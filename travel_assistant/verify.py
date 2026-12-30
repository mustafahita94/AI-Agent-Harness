"""Checks on the reply. Phase 2: every flight ID must come from a tool result."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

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
