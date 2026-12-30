"""Approval records and rules. Only the /approve command can approve, and only once."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

APPROVE = "/approve"
DENY = "/deny"
COMMANDS = (APPROVE, DENY)


class Approval(BaseModel):
    """One exact booking the user may approve. Its ID is also the booking's request ID."""

    approval_id: str
    session_id: str
    user_id: str
    flight_id: str
    passenger_ids: list[str]
    fare_inr_per_passenger: int
    expires_at: datetime
    status: Literal["pending", "used", "denied", "expired", "rejected"] = "pending"

    @property
    def total_inr(self) -> int:
        return self.fare_inr_per_passenger * len(self.passenger_ids)


def create(
    session_id: str,
    user_id: str,
    flight_id: str,
    passenger_ids: list[str],
    fare_inr_per_passenger: int,
    now: datetime,
    ttl_seconds: int,
) -> Approval:
    return Approval(
        approval_id=f"APR-{uuid4().hex[:12]}",
        session_id=session_id,
        user_id=user_id,
        flight_id=flight_id,
        passenger_ids=list(passenger_ids),
        fare_inr_per_passenger=fare_inr_per_passenger,
        expires_at=now + timedelta(seconds=ttl_seconds),
    )


def resolve(command: str, approval: Approval | None, session_id: str, user_id: str, now: datetime) -> tuple[str, str]:
    """Return (outcome, reason). Only the outcome "approved" allows a booking.

    Any other answer to a pending approval ends it, so it cannot be used later.
    "approved" marks it used before anything is written.
    """
    if approval is None:
        return "rejected", "there is no booking waiting for approval"
    if (approval.session_id, approval.user_id) != (session_id, user_id):
        return "rejected", "that approval belongs to another user or session"
    if approval.status != "pending":
        return "rejected", f"that approval was already {approval.status}"
    if now >= approval.expires_at:
        approval.status = "expired"
        return "expired", "that approval expired"
    if command == DENY:
        approval.status = "denied"
        return "denied", "you denied the booking"
    if command != APPROVE:
        return "rejected", "only /approve approves a booking"
    approval.status = "used"
    return "approved", "approved by the user"


def describe(approval: Approval, flight: dict, departed: bool) -> str:
    """The proposal, written by the harness with the exact price and expiry."""
    left = " (already departed)" if departed else ""
    return (
        "Booking proposal. Nothing is booked yet.\n"
        f"Flight: {approval.flight_id} {flight['origin']} to {flight['destination']}, "
        f"{flight['departure_at'][:10]} {flight['departure_at'][11:16]}{left}\n"
        f"Passenger(s): {', '.join(approval.passenger_ids)}\n"
        f"Price: ₹{approval.fare_inr_per_passenger:,} per passenger, ₹{approval.total_inr:,} in total\n"
        f"Expires at {approval.expires_at:%H:%M:%S} India time.\n"
        "Type /approve to book or /deny to cancel. A chat reply such as \"yes\" approves nothing."
    )
