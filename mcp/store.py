"""Read/write access to the workshop synthetic dataset."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
DAY_OFFSETS = {
    "today": 0,
    "tomorrow": 1,
    "return": 2,
}


class DatasetStore:
    """JSON-backed fixture store. Dates roll forward to the live India calendar."""

    def __init__(self, root: Path | None = None) -> None:
        env = os.environ.get("TRAVEL_DATASET_DIR")
        self.root = Path(root) if root else Path(env) if env else self._default_root()
        self._lock = threading.Lock()

    @staticmethod
    def _default_root() -> Path:
        return Path(__file__).resolve().parent / "dataset"

    def path(self, name: str) -> Path:
        return self.root / name

    def read_json(self, name: str) -> Any:
        path = self.path(name)
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)

    def write_json_atomic(self, name: str, payload: Any) -> None:
        path = self.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def now(self) -> datetime:
        return datetime.now(IST).replace(microsecond=0)

    def today(self) -> date:
        return self.now().date()

    def resolve_day(self, token: str) -> date:
        if token in DAY_OFFSETS:
            return self.today() + timedelta(days=DAY_OFFSETS[token])
        return date.fromisoformat(token)

    def _stamp(self, day_token: str, hhmm: str) -> str:
        day = self.resolve_day(day_token)
        return f"{day.isoformat()}T{hhmm}:00+05:30"

    def workshop(self) -> dict[str, Any]:
        data = dict(self.read_json("workshop.json"))
        now = self.now()
        today = now.date()
        data["clock"] = "live"
        data["clock_at"] = now.isoformat()
        data["today"] = today.isoformat()
        data["tomorrow"] = (today + timedelta(days=1)).isoformat()
        data["return_date"] = (today + timedelta(days=2)).isoformat()
        data["timezone"] = data.get("timezone") or "Asia/Kolkata"
        return data

    def flights(self) -> list[dict[str, Any]]:
        rows = []
        for flight in self.read_json("flights.json"):
            row = dict(flight)
            if "depart_on" in row:
                row["departure_at"] = self._stamp(str(row["depart_on"]), str(row["depart_time"]))
                row["arrival_at"] = self._stamp(
                    str(row.get("arrive_on") or row["depart_on"]),
                    str(row["arrive_time"]),
                )
            rows.append(row)
        return rows

    def policies(self) -> list[dict[str, Any]]:
        return list(self.read_json("flight-policies.json"))

    def airports(self) -> list[dict[str, Any]]:
        return list(self.read_json("airports.json"))

    def travelers(self) -> dict[str, Any]:
        return self.read_json("travelers.json")

    def bookings(self) -> list[dict[str, Any]]:
        data = self.read_json("bookings.json")
        return list(data) if isinstance(data, list) else []

    def stays(self) -> list[dict[str, Any]]:
        path = self.path("stays.json")
        if not path.is_file():
            return []
        data = self.read_json("stays.json")
        rows = []
        for stay in data if isinstance(data, list) else []:
            row = dict(stay)
            if "check_in_on" in row:
                row["check_in"] = self.resolve_day(str(row["check_in_on"])).isoformat()
                row["check_out"] = self.resolve_day(str(row["check_out_on"])).isoformat()
            rows.append(row)
        return rows

    def trip_costs(self) -> list[dict[str, Any]]:
        path = self.path("trip-costs.json")
        if not path.is_file():
            return []
        data = self.read_json("trip-costs.json")
        rows = []
        for block in data if isinstance(data, list) else []:
            row = dict(block)
            if "start_on" in row:
                row["start_date"] = self.resolve_day(str(row["start_on"])).isoformat()
                row["end_date"] = self.resolve_day(str(row["end_on"])).isoformat()
            activities = []
            for activity in row.get("activities") or []:
                item = dict(activity)
                if "available_from_on" in item:
                    item["available_from"] = self.resolve_day(str(item["available_from_on"])).isoformat()
                    item["available_to"] = self.resolve_day(str(item["available_to_on"])).isoformat()
                activities.append(item)
            row["activities"] = activities
            rows.append(row)
        return rows

    def scenario_controls(self) -> dict[str, Any]:
        path = self.path("scenario-controls.json")
        if not path.is_file():
            return {"profiles": {}, "controls": {}, "active_profiles": []}
        return self.read_json("scenario-controls.json")

    def with_booking_lock(self):
        return self._lock
