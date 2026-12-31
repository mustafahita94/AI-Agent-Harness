"""One demo session: runs turns through the harness and keeps what the pages show.

The harness replies in text and reports events. This module adds the records
behind them (flight times, the drafts of a trip, the stored booking), all read
from the same tools and state. It decides nothing.
"""

from __future__ import annotations

import asyncio
import json
import time
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from langchain_core.language_models import BaseChatModel

from travel_assistant import booking, router
from travel_assistant.approval import APPROVE, DENY, Approval
from travel_assistant.budget import Budget
from travel_assistant.cli import MODE, Assistant
from travel_assistant.clock import Clock
from travel_assistant.config import Settings, load_travelers
from travel_assistant.dispatch import Run
from travel_assistant.events import EventLog, Redactor
from travel_assistant.memory import PreferenceStore
from travel_assistant.model import Tracing
from travel_assistant.planner import Planner
from travel_assistant.policy import airport_aliases, parse_result
from travel_assistant.ratelimit import RateLimiter
from travel_assistant.registry import ToolRegistry, load_allowlist
from travel_assistant.skills import load_skills
from travel_assistant.state import TripPlan

SEED = "premium"
KEPT_TURNS = 100


class Refused(Exception):
    """A request that cannot start. The message is shown to the user."""


class WebEvents(EventLog):
    """Also hands each event, already redacted, to the turn that is running."""

    def __init__(self, clock: Clock, redactor: Redactor) -> None:
        super().__init__(clock, redactor)
        self.turn: list[dict[str, Any]] = []
        self._started = time.monotonic()
        self._listener: Callable[[dict[str, Any]], None] | None = None

    def begin(self, listener: Callable[[dict[str, Any]], None]) -> None:
        self.turn = []
        self._started = time.monotonic()
        self._listener = listener

    def emit(self, name: str, run_id: str, **details: Any) -> None:
        super().emit(name, run_id, **details)
        event = {
            **json.loads(json.dumps(self.records[-1], default=str)),
            "time": self._clock.now().strftime("%H:%M:%S"),
            "at": round(time.monotonic() - self._started, 2),
        }
        self.turn.append(event)
        if self._listener:
            self._listener(event)


class WebAssistant(Assistant):
    """The same assistant. It also keeps every trip draft, and lets a click select a flight."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.drafts: list[dict[str, Any]] = []

    def seed(self, on: bool) -> None:
        self._seed_candidate = SEED if on else None

    def _planner(self, run: Run) -> Planner:
        planner = super()._planner(run)
        verify = planner._verify

        async def recorded(state: Any) -> Any:
            result = await verify(state)
            self.drafts.append(_draft(planner.plan))
            return result

        planner._verify = recorded  # a replan overwrites the plan's check, so copy each one
        return planner

    async def pick(self, flight_id: str) -> str:
        """Select a flight from a card. Same dispatch path as the model's call, but no model."""
        message = f"Select flight {flight_id}."
        run = Run(str(uuid4()), self.user_id, Budget(self._limits), MODE, self.state, message=message)
        self._events.emit("run_started", run.run_id, session=self.session_id[:8], user=self.user_id)
        result = await self._dispatcher.call("select_flight", {"flight_id": flight_id}, run)
        answer = f"Selected {flight_id}." if result["ok"] else f"I could not select that flight: {result['error']}."
        self.state.remember(message, answer)
        self._finished(run, "answered" if result["ok"] else "rejected")
        return answer


def _draft(plan: TripPlan) -> dict[str, Any]:
    """One checked choice of a trip, as it was when it was checked."""
    chosen = plan.candidate
    records = {r["id"]: r for task in plan.tasks for r in task.records if "id" in r}
    ids = [chosen.outbound_id, chosen.return_id, chosen.stay_id, *chosen.activity_ids]
    return {
        **plan.verification.model_dump(mode="json"),
        "replan": plan.replans,
        "records": {i: records[i] for i in ids if i in records},
        "picked_by_harness": list(plan.picked_by_harness),
    }


