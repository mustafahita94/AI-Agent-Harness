"""Phase 5 checks: Plan and Execute. Real MCP servers, a scripted model, no API key."""

import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

from langchain_core.messages import AIMessage

from tests.fakes import ScriptedModel, calls
from tests.test_phase2 import AIRPORTS, NOON, TODAY
from travel_assistant.budget import Budget, Limits
from travel_assistant.cli import Assistant
from travel_assistant.config import load_settings, prepare_dataset
from travel_assistant.dispatch import Dispatcher, Run
from travel_assistant.events import EventLog, Redactor
from travel_assistant.mcp_client import connect
from travel_assistant.memory import PreferenceStore
from travel_assistant.registry import ToolRegistry, load_allowlist
from travel_assistant.router import mode_for
from travel_assistant.state import TASK_KINDS

TRIP = (
    "Plan a three-day Goa trip starting today, one traveler, within ₹25,000 including return "
    "flights, two hotel nights, food, activities and local transportation."
)
SIMPLE = "Find BLR to GOI flights tomorrow."
PLAN = calls(("submit_plan", {"destination": "Goa", "budget_inr": 25000}))
CHOICE = {"outbound_id": "F102", "return_id": "F201", "stay_id": "H102", "activity_ids": ["A101"]}
DRAFT = calls(("submit_draft", CHOICE))


class RouterTests(unittest.TestCase):
    def test_only_trip_plan_requests_use_the_planner(self):
        for message in (TRIP, "Can you put together an itinerary for Goa?"):
            self.assertEqual(mode_for(message), "plan_execute", message)
        for message in (
            SIMPLE,
            "What is the cancellation policy?",
            "Remember that I like to plan beach holidays.",
            "Book the cheaper flight.",
        ):
            self.assertEqual(mode_for(message), "react", message)


class PlannerTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def harness(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "dataset"
            prepare_dataset(target=data)
            async with connect(load_settings({}).server_python, data) as tools:
                registry = ToolRegistry(tools, load_allowlist())

                def make(replies, **options):
                    events = EventLog(NOON, Redactor(), lambda line: None)
                    model = ScriptedModel(replies=replies, seen=[])
                    store = PreferenceStore()
                    store.save("U001", "home_airport", "BLR")
                    assistant = Assistant(
                        model, registry, NOON, events, "U001", AIRPORTS, preferences=store, **options
                    )
                    return assistant, events.records, model

                yield make, registry
            self.assertEqual(json.loads((data / "bookings.json").read_text()), [])

    def of(self, records, name):
        return [r for r in records if r["event"] == name]

    async def test_five_tasks_are_listed_first_and_run_in_order(self):
        async with self.harness() as (make, _):
            assistant, events, model = make([PLAN, DRAFT])
            answer = await assistant.turn(TRIP)

            self.assertEqual(self.of(events, "mode_selected")[0]["mode"], "plan_execute")
            self.assertEqual(self.of(events, "plan_created")[0]["tasks"], list(TASK_KINDS))
            names = [r["event"] for r in events]
            self.assertLess(names.index("plan_created"), names.index("tool_started"))
            done = [r for r in self.of(events, "task_updated") if r["status"] == "done"]
            self.assertEqual([r["task"] for r in done], list(TASK_KINDS))
            for task in done:
                self.assertEqual("ids" in task, task["task"] != "estimates", task)

            plan = assistant.state.trip
            self.assertEqual(plan.start_date, TODAY)
            self.assertEqual((plan.end_date - plan.start_date).days, 2)
            self.assertEqual(plan.origin, "BLR")
            self.assertEqual(plan.candidate.model_dump(), CHOICE)
            self.assertTrue(answer.startswith("Draft, not verified"))
            for record_id in ("F102", "F201", "H102", "A101"):
                self.assertIn(record_id, answer)
            self.assertIn("A101 Beach day package (morning, beach)", answer)
            # No total: neither candidate's sum appears.
            for total in ("23,000", "28,000"):
                self.assertNotIn(total, answer)
            self.assertEqual(len(model.seen), 2)
            self.assertEqual(self.of(events, "run_finished")[0]["tool_calls"], 5)
            # The chat's own search is left alone.
            self.assertEqual(assistant.state.last_results, [])
            self.assertIsNone(assistant.state.constraints.origin)

    async def test_ids_no_search_returned_are_replaced(self):
        async with self.harness() as (make, _):
            bad = calls(("submit_draft", {"outbound_id": "F999", "return_id": "F201", "activity_ids": ["A999"]}))
            assistant, _, _ = make([PLAN, bad])
            answer = await assistant.turn(TRIP)
            plan = assistant.state.trip
            self.assertIn(plan.candidate.outbound_id, plan.task("outbound_flight").result_ids)
            self.assertEqual(plan.candidate.activity_ids, [])
            self.assertEqual(plan.picked_by_harness, ["outbound_flight", "stay"])
            self.assertNotIn("F999", answer)

    async def test_a_past_date_is_refused_before_any_search(self):
        async with self.harness() as (make, _):
            past = calls(("submit_plan", {"destination": "Goa", "start_date": "2020-01-01"}))
            assistant, events, _ = make([past])
            self.assertIn("in the past", await assistant.turn(TRIP))
            self.assertEqual(self.of(events, "tool_started"), [])

    async def test_book_flight_is_denied_while_planning(self):
        async with self.harness() as (_, registry):
            self.assertEqual(
                registry.names("plan_execute"),
                [
                    "get_destination_estimates",
                    "get_flight_details",
                    "search_activities",
                    "search_flights",
                    "search_hotels",
                ],
            )
            events = EventLog(NOON, Redactor(), lambda line: None)
            dispatcher = Dispatcher(registry, NOON, events, AIRPORTS, PreferenceStore(), {})
            run = Run("run", "U001", Budget(Limits()), "plan_execute")
            result = await dispatcher.call("book_flight", {"flight_id": "F102"}, run)
            self.assertEqual(result["error_code"], "NOT_ALLOWED")

    async def test_the_shared_limit_stops_the_graph_with_a_partial_plan(self):
        async with self.harness() as (make, _):
            assistant, events, _ = make([PLAN, DRAFT], plan_limits=Limits(24, 2, 120))
            answer = await assistant.turn(TRIP)
            self.assertEqual(self.of(events, "limit_reached")[0]["limit"], "tool_calls")
            self.assertEqual(len(self.of(events, "tool_started")), 2)
            self.assertIn("partial", answer)
            self.assertIn("Draft, not verified", answer)
            self.assertIn("F102", answer)

    async def test_the_model_call_limit_is_shared_too(self):
        async with self.harness() as (make, _):
            assistant, events, _ = make([PLAN, DRAFT], plan_limits=Limits(1, 32, 120))
            await assistant.turn(TRIP)
            self.assertEqual(self.of(events, "limit_reached")[0]["limit"], "model_calls")

    async def test_a_simple_search_still_uses_react(self):
        async with self.harness() as (make, _):
            assistant, events, _ = make([AIMessage("Which date?")])
            await assistant.turn(SIMPLE)
            self.assertEqual(self.of(events, "mode_selected")[0]["mode"], "react")
            self.assertEqual(self.of(events, "plan_created"), [])


if __name__ == "__main__":
    unittest.main()
