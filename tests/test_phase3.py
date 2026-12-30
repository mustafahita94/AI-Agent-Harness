"""Phase 3 checks: session state. Real MCP servers, a scripted model, no API key."""

import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

from langchain_core.messages import AIMessage

from tests.fakes import ScriptedModel, calls
from tests.test_phase2 import AIRPORTS, NOON, SEARCH
from travel_assistant.cli import Assistant
from travel_assistant.config import load_settings, prepare_dataset
from travel_assistant.events import EventLog, Redactor
from travel_assistant.mcp_client import connect
from travel_assistant.registry import ToolRegistry, load_allowlist
from travel_assistant.state import SessionState

TOMORROW = NOON.days()["tomorrow"]
NEXT_DAY = {"origin": "BLR", "destination": "GOI", "departure_date": TOMORROW}


def option(flight_id, fare=5000):
    return {
        "id": flight_id, "origin": "BLR", "destination": "GOI",
        "departure_at": "2030-01-01T14:00:00+05:30", "fare_inr_per_passenger": fare, "policy_id": "CP002",
    }


def stored(state):
    return state.constraints.model_dump(mode="json", exclude_none=True)


class StateTests(unittest.TestCase):
    def searched(self, **change):
        """A session that already ran one search."""
        state = SessionState()
        sent = {**NEXT_DAY, "max_fare_inr": 7000, "time_of_day": "morning", **change}
        state.accept_search(sent, set(), set(sent))
        return state

    def test_omitted_keeps_new_replaces_null_clears(self):
        state = self.searched()
        args, cleared = state.search_arguments({"departure_date": "2030-01-02"})
        self.assertEqual((args["origin"], args["max_fare_inr"], args["departure_date"]), ("BLR", 7000, "2030-01-02"))
        self.assertEqual(cleared, set())

        args, cleared = state.search_arguments({"max_fare_inr": 9000, "time_of_day": None})
        self.assertEqual(args["max_fare_inr"], 9000)
        self.assertNotIn("time_of_day", args)
        self.assertEqual(cleared, {"time_of_day"})
        changes = state.accept_search(args, cleared, {"max_fare_inr"})
        self.assertEqual(
            [(c.field, c.old, c.new) for c in changes],
            [("max_fare_inr", 7000, 9000), ("time_of_day", "morning", None)],
        )
        self.assertNotIn("time_of_day", stored(state))

    def test_select_by_position_and_by_id(self):
        state = SessionState()
        state.record_result("search_flights", {"ok": True, "flights": [option("F122"), option("F125", 5800)]})
        result, changes = state.select(position=2)
        self.assertEqual((result["flight"]["id"], state.selected_flight_id), ("F125", "F125"))
        self.assertEqual((changes[0].field, changes[0].old, changes[0].new), ("selected_flight_id", None, "F125"))
        self.assertTrue(state.select(flight_id="F122")[0]["ok"])
        self.assertEqual(state.selected_flight_id, "F122")

    def test_only_returned_flights_can_be_selected(self):
        state = SessionState()
        state.record_result("search_flights", {"ok": True, "flights": [option("F122")]})
        self.assertEqual(state.select(flight_id="F101")[0]["error_code"], "NOT_RETURNED")
        self.assertEqual(state.select(position=2)[0]["error_code"], "NO_SUCH_POSITION")
        self.assertIsNone(state.selected_flight_id)

    def test_an_earlier_list_stays_selectable_by_id_only(self):
        state = SessionState()
        state.record_result("search_flights", {"ok": True, "flights": [option("F102")]})
        state.record_result("search_flights", {"ok": True, "flights": []})
        self.assertFalse(state.select(position=1)[0]["ok"])
        self.assertTrue(state.select(flight_id="F102")[0]["ok"])

    def test_a_failed_result_is_not_remembered(self):
        state = SessionState()
        state.record_result("search_flights", {"ok": False, "error": "no flight F102"})
        self.assertEqual((state.seen_flights, state.grounded_ids), ({}, set()))

    def test_only_recent_messages_are_kept(self):
        state = SessionState()
        for number in range(10):
            state.remember(f"question {number}", f"answer {number}")
        self.assertEqual(len(state.messages), 6)
        self.assertEqual(state.messages[0].content, "question 7")


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def sessions(self):
        """Yields a maker of sessions that share one server and nothing else."""
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "dataset"
            prepare_dataset(target=data)
            async with connect(load_settings({}).server_python, data) as tools:
                registry = ToolRegistry(tools, load_allowlist())

                def make(replies):
                    events = EventLog(NOON, Redactor(), lambda line: None)
                    model = ScriptedModel(replies=replies, seen=[])
                    return Assistant(model, registry, NOON, events, "U001", AIRPORTS), events.records, model

                yield make
            self.assertEqual(json.loads((data / "bookings.json").read_text()), [])

    def of(self, records, name):
        return [r for r in records if r["event"] == name]

    async def test_the_demo_conversation(self):
        replies = [
            calls(("search_flights", SEARCH)), AIMessage("F102, F105, F103."),
            calls(("search_flights", NEXT_DAY)), AIMessage("F122, F125, F123."),
            calls(("select_flight", {"position": 2})), AIMessage("Selected F125."),
            AIMessage("You selected F125, ₹5,800."),
        ]
        async with self.sessions() as make:
            assistant, events, model = make(replies)
            await assistant.turn("Find BLR to GOI flights today under ₹7,000.")

            await assistant.turn("What about the next day?")
            second = self.of(events, "tool_started")[-1]["args"]
            self.assertEqual((second["departure_date"], second["max_fare_inr"]), (TOMORROW, 7000))
            self.assertEqual(self.of(events, "tool_finished")[-1]["ids"], ["F122", "F125", "F123"])
            changed = [r["field"] for r in self.of(events, "state_changed") if r["run_id"] == events[-1]["run_id"]]
            self.assertEqual(changed, ["departure_date", "last_results"])

            await assistant.turn("Select the second flight.")
            selection = self.of(events, "state_changed")[-1]
            self.assertEqual((selection["field"], selection["new"]), ("selected_flight_id", "F125"))

            answer = await assistant.turn("Which flight did I select, and what does it cost?")
            self.assertEqual(answer, "You selected F125, ₹5,800.")
            # No tool ran in that turn, so grounding used the session's results.
            self.assertEqual(events[-1]["tool_calls"], 0)
            self.assertEqual(self.of(events, "verification_finished")[-1]["result"], "pass")
            system = model.seen[-1][0].content
            self.assertIn("max_fare_inr=7000", system)
            self.assertIn("2. F125", system)
            self.assertRegex(system, r"Selected flight: F125 BLR to GOI, .*₹5,800")
            self.assertIn("What about the next day?", [m.content for m in model.seen[-1]])

    async def test_a_denied_search_changes_nothing(self):
        replies = [
            calls(("search_flights", SEARCH)), AIMessage("Done."),
            calls(("search_flights", {**NEXT_DAY, "departure_date": "2000-01-01", "max_fare_inr": 1})),
            AIMessage("That date is past."),
        ]
        async with self.sessions() as make:
            assistant, events, _ = make(replies)
            await assistant.turn("search")
            before = stored(assistant.state)
            await assistant.turn("search the past")
            self.assertEqual(stored(assistant.state), before)
            self.assertEqual(len(self.of(events, "tool_started")), 1)

    async def test_an_id_never_returned_is_rejected(self):
        replies = [calls(("select_flight", {"flight_id": "F102"})), AIMessage("I could not select that.")]
        async with self.sessions() as make:
            assistant, events, _ = make(replies)
            await assistant.turn("Select F102.")
            self.assertEqual(self.of(events, "tool_finished")[0]["error_code"], "NOT_RETURNED")
            self.assertEqual(self.of(events, "state_changed"), [])
            self.assertIsNone(assistant.state.selected_flight_id)

    async def test_two_sessions_do_not_share_state(self):
        async with self.sessions() as make:
            first, _, _ = make([
                calls(("search_flights", SEARCH)), AIMessage("Found."),
                calls(("select_flight", {"position": 1})), AIMessage("Selected F102."),
            ])
            await first.turn("search")
            await first.turn("select the first")
            second, events, model = make([calls(("select_flight", {"position": 1})), AIMessage("Nothing to select.")])
            await second.turn("select the first")
            self.assertEqual(first.state.selected_flight_id, "F102")
            self.assertIsNone(second.state.selected_flight_id)
            self.assertEqual(self.of(events, "tool_finished")[0]["error_code"], "NO_SUCH_POSITION")
            self.assertIn("Selected flight: none", model.seen[0][0].content)
            self.assertEqual(len(model.seen[0]), 2)


if __name__ == "__main__":
    unittest.main()
