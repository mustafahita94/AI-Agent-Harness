"""Typed input schemas for airline MCP tools."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from airports import resolve_airport_code


class SearchFlightsInput(BaseModel):
    """Find synthetic flights for a route and local calendar date."""

    origin: str = Field(
        ...,
        min_length=3,
        max_length=3,
        description=(
            "IATA origin airport code (preferred), e.g. BLR. "
            "City names such as Bengaluru / Bangalore are accepted and mapped."
        ),
    )
    destination: str = Field(
        ...,
        min_length=3,
        max_length=3,
        description=(
            "IATA destination airport code (preferred), e.g. GOI. "
            "City names such as Goa are accepted and mapped."
        ),
    )
    departure_date: str = Field(
        ...,
        description="Local departure date as YYYY-MM-DD (Asia/Kolkata).",
    )
    max_fare_inr: int | None = Field(
        default=None,
        ge=0,
        description="Optional inclusive fare cap in INR per passenger.",
    )
    time_of_day: Literal["any", "morning", "afternoon", "evening"] = Field(
        default="any",
        description=(
            "Optional window: morning before 12:00, afternoon 12:00–16:59, "
            "evening from 17:00. Defaults to any. If the preferred window is "
            "empty under the fare cap, call again with afternoon or any."
        ),
    )

    @field_validator("origin", "destination", mode="before")
    @classmethod
    def _normalize_airport(cls, value: object) -> str:
        if not isinstance(value, str):
            return value  # type: ignore[return-value]
        return resolve_airport_code(value)


class GetFlightDetailsInput(BaseModel):
    """Load one flight and its cancellation policy."""

    flight_id: str = Field(..., description="Flight id, e.g. F102.")

    @field_validator("flight_id")
    @classmethod
    def _strip_id(cls, value: str) -> str:
        return value.strip().upper()


class BookFlightInput(BaseModel):
    """Create a simulated booking after permission checks."""

    request_id: str = Field(
        ...,
        min_length=1,
        description="Idempotency key for this approved booking request.",
    )
    user_id: str = Field(..., description="Mock user id that owns the passengers.")
    flight_id: str = Field(..., description="Flight id to book.")
    passenger_ids: list[str] = Field(
        ...,
        min_length=1,
        description="Distinct passenger ids that must belong to user_id.",
    )
    fare_inr_per_passenger: int = Field(
        ...,
        ge=0,
        description="Quoted fare that must match the current flight fare.",
    )

    @field_validator("flight_id", "user_id", "request_id")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("passenger_ids")
    @classmethod
    def _normalize_passengers(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip().upper() for item in value]
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("passenger_ids must be distinct")
        return cleaned


class GetBookingInput(BaseModel):
    """Fetch a simulated booking by reference or request id."""

    reference: str | None = Field(
        default=None,
        description=(
            "Booking reference such as DEMO-0001. Required unless request_id is set. "
            "Use last_booking.reference from structured state when available."
        ),
    )
    request_id: str | None = Field(
        default=None,
        description=(
            "Original booking request_id if reference is unknown. "
            "At least one of reference or request_id is required."
        ),
    )

    @field_validator("reference", "request_id")
    @classmethod
    def _empty_to_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None
