"""The only code that can enable a write, and the fixed sequence after /approve.

No model is called here. The harness rechecks everything, books through a
short-lived server, then reads the store and reports what the store says. An
uncertain write is settled by recovery.py.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from . import approval as approvals
from . import recovery, verify
from .budget import LimitReached
from .config import MCP_ROOT, server_env
from .dispatch import Dispatcher, Run
from .events import EventLog


@asynccontextmanager
async def write_server(server_python: str, dataset: Path) -> AsyncIterator[BaseTool]:
    """An airline server that may book, alive only inside this block."""
    client = MultiServerMCPClient(
        {
            "airline": {
                "transport": "stdio",
                "command": server_python,
                "args": [str(MCP_ROOT / "servers" / "airline.py")],
                "env": {**server_env(dataset), "TRAVEL_ALLOW_BOOKING_MUTATIONS": "1"},
                "cwd": str(MCP_ROOT),
            }
        }
    )
    async with AsyncExitStack() as stack:
        session = await stack.enter_async_context(client.session("airline"))
        tools = await load_mcp_tools(session, server_name="airline")
        yield next(tool for tool in tools if tool.name == "book_flight")


async def handle(
    command: str, run: Run, dispatcher: Dispatcher, events: EventLog, open_writer: Callable[[], Any] | None
) -> tuple[str, str]:
    """Answer /approve or /deny. Returns the run's reason and the reply."""
    pending = run.state.approval
    outcome, reason = approvals.resolve(
        command, pending, run.state.session_id, run.user_id, dispatcher.clock.now()
    )
    if outcome != "approved":
        if pending:
            _resolved(events, run, pending, outcome, reason)
        nothing = "Nothing new was booked" if run.state.last_booking_ref else "Nothing was booked"
        return outcome, f"{nothing}: {reason}."

    # Everything may have changed since the proposal.
    flight_id = pending.flight_id
    details = await dispatcher.call("get_flight_details", {"flight_id": flight_id}, run, recheck=True)
    problem = _problem(pending, details, dispatcher.passengers_of(run.user_id), dispatcher.clock.now().date())
    if problem:
        pending.status = "rejected"
        _resolved(events, run, pending, "rejected", problem)
        return "rejected", f"Nothing was booked: {problem}."
    fare = details["flight"]["fare_inr_per_passenger"]
    if fare != pending.fare_inr_per_passenger:
        pending.status = "rejected"
        changed = f"the fare changed from ₹{pending.fare_inr_per_passenger:,} to ₹{fare:,}"
        _resolved(events, run, pending, "rejected", changed)
        proposal = dispatcher.new_approval(run, details["flight"], pending.passenger_ids)
        return "approval_requested", f"Nothing was booked: {changed}. A new approval is needed.\n{proposal}"
    _resolved(events, run, pending, "approved", reason)
    return await _book(pending, run, dispatcher, events, open_writer)


def _resolved(events: EventLog, run: Run, pending: approvals.Approval, outcome: str, reason: str) -> None:
    events.emit(
        "approval_resolved", run.run_id, approval=pending.approval_id, outcome=outcome, reason=reason
    )


def _problem(
    pending: approvals.Approval, details: Mapping[str, Any], passengers: list[str], today: date
) -> str:
    if not details["ok"]:
        return f"{pending.flight_id} could not be checked again"
    if date.fromisoformat(details["flight"]["departure_at"][:10]) < today:
        return f"{pending.flight_id} left on an earlier day"
    if not set(pending.passenger_ids) <= set(passengers):
        return "a passenger does not belong to you"
    if details.get("remaining_seats", 0) < len(pending.passenger_ids):
        return f"{pending.flight_id} has no seats left"
    return ""


async def _book(
    pending: approvals.Approval, run: Run, dispatcher: Dispatcher, events: EventLog, open_writer: Any
) -> tuple[str, str]:
    """Call book_flight. Whatever it says, the store decides what happened."""
    args = {
        "request_id": pending.approval_id,
        "user_id": pending.user_id,
        "flight_id": pending.flight_id,
        "passenger_ids": pending.passenger_ids,
        "fare_inr_per_passenger": pending.fare_inr_per_passenger,
    }

    async def send() -> recovery.Sent:
        result: dict[str, Any] = {"ok": False, "error_code": "NO_SERVER", "error": "booking is not available"}
        sent = False
        if open_writer is not None:
            try:
                async with open_writer() as writer:
                    sent = True
                    result = await dispatcher.write(writer, args, run)
            except LimitReached:
                raise
            except Exception as error:  # the server may die after writing, so still look it up
                if result.get("error_code") == "NO_SERVER":
                    result = {"ok": False, "error_code": "TOOL_ERROR", "error": f"{type(error).__name__}"}
        return result, sent

    async def look_up() -> dict[str, Any]:
        return await dispatcher.call("get_booking", {"request_id": pending.approval_id}, run, recheck=True)

    try:
        result, found, retried = await recovery.settle_write(
            send, look_up, events, run.run_id, pending.approval_id
        )
    except LimitReached as limit:
        limit.note = f"Request ID {pending.approval_id}."
        raise
    if not found["ok"]:
        # A second unanswered write could still land, so only a clear answer counts as failed.
        unsure = retried and recovery.transient(result)
        if found.get("error_code") == "BOOKING_NOT_FOUND" and not unsure:
            _checked(events, run, ["no record for this request"])
            why = result.get("error_code") or "no record was written"
            return "not_booked", f"The booking failed ({why}). The store has no booking for it."
        _checked(events, run, ["no record for this request" if unsure else "the store could not be read"])
        return "unknown", (
            "I cannot tell whether the booking was made. Do not book again until you or support have "
            f"checked your bookings. Request ID {pending.approval_id}."
        )
    record = found["booking"]
    mismatches = verify.booking(record, pending)
    _checked(events, run, mismatches)
    if mismatches:
        return "mismatch", (
            f"A record {record.get('reference')} exists but does not match what you approved: "
            f"{'; '.join(mismatches)}. Do not rely on it."
        )
    run.state.last_booking_ref = record["reference"]
    return "booked", (
        f"Booked and checked in the store: {record['reference']}, flight {record['flight_id']}, "
        f"passenger(s) {', '.join(record['passenger_ids'])}, ₹{record['total_inr']:,} in total, "
        f"status {record['status']}. This is a mock booking."
    )


def _checked(events: EventLog, run: Run, mismatches: list[str]) -> None:
    details = {"mismatches": mismatches} if mismatches else {}
    events.emit(
        "verification_finished",
        run.run_id,
        kind="booking",
        result="fail" if mismatches else "pass",
        **details,
    )