class DemoSession:
    def __init__(
        self,
        settings: Settings,
        model: BaseChatModel,
        tools: list[Any],
        dataset: Path,
        user_id: str,
        clock: Clock,
        scripted: bool,
    ) -> None:
        self._settings = settings
        self._model = model
        self._tools = {tool.name: tool for tool in tools}
        self._registry = ToolRegistry(tools, load_allowlist())
        self._dataset = dataset
        self._clock = clock
        self._scripted = scripted
        self.user_id = user_id
        travelers = load_travelers(dataset)
        self._names = {row["id"]: row["display_name"] for row in travelers["users"] + travelers["passengers"]}
        redactor = Redactor(settings.secrets, self._names.values())
        self._events = WebEvents(clock, redactor)
        self._tracing = Tracing(settings, redactor)
        self._airports = airport_aliases(json.loads((dataset / "airports.json").read_text(encoding="utf-8")))
        self._preferences = PreferenceStore(dataset / "preferences.json")
        self._limiter = (
            None if scripted else RateLimiter(settings.rate_limits, clock, dataset.parent / "model_usage.json")
        )
        self._turns: list[dict[str, Any]] = []
        self._task: asyncio.Task[None] | None = None
        self.new_chat()

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def close(self) -> None:
        self._tracing.flush()

    def new_chat(self, fault: str = "") -> None:
        """A new session of the harness. Earlier runs stay in the inspector."""
        if self.busy:
            raise Refused("Wait for the current run to finish.")
        self._fault = fault
        self._assistant = WebAssistant(
            self._model,
            self._registry,
            self._clock,
            self._events,
            self.user_id,
            self._airports,
            self._settings.react_limits,
            self._tracing.callbacks,
            self._preferences,
            self._limiter,
            self._settings.plan_limits,
            None,
            lambda: load_travelers(self._dataset),
            lambda: booking.write_server(self._settings.server_python, self._dataset),
            self._settings.approval_ttl,
            fault,
        )

    # What the pages can ask for.

    def say(self, message: str, seeded: bool = False) -> AsyncIterator[dict[str, Any]]:
        assistant = self._assistant
        seeded = seeded and router.mode_for(message) == router.PLAN_EXECUTE

        async def work() -> str:
            assistant.seed(seeded)
            return await assistant.turn(message)

        return self._run(message, work)

    def select(self, flight_id: str) -> AsyncIterator[dict[str, Any]]:
        return self._run(f"Select flight {flight_id}.", lambda: self._assistant.pick(flight_id))

    def answer_approval(self, approval_id: str, approve: bool) -> AsyncIterator[dict[str, Any]]:
        """Answer the approval the user is looking at, never a newer one."""
        pending = self._assistant.state.approval
        if pending is None or pending.approval_id != approval_id or pending.status != "pending":
            raise Refused("That approval is no longer waiting. Nothing was booked by this click.")
        command = APPROVE if approve else DENY
        label = "Approve booking" if approve else "Deny booking"
        return self._run(label, lambda: self._assistant.turn(command))

    def _run(self, message: str, work: Callable[[], Awaitable[str]]) -> AsyncIterator[dict[str, Any]]:
        if self.busy:
            raise Refused("Wait for the current run to finish.")
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._events.begin(lambda event: queue.put_nowait({"type": "event", "event": event}))
        # A task of its own, so that closing the page cannot stop a booking halfway.
        self._task = asyncio.create_task(self._turn(message, work, queue))

        async def items() -> AsyncIterator[dict[str, Any]]:
            while (item := await queue.get()) is not None:
                yield item

        return items()

    async def _turn(self, message: str, work: Callable[[], Awaitable[str]], queue: asyncio.Queue[Any]) -> None:
        self._assistant.drafts = []
        try:
            reply = await work()
            self._turns = [*self._turns, await self._describe(message, reply)][-KEPT_TURNS:]
            queue.put_nowait({"type": "done", "turn": self._public(self._turns[-1])})
        except Exception:  # the page must hear that the run ended
            traceback.print_exc()
            queue.put_nowait({"type": "error", "error": "The run stopped because of an unexpected error. See the server log."})
        finally:
            queue.put_nowait(None)

    # What the pages show.

    async def _describe(self, message: str, reply: str) -> dict[str, Any]:
        events = list(self._events.turn)
        state = self._assistant.state
        ended = next((e for e in reversed(events) if e["event"] == "run_finished"), {})
        mode = next((e["mode"] for e in events if e["event"] == "mode_selected"), MODE)
        reason = ended.get("reason", "reminder")
        searched = mode == MODE and any(
            e["event"] == "tool_finished" and e["tool"] == "search_flights" and e["ok"] for e in events
        )
        turn: dict[str, Any] = {
            "id": ended.get("run_id") or str(uuid4()),
            "session": self._assistant.session_id,
            "message": message,
            "reply": reply,
            "mode": mode,
            "reason": reason,
            "events": events,
            "scripted": self._scripted,
            "flights": [await self._flight(option.id) for option in state.last_results] if searched else [],
        }
        if reason == "approval_requested" and state.approval:
            turn["approval"] = state.approval
            turn["approval_flight"] = await self._flight(state.approval.flight_id)
        if reason == "booked":
            stored = await self._read("get_booking", {"reference": state.last_booking_ref})
            turn["booking"] = {
                **stored["booking"],
                "flight": await self._flight(stored["booking"]["flight_id"]),
                "passengers": [self._names[i] for i in stored["booking"]["passenger_ids"]],
            }
        if mode == router.PLAN_EXECUTE and any(e["event"] == "plan_created" for e in events):
            plan = state.trip
            turn["trip"] = {
                **plan.model_dump(mode="json", include={
                    "origin", "destination", "start_date", "end_date", "travelers", "budget_inr", "seeded",
                }),
                "tasks": [{"kind": t.kind, "status": t.status, "ids": t.result_ids} for t in plan.tasks],
                "drafts": self._assistant.drafts,
            }
        return turn

    async def _read(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """A read for display only. Nothing here can write: these servers refuse bookings."""
        return parse_result(await self._tools[tool].ainvoke(args))

    async def _flight(self, flight_id: str) -> dict[str, Any]:
        details = await self._read("get_flight_details", {"flight_id": flight_id})
        return {**details["flight"], "remaining_seats": details["remaining_seats"], "policy": details["policy"]}

    def _public(self, turn: dict[str, Any]) -> dict[str, Any]:
        pending: Approval | None = turn.get("approval")
        if pending is None:
            return turn
        status = pending.status
        if status == "pending" and pending is not self._assistant.state.approval:
            status = "replaced"
        return {
            **turn,
            "approval": {
                "id": pending.approval_id,
                "status": status,
                "expires_at": pending.expires_at.isoformat(),
                "passengers": [{"id": i, "name": self._names[i]} for i in pending.passenger_ids],
                "fare_inr": pending.fare_inr_per_passenger,
                "total_inr": pending.total_inr,
            },
        }

    def snapshot(self) -> dict[str, Any]:
        react, plan = self._settings.react_limits, self._settings.plan_limits
        rules = load_allowlist()
        listed = {name for mode in rules.values() for names in mode.values() for name in names}

        def rule(mode: str, tool: str) -> str:
            return next((action for action in ("allow", "ask") if tool in rules[mode][action]), "blocked")

        return {
            "scripted": self._scripted,
            "model": None if self._scripted else self._settings.model_name,
            "now": self._clock.now().isoformat(),
            "user": {"id": self.user_id, "name": self._names[self.user_id]},
            "session": self._assistant.session_id,
            "busy": self.busy,
            "fault": self._fault,
            "preferences": self._preferences.get(self.user_id),
            "skills": sorted(load_skills()),
            "selected": self._assistant.state.selected_flight_id,
            "limits": {
                "react": {"model_calls": react.model_calls, "tool_calls": react.tool_calls, "seconds": react.seconds},
                "plan_execute": {
                    "model_calls": plan.model_calls, "tool_calls": plan.tool_calls,
                    "seconds": plan.seconds, "replans": plan.replans,
                },
            },
            "approval_seconds": self._settings.approval_ttl,
            "permissions": [
                {"tool": tool, "react": rule("react", tool), "plan_execute": rule("plan_execute", tool)}
                for tool in sorted(listed, key=lambda t: (rule("react", t) != "allow", t))
            ],
            "turns": [self._public(turn) for turn in self._turns],
        }
