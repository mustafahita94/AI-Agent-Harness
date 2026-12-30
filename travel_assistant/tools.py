"""The harness's own tools. They use the same dispatch path as the MCP tools.

Only the description and arguments live here. The dispatcher runs them.
"""

from __future__ import annotations

from langchain_core.tools import StructuredTool

from .policy import BookFlight, ForgetPreference, LoadSkill, SavePreference, SelectFlight, TripChoice, TripRequest


def _dispatched(**_: object) -> str:
    raise RuntimeError("Local tools run only through dispatch.py")


SELECT_FLIGHT = StructuredTool.from_function(
    func=_dispatched,
    name="select_flight",
    description=(
        "Remember the flight the user picks. Give position (1 is the first flight of the last "
        "shown list) or flight_id, not both. Only flights returned in this session can be selected."
    ),
    args_schema=SelectFlight,
)



def _tool(name: str, description: str, args: type) -> StructuredTool:
    return StructuredTool.from_function(func=_dispatched, name=name, description=description, args_schema=args)


SAVE_PREFERENCE = _tool(
    "save_preference",
    "Keep one preference for later sessions, only when the user asks you to remember it. "
    "Call once per key. home_airport is a city or code, comfort_level is basic or comfortable, "
    "time_of_day is morning, afternoon or evening, trip_theme is a word such as beach.",
    SavePreference,
)
FORGET_PREFERENCE = _tool(
    "forget_preference", "Delete one saved preference, only when the user asks you to.", ForgetPreference
)
LOAD_SKILL = _tool("load_skill", "Load the full text of one skill from the skill list for this turn.", LoadSkill)

# How the planner's two model calls answer. They are read by planner.py and never run.
SUBMIT_PLAN = _tool(
    "submit_plan",
    "Give the trip's fields. Airports are a city or code, start_date is YYYY-MM-DD.",
    TripRequest,
)
SUBMIT_DRAFT = _tool("submit_draft", "Give the IDs picked for the trip.", TripChoice)

# Replaces the server's book_flight: the model gives the flight and nothing else.
BOOK_FLIGHT = _tool(
    "book_flight",
    "Propose booking one flight. Give the flight_id only. Nothing is booked until the user types /approve.",
    BookFlight,
)

LOCAL_TOOLS = (SELECT_FLIGHT, SAVE_PREFERENCE, FORGET_PREFERENCE, LOAD_SKILL)
