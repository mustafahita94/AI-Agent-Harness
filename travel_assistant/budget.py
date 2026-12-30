"""Run limits shared by every model and tool call in one turn."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

REPEAT_LIMIT = 3


class LimitReached(Exception):
    def __init__(self, limit: str, value: float, note: str = "") -> None:
        super().__init__(f"{limit} limit of {value} reached")
        self.note = note
        self.limit = limit
        self.value = value


@dataclass(frozen=True)
class Limits:
    model_calls: int = 8
    tool_calls: int = 10
    seconds: float = 60
    replans: int = 0


class Budget:
    def __init__(self, limits: Limits, timer: Callable[[], float] = time.monotonic) -> None:
        self.limits = limits
        self._timer = timer
        self._started = timer()
        self._seen: dict[str, int] = {}
        self.model_calls = 0
        self.tool_calls = 0

    def elapsed(self) -> float:
        return self._timer() - self._started

    def exclude(self, seconds: float) -> None:
        """Time spent waiting for the provider's rate limit does not count."""
        self._started += seconds

    def remaining_seconds(self) -> float:
        left = self.limits.seconds - self.elapsed()
        if left <= 0:
            raise LimitReached("seconds", self.limits.seconds)
        return left

    def use_model_call(self) -> int:
        self.remaining_seconds()
        if self.model_calls >= self.limits.model_calls:
            raise LimitReached("model_calls", self.limits.model_calls)
        self.model_calls += 1
        return self.model_calls

    def use_tool_call(self) -> None:
        self.remaining_seconds()
        if self.tool_calls >= self.limits.tool_calls:
            raise LimitReached("tool_calls", self.limits.tool_calls)
        self.tool_calls += 1

    def is_repeat(self, tool: str, args: dict[str, Any]) -> bool:
        """True from the third time the same call is proposed."""
        key = tool + json.dumps(args, sort_keys=True, default=str)
        self._seen[key] = self._seen.get(key, 0) + 1
        return self._seen[key] >= REPEAT_LIMIT
