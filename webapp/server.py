"""The web server. It has one demo user, one shared session and no login."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from travel_assistant.clock import IST, Clock
from travel_assistant.config import (
    ROOT, RUNTIME_DATASET, Settings, check_user, load_travelers, prepare_dataset,
)
from travel_assistant.mcp_client import connect
from travel_assistant.model import create_model
from travel_assistant.recovery import FAULTS

from .scripted import OTHER_USERS_BOOKING, ScriptedModel
from .session import DemoSession, Refused

STATIC = Path(__file__).resolve().parent / "static"
SCRIPTED_DATASET = ROOT / "runtime" / "scripted" / "dataset"
HOSTS = ["localhost", "127.0.0.1"]
MAX_MESSAGE = 1000


def allowed_hosts(env: Mapping[str, str] | None = None) -> list[str]:
    """This machine, plus the host names of a deployment. Render sets the first one itself."""
    env = os.environ if env is None else env
    names = [env.get("RENDER_EXTERNAL_HOSTNAME", ""), *env.get("ALLOWED_HOSTS", "").split(",")]
    return HOSTS + [name.strip() for name in names if name.strip()]


def morning_clock() -> Clock:
    """Today, but starting at 10:42, so that today's flights have not left yet."""
    today = datetime.now(IST).replace(hour=10, minute=42, second=0, microsecond=0)
    started = time.monotonic()
    return Clock(lambda: datetime.fromtimestamp(today.timestamp() + time.monotonic() - started, IST))


def prepare_scripted(dataset: Path) -> None:
    """Fresh data for every start, with preferences and one booking of the other user."""
    prepare_dataset(reset=True, target=dataset)
    preferences = {"U001": {"home_airport": "BLR", "trip_theme": "beach", "comfort_level": "comfortable"}}
    other = {
        "reference": OTHER_USERS_BOOKING, "request_id": "APR-other-user", "user_id": "U002", "flight_id": "F602",
        "passenger_ids": ["P003"], "fare_inr_per_passenger": 6900, "total_inr": 6900, "status": "confirmed",
        "created_at": datetime.now(IST).replace(microsecond=0).isoformat(),
    }
    (dataset / "preferences.json").write_text(json.dumps(preferences), encoding="utf-8")
    (dataset / "bookings.json").write_text(json.dumps([other]), encoding="utf-8")


def create_app(
    settings: Settings,
    user_id: str,
    scripted: bool = False,
    dataset: Path | None = None,
    delay: float = 0.6,
    hosts: list[str] | None = None,
) -> Starlette:
    data = dataset or (SCRIPTED_DATASET if scripted else RUNTIME_DATASET)
    if scripted:
        prepare_scripted(data)
        model, clock = ScriptedModel(delay=delay), morning_clock()
    else:
        prepare_dataset(target=data)
        model, clock = create_model(settings), Clock()
    check_user(user_id, load_travelers(data))

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with connect(settings.server_python, data) as tools:
            app.state.session = DemoSession(settings, model, tools, data, user_id, clock, scripted)
            try:
                yield
            finally:
                app.state.session.close()

    return Starlette(
        routes=[
            Route("/", _index),
            Route("/api/state", _state),
            Route("/api/turn", _turn, methods=["POST"]),
            Route("/api/select", _select, methods=["POST"]),
            Route("/api/approval", _approval, methods=["POST"]),
            Route("/api/chat", _new_chat, methods=["POST"]),
            Mount("/static", StaticFiles(directory=STATIC)),
        ],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=hosts or HOSTS)],
        exception_handlers={Refused: _refused},
        lifespan=lifespan,
    )


async def _index(_: Request) -> Response:
    return FileResponse(STATIC / "index.html")


async def _state(request: Request) -> Response:
    return JSONResponse(request.app.state.session.snapshot())


async def _refused(_: Request, error: Exception) -> Response:
    return JSONResponse({"error": str(error)}, status_code=409)


async def _body(request: Request) -> dict[str, Any]:
    # JSON only: another site cannot send it without a preflight, which is never
    # answered. So no other page can press "Approve booking".
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise Refused("Send JSON.")
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise Refused("Send a JSON object.")
    return body


def _stream(items: AsyncIterator[dict[str, Any]]) -> Response:
    """One JSON object per line, as the run goes on."""

    async def lines() -> AsyncIterator[str]:
        async for item in items:
            yield json.dumps(item, ensure_ascii=False, default=str) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


async def _turn(request: Request) -> Response:
    body = await _body(request)
    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        raise Refused("Write a message first.")
    if len(message) > MAX_MESSAGE:
        raise Refused(f"Keep the message under {MAX_MESSAGE} characters.")
    return _stream(request.app.state.session.say(message.strip(), body.get("seeded") is True))


async def _select(request: Request) -> Response:
    flight_id = (await _body(request)).get("flight_id")
    if not isinstance(flight_id, str) or not re.fullmatch(r"F\d{3}", flight_id):
        raise Refused("That is not a flight ID.")
    return _stream(request.app.state.session.select(flight_id))


async def _approval(request: Request) -> Response:
    body = await _body(request)
    decision = body.get("decision")
    if decision not in ("approve", "deny"):
        raise Refused("The decision is approve or deny.")
    return _stream(request.app.state.session.answer_approval(str(body.get("approval_id")), decision == "approve"))


async def _new_chat(request: Request) -> Response:
    fault = (await _body(request)).get("fault") or ""
    if fault and fault not in FAULTS:
        raise Refused("That fault does not exist.")
    session = request.app.state.session
    session.new_chat(fault)
    return JSONResponse(session.snapshot())
