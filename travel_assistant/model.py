"""The model gateway. Every model call goes through here."""

from __future__ import annotations

import asyncio
from typing import Any

from langchain_core.tracers.langchain import LangChainTracer, wait_for_all_tracers
from langchain_openai import ChatOpenAI
from langsmith import Client

from .budget import LimitReached
from .config import ConfigError, Settings
from .events import EventLog, Redactor

TIMEOUT_SECONDS = 60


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

    def __init__(self, events: EventLog) -> None:
        self._events = events

    async def call(self, request: Any, handler: Any, run: Any) -> Any:
        number = run.budget.use_model_call()
        try:
            response = await asyncio.wait_for(handler(request), run.budget.remaining_seconds())
        except TimeoutError:
            raise LimitReached("seconds", run.budget.limits.seconds) from None
        usage = response.result[-1].usage_metadata or {}
        self._events.emit(
            "model_called",
            run.run_id,
            call=number,
            input_tokens=usage.get("input_tokens", "unknown"),
            output_tokens=usage.get("output_tokens", "unknown"),
        )
        return response
