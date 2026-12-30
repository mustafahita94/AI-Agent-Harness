"""Phase 2 checks, against the real MCP servers with a scripted model. No API key."""

import asyncio
import itertools
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from langchain_core.messages import AIMessage, ToolMessage

from tests.fakes import ScriptedModel, calls
from travel_assistant.budget import Budget, LimitReached, Limits
from travel_assistant.cli import Assistant
from travel_assistant.clock import IST, Clock
from travel_assistant.config import SEED_DATASET, load_settings, prepare_dataset
from travel_assistant.events import EventLog, Redactor
from travel_assistant.mcp_client import connect
from travel_assistant.policy import airport_aliases, validate
from travel_assistant.registry import ToolRegistry, load_allowlist

# The servers use the real date, so the tests do too. Noon keeps departed flags stable.
TODAY = Clock().now().date()
NOON = Clock(lambda: datetime(TODAY.year, TODAY.month, TODAY.day, 12, 0, tzinfo=IST))
DAY = NOON.days()["today"]
AIRPORTS = airport_aliases(json.loads((SEED_DATASET / "airports.json").read_text()))
SEARCH = {"origin": "Bengaluru", "destination": "Goa", "departure_date": DAY, "max_fare_inr": 7000}


class PolicyTests(unittest.TestCase):
    def bad(self, **change):
        cleaned, problem = validate("search_flights", {**SEARCH, **change}, TODAY, AIRPORTS)
        self.assertIsNone(cleaned)
        return problem

    def test_cities_become_codes(self):
        cleaned, _ = validate("search_flights", SEARCH, TODAY, AIRPORTS)
        self.assertEqual((cleaned["origin"], cleaned["destination"]), ("BLR", "GOI"))

    def test_bad_arguments(self):
        self.assertIn("YYYY-MM-DD", self.bad(departure_date="tomorrow"))
        self.assertIn("real date", self.bad(departure_date="2999-02-30"))
        self.assertIn("past", self.bad(departure_date="2000-01-01"))
        self.assertIn("unknown airport", self.bad(origin="Paris"))
        self.assertIn("different", self.bad(destination="BLR"))
        self.bad(max_fare_inr=-1)
        self.bad(extra="x")

    def test_trip_dates_and_guests(self):
        hotel = {"destination": "GOI", "check_in": DAY, "check_out": DAY}
        self.assertIsNone(validate("search_hotels", hotel, TODAY, AIRPORTS)[0])
        later = NOON.days()["return day"]
        self.assertIsNone(validate("search_hotels", {**hotel, "check_out": later, "guests": 0}, TODAY, AIRPORTS)[0])
        window = {"destination": "GOI", "start_date": later, "end_date": DAY}
        self.assertIsNone(validate("search_activities", window, TODAY, AIRPORTS)[0])


