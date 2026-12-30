"""The one path to any tool: resolve, allowlist, validate, policy, execute, trace, state."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import approval, policy, recovery
from .budget import Budget, LimitReached
from .clock import Clock
from .events import EventLog
from .memory import PreferenceStore
from .registry import ToolRegistry
from .skills import Skill
from .state import Change, SessionState


@dataclass
class Run:
    """Everything that belongs to one user turn."""

    run_id: str
    user_id: str
    budget: Budget
    mode: str = "react"
    state: SessionState = field(default_factory=SessionState)
    results: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    # The user's own words, which decide whether a preference may change.
    message: str = ""
    # The one skill loaded in this turn.
    skill: Skill | None = None
    # The booking proposal made in this turn. It ends the turn and is the reply.
    proposal: str = ""


class Dispatcher:
    def __init__(
        self,
        registry: ToolRegistry,
        clock: Clock,
        events: EventLog,
        airports: Mapping[str, str],
        preferences: PreferenceStore,
        skills: Mapping[str, Skill],
        travelers: Callable[[], Mapping[str, Any]] | None = None,
        approval_ttl: int = 300,
        faults: recovery.Faults | None = None,
        call_timeout: float = recovery.CALL_TIMEOUT_SECONDS,
    ) -> None:
        self._registry = registry
        self._clock = clock
        self._events = events
        self._airports = airports
        self._preferences = preferences
        self._skills = skills
        self._travelers = travelers
        self._approval_ttl = approval_ttl
        self._faults = faults or recovery.Faults()
        self._call_timeout = call_timeout
        # Calls run one at a time, in the order proposed, so state updates are predictable.
        self._lock = asyncio.Lock()

    @property
    def clock(self) -> Clock:
        return self._clock

    def passengers_of(self, user_id: str) -> list[str]:
        rows = self._travelers()["passengers"] if self._travelers else []
        return [row["id"] for row in rows if row["user_id"] == user_id]

    def new_approval(self, run: Run, flight: Mapping[str, Any], passenger_ids: list[str]) -> str:
        """Store one pending approval, replacing any earlier one, and return the proposal."""
        pending = approval.create(
            run.state.session_id,
            run.user_id,
            flight["id"],
            passenger_ids,
            flight["fare_inr_per_passenger"],
            self._clock.now(),
            self._approval_ttl,
        )
        run.state.approval = pending
        self._events.emit(
            "approval_requested",
            run.run_id,
            approval=pending.approval_id,
            flight=pending.flight_id,
            price=pending.total_inr,
            expires=pending.expires_at.isoformat(timespec="seconds"),
        )
        departed = datetime.fromisoformat(flight["departure_at"]) < self._clock.now()
        return approval.describe(pending, dict(flight), departed)

    async def write(self, writer: Any, args: Mapping[str, Any], run: Run) -> dict[str, Any]:
        """The one booking call, on the short-lived server. Only booking.py uses it,
        after an approval. It is the same path: allowlist, rules, budget and events."""
        async with self._lock:
            tool = "book_flight"
            if tool not in self._registry.allowlist.get(run.mode, {}).get("ask", []):
                return self._deny(run, tool, "NOT_ALLOWED", f"{tool} is not allowed")
            cleaned = policy.BookingWrite.model_validate(dict(args)).model_dump()
            self._events.emit(
                "policy_decision", run.run_id, tool=tool, decision="allow", reason="approved by the user"
            )
            run.budget.use_tool_call()
            self._events.emit("tool_started", run.run_id, tool=tool, args=cleaned)
            started = run.budget.elapsed()
            simulated = False
            try:
                timeout = min(run.budget.remaining_seconds(), self._call_timeout)
                raw = await asyncio.wait_for(writer.ainvoke(cleaned), timeout)
                if self._faults.take("book_timeout_after_write"):
                    simulated = True
                    raise TimeoutError  # the server answered, the harness never hears it
                result = policy.parse_result(raw)
            except TimeoutError:
                result = {"ok": False, "error_code": "TIMEOUT", "error": "The booking call timed out"}
            except Exception as error:
                result = {"ok": False, "error_code": "TOOL_ERROR", "error": f"{tool} failed ({type(error).__name__})"}
            self._finish(run, tool, started, result, simulated)
            return result

    async def _propose(self, flight_id: str, run: Run) -> dict[str, Any]:
        """The "ask" answer: read the fare and seats, store an approval, book nothing."""
        passengers = self.passengers_of(run.user_id)[:1]
        if run.proposal:
            return self._deny(run, "book_flight", "ONE_AT_A_TIME", "A proposal is already waiting")
        if not passengers:
            return self._deny(run, "book_flight", "NOT_AVAILABLE", "Booking is not available")
        details = await self._call("get_flight_details", {"flight_id": flight_id}, run, True)
        if not details["ok"]:
            return details
        flight = details["flight"]
        if datetime.fromisoformat(flight["departure_at"]).date() < self._clock.now().date():
            return self._deny(run, "book_flight", "FLIGHT_PAST", f"{flight_id} left on an earlier day")
        if details.get("remaining_seats", 0) < len(passengers):
            return self._deny(run, "book_flight", "SOLD_OUT", f"{flight_id} has no seats left")
        self._events.emit(
            "policy_decision", run.run_id, tool="book_flight", decision="ask", reason="needs the user's approval"
        )
        run.proposal = self.new_approval(run, flight, passengers)
        return {"ok": True, "status": "awaiting_approval", "booked": False}

    async def call(
        self, tool: str, args: Mapping[str, Any], run: Run, recheck: bool = False
    ) -> dict[str, Any]:
        """`recheck` marks the harness's own verification reads. They repeat by
        design, so only the repeated-call rule is skipped. Everything else applies."""
        async with self._lock:
            return await self._call(tool, args, run, recheck)

    async def _call(self, tool: str, args: Mapping[str, Any], run: Run, recheck: bool) -> dict[str, Any]:
        if not recheck and run.budget.is_repeat(tool, dict(args)):
            return self._deny(run, tool, "REPEATED_CALL", "Same call proposed a third time. Use the earlier result.")
        # 1. Resolve and 2. allowlist.
        if tool not in self._registry.found():
            return self._deny(run, tool, "UNKNOWN_TOOL", f"There is no tool called {tool}")
        if tool not in self._registry.names(run.mode):
            return self._deny(run, tool, "NOT_ALLOWED", f"{tool} is not allowed")
        # 3. Validate. A flight search is first filled from the stored constraints.
        given: set[str] = set()
        cleared: set[str] = set()
        if tool == "search_flights" and run.mode == "react":
            given = {name for name, value in args.items() if value is not None}
            args, cleared = run.state.search_arguments(args)
        cleaned, problem = policy.validate(tool, args, self._clock.now().date(), self._airports)
        if cleaned is None:
            return self._deny(run, tool, "INVALID_ARGUMENT", problem)
        # 4. Policy.
        decision = policy.decide(tool, run.mode, self._registry.allowlist)
        if decision.action == "ask" and tool == "book_flight":
            return await self._propose(cleaned["flight_id"], run)
        if decision.action != "allow":
            return self._deny(run, tool, "NOT_ALLOWED", decision.reason)
        if tool in ("save_preference", "forget_preference"):
            saved = self._preferences.get(run.user_id)
            refusal = policy.unrequested(tool, cleaned, run.message, self._airports, saved)
            if refusal:
                return self._deny(run, tool, "NOT_REQUESTED", refusal)
        self._events.emit("policy_decision", run.run_id, tool=tool, decision="allow", reason=decision.reason)
        # 5. Execute, inside the budget. 6. Trace.
        run.budget.use_tool_call()
        self._events.emit("tool_started", run.run_id, tool=tool, args=cleaned)
        started = run.budget.elapsed()
        changes: list[Change] = []
        if tool == "select_flight":
            # A local tool: it only reads and writes this session's state.
            result, changes = run.state.select(**cleaned)
            if result["ok"]:
                self._mark_departed([result["flight"]])
        elif tool == "save_preference":
            result = self._save(run, **cleaned)
        elif tool == "forget_preference":
            result = self._forget(run, **cleaned)
        elif tool == "load_skill":
            result = self._load(run, **cleaned)
        else:
            # A server tool, and only reads reach here. A failed one is tried once more.
            result, simulated = await self._execute(tool, cleaned, run)
            if recovery.transient(result):
                self._finish(run, tool, started, result, simulated)
                run.budget.use_tool_call()
                self._events.emit(
                    "retry_scheduled", run.run_id, tool=tool, attempt=2, reason=result["error_code"]
                )
                self._events.emit("tool_started", run.run_id, tool=tool, args=cleaned)
                started = run.budget.elapsed()
                result, simulated = await self._execute(tool, cleaned, run)
        self._finish(run, tool, started, result)
        # 7. State, only from calls that succeeded.
        # A planner's searches leave the chat's own search and list as they were.
        if run.mode != "react":
            run.state.note_result(result)
        elif result["ok"]:
            if tool == "search_flights":
                changes += run.state.accept_search(cleaned, cleared, given)
            changes += run.state.record_result(tool, result)
        for change in changes:
            self._events.emit("state_changed", run.run_id, field=change.field, old=change.old, new=change.new)
        run.results.append((tool, result))
        return result

    def _save(self, run: Run, key: str, value: str) -> dict[str, Any]:
        self._preferences.save(run.user_id, key, value)
        self._events.emit("preference_changed", run.run_id, key=key, action="saved")
        return {"ok": True, "saved": {key: value}}

    def _forget(self, run: Run, key: str) -> dict[str, Any]:
        removed = self._preferences.forget(run.user_id, key)
        if removed:
            self._events.emit("preference_changed", run.run_id, key=key, action="forgotten")
        return {"ok": True, "forgotten": key, "was_saved": removed}

    def _load(self, run: Run, name: str) -> dict[str, Any]:
        skill = self._skills.get(name)
        if skill is None:
            return {"ok": False, "error_code": "UNKNOWN_SKILL", "error": f"There is no skill called {name}"}
        run.skill = skill
        self._events.emit("skill_loaded", run.run_id, skill=name)
        # The text goes into the instructions, not into this untrusted result.
        return {"ok": True, "loaded": name}

    def _finish(
        self, run: Run, tool: str, started: float, result: Mapping[str, Any], simulated: bool = False
    ) -> None:
        details: dict[str, Any] = {"ok": result["ok"]}
        if result["ok"]:
            if "count" in result:
                details["count"] = result["count"]
            found = result.get("flights") or result.get("hotels") or result.get("activities")
            if found:
                details["ids"] = [item["id"] for item in found]
        else:
            details["error_code"] = result.get("error_code")
        if simulated:
            details["simulated"] = True
        self._events.emit(
            "tool_finished", run.run_id, tool=tool, seconds=round(run.budget.elapsed() - started, 1), **details
        )

    async def _execute(self, tool: str, args: dict[str, Any], run: Run) -> tuple[dict[str, Any], bool]:
        """Call the MCP server once. Returns the result and whether its failure was simulated."""
        remaining = run.budget.remaining_seconds()
        timed_out = {"ok": False, "error_code": "TIMEOUT", "error": f"{tool} timed out"}
        if self._faults.take("read_timeout_once"):
            return timed_out, True
        try:
            raw = await asyncio.wait_for(self._registry.get(tool).ainvoke(args), min(remaining, self._call_timeout))
            return self._check(tool, policy.parse_result(raw), run), False
        except LimitReached:
            raise
        except TimeoutError:
            if remaining <= self._call_timeout:  # it was the run's time that ran out
                raise LimitReached("seconds", run.budget.limits.seconds) from None
            return timed_out, False
        except Exception as error:  # a broken server must not end the chat
            return {"ok": False, "error_code": "TOOL_ERROR", "error": f"{tool} failed ({type(error).__name__})"}, False

    def _deny(self, run: Run, tool: str, code: str, reason: str) -> dict[str, Any]:
        self._events.emit("policy_decision", run.run_id, tool=tool, decision="deny", reason=reason)
        return {"ok": False, "error_code": code, "error": reason}

    def _check(self, tool: str, result: dict[str, Any], run: Run) -> dict[str, Any]:
        if not result["ok"]:
            return result
        if tool == "get_booking" and result.get("booking", {}).get("user_id") != run.user_id:
            # The server does not check the caller, so the harness must.
            self._events.emit(
                "policy_decision", run.run_id, tool=tool, decision="deny", reason="booking of another user"
            )
            return {"ok": False, "error_code": "PERMISSION_DENIED", "error": "That booking is not yours"}
        flights = list(result.get("flights") or [])
        if result.get("flight"):
            flights.append(result["flight"])
        self._mark_departed(flights)
        return result

    def _mark_departed(self, flights: list[dict[str, Any]]) -> None:
        now = self._clock.now()
        for flight in flights:
            flight["departed"] = datetime.fromisoformat(flight["departure_at"]) < now
