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


class BookFlight(FlightDetails):
    """What the model may say about a booking."""


class BookingWrite(_Args):
    """What the harness sends to the server after an approval."""

    request_id: str
    user_id: str
    flight_id: str
    passenger_ids: list[str] = Field(min_length=1)
    fare_inr_per_passenger: int = Field(ge=0)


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


PreferenceKey = Literal["home_airport", "trip_theme", "comfort_level", "time_of_day"]


class SavePreference(_Args):
    key: PreferenceKey
    value: str

    @model_validator(mode="after")
    def _value(self, info: ValidationInfo) -> "SavePreference":
        value = " ".join(self.value.split())
        if self.key == "home_airport":
            self.value = _airport(value, info)
            return self
        value = value.lower()
        if self.key == "comfort_level" and value not in ("basic", "comfortable"):
            raise ValueError("comfort_level is basic or comfortable")
        if self.key == "time_of_day" and value not in ("morning", "afternoon", "evening"):
            raise ValueError("time_of_day is morning, afternoon or evening")
        # The value returns to the model in later sessions, so keep it short and plain.
        if self.key == "trip_theme" and not re.fullmatch(r"[a-z][a-z -]{0,39}", value):
            raise ValueError("trip_theme is a few plain words, such as beach")
        self.value = value
        return self


class ForgetPreference(_Args):
    key: PreferenceKey


class LoadSkill(_Args):
    name: str


_SAVE_REQUEST = re.compile(r"\b(remember|save|store|keep in mind|note that|from now on)\b", re.IGNORECASE)
_FORGET_REQUEST = re.compile(r"\b(forget|remove|delete|clear|erase|stop remembering)\b", re.IGNORECASE)
_REFUSED = re.compile(r"\b(don't|do not|never)\s+(remember|save|store|forget|remove|delete)\b", re.IGNORECASE)
_KEY_WORDS = {
    "home_airport": ("home", "airport"),
    "trip_theme": ("theme", "holiday", "trip"),
    "comfort_level": ("comfort", "hotel"),
    "time_of_day": ("time", "morning", "afternoon", "evening"),
}


def _says(message: str, word: str) -> bool:
    return re.search(rf"\b{re.escape(word)}", message, re.IGNORECASE) is not None


def unrequested(
    tool: str, args: Mapping[str, Any], message: str, airports: Mapping[str, str], saved: Mapping[str, str]
) -> str:
    """Why the user's current message did not ask for this save or forget, or ""."""
    message = message.replace("\u2019", "'")
    request = _SAVE_REQUEST if tool == "save_preference" else _FORGET_REQUEST
    if not request.search(message) or _REFUSED.search(message):
        verb = "remember" if tool == "save_preference" else "forget"
        return f"the user did not ask to {verb} anything in this message"
    key = args["key"]
    if tool == "save_preference":
        value = args["value"]
        if key == "home_airport":
            named = any(_says(message, name) for name, code in airports.items() if code == value)
        else:
            named = all(_says(message, word) for word in value.split())
        return "" if named else f"the user's message does not mention {value}"
    words = [*_KEY_WORDS[key], "preference", "everything", *saved.get(key, "").split()]
    return "" if any(_says(message, word) for word in words) else f"the user did not ask to forget {key}"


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


class TripRequest(_Args):
    """The fields of a trip plan, as the model reads them from the request."""

    origin: str | None = None
    destination: str | None = None
    start_date: str | None = None
    travelers: int = Field(default=1, ge=1)
    budget_inr: int | None = Field(default=None, ge=1)
    comfort_level: Literal["any", "basic", "comfortable"] = "any"
    time_of_day: TimeOfDay = "any"
    trip_theme: str | None = Field(default=None, max_length=40)

    _airports = field_validator("origin", "destination")(_airport)
    _dates = field_validator("start_date")(_day)

    @model_validator(mode="after")
    def _different(self) -> "TripRequest":
        if self.origin and self.origin == self.destination:
            raise ValueError("origin and destination must be different")
        return self


class TripChoice(_Args):
    """The records the model picks for a draft."""

    outbound_id: str | None = None
    return_id: str | None = None
    stay_id: str | None = None
    activity_ids: list[str] = Field(default_factory=list)


MODELS: dict[str, type[_Args]] = {
    "submit_plan": TripRequest,
    "search_flights": SearchFlights,
    "get_flight_details": FlightDetails,
    "get_booking": GetBooking,
    "book_flight": BookFlight,
    "select_flight": SelectFlight,
    "save_preference": SavePreference,
    "forget_preference": ForgetPreference,
    "load_skill": LoadSkill,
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
