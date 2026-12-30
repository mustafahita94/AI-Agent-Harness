"""Preferences kept per user across sessions, in preferences.json.

The user ID always comes from the session, never from the model. Without a file
path the store lives in memory only.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

KEYS = ("home_airport", "trip_theme", "comfort_level", "time_of_day")


class PreferenceStore:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._memory: dict[str, dict[str, str]] = {}

    def get(self, user_id: str) -> dict[str, str]:
        saved = self._read().get(user_id, {})
        return {key: saved[key] for key in KEYS if key in saved}

    def save(self, user_id: str, key: str, value: str) -> None:
        data = self._read()
        data.setdefault(user_id, {})[key] = value
        self._write(data)

    def forget(self, user_id: str, key: str) -> bool:
        """True if there was something to forget."""
        data = self._read()
        if key not in data.get(user_id, {}):
            return False
        del data[user_id][key]
        if not data[user_id]:
            del data[user_id]
        self._write(data)
        return True

    def _read(self) -> dict[str, dict[str, str]]:
        if self._path is None:
            return self._memory
        if not self._path.exists():
            return {}
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _write(self, data: dict[str, dict[str, str]]) -> None:
        if self._path is None:
            self._memory = data
            return
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, self._path)
