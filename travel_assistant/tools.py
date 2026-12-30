"""The harness's own tools. They use the same dispatch path as the MCP tools.

Only the description and arguments live here. The dispatcher runs them.
"""

from __future__ import annotations

from langchain_core.tools import StructuredTool

from .policy import SelectFlight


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

LOCAL_TOOLS = (SELECT_FLIGHT,)