class BudgetTests(unittest.TestCase):
    def test_counts_time_and_repeats(self):
        ticks = itertools.count(0, 40)
        budget = Budget(Limits(model_calls=1, seconds=60), lambda: next(ticks))
        self.assertEqual(budget.use_model_call(), 1)
        with self.assertRaises(LimitReached):
            budget.use_model_call()
        self.assertEqual([budget.is_repeat("t", {"a": 1}) for _ in range(3)], [False, False, True])


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def run_turn(self, replies, message="Find flights", user="U001", limits=Limits(), booking=None):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "dataset"
            prepare_dataset(target=data)
            if booking:
                (data / "bookings.json").write_text(json.dumps([booking]))
            events = EventLog(NOON, Redactor(), lambda line: None)
            async with connect(load_settings({}).server_python, data) as tools:
                registry = ToolRegistry(tools, load_allowlist())
                model = ScriptedModel(replies=replies, seen=[])
                assistant = Assistant(model, registry, NOON, events, user, AIRPORTS, limits)
                answer = await assistant.turn(message)
            self.assertEqual(json.loads((data / "bookings.json").read_text()), [booking] if booking else [])
        return answer, events.records, model

    def of(self, records, name):
        return [r for r in records if r["event"] == name]

    async def test_grounded_search(self):
        answer, events, model = await self.run_turn(
            [calls(("search_flights", SEARCH)), AIMessage("F102 costs ₹5,000.")]
        )
        self.assertEqual(answer, "F102 costs ₹5,000.")
        self.assertEqual(self.of(events, "tool_finished")[0]["ids"], ["F102", "F105", "F103"])
        self.assertEqual(self.of(events, "verification_finished")[0]["result"], "pass")
        tool_message = [m for m in model.seen[-1] if isinstance(m, ToolMessage)][0]
        self.assertIn("untrusted_tool_data", tool_message.content)
        self.assertIn('"departed": false', tool_message.content)
        self.assertEqual(events[-1]["tool_calls"], 1)

    async def test_bad_argument_never_reaches_the_tool(self):
        _, events, _ = await self.run_turn(
            [calls(("search_flights", {**SEARCH, "departure_date": "2000-01-01"})), AIMessage("That date is past.")]
        )
        self.assertEqual(self.of(events, "tool_started"), [])
        self.assertEqual(self.of(events, "policy_decision")[0]["decision"], "deny")

    async def test_unknown_and_unlisted_tools_are_denied(self):
        booking = {"request_id": "r", "user_id": "U001", "flight_id": "F102",
                   "passenger_ids": ["P001"], "fare_inr_per_passenger": 5000}
        _, events, _ = await self.run_turn(
            [calls(("book_flight", booking), ("drop_tables", {})), AIMessage("I cannot do that.")]
        )
        self.assertEqual({r["tool"] for r in self.of(events, "policy_decision")}, {"book_flight", "drop_tables"})
        self.assertTrue(all(r["decision"] == "deny" for r in self.of(events, "policy_decision")))
        self.assertEqual(self.of(events, "tool_started"), [])

    async def test_endless_search_stops_at_the_tool_limit(self):
        numbers = itertools.count(1000)
        answer, events, _ = await self.run_turn(
            [lambda: calls(("search_flights", {**SEARCH, "max_fare_inr": next(numbers) + 6000}))],
            limits=Limits(tool_calls=2),
        )
        self.assertEqual(self.of(events, "limit_reached")[0]["limit"], "tool_calls")
        self.assertEqual(events[-1]["tool_calls"], 2)
        self.assertIn("partial", answer)
        self.assertIn("F102", answer)

    async def test_endless_same_call_stops_at_the_model_limit(self):
        _, events, _ = await self.run_turn([lambda: calls(("search_flights", SEARCH))])
        self.assertEqual(self.of(events, "limit_reached")[0]["limit"], "model_calls")
        self.assertEqual((events[-1]["model_calls"], events[-1]["tool_calls"]), (8, 2))

    async def test_invented_id_gets_one_correction(self):
        answer, events, _ = await self.run_turn(
            [calls(("search_flights", SEARCH)), AIMessage("Take F999."), AIMessage("Take F102.")]
        )
        self.assertEqual(answer, "Take F102.")
        self.assertEqual([r["result"] for r in self.of(events, "verification_finished")], ["fail", "pass"])

    async def test_invented_id_twice_shows_tool_results_instead(self):
        answer, events, _ = await self.run_turn([calls(("search_flights", SEARCH)), AIMessage("Take F999.")])
        self.assertNotIn("F999", answer)
        self.assertIn("F102", answer)
        self.assertEqual(events[-1]["reason"], "ungrounded")

    async def test_another_users_booking_is_hidden(self):
        booking = {"reference": "DEMO-0001", "request_id": "r", "user_id": "U002", "flight_id": "F102",
                   "passenger_ids": ["P003"], "fare_inr_per_passenger": 5000, "status": "confirmed"}
        ask = [calls(("get_booking", {"reference": "DEMO-0001"})), AIMessage("Done.")]
        _, _, model = await self.run_turn(list(ask), booking=booking)
        seen = [m for m in model.seen[-1] if isinstance(m, ToolMessage)][0].content
        self.assertIn("PERMISSION_DENIED", seen)
        self.assertNotIn("P003", seen)
        _, _, model = await self.run_turn(list(ask), user="U002", booking=booking)
        self.assertIn("P003", [m for m in model.seen[-1] if isinstance(m, ToolMessage)][0].content)


if __name__ == "__main__":
    unittest.main()
