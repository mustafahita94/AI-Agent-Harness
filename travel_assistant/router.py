"""Picks the orchestration mode in code, from the user's message."""

from __future__ import annotations

import re

REACT = "react"
PLAN_EXECUTE = "plan_execute"

# "Plan a three-day Goa trip", "put together an itinerary": a planning verb and,
# later in the same sentence, what is to be planned.
_PLAN_REQUEST = re.compile(
    r"\b(plan|arrange|organi[sz]e|put together|build|create|make|draft)\b[^.?!]*"
    r"\b(trip|holiday|vacation|getaway|tour|itinerary)\b"
    r"|\bitinerary (for|to)\b",
    re.IGNORECASE,
)
# Saving a preference mentions trips and holidays without asking for a plan.
_NOT_A_PLAN = re.compile(r"\b(remember|forget|don't plan|do not plan)\b", re.IGNORECASE)


def mode_for(message: str) -> str:
    """A request to plan a trip uses Plan and Execute. Everything else uses ReAct."""
    message = message.replace("\u2019", "'")
    if _PLAN_REQUEST.search(message) and not _NOT_A_PLAN.search(message):
        return PLAN_EXECUTE
    return REACT
