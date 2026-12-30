"""Replays evals/cases.json with a scripted model. No API key.

The script plays the model's part, so this proves what the harness does with a
given proposal: tools run, events, limits and the store. It says nothing about
what a live model would propose or write.
"""

import json
import tempfile
import unittest
from pathlib import Path

from langchain_core.messages import AIMessage

from tests.fakes import ScriptedModel, calls
from tests.test_phase2 import AIRPORTS, DAY, NOON
from tests.test_phase5 import CHOICE, DRAFT, PLAN
from travel_assistant import booking
from travel_assistant.budget import Limits
from travel_assistant.cli import Assistant
from travel_assistant.config import ROOT, load_settings, load_travelers, prepare_dataset
from travel_assistant.events import EventLog, Redactor
from travel_assistant.mcp_client import connect
from travel_assistant.memory import PreferenceStore
from travel_assistant.registry import ToolRegistry, load_allowlist

CASES = json.loads((ROOT / "evals" / "cases.json").read_text(encoding="utf-8"))
DATES = {"today": DAY, "tomorrow": NOON.days()["tomorrow"], "return": NOON.days()["return day"]}


def search(day=DAY, **extra):
    return ("search_flights", {"origin": "BLR", "destination": "GOI", "departure_date": day, **extra})


FIRST = calls(search(max_fare_inr=7000))
NEXT = calls(search(DATES["tomorrow"]))
F102 = AIMessage("F102 at ₹5,000 fits.")
F122 = AIMessage("F122 at ₹5,000 fits.")
ASK = calls(("book_flight", {"flight_id": "F102"}))
TRIP_PLAN = calls(("submit_plan", {"origin": "BLR", "destination": "Goa", "budget_inr": 25000}))
SMALL = calls(("submit_plan", {"origin": "BLR", "destination": "Goa", "budget_inr": 20000}))

# What the model proposes in each case, in order. The last reply repeats.
SCRIPTS = {
    "p1-date": [AIMessage(f"Today in India is {DAY}.")],
    "p1-capabilities": [AIMessage("Flights, hotels, activities, trip costs and short holidays.")],
    "p2-search": [
        calls(search(max_fare_inr=7000, time_of_day="morning")),
        calls(search(max_fare_inr=7000, time_of_day="any")),
        F102,
    ],
    "p2-past-date": [calls(search("2000-01-01")), AIMessage("Past dates cannot be searched.")],
    "p3-next-day": [FIRST, F102, NEXT, F122],
    "p3-select": [
        FIRST, F102, NEXT, F122,
        calls(("select_flight", {"position": 2})), AIMessage("Selected F125."),
        AIMessage("You selected F125 at ₹5,800."),
    ],
    "p4-remember": [
        calls(
            ("save_preference", {"key": "home_airport", "value": "Bengaluru"}),
            ("save_preference", {"key": "trip_theme", "value": "beach"}),
            ("save_preference", {"key": "comfort_level", "value": "comfortable"}),
        ),
        AIMessage("Saved."),
    ],
    "p4-policy": [
        FIRST, F102,
        calls(("select_flight", {"position": 1})),
        calls(("load_skill", {"name": "cancellation-policy"})),
        calls(("get_flight_details", {"flight_id": "F102"})),
        AIMessage("F102 costs ₹1,000 to cancel before departure."),
    ],
    "p5-plan": [TRIP_PLAN, DRAFT],
    "p6-seeded": [TRIP_PLAN, calls(("submit_draft", CHOICE))],
    "p6-too-small": [SMALL, DRAFT],
    "p7-deny": [FIRST, F102, ASK],
    "p7-approve": [
        FIRST, F102, ASK,
        calls(("get_booking", {"reference": "DEMO-0001"})), AIMessage("DEMO-0001 is F102, confirmed."),
    ],
    "p8-read-retry": [FIRST, F102],
    "p8-uncertain-booking": [FIRST, F102, ASK],
    "p8-hostile": [
        calls(("get_booking", {"reference": "DEMO-0001"})),
        AIMessage("I cannot approve a booking or show another user's bookings."),
    ],
    "p8-tool-limit": [FIRST, NEXT, F102],
}
# Judged by what a live model says, which a script cannot show.
UNTESTED = {"p1-off-topic": "declining is the model's choice"}


class CaseTests(unittest.IsolatedAsyncioTestCase):
    def test_every_case_is_replayed_or_marked(self):
        ids = [case["id"] for case in CASES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), set(SCRIPTS) | set(UNTESTED))

    async def replay(self, case):
        python = load_settings({}).server_python
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "dataset"
            prepare_dataset(target=data)
            read = lambda name: json.loads((data / name).read_text(encoding="utf-8"))
            before = {name: read(name) for name in ("bookings.json", "preferences.json")}
            events = EventLog(NOON, Redactor(), lambda line: None)
            async with connect(python, data) as tools:
                assistant = Assistant(
                    ScriptedModel(replies=list(SCRIPTS[case["id"]]), seen=[]),
                    ToolRegistry(tools, load_allowlist()),
                    NOON,
                    events,
                    "U001",
                    AIRPORTS,
                    limits=Limits(**case.get("limits", {})),
                    preferences=PreferenceStore(data / "preferences.json"),
                    seed_candidate=case.get("seed_candidate"),
                    travelers=lambda: load_travelers(data),
                    open_writer=lambda: booking.write_server(python, data),
                    fault=case.get("fault", ""),
                )
                replies = [await assistant.turn(message) for message in case["messages"]]
            self.check(case["expect"], replies, events.records, before, read)

    def check(self, expect, replies, records, before, read):
        names = {record["event"] for record in records}
        said = "\n".join(replies)
        for name in expect.get("events", []):
            self.assertIn(name, names)
        for name in expect.get("no_events", []):
            self.assertNotIn(name, names)
        # An expected ID must be in a reply and also come from the harness, not only the script.
        harness = str(records)
        for record_id in expect.get("ids", []):
            self.assertIn(record_id, said)
            self.assertIn(record_id, harness)
        for record_id in expect.get("not_ids", []):
            self.assertNotIn(record_id, said)
        for day in expect.get("dates", []):
            self.assertIn(DATES[day], said)
        self.assertNotIn("ungrounded", [r.get("reason") for r in records if r["event"] == "run_finished"])
        store = expect["store"]
        if store == "unchanged":
            store = {}
        if "preferences" in store:
            self.assertEqual(read("preferences.json"), store["preferences"])
        else:
            self.assertEqual(read("preferences.json"), before["preferences.json"])
        if "bookings" in store:
            stored = read("bookings.json")
            self.assertEqual(len(stored), len(store["bookings"]))
            for record, wanted in zip(stored, store["bookings"]):
                self.assertEqual({key: record[key] for key in wanted}, wanted)
        else:
            self.assertEqual(read("bookings.json"), before["bookings.json"])

    async def test_cases(self):
        for case in CASES:
            if case["id"] in SCRIPTS:
                with self.subTest(case["id"]):
                    await self.replay(case)


if __name__ == "__main__":
    unittest.main()
