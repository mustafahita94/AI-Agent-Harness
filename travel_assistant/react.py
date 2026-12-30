"""The LangChain ReAct loop. The model proposes, the dispatcher decides."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from . import context
from .budget import LimitReached
from .dispatch import Dispatcher, Run
from .model import ModelGateway


class _Harness(AgentMiddleware):
    """Puts every model call through the gateway and every tool call through dispatch."""

    def __init__(self, gateway: ModelGateway, dispatcher: Dispatcher, run: Run) -> None:
        super().__init__()
        self._gateway = gateway
        self._dispatcher = dispatcher
        self._run = run

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        # A booking proposal ends the turn: the harness replies, not the model.
        if self._run.proposal:
            return ModelResponse(result=[AIMessage(self._run.proposal)])
        if self._run.skill:
            request = request.override(messages=context.with_skill(request.messages, self._run.skill))
        return await self._gateway.call(request, handler, self._run)

    async def awrap_tool_call(self, request: Any, handler: Any) -> ToolMessage:
        call = request.tool_call
        result = await self._dispatcher.call(call["name"], call["args"], self._run)
        return ToolMessage(
            context.wrap_tool_result(json.dumps(result, ensure_ascii=False)),
            tool_call_id=call["id"],
            name=call["name"],
            status="success" if result["ok"] else "error",
        )


async def run_react(
    model: BaseChatModel,
    tools: Sequence[Any],
    messages: list[BaseMessage],
    gateway: ModelGateway,
    dispatcher: Dispatcher,
    run: Run,
    callbacks: Sequence[Any],
    trace_id: UUID,
    metadata: dict[str, str],
    name: str = "travel-turn",
) -> list[BaseMessage]:
    """Run the loop until the model answers or a limit is reached."""
    agent = create_agent(model, list(tools), middleware=[_Harness(gateway, dispatcher, run)])
    config = {
        "callbacks": list(callbacks),
        "run_id": trace_id,
        "run_name": name,
        "metadata": metadata,
    }
    task = asyncio.ensure_future(agent.ainvoke({"messages": messages}, config=config))
    try:
        # The deadline moves when the gateway waits for a rate limit, so ask again each time.
        while not task.done():
            await asyncio.wait({task}, timeout=run.budget.remaining_seconds())
    finally:
        task.cancel()
    try:
        return task.result()["messages"]
    except TimeoutError:
        raise LimitReached("seconds", run.budget.limits.seconds) from None
