"""Checks in code. Grounding: every flight ID in a reply must come from a tool result.
Trip: the chosen records are read again, then dates, nights, categories, guests
and the total are checked. The model never does the sum.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

# A three-day trip.
NIGHTS = 2
# Each estimate is per traveler for the whole trip. The activities estimate already
# covers the listed activities, so their own prices are never added.
ESTIMATE_CATEGORIES = ("food", "local_transport", "activities")

FLIGHT_ID = re.compile(r"\bF\d{3}\b", re.IGNORECASE)


def flight_ids(text: str) -> set[str]:
    return {match.upper() for match in FLIGHT_ID.findall(text)}


def ungrounded_ids(
    answer: str,
    results: Iterable[tuple[str, dict[str, Any]]],
    user_message: str,
    session_ids: Iterable[str] = (),
) -> list[str]:
    """IDs in the answer that no tool result in this session and not the user mentioned."""
    known = flight_ids(user_message) | set(session_ids)
    for _, result in results:
        if result.get("ok"):
            known |= flight_ids(json.dumps(result))
    return sorted(flight_ids(answer) - known)


def summarize(results: Iterable[tuple[str, dict[str, Any]]]) -> str:
    """What the tools returned, written by the harness with no model."""
    lines: dict[str, str] = {}
    for _, result in results:
        if not result.get("ok"):
            continue
        flights = list(result.get("flights") or [])
        if result.get("flight"):
            flights.append(result["flight"])
        for f in flights:
            left = " (already departed)" if f.get("departed") else ""
            lines[f["id"]] = (
                f"{f['id']} {f['origin']} to {f['destination']}, {f['departure_at'][:10]} "
                f"{f['departure_at'][11:16]}, ₹{f['fare_inr_per_passenger']:,}{left}"
            )
        for h in result.get("hotels") or []:
            lines[h["id"]] = f"{h['id']} {h['name']}, ₹{h['total_inr']:,} for the stay"
    return "\n".join(lines.values()) or "No results were collected."


class TripItem(BaseModel):
    """One line of the total, already multiplied by the travelers where that applies."""

    category: str
    record_id: str | None = None
    unit_inr: int
    quantity: int = 1
    amount_inr: int


class VerificationResult(BaseModel):
    ok: bool
    items: list[TripItem] = Field(default_factory=list)
    # None when something is missing: a sum of the rest would look like a price.
    total_inr: int | None = None
    violations: list[str] = Field(default_factory=list)


async def read_sources(
    candidate: Any, plan: Any, call: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    """Read the chosen records again. `call` runs one tool through dispatch."""
    flights: dict[str, dict[str, Any]] = {}
    for flight_id in (candidate.outbound_id, candidate.return_id):
        if flight_id:
            result = await call("get_flight_details", {"flight_id": flight_id})
            if result["ok"] and result.get("flight"):
                flights[flight_id] = result["flight"]
    start, end = plan.start_date.isoformat(), plan.end_date.isoformat()
    stays = await call(
        "search_hotels",
        {
            "destination": plan.destination,
            "check_in": start,
            "check_out": end,
            "guests": plan.travelers,
            "refresh": True,
        },
    )
    estimates = await call(
        "get_destination_estimates", {"destination": plan.destination, "start_date": start, "end_date": end}
    )
    return {
        "flights": flights,
        "stays": {item["id"]: item for item in stays.get("hotels") or []},
        "estimates": {item["category"]: item["total_inr"] for item in estimates.get("estimates") or []},
    }


def booking(record: Mapping[str, Any], approved: Any) -> list[str]:
    """How a stored booking differs from what was approved. Empty means it matches."""
    expected = {
        "request_id": approved.approval_id,
        "user_id": approved.user_id,
        "flight_id": approved.flight_id,
        "passenger_ids": approved.passenger_ids,
        "fare_inr_per_passenger": approved.fare_inr_per_passenger,
        "total_inr": approved.total_inr,
        "status": "confirmed",
    }
    return [f"{key} is {record.get(key)}, not {value}" for key, value in expected.items() if record.get(key) != value]


def trip(candidate: Any, plan: Any, sources: Mapping[str, Any]) -> VerificationResult:
    """Check one choice of records against the plan's dates, guests and budget."""
    items: list[TripItem] = []
    violations: list[str] = []
    missing = False
    travelers = plan.travelers

    def add(category: str, unit: int, quantity: int, record_id: str | None = None) -> None:
        items.append(
            TripItem(
                category=category, record_id=record_id, unit_inr=unit, quantity=quantity, amount_inr=unit * quantity
            )
        )

    for label, flight_id, origin, destination, day in (
        ("outbound flight", candidate.outbound_id, plan.origin, plan.destination, plan.start_date),
        ("return flight", candidate.return_id, plan.destination, plan.origin, plan.end_date),
    ):
        flight = sources["flights"].get(flight_id)
        if flight is None:
            missing = True
            violations.append(f"missing {label}" + (f": {flight_id} could not be read again" if flight_id else ""))
            continue
        if (flight["origin"], flight["destination"]) != (origin, destination):
            violations.append(f"{label} {flight_id} does not fly {origin} to {destination}")
        departs = date.fromisoformat(flight["departure_at"][:10])
        if departs != day:
            violations.append(f"{label} {flight_id} leaves on {departs}, not {day}")
        add(label, flight["fare_inr_per_passenger"], travelers, flight_id)

    stay = sources["stays"].get(candidate.stay_id)
    if stay is None:
        missing = True
        violations.append(
            f"missing stay: no record {candidate.stay_id or 'chosen'} for {travelers} guest(s) on these dates"
        )
    else:
        check_in, check_out = date.fromisoformat(stay["check_in"]), date.fromisoformat(stay["check_out"])
        nights = (check_out - check_in).days
        if nights != NIGHTS:
            violations.append(f"stay {stay['id']} is {nights} night(s), not {NIGHTS}")
        if (check_in, check_out) != (plan.start_date, plan.end_date):
            violations.append(
                f"stay {stay['id']} is {check_in} to {check_out}, not {plan.start_date} to {plan.end_date}"
            )
        if stay.get("max_guests") is not None and travelers > stay["max_guests"]:
            violations.append(f"stay {stay['id']} takes {stay['max_guests']} guests, not {travelers}")
        add("stay", stay["total_inr"], 1, stay["id"])

    for category in ESTIMATE_CATEGORIES:
        name = category.replace("_", " ")
        if category not in sources["estimates"]:
            missing = True
            violations.append(f"missing {name} estimate")
            continue
        add(name, sources["estimates"][category], travelers)

    total = None if missing else sum(item.amount_inr for item in items)
    if total is not None and plan.budget_inr is not None and total > plan.budget_inr:
        violations.append(
            f"total ₹{total:,} is over the budget of ₹{plan.budget_inr:,} by ₹{total - plan.budget_inr:,}"
        )
    return VerificationResult(ok=not violations, items=items, total_inr=total, violations=violations)
