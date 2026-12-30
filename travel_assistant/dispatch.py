"""The one path to any tool: resolve, allowlist, validate, policy, execute, trace, state."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import policy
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


class Dispatcher:
    def __init__(
        self,
        registry: ToolRegistry,
        clock: Clock,
        events: EventLog,
        airports: Mapping[str, str],
        preferences: PreferenceStore,
        skills: Mapping[str, Skill],
    ) -> None:
        self._registry = registry
        self._clock = clock
        self._events = events
        self._airports = airports
        self._preferences = preferences
        self._skills = skills
        # Calls run one at a time, in the order proposed, so state updates are predictable.
        self._lock = asyncio.Lock()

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
            result = await self._execute(tool, cleaned, run)
        details = {"ok": result["ok"]}
        if result["ok"]:
            if "count" in result:
                details["count"] = result["count"]
            found = result.get("flights") or result.get("hotels") or result.get("activities")
            if found:
                details["ids"] = [item["id"] for item in found]
        else:
            details["error_code"] = result.get("error_code")
        self._events.emit(
            "tool_finished", run.run_id, tool=tool, seconds=round(run.budget.elapsed() - started, 1), **details
        )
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

    async def _execute(self, tool: str, args: dict[str, Any], run: Run) -> dict[str, Any]:
        """Call the MCP server inside the remaining time."""
        try:
            raw = await asyncio.wait_for(self._registry.get(tool).ainvoke(args), run.budget.remaining_seconds())
            return self._check(tool, policy.parse_result(raw), run)
        except LimitReached:
            raise
        except TimeoutError:
            raise LimitReached("seconds", run.budget.limits.seconds) from None
        except Exception as error:  # a broken server must not end the chat
            return {"ok": False, "error_code": "TOOL_ERROR", "error": f"{tool} failed ({type(error).__name__})"}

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
