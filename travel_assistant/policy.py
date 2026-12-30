"""Argument rules, applied before a tool runs, and the allow/ask/deny decision."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator

TimeOfDay = Literal["any", "morning", "afternoon", "evening"]


def airport_aliases(rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """City names, aliases and codes, upper-cased, mapped to the airport code."""
    aliases: dict[str, str] = {}
    for row in rows:
        for name in [row["code"], row["city"], row["name"], *row.get("aliases", [])]:
            aliases[str(name).upper()] = row["code"]
    return aliases


def _airport(value: str, info: ValidationInfo) -> str:
    code = info.context["airports"].get(" ".join(value.upper().split()))
    if code is None:
        raise ValueError(f"unknown airport {value!r}")
    return code


def _day(value: str, info: ValidationInfo) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"date must be YYYY-MM-DD, got {value!r}")
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{value} is not a real date") from None
    if day < info.context["today"]:
        raise ValueError(f"{value} is in the past, today is {info.context['today']}")
    return value


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchFlights(_Args):
    origin: str
    destination: str
    departure_date: str
    max_fare_inr: int | None = Field(default=None, ge=0)
    time_of_day: TimeOfDay = "any"

    _airports = field_validator("origin", "destination")(_airport)
    _dates = field_validator("departure_date")(_day)

    @model_validator(mode="after")
    def _different(self) -> "SearchFlights":
        if self.origin == self.destination:
            raise ValueError("origin and destination must be different")
        return self


class FlightDetails(_Args):
    flight_id: str

    @field_validator("flight_id")
    @classmethod
    def _id(cls, value: str) -> str:
        value = value.strip().upper()
        if not re.fullmatch(r"F\d{3}", value):
            raise ValueError("flight_id looks like F102")
        return value


class SelectFlight(_Args):
    position: int | None = Field(default=None, ge=1)
    flight_id: str | None = None

    @field_validator("flight_id")
    @classmethod
    def _id(cls, value: str | None) -> str | None:
        return None if value is None else FlightDetails(flight_id=value).flight_id

    @model_validator(mode="after")
    def _one(self) -> "SelectFlight":
        if (self.position is None) == (self.flight_id is None):
            raise ValueError("give either a position or a flight_id")
        return self


class GetBooking(_Args):
    reference: str | None = None
    request_id: str | None = None

    @model_validator(mode="after")
    def _one(self) -> "GetBooking":
        if not (self.reference or self.request_id):
            raise ValueError("give a reference or a request_id")
        return self


class SearchHotels(_Args):
    destination: str
    check_in: str
    check_out: str
    guests: int | None = Field(default=1, ge=1)
    comfort_level: Literal["any", "basic", "comfortable"] = "any"
    refresh: bool = False

    _airports = field_validator("destination")(_airport)
    _dates = field_validator("check_in", "check_out")(_day)

    @model_validator(mode="after")
    def _order(self) -> "SearchHotels":
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        return self


class _Window(_Args):
    destination: str
    start_date: str
    end_date: str

    _airports = field_validator("destination")(_airport)
    _dates = field_validator("start_date", "end_date")(_day)

    @model_validator(mode="after")
    def _order(self) -> "_Window":
        if self.end_date < self.start_date:
            raise ValueError("end_date must not be before start_date")
        return self


class SearchActivities(_Window):
    time_window: TimeOfDay = "any"


class DestinationEstimates(_Window):
    pass


MODELS: dict[str, type[_Args]] = {
    "search_flights": SearchFlights,
    "get_flight_details": FlightDetails,
    "get_booking": GetBooking,
    "select_flight": SelectFlight,
    "search_hotels": SearchHotels,
    "search_activities": SearchActivities,
    "get_destination_estimates": DestinationEstimates,
}


@dataclass(frozen=True)
class Decision:
    action: Literal["allow", "ask", "deny"]
    reason: str


def validate(
    tool: str, args: Mapping[str, Any], today: date, airports: Mapping[str, str]
) -> tuple[dict[str, Any] | None, str]:
    """Return cleaned arguments, or None and what is wrong with them."""
    model = MODELS.get(tool)
    if model is None:
        return None, f"no argument rules for {tool}"
    try:
        checked = model.model_validate(dict(args), context={"today": today, "airports": airports})
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg'].removeprefix('Value error, ')}"
            for item in error.errors()
        ]
        return None, "; ".join(problems)
    return checked.model_dump(exclude_none=True), ""


def decide(tool: str, mode: str, allowlist: Mapping[str, Any]) -> Decision:
    rules = allowlist.get(mode, {})
    if tool in rules.get("allow", []):
        return Decision("allow", "on the allowlist")
    if tool in rules.get("ask", []):
        return Decision("ask", "needs the user's approval")
    return Decision("deny", f"not allowed in {mode} mode")


def parse_result(raw: Any) -> dict[str, Any]:
    """Turn what an MCP tool returned into a dict with an ok field."""
    if isinstance(raw, list):
        raw = "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in raw)
    try:
        result = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        result = None
    if not isinstance(result, dict) or "ok" not in result:
        return {"ok": False, "error_code": "TOOL_ERROR", "error": "The tool gave an unreadable reply"}
    return result
