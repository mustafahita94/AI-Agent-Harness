"""Local airline MCP server backed by dataset/ fixtures.

Run:
  python servers/airline.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from airline_service import AirlineService, AirlineServiceError
from schemas import (
    BookFlightInput,
    GetBookingInput,
    GetFlightDetailsInput,
    SearchFlightsInput,
)
from store import DatasetStore

server = MCPServer(
    "airline",
    title="Mock Airline",
    description=(
        "Synthetic flights, policies, and simulated bookings for the travel workshop."
    ),
    version="0.1.0",
    instructions=(
        "Use search_flights and get_flight_details for inventory. "
        "book_flight writes an isolated simulated booking only after an approved "
        "request_id and fare match. get_booking reads the ledger. "
        "Do not invent fares or references."
    ),
)

_service = AirlineService(DatasetStore())


def _result(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _error(exc: AirlineServiceError) -> str:
    return _result(exc.as_dict())


def _mutations_allowed() -> bool:
    """Direct MCP booking writes require an explicit opt-in env flag."""
    return os.environ.get("TRAVEL_ALLOW_BOOKING_MUTATIONS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@server.tool(
    name="search_flights",
    description=(
        "Search synthetic flights by origin, destination, and local departure date. "
        "Prefer IATA codes (BLR, GOI, BOM, DEL); city names are mapped when possible. "
        "Optional max_fare_inr and time_of_day filters. "
        "Empty list means no inventory for that filter — try afternoon/any if morning is empty."
    ),
)
def search_flights(
    origin: str,
    destination: str,
    departure_date: str,
    max_fare_inr: int | None = None,
    time_of_day: Literal["any", "morning", "afternoon", "evening"] = "any",
) -> str:
    try:
        params = SearchFlightsInput(
            origin=origin,
            destination=destination,
            departure_date=departure_date,
            max_fare_inr=max_fare_inr,
            time_of_day=time_of_day,
        )
        return _result(_service.search_flights(params))
    except Exception as exc:
        if isinstance(exc, AirlineServiceError):
            return _error(exc)
        return _result(
            {"ok": False, "error_code": "INVALID_ARGUMENT", "error": str(exc)}
        )


@server.tool(
    name="get_flight_details",
    description=(
        "Return one flight, remaining seats, and its cancellation policy from fixtures."
    ),
)
def get_flight_details(flight_id: str) -> str:
    try:
        params = GetFlightDetailsInput(flight_id=flight_id)
        return _result(_service.get_flight_details(params))
    except AirlineServiceError as exc:
        return _error(exc)
    except Exception as exc:
        return _result(
            {"ok": False, "error_code": "INVALID_ARGUMENT", "error": str(exc)}
        )


@server.tool(
    name="book_flight",
    description=(
        "Create a simulated booking with a unique DEMO-#### reference after an "
        "approved request_id, fare match, passenger ownership, and seat checks. "
        "Side effect: appends to bookings.json under TRAVEL_DATASET_DIR. "
        "Requires TRAVEL_ALLOW_BOOKING_MUTATIONS=1 from the harness approved path only."
    ),
)
def book_flight(
    request_id: str,
    user_id: str,
    flight_id: str,
    passenger_ids: list[str],
    fare_inr_per_passenger: int,
) -> str:
    if not _mutations_allowed():
        return _result(
            {
                "ok": False,
                "error_code": "MUTATION_DISABLED",
                "error": (
                    "book_flight is gated. Only the harness Approve path may set "
                    "TRAVEL_ALLOW_BOOKING_MUTATIONS=1 against an isolated dataset."
                ),
            }
        )
    try:
        params = BookFlightInput(
            request_id=request_id,
            user_id=user_id,
            flight_id=flight_id,
            passenger_ids=passenger_ids,
            fare_inr_per_passenger=fare_inr_per_passenger,
        )
        return _result(_service.book_flight(params))
    except AirlineServiceError as exc:
        return _error(exc)
    except Exception as exc:
        return _result(
            {"ok": False, "error_code": "INVALID_ARGUMENT", "error": str(exc)}
        )


@server.tool(
    name="get_booking",
    description=(
        "Fetch a simulated booking. Pass reference (DEMO-####) and/or request_id. "
        "Do not call with both null — ask the user or use last_booking from state."
    ),
)
def get_booking(
    reference: str | None = None,
    request_id: str | None = None,
) -> str:
    try:
        params = GetBookingInput(reference=reference, request_id=request_id)
        return _result(_service.get_booking(params))
    except AirlineServiceError as exc:
        return _error(exc)
    except Exception as exc:
        return _result(
            {"ok": False, "error_code": "INVALID_ARGUMENT", "error": str(exc)}
        )


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
