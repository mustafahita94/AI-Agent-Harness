"""The harness's only time source: the current time in Asia/Kolkata."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
RETURN_OFFSET_DAYS = 2


class Clock:
    """Reads India time. Tests pass a fixed source instead of the system clock."""

    def __init__(self, source: Callable[[], datetime] | None = None) -> None:
        self._source = source or (lambda: datetime.now(IST))

    def now(self) -> datetime:
        value = self._source()
        if value.tzinfo is None:
            raise ValueError("The clock source must return a time with a time zone")
        return value.astimezone(IST).replace(microsecond=0)

    def days(self) -> dict[str, str]:
        """The three dates the mock inventory covers."""
        today = self.now().date()
        return {
            "today": today.isoformat(),
            "tomorrow": (today + timedelta(days=1)).isoformat(),
            "return day": (today + timedelta(days=RETURN_OFFSET_DAYS)).isoformat(),
        }
