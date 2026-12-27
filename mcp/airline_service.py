"""Airline domain logic over synthetic fixtures (MCP-independent)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from schemas import (
    BookFlightInput,
    GetBookingInput,
    GetFlightDetailsInput,
    SearchFlightsInput,
)
from store import DatasetStore

IST = ZoneInfo("Asia/Kolkata")


class AirlineServiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def as_dict(self) -> dict[str, Any]:
        return {"ok": False, "error_code": self.code, "error": self.message}


class AirlineService:
    def __init__(self, store: DatasetStore | None = None) -> None:
        self.store = store or DatasetStore()

    def search_flights(self, params: SearchFlightsInput) -> dict[str, Any]:
        matches: list[dict[str, Any]] = []
        for flight in self.store.flights():
            if flight.get("origin") != params.origin:
                continue
            if flight.get("destination") != params.destination:
                continue
            dep = _parse_dt(flight.get("departure_at"))
            if dep is None or dep.date().isoformat() != params.departure_date:
                continue
            if not _matches_time_of_day(dep, params.time_of_day):
                continue
            fare = int(flight.get("fare_inr_per_passenger", 0))
            if params.max_fare_inr is not None and fare > params.max_fare_inr:
                continue
            matches.append(_public_flight(flight))
        matches.sort(
            key=lambda item: (item["departure_at"], item["fare_inr_per_passenger"])
        )
        return {
            "ok": True,
            "query": params.model_dump(),
            "count": len(matches),
            "flights": matches,
        }

    def get_flight_details(self, params: GetFlightDetailsInput) -> dict[str, Any]:
        flight = self._flight_by_id(params.flight_id)
        if flight is None:
            raise AirlineServiceError(
                "FLIGHT_NOT_FOUND", f"No flight {params.flight_id}"
            )
        policy = self._policy_by_id(str(flight.get("policy_id", "")))
        remaining = self._remaining_seats(flight)
        return {
            "ok": True,
            "flight": _public_flight(flight),
            "remaining_seats": remaining,
            "policy": policy,
        }

    def book_flight(self, params: BookFlightInput) -> dict[str, Any]:
        with self.store.with_booking_lock():
            return self._book_flight_locked(params)

    def get_booking(self, params: GetBookingInput) -> dict[str, Any]:
        if not params.reference and not params.request_id:
            raise AirlineServiceError(
                "INVALID_ARGUMENT",
                "Provide reference or request_id",
            )
        for booking in self.store.bookings():
            if params.reference and booking.get("reference") == params.reference:
                return {"ok": True, "booking": booking}
            if params.request_id and booking.get("request_id") == params.request_id:
                return {"ok": True, "booking": booking}
        raise AirlineServiceError("BOOKING_NOT_FOUND", "No matching booking")

    def list_seed_summary(self) -> dict[str, Any]:
        """Read-only explorer snapshot (no mutations)."""
        return {
            "dataset_dir": str(self.store.root),
            "server": "airline",
            "status": "ready",
            "workshop": self.store.workshop(),
            "flight_count": len(self.store.flights()),
            "policy_count": len(self.store.policies()),
            "airport_count": len(self.store.airports()),
            "booking_count": len(self.store.bookings()),
            "flight_ids": [f.get("id") for f in self.store.flights()],
            "flights": [_public_flight(f) for f in self.store.flights()],
            "policies": self.store.policies(),
            "bookings": self.store.bookings(),
            "airports": self.store.airports(),
        }

    def _book_flight_locked(self, params: BookFlightInput) -> dict[str, Any]:
        active = self._active_booking_failure(params.flight_id)
        if active is not None:
            raise AirlineServiceError(
                str(active.get("error_code", "MOCK_PROVIDER_FAILURE")),
                "Mock provider refused the booking",
            )

        flight = self._flight_by_id(params.flight_id)
        if flight is None:
            raise AirlineServiceError(
                "FLIGHT_NOT_FOUND", f"No flight {params.flight_id}"
            )

        current_fare = int(flight["fare_inr_per_passenger"])
        if current_fare != params.fare_inr_per_passenger:
            raise AirlineServiceError(
                "FARE_MISMATCH",
                (
                    f"Quoted fare {params.fare_inr_per_passenger} does not match "
                    f"current fare {current_fare}"
                ),
            )

        self._assert_passenger_permission(params.user_id, params.passenger_ids)

        existing = self._booking_by_request_id(params.request_id)
        if existing is not None:
            if _same_booking_details(existing, params, current_fare):
                return {"ok": True, "booking": existing, "idempotent_replay": True}
            raise AirlineServiceError(
                "REQUEST_CONFLICT",
                f"request_id {params.request_id} already used with different details",
            )

        remaining = self._remaining_seats(flight)
        if remaining < len(params.passenger_ids):
            raise AirlineServiceError(
                "SOLD_OUT",
                f"Only {remaining} seats remain on {params.flight_id}",
            )

        clock = self.store.now().isoformat()
        reference = self._next_reference()
        booking = {
            "reference": reference,
            "request_id": params.request_id,
            "user_id": params.user_id,
            "flight_id": params.flight_id,
            "passenger_ids": list(params.passenger_ids),
            "fare_inr_per_passenger": current_fare,
            "total_inr": current_fare * len(params.passenger_ids),
            "status": "confirmed",
            "created_at": clock,
        }
        ledger = self.store.bookings()
        ledger.append(booking)
        self.store.write_json_atomic("bookings.json", ledger)
        return {"ok": True, "booking": booking, "idempotent_replay": False}

    def _assert_passenger_permission(
        self, user_id: str, passenger_ids: list[str]
    ) -> None:
        travelers = self.store.travelers()
        users = {u["id"] for u in travelers.get("users", [])}
        if user_id not in users:
            raise AirlineServiceError("USER_NOT_FOUND", f"Unknown user {user_id}")
        by_id = {p["id"]: p for p in travelers.get("passengers", [])}
        for pid in passenger_ids:
            passenger = by_id.get(pid)
            if passenger is None:
                raise AirlineServiceError(
                    "PASSENGER_NOT_FOUND",
                    f"Unknown passenger {pid}",
                )
            if passenger.get("user_id") != user_id:
                raise AirlineServiceError(
                    "PERMISSION_DENIED",
                    f"Passenger {pid} does not belong to user {user_id}",
                )

    def _flight_by_id(self, flight_id: str) -> dict[str, Any] | None:
        for flight in self.store.flights():
            if flight.get("id") == flight_id:
                return flight
        return None

    def _policy_by_id(self, policy_id: str) -> dict[str, Any] | None:
        for policy in self.store.policies():
            if policy.get("id") == policy_id:
                return policy
        return None

    def _booking_by_request_id(self, request_id: str) -> dict[str, Any] | None:
        for booking in self.store.bookings():
            if booking.get("request_id") == request_id:
                return booking
        return None

    def _remaining_seats(self, flight: dict[str, Any]) -> int:
        capacity = int(flight.get("seat_capacity", 0))
        used = 0
        for booking in self.store.bookings():
            if booking.get("flight_id") != flight.get("id"):
                continue
            if booking.get("status") != "confirmed":
                continue
            used += len(booking.get("passenger_ids") or [])
        return max(0, capacity - used)

    def _next_reference(self) -> str:
        existing = [
            b.get("reference", "")
            for b in self.store.bookings()
            if isinstance(b.get("reference"), str)
        ]
        next_num = 1
        for ref in existing:
            if ref.startswith("DEMO-"):
                try:
                    next_num = max(next_num, int(ref.split("-", 1)[1]) + 1)
                except ValueError:
                    continue
        return f"DEMO-{next_num:04d}"

    def _active_booking_failure(self, flight_id: str) -> dict[str, Any] | None:
        controls = self.store.scenario_controls()
        active = controls.get("active_profiles") or []
        profiles = controls.get("profiles") or {}
        for name in active:
            profile = profiles.get(name)
            if not profile:
                continue
            if profile.get("operation") != "book_flight":
                continue
            if profile.get("flight_id") and profile.get("flight_id") != flight_id:
                continue
            if profile.get("outcome") == "provider_error":
                return profile
        return None


def _public_flight(flight: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": flight.get("id"),
        "carrier": flight.get("carrier"),
        "origin": flight.get("origin"),
        "destination": flight.get("destination"),
        "departure_at": flight.get("departure_at"),
        "arrival_at": flight.get("arrival_at"),
        "fare_inr_per_passenger": flight.get("fare_inr_per_passenger"),
        "seat_capacity": flight.get("seat_capacity"),
        "policy_id": flight.get("policy_id"),
    }


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST)


def _matches_time_of_day(dep: datetime, window: str) -> bool:
    hour = dep.hour
    if window == "any":
        return True
    if window == "morning":
        return hour < 12
    if window == "afternoon":
        return 12 <= hour < 17
    if window == "evening":
        return hour >= 17
    return True


def _same_booking_details(
    existing: dict[str, Any],
    params: BookFlightInput,
    current_fare: int,
) -> bool:
    return (
        existing.get("user_id") == params.user_id
        and existing.get("flight_id") == params.flight_id
        and list(existing.get("passenger_ids") or []) == list(params.passenger_ids)
        and int(existing.get("fare_inr_per_passenger", -1)) == current_fare
    )
