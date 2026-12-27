"""Local itinerary MCP server (stays, activities, destination estimates).

Run:
  python servers/itinerary.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from itinerary_schemas import (
    GetDestinationEstimatesInput,
    SearchActivitiesInput,
    SearchHotelsInput,
)
from itinerary_service import ItineraryService, ItineraryServiceError
from store import DatasetStore

server = MCPServer(
    "itinerary",
    title="Mock Itinerary",
    description=(
        "Synthetic hotels, activities, and destination cost estimates for "
        "short-holiday planning. Read-only — never writes bookings."
    ),
    version="0.1.0",
    instructions=(
        "Use search_hotels for stays, search_activities for timed activities, "
        "and get_destination_estimates for food/local/activities totals. "
        "Do not invent prices or IDs. Planning must not call book_flight."
    ),
)

_service = ItineraryService(DatasetStore())


def _result(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _error(exc: ItineraryServiceError) -> str:
    return _result(exc.as_dict())


@server.tool(
    name="search_hotels",
    description=(
        "Search synthetic hotel/stay inventory by destination and check-in/out "
        "dates. Returns stable stay IDs (H101, H102), comfort, themes, and "
        "total_inr for the stay window. Set refresh=true to re-validate prices."
    ),
)
def search_hotels(
    destination: str,
    check_in: str,
    check_out: str,
    guests: int | None = 1,
    comfort_level: Literal["any", "basic", "comfortable"] = "any",
    refresh: bool = False,
) -> str:
    try:
        params = SearchHotelsInput(
            destination=destination,
            check_in=check_in,
            check_out=check_out,
            guests=guests,
            comfort_level=comfort_level,
            refresh=refresh,
        )
        return _result(_service.search_hotels(params))
    except Exception as exc:
        if isinstance(exc, ItineraryServiceError):
            return _error(exc)
        return _result(
            {"ok": False, "error_code": "INVALID_ARGUMENT", "error": str(exc)}
        )


@server.tool(
    name="search_activities",
    description=(
        "Search synthetic activities with stable IDs, date availability, prices, "
        "and time windows (morning/afternoon/evening) for a destination range."
    ),
)
def search_activities(
    destination: str,
    start_date: str,
    end_date: str,
    time_window: Literal["any", "morning", "afternoon", "evening"] = "any",
) -> str:
    try:
        params = SearchActivitiesInput(
            destination=destination,
            start_date=start_date,
            end_date=end_date,
            time_window=time_window,
        )
        return _result(_service.search_activities(params))
    except Exception as exc:
        if isinstance(exc, ItineraryServiceError):
            return _error(exc)
        return _result(
            {"ok": False, "error_code": "INVALID_ARGUMENT", "error": str(exc)}
        )


@server.tool(
    name="get_destination_estimates",
    description=(
        "Return fixture food, local transport, and activities totals for a "
        "destination and date window (per-traveler trip estimates)."
    ),
)
def get_destination_estimates(
    destination: str,
    start_date: str,
    end_date: str,
) -> str:
    try:
        params = GetDestinationEstimatesInput(
            destination=destination,
            start_date=start_date,
            end_date=end_date,
        )
        return _result(_service.get_destination_estimates(params))
    except Exception as exc:
        if isinstance(exc, ItineraryServiceError):
            return _error(exc)
        return _result(
            {"ok": False, "error_code": "INVALID_ARGUMENT", "error": str(exc)}
        )


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
