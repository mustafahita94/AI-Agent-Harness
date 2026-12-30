"""Keeps model calls inside the provider's limits by waiting before a call.

Usage is kept in a small file so that a restart does not forget it. Both windows
roll: the last 60 seconds and the last 24 hours.
"""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from .budget import LimitReached
from .clock import Clock

MINUTE = 60
DAY = 24 * 60 * 60


@dataclass(frozen=True)
class RateLimits:
    requests_per_minute: int = 10
    tokens_per_minute: int = 8000
    requests_per_day: int = 100
    tokens_per_day: int = 200_000


class RateLimiter:
    def __init__(
        self,
        limits: RateLimits,
        clock: Clock,
        path: Path | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._limits = limits
        self._clock = clock
        self._path = path
        self._sleep = sleep
        # One [time, tokens] pair per request.
        self._calls: list[list[float]] = []
        if path and path.exists():
            try:
                self._calls = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                pass  # a damaged file must not stop the chat

    async def acquire(self, tokens: int, on_wait: Callable[[int, str], None]) -> list[float]:
        """Wait until a request of about this size fits, then record it."""
        while True:
            now = self._clock.now().timestamp()
            self._calls = [call for call in self._calls if now - call[0] < DAY]
            self._check_day(tokens, now)
            wait, reason = self._minute_wait(tokens, now)
            if not wait:
                break
            on_wait(wait, reason)
            await self._sleep(wait)
        call = [now, tokens]
        self._calls.append(call)
        self._save()
        return call

    def settle(self, call: list[float], tokens: int) -> None:
        """Replace the estimate with what the provider reported."""
        call[1] = tokens
        self._save()

    def _check_day(self, tokens: int, now: float) -> None:
        limits = self._limits
        if len(self._calls) >= limits.requests_per_day:
            name, value = "requests_per_day", limits.requests_per_day
        elif self._calls and sum(call[1] for call in self._calls) + tokens > limits.tokens_per_day:
            name, value = "tokens_per_day", limits.tokens_per_day
        else:
            return
        again = self._clock.now() + timedelta(seconds=self._calls[0][0] + DAY - now)
        raise LimitReached(name, value, f"Room frees up from {again:%d %B, %H:%M}.")

    def _minute_wait(self, tokens: int, now: float) -> tuple[int, str]:
        recent = [call for call in self._calls if now - call[0] < MINUTE]
        count, used = len(recent), sum(call[1] for call in recent)
        wait, reason = 0, ""
        # Drop the oldest requests until this one fits. A request larger than the
        # whole allowance goes out once the window is empty.
        for when, spent in recent:
            if count < self._limits.requests_per_minute and used + tokens <= self._limits.tokens_per_minute:
                break
            reason = "requests" if count >= self._limits.requests_per_minute else "tokens"
            wait = math.ceil(when + MINUTE - now) + 1
            count, used = count - 1, used - spent
        return wait, reason

    def _save(self) -> None:
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._calls), encoding="utf-8")
