"""The chat loop. One ReAct run per message, with state kept for the session."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from openai import APIConnectionError, APIError, APIStatusError

from . import approval, booking, context, planner, recovery, router, verify
from .budget import Budget, LimitReached, Limits
from .clock import Clock
from .config import PLAN_LIMITS, RUNTIME_DATASET, Settings, check_user, load_travelers, prepare_dataset
from .dispatch import Dispatcher, Run
from .events import EventLog, Redactor
from .mcp_client import connect
from .memory import PreferenceStore
from .model import ModelGateway, Tracing, create_model
from .policy import airport_aliases
from .ratelimit import RateLimiter
from .react import run_react
from .registry import ToolRegistry, load_allowlist
from .skills import load_skills
from .state import SessionState
from .tools import BOOK_FLIGHT, LOCAL_TOOLS

MODE = router.REACT
# A bare confirmation while a booking waits. The harness answers it, so no model
# can reply as if it had approved anything.
CONFIRMATION = re.compile(
    r"\W*(yes|yeah|yep|ok|okay|sure|confirm|confirmed|approve|approved|go ahead|do it|book it)"
    r"(\W+(please|yes|go ahead|do it|book it))*\W*",
    re.IGNORECASE,
)


class Assistant:
    """Handles one message at a time for one user and one session."""

    def __init__(
        self,
        model: BaseChatModel,
        registry: ToolRegistry,
        clock: Clock,
        events: EventLog,
        user_id: str,
        airports: dict[str, str],
        limits: Limits = Limits(),
        callbacks: Sequence[Any] = (),
        preferences: PreferenceStore | None = None,
        limiter: RateLimiter | None = None,
        plan_limits: Limits = PLAN_LIMITS,
        seed_candidate: str | None = None,
        travelers: Callable[[], Any] | None = None,
        open_writer: Callable[[], Any] | None = None,
        approval_ttl: int = 300,
        fault: str = "",
        call_timeout: float = recovery.CALL_TIMEOUT_SECONDS,
    ) -> None:
        self._model = model
        self._registry = registry.masked(BOOK_FLIGHT).extended(LOCAL_TOOLS)
        self._clock = clock
        self._events = events
        self._gateway = ModelGateway(events, limiter)
        self._preferences = preferences or PreferenceStore()
        self._skills = load_skills()
        self._dispatcher = Dispatcher(
            self._registry, clock, events, airports, self._preferences, self._skills, travelers, approval_ttl,
            recovery.Faults(fault), call_timeout,
        )
        self._open_writer = open_writer
        self._limits = limits
        self._plan_limits = plan_limits
        self._seed_candidate = seed_candidate
        self._airports = airports
        self._callbacks = callbacks
        self.user_id = user_id
        self.session_id = str(uuid4())
        self.state = SessionState(session_id=self.session_id, user_id=user_id)

    async def turn(self, message: str) -> str:
        if message.strip().lower() in approval.COMMANDS:
            return await self._command(message.strip().lower())
        pending = self.state.approval
        if pending and pending.status == "pending" and CONFIRMATION.fullmatch(message):
            return (
                "A chat reply approves nothing, and nothing is booked. "
                "Type /approve to book or /deny to cancel."
            )
        run_id = uuid4()
        mode = router.mode_for(message)
        limits = self._plan_limits if mode == router.PLAN_EXECUTE else self._limits
        run = Run(str(run_id), self.user_id, Budget(limits), mode, self.state, message=message)
        self._events.emit("run_started", run.run_id, session=self.session_id[:8], user=self.user_id)
        self._events.emit("clock_read", run.run_id, now=self._clock.now().isoformat())
        self._events.emit("mode_selected", run.run_id, mode=mode)
        reason = "answered"
        trip: planner.Planner | None = None
        try:
            if mode == router.PLAN_EXECUTE:
                trip = self._planner(run)
                metadata = {"session_id": self.session_id, "user_id": self.user_id, "turn_id": run.run_id}
                answer = await trip.answer(message, self._callbacks, metadata)
            else:
                messages = context.build(
                    self._clock,
                    self._registry.names(MODE),
                    message,
                    self.state,
                    self._preferences.get(self.user_id),
                    self._skills,
                )
                answer, messages = await self._ask(messages, run, run_id)
                if run.proposal:
                    reason, answer = "approval_requested", run.proposal
                elif not answer:
                    reason, answer = "empty_reply", "The model sent an empty reply. Please try again."
                else:
                    reason, answer = await self._ground(answer, messages, message, run)
        except LimitReached as limit:
            self._events.emit("limit_reached", run.run_id, limit=limit.limit, value=limit.value)
            reason = "limit_reached"
            found = (
                planner.partial(trip.plan, run, self._clock.now()) if trip else verify.summarize(run.results)
            )
            answer = f"I stopped at the {limit.limit} limit of {limit.value}, so this is partial. {limit.note}\n{found}"
        except APIError as error:
            reason, answer = "model_error", explain(error)
        # A proposal made before a failure is still waiting, so still show it.
        if run.proposal and reason != "approval_requested":
            reason, answer = "approval_requested", run.proposal
        if reason != "model_error":
            self.state.remember(message, answer)
        self._finished(run, reason)
        return answer

    async def _command(self, command: str) -> str:
        """/approve and /deny are handled by code, with no model call."""
        run = Run(str(uuid4()), self.user_id, Budget(self._limits), MODE, self.state, message=command)
        self._events.emit("run_started", run.run_id, session=self.session_id[:8], user=self.user_id)
        self._events.emit("clock_read", run.run_id, now=self._clock.now().isoformat())
        try:
            reason, answer = await booking.handle(
                command, run, self._dispatcher, self._events, self._open_writer
            )
        except LimitReached as limit:
            self._events.emit("limit_reached", run.run_id, limit=limit.limit, value=limit.value)
            reason = "limit_reached"
            answer = (
                f"I stopped at the {limit.limit} limit. I cannot confirm a booking. "
                f"Check your bookings before trying again. {limit.note}".rstrip()
            )
        self.state.remember(command, answer)
        self._finished(run, reason)
        return answer

    def _finished(self, run: Run, reason: str) -> None:
        self._events.emit(
            "run_finished",
            run.run_id,
            reason=reason,
            model_calls=run.budget.model_calls,
            tool_calls=run.budget.tool_calls,
            seconds=round(run.budget.elapsed(), 1),
        )

    def _planner(self, run: Run) -> planner.Planner:
        return planner.Planner(
            self._model,
            self._gateway,
            self._dispatcher,
            self._events,
            self._clock,
            self._airports,
            self._preferences.get(self.user_id),
            self._skills,
            run,
            self._seed_candidate,
        )

    async def _ask(
        self, messages: list[BaseMessage], run: Run, trace_id: UUID, name: str = "travel-turn"
    ) -> tuple[str, list[BaseMessage]]:
        messages = await run_react(
            self._model,
            self._registry.tools(MODE),
            messages,
            self._gateway,
            self._dispatcher,
            run,
            self._callbacks,
            trace_id,
            {"session_id": self.session_id, "user_id": self.user_id, "turn_id": run.run_id},
            name,
        )
        return str(messages[-1].text).strip(), messages

    async def _ground(
        self, answer: str, messages: list[BaseMessage], message: str, run: Run
    ) -> tuple[str, str]:
        """Check the flight IDs in the answer, with one correction attempt."""
        unknown = verify.ungrounded_ids(answer, run.results, message, run.state.grounded_ids)
        self._report_grounding(run, unknown)
        if not unknown:
            return "answered", answer
        correction = HumanMessage(
            f"Your answer mentioned {', '.join(unknown)}, which no tool returned. "
            "Answer again using only tool results."
        )
        answer, _ = await self._ask([*messages, correction], run, uuid4(), "travel-correction")
        unknown = verify.ungrounded_ids(answer, run.results, message, run.state.grounded_ids)
        self._report_grounding(run, unknown)
        if answer and not unknown:
            return "answered", answer
        return "ungrounded", f"I could not give a reliable answer. The tools returned:\n{verify.summarize(run.results)}"

    def _report_grounding(self, run: Run, unknown: list[str]) -> None:
        details = {"unknown_ids": unknown} if unknown else {}
        self._events.emit(
            "verification_finished", run.run_id, kind="grounding", result="fail" if unknown else "pass", **details
        )


def explain(error: APIError) -> str:
    """A plain message for a failed model call. Never shows the raw error."""
    if isinstance(error, APIStatusError):
        if error.status_code in (401, 403):
            return "The model provider refused the key. Check OPENAI_API_KEY in .env."
        if error.status_code == 429:
            return "The model provider's rate limit was reached. Wait a minute and try again."
        return f"The model provider returned an error ({error.status_code}). Please try again."
    if isinstance(error, APIConnectionError):
        return "The model provider could not be reached in time. Check your connection."
    return "The model call failed. Please try again."


async def chat(
    settings: Settings,
    user_id: str,
    dataset: Path = RUNTIME_DATASET,
    model: BaseChatModel | None = None,
    clock: Clock | None = None,
    read: Callable[[str], str] = input,
    write: Callable[[str], None] = print,
    seed_candidate: str | None = None,
) -> EventLog:
    prepare_dataset(target=dataset)
    travelers = load_travelers(dataset)
    check_user(user_id, travelers)
    model = model or create_model(settings)
    clock = clock or Clock()
    names = [item["display_name"] for item in travelers["users"] + travelers["passengers"]]
    redactor = Redactor(settings.secrets, names)
    events = EventLog(clock, redactor, write)
    # Tracing goes only through the redacting client below, never LangChain's own.
    os.environ["LANGSMITH_TRACING"] = "false"
    tracing = Tracing(settings, redactor)

    write("Starting the travel tools ...")
    async with connect(settings.server_python, dataset) as tools:
        registry = ToolRegistry(tools, load_allowlist())
        events.emit(
            "tools_discovered",
            "startup",
            found=len(registry.found()),
            allowed=len(registry.names(MODE)),
            allowed_names=registry.names(MODE),
            not_allowed=[n for n in registry.found() if n not in registry.names(MODE)],
        )
        if not settings.tracing:
            write("LangSmith tracing is off.")
        airports = airport_aliases(json.loads((dataset / "airports.json").read_text(encoding="utf-8")))
        preferences = PreferenceStore(dataset / "preferences.json")
        assistant = Assistant(
            model, registry, clock, events, user_id, airports, settings.react_limits, tracing.callbacks,
            preferences,
            # Beside the dataset, so --reset does not forget what was really used.
            RateLimiter(settings.rate_limits, clock, dataset.parent / "model_usage.json"),
            settings.plan_limits,
            seed_candidate,
            lambda: load_travelers(dataset),
            lambda: booking.write_server(settings.server_python, dataset),
            settings.approval_ttl,
            settings.fault,
        )
        write(f"AI Travel Companion, user {user_id}. Type /quit to leave, /approve or /deny to answer a booking.")
        if settings.fault:
            write(f"Simulated fault: {settings.fault}, once in this session.")
        if seed_candidate:
            write(f"Seeded run: trip plans start from the {seed_candidate} candidate.")
        saved = ", ".join(f"{key}={value}" for key, value in preferences.get(user_id).items())
        write(f"Saved preferences: {saved or 'none'}")
        write(f"Skills (loaded when a message needs one): {', '.join(load_skills()) or 'none'}")
        try:
            while True:
                try:
                    message = read("\nYou: ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if message == "/quit":
                    break
                if message:
                    write(f"\nAssistant: {await assistant.turn(message)}")
        finally:
            tracing.flush()
    write("Goodbye.")
    return events
