"""Discovered tools, filtered by allowlist.json. Unlisted tools stay hidden."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ALLOWLIST_PATH = Path(__file__).resolve().parent / "allowlist.json"


def load_allowlist(path: Path = ALLOWLIST_PATH) -> dict[str, dict[str, list[str]]]:
    return json.loads(path.read_text(encoding="utf-8"))


class ToolRegistry:
    def __init__(self, tools: Iterable[Any], allowlist: dict[str, dict[str, list[str]]]) -> None:
        self._tools: dict[str, Any] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"Two servers offer a tool called {tool.name}")
            self._tools[tool.name] = tool
        self._allowlist = allowlist

    def extended(self, tools: Iterable[Any]) -> ToolRegistry:
        """A copy that also holds the harness's own tools. The allowlist still applies."""
        return ToolRegistry([*self._tools.values(), *tools], self._allowlist)

    def masked(self, tool: Any) -> ToolRegistry:
        """A copy where a discovered tool shows the model the harness's own arguments.

        Nothing is added if no server offers a tool of that name.
        """
        if tool.name not in self._tools:
            return self
        return ToolRegistry({**self._tools, tool.name: tool}.values(), self._allowlist)

    @property
    def allowlist(self) -> dict[str, dict[str, list[str]]]:
        return self._allowlist

    def get(self, name: str) -> Any:
        return self._tools[name]

    def found(self) -> list[str]:
        return sorted(self._tools)

    def tools(self, mode: str) -> list[Any]:
        """Tools the model may see in this mode. An unknown mode gets none."""
        rules = self._allowlist.get(mode, {})
        listed = {*rules.get("allow", []), *rules.get("ask", [])}
        return [self._tools[name] for name in self.found() if name in listed]

    def names(self, mode: str) -> list[str]:
        return [tool.name for tool in self.tools(mode)]
