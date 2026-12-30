"""Typed records kept for one session, and the only code that changes them.

State comes from accepted arguments and successful tool results, never from model
text. It lives in memory and is gone when the session ends.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import BaseModel, Field

from .approval import Approval
from .verify import VerificationResult, flight_ids

# Three turns of user message and reply.
RECENT_MESSAGES = 6


class SearchConstraints(BaseModel):
    origin: str | None = None
    destination: str | None = None
    departure_date: date | None = None
    max_fare_inr: int | None = None
    time_of_day: str | None = None


SEARCH_FIELDS = tuple(SearchConstraints.model_fields)


class FlightOption(BaseModel):
    id: str
    origin: str
    destination: str
    departure_at: datetime
    fare_inr_per_passenger: int
    policy_id: str


# The fixed task kinds of a plan, in the order they run.
TASK_KINDS = ("outbound_flight", "return_flight", "stay", "estimates", "activities")


class PlanTask(BaseModel):
    kind: str
    status: str = "pending"
    result_ids: list[str] = Field(default_factory=list)
    # The records the tool returned, which the draft picks from.
    records: list[dict[str, Any]] = Field(default_factory=list)


class TripCandidate(BaseModel):
    outbound_id: str | None = None
    return_id: str | None = None
    stay_id: str | None = None
    activity_ids: list[str] = Field(default_factory=list)


class TripPlan(BaseModel):
    origin: str
    destination: str
    start_date: date
    end_date: date
    travelers: int = 1
    budget_inr: int | None = None
    comfort_level: str = "any"
    time_of_day: str = "any"
    trip_theme: str | None = None
    tasks: list[PlanTask] = Field(default_factory=list)
    candidate: TripCandidate | None = None
    picked_by_harness: list[str] = Field(default_factory=list)
    # The check of the current candidate, and how many replans it took.
    verification: VerificationResult | None = None
    replans: int = 0
    seeded: str | None = None

    def task(self, kind: str) -> PlanTask:
        return next(task for task in self.tasks if task.kind == kind)


@dataclass(frozen=True)
class Change:
    field: str
    old: Any
    new: Any


class SessionState(BaseModel):
    session_id: str = ""
    user_id: str = ""
    messages: list[BaseMessage] = Field(default_factory=list)
    constraints: SearchConstraints = Field(default_factory=SearchConstraints)
    # The last shown list, in the order the tool returned it.
    last_results: list[FlightOption] = Field(default_factory=list)
    # Every flight a tool returned in this session. Only these can be selected.
    seen_flights: dict[str, FlightOption] = Field(default_factory=dict)
    # Every flight ID in any successful result, for the grounding check.
    grounded_ids: set[str] = Field(default_factory=set)
    selected_flight_id: str | None = None
    last_booking_ref: str | None = None
    # The one booking waiting for /approve or /deny.
    approval: Approval | None = None
    # The last trip planned in this session.
    trip: TripPlan | None = None

    @property
    def selected(self) -> FlightOption | None:
        return self.seen_flights.get(self.selected_flight_id or "")

    def search_arguments(self, proposed: Mapping[str, Any]) -> tuple[dict[str, Any], set[str]]:
        """Fill a flight search from what is stored.

        An omitted field keeps its value, a new value replaces it and an explicit
        null clears it. Returns the arguments to run and the fields to clear.
        """
        merged = self.constraints.model_dump(mode="json", exclude_none=True)
        cleared: set[str] = set()
        for name, value in proposed.items():
            if value is None:
                merged.pop(name, None)
                cleared.add(name)
            else:
                merged[name] = value
        return merged, cleared

    def accept_search(self, sent: Mapping[str, Any], cleared: set[str], given: set[str]) -> list[Change]:
        """Store the constraints of a search that ran. `given` names the fields that had a value."""
        before = self.constraints.model_dump(mode="json")
        after = dict(before)
        for name in SEARCH_FIELDS:
            if name in cleared:
                after[name] = None
            elif name in given:
                after[name] = sent.get(name)
        self.constraints = SearchConstraints.model_validate(after)
        stored = self.constraints.model_dump(mode="json")
        return [Change(name, before[name], stored[name]) for name in SEARCH_FIELDS if before[name] != stored[name]]

    def note_result(self, result: Mapping[str, Any]) -> None:
        """Remember the flights of a planner search without touching the chat's search."""
        if not result.get("ok"):
            return
        self.grounded_ids |= flight_ids(str(result))
        options = [FlightOption.model_validate(item) for item in result.get("flights") or []]
        self.seen_flights.update({option.id: option for option in options})

    def record_result(self, tool: str, result: Mapping[str, Any]) -> list[Change]:
        """Remember what a successful tool call returned."""
        if not result.get("ok"):
            return []
        self.grounded_ids |= flight_ids(str(result))
        if tool == "search_flights":
            options = [FlightOption.model_validate(item) for item in result.get("flights") or []]
            self.seen_flights.update({option.id: option for option in options})
            old = [option.id for option in self.last_results]
            self.last_results = options
            new = [option.id for option in options]
            return [Change("last_results", old, new)] if old != new else []
        if tool == "get_flight_details" and result.get("flight"):
            option = FlightOption.model_validate(result["flight"])
            self.seen_flights[option.id] = option
        return []

    def select(self, position: int | None = None, flight_id: str | None = None) -> tuple[dict[str, Any], list[Change]]:
        """Select by position in the last shown list, or by an ID returned in this session."""
        if position is not None:
            if position > len(self.last_results):
                return _refuse(
                    "NO_SUCH_POSITION",
                    f"The last search showed {len(self.last_results)} flights, so there is no number {position}",
                )
            option = self.last_results[position - 1]
        else:
            option = self.seen_flights.get(flight_id or "")
            if option is None:
                return _refuse("NOT_RETURNED", f"{flight_id} was not returned by any search in this session")
        old = self.selected_flight_id
        self.selected_flight_id = option.id
        changes = [Change("selected_flight_id", old, option.id)] if old != option.id else []
        return {"ok": True, "flight": option.model_dump(mode="json")}, changes

    def remember(self, message: str, answer: str) -> None:
        self.messages = [*self.messages, HumanMessage(message), AIMessage(answer)][-RECENT_MESSAGES:]


def _refuse(code: str, reason: str) -> tuple[dict[str, Any], list[Change]]:
    return {"ok": False, "error_code": code, "error": reason}, []
