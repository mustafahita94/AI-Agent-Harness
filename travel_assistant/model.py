"""The model gateway. Every model call goes through here."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from langchain_core.tracers.langchain import LangChainTracer, wait_for_all_tracers
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai import ChatOpenAI
from langsmith import Client

from .budget import LimitReached
from .config import ConfigError, Settings
from .events import EventLog, Redactor
from .ratelimit import RateLimiter

TIMEOUT_SECONDS = 60
# Room kept for the reply when estimating a request before it is sent.
REPLY_TOKENS = 300


def estimate_tokens(request: Any) -> int:
    """A rough, slightly high count: about 3.5 characters to a token."""
    parts = [str(message.content) + str(getattr(message, "tool_calls", "")) for message in request.messages]
    parts += [json.dumps(convert_to_openai_tool(tool), default=str) for tool in request.tools]
    return int(sum(map(len, parts)) / 3.5) + REPLY_TOKENS


def create_model(settings: Settings) -> ChatOpenAI:
    if not settings.model_key:
        raise ConfigError("OPENAI_API_KEY is empty. Add your Groq key to .env.")
    # No hidden retries: every request to the provider must be visible.
    return ChatOpenAI(
        model=settings.model_name,
        api_key=settings.model_key,
        base_url=settings.model_base_url,
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
    )


class Tracing:
    """Sends redacted runs to LangSmith, or does nothing when tracing is off."""

    def __init__(self, settings: Settings, redactor: Redactor) -> None:
        self._client: Client | None = None
        self.callbacks: list[Any] = []
        if settings.tracing:
            self._client = Client(
                api_url=settings.langsmith_endpoint,
                api_key=settings.langsmith_key,
                anonymizer=redactor.data,
            )
            self.callbacks = [
                LangChainTracer(project_name=settings.langsmith_project, client=self._client)
            ]

    def flush(self) -> None:
        if self._client:
            wait_for_all_tracers()
            self._client.flush()


class ModelGateway:
    """Counts each model call against the budget and reports it."""

    def __init__(self, events: EventLog, limiter: RateLimiter | None = None) -> None:
        self._events = events
        self._limiter = limiter

    async def call(self, request: Any, handler: Any, run: Any) -> Any:
        number = run.budget.use_model_call()
        reserved = None
        if self._limiter:
            def waiting(seconds: int, reason: str) -> None:
                run.budget.exclude(seconds)
                self._events.emit("rate_limit_wait", run.run_id, seconds=seconds, limit=f"{reason}_per_minute")

            reserved = await self._limiter.acquire(estimate_tokens(request), waiting)
        try:
            response = await asyncio.wait_for(handler(request), run.budget.remaining_seconds())
        except TimeoutError:
            raise LimitReached("seconds", run.budget.limits.seconds) from None
        usage = response.result[-1].usage_metadata or {}
        if reserved and "input_tokens" in usage:
            self._limiter.settle(reserved, usage["input_tokens"] + usage.get("output_tokens", 0))
        self._events.emit(
            "model_called",
            run.run_id,
            call=number,
            input_tokens=usage.get("input_tokens", "unknown"),
            output_tokens=usage.get("output_tokens", "unknown"),
        )
        return response
