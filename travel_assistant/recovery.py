"""What happens when a call fails: one retry for a read, and for a write a lookup first.

Also the simulated faults of TRAVEL_FAULT. They are applied here in the harness,
because the servers cannot produce them, and they are off by default.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from .budget import LimitReached
from .events import EventLog

# The longest one tool call may take, so a hung call leaves time to recover.
CALL_TIMEOUT_SECONDS = 15.0

FAULTS = ("read_timeout_once", "book_timeout_after_write")

# Failures that say nothing about the request. A refusal with any other code is an
# answer, and asking again would not change it.
TRANSIENT = ("TIMEOUT", "TOOL_ERROR")


def transient(result: Mapping[str, Any]) -> bool:
    return not result.get("ok") and result.get("error_code") in TRANSIENT


class Faults:
    """Each named fault happens once in a session, then never again."""

    def __init__(self, name: str = "") -> None:
        if name and name not in FAULTS:
            raise ValueError(f"Unknown fault {name}")
        self._waiting = name

    def take(self, name: str) -> bool:
        if self._waiting != name:
            return False
        self._waiting = ""
        return True


Sent = tuple[dict[str, Any], bool]


async def settle_write(
    send: Callable[[], Awaitable[Sent]],
    look_up: Callable[[], Awaitable[dict[str, Any]]],
    events: EventLog,
    run_id: str,
    request_id: str,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Write once, then ask the store. Returns (write result, lookup, retried).

    `send` returns the result and whether the request reached a server. A write
    with an uncertain result is tried once more, with the same request ID, and
    only if the store was read and does not have it.
    """

    def uncertain(lookup: str) -> None:
        events.emit("write_uncertain", run_id, request=request_id, lookup=lookup)

    async def attempt() -> tuple[dict[str, Any], dict[str, Any], str]:
        result, sent = await send()
        unsure = sent and transient(result)
        try:
            found = await look_up()
        except LimitReached:
            if unsure:
                uncertain("not_checked")
            raise
        if found["ok"]:
            lookup = "found"
        elif found.get("error_code") == "BOOKING_NOT_FOUND":
            lookup = "not_found"
        else:
            lookup = "unreadable"
        if unsure:
            uncertain(lookup)
        return result, found, lookup if unsure else ""

    result, found, lookup = await attempt()
    if lookup != "not_found":
        return result, found, False
    events.emit("retry_scheduled", run_id, tool="book_flight", attempt=2, reason=result["error_code"])
    result, found, _ = await attempt()
    return result, found, True
