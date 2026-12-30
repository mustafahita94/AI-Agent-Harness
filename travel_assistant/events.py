"""Event names, printing and redaction. Later phases add their events here."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

from .clock import Clock

EVENTS = {
    "run_started",
    "clock_read",
    "tools_discovered",
    "model_called",
    "run_finished",
    "policy_decision",
    "tool_started",
    "tool_finished",
    "limit_reached",
    "verification_finished",
    "state_changed",
    "preference_changed",
    "skill_loaded",
    "rate_limit_wait",
    "mode_selected",
    "plan_created",
    "task_updated",
    "replan_started",
    "approval_requested",
    "approval_resolved",
    "retry_scheduled",
    "write_uncertain",
}

_KEY_PATTERN = re.compile(
    r"\b(?:gsk_|lsv2_|sk-|pk-lf-)[A-Za-z0-9_\-]{6,}|(?<=Bearer )[A-Za-z0-9._\-]{8,}"
)


class Redactor:
    """Removes keys and traveler names from anything printed or traced."""

    def __init__(self, secrets: Iterable[str] = (), names: Iterable[str] = ()) -> None:
        self._secrets = [value for value in secrets if value]
        names = sorted({name for name in names if name}, key=len, reverse=True)
        self._names = (
            re.compile("|".join(re.escape(name) for name in names), re.IGNORECASE)
            if names
            else None
        )

    def text(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, "[key]")
        value = _KEY_PATTERN.sub("[key]", value)
        return self._names.sub("[name]", value) if self._names else value

    def data(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {key: self.data(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.data(item) for item in value]
        return value


class EventLog:
    """Prints one line per event and keeps the events for tests."""

    def __init__(
        self, clock: Clock, redactor: Redactor, write: Callable[[str], None] = print
    ) -> None:
        self._clock = clock
        self._redactor = redactor
        self._write = write
        self.records: list[dict[str, Any]] = []

    def emit(self, name: str, run_id: str, **details: Any) -> None:
        if name not in EVENTS:
            raise ValueError(f"Unknown event {name}")
        details = self._redactor.data(details)
        self.records.append({"event": name, "run_id": run_id, **details})
        shown = " ".join(f"{key}={_show(value)}" for key, value in details.items())
        stamp = self._clock.now().strftime("%H:%M:%S")
        self._write(f"  [{stamp}] {run_id[:8]} {name} {shown}".rstrip())


def _show(value: Any) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key}={item}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(str(item) for item in value) + "]"
    text = str(value)
    return f'"{text}"' if " " in text else text
