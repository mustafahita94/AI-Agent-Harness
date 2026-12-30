"""A scripted model: it returns the replies you give it, in order. No network."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult


def calls(*requests):
    """An AI message that asks for tools: calls(("search_flights", {...}))."""
    return AIMessage(
        "",
        tool_calls=[{"name": name, "args": args, "id": f"call{i}{name}"} for i, (name, args) in enumerate(requests)],
    )


class ScriptedModel(BaseChatModel):
    replies: list[Any]
    seen: list[Any] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        # The last reply repeats, which gives an endless loop when it asks for a tool.
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        reply = reply() if callable(reply) else reply
        return ChatResult(generations=[ChatGeneration(message=reply.model_copy(update={"id": None}))])
