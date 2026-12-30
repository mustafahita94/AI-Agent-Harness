"""Phase 7 checks: approval and one verified booking. Real servers, a scripted model, no API key."""

import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from langchain_core.messages import AIMessage

from tests.fakes import ScriptedModel, calls
from tests.test_phase2 import AIRPORTS, NOON
from travel_assistant import booking
from travel_assistant.cli import Assistant
from travel_assistant.clock import Clock
from travel_assistant.config import load_settings, load_travelers, prepare_dataset
from travel_assistant.events import EventLog, Redactor
from travel_assistant.mcp_client import connect
from travel_assistant.registry import ToolRegistry, load_allowlist

ASK = calls(("book_flight", {"flight_id": "F102"}))
BOOK = "Book the cheaper flight."


class MovingClock:
    """NOON, plus however far a test moves it."""

    def __init__(self):
        self.ahead = timedelta()
        self.clock = Clock(lambda: NOON.now() + self.ahead)


class BookingTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def harness(self, replies=(ASK,), user="U001", writer=None):
        python = load_settings({}).server_python
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "dataset"
            prepare_dataset(target=data)
            async with connect(python, data) as tools:
                events = EventLog(NOON, Redactor(), lambda line: None)
                moving = MovingClock()
                model = ScriptedModel(replies=list(replies), seen=[])
                assistant = Assistant(
                    model,
                    ToolRegistry(tools, load_allowlist()),
                    moving.clock,
                    events,
                    user,
                    AIRPORTS,
                    travelers=lambda: load_travelers(data),
                    open_writer=writer or (lambda: booking.write_server(python, data)),
                )
                stored = lambda: json.loads((data / "bookings.json").read_text())
                yield assistant, events.records, model, stored, data, moving

    def of(self, records, name):
        return [r for r in records if r["event"] == name]

    async def test_proposal_then_one_verified_booking(self):
        async with self.harness() as (assistant, events, model, stored, _, _moving):
            proposal = await assistant.turn(BOOK)
            for part in ("F102", "P001", "₹5,000", "Expires at 12:05:00", "/approve"):
                self.assertIn(part, proposal)
            self.assertEqual(stored(), [])
            # The proposal ends the turn: the model is not asked again.
            self.assertEqual(len(model.seen), 1)
            answer = await assistant.turn("/approve")
            self.assertIn("DEMO-0001", answer)
            self.assertEqual(len(model.seen), 1)
            [record] = stored()
            self.assertEqual(
                (record["user_id"], record["flight_id"], record["passenger_ids"], record["total_inr"], record["status"]),
                ("U001", "F102", ["P001"], 5000, "confirmed"),
            )
            checks = [r for r in self.of(events, "verification_finished") if r["kind"] == "booking"]
            self.assertEqual([r["result"] for r in checks], ["pass"])
            self.assertEqual(assistant.state.last_booking_ref, "DEMO-0001")
            again = await assistant.turn("/approve")
            self.assertIn("Nothing new was booked: that approval was already used", again)
            self.assertEqual(len(stored()), 1)

    async def test_yes_and_deny_write_nothing(self):
        async with self.harness() as (assistant, events, model, stored, _, _moving):
            await assistant.turn(BOOK)
            for reply in ("yes", "Yes, please!", "go ahead"):
                self.assertIn("approves nothing", await assistant.turn(reply))
            self.assertEqual(len(model.seen), 1)
            await assistant.turn("/deny")
            self.assertEqual(self.of(events, "approval_resolved")[-1]["outcome"], "denied")
            self.assertIn("already denied", await assistant.turn("/approve"))
            self.assertEqual(stored(), [])
            self.assertEqual(self.of(events, "tool_started")[-1]["tool"], "get_flight_details")

    async def test_expired_and_foreign_approvals_write_nothing(self):
        async with self.harness() as (assistant, events, _, stored, _data, moving):
            await assistant.turn(BOOK)
            moving.ahead = timedelta(seconds=300)
            self.assertIn("expired", await assistant.turn("/approve"))
            for field, other in (("user_id", "U002"), ("session_id", "other")):
                await assistant.turn(BOOK)
                setattr(assistant.state.approval, field, other)
                self.assertIn("another user or session", await assistant.turn("/approve"))
            self.assertEqual(stored(), [])
            self.assertIn("no booking waiting", await self._fresh())

    async def _fresh(self):
        async with self.harness() as (assistant, _, _, stored, _data, _moving):
            answer = await assistant.turn("/approve")
            self.assertEqual(stored(), [])
            return answer

    async def test_a_changed_fare_needs_a_new_approval(self):
        async with self.harness() as (assistant, _, _, stored, data, _moving):
            await assistant.turn(BOOK)
            path = data / "flights.json"
            flights = json.loads(path.read_text())
            next(f for f in flights if f["id"] == "F102")["fare_inr_per_passenger"] = 6200
            path.write_text(json.dumps(flights))
            answer = await assistant.turn("/approve")
            self.assertIn("fare changed", answer)
            self.assertIn("₹6,200", answer)
            self.assertEqual(stored(), [])
            await assistant.turn("/approve")
            self.assertEqual(stored()[0]["total_inr"], 6200)

    async def test_the_harness_picks_the_users_own_passenger(self):
        async with self.harness(user="U002") as (assistant, _, _, stored, _data, _moving):
            self.assertIn("P003", await assistant.turn(BOOK))
            assistant.state.approval.passenger_ids = ["P001"]
            self.assertIn("does not belong", await assistant.turn("/approve"))
            self.assertEqual(stored(), [])

    async def test_the_model_cannot_choose_passengers_or_fare(self):
        cheat = calls(("book_flight", {"flight_id": "F102", "fare_inr_per_passenger": 1}))
        async with self.harness([cheat, AIMessage("I could not.")]) as (assistant, events, _, stored, _d, _m):
            await assistant.turn(BOOK)
            self.assertEqual(self.of(events, "approval_requested"), [])
            self.assertEqual(stored(), [])

    async def test_a_provider_failure_is_never_success(self):
        async with self.harness() as (assistant, events, _, stored, data, _moving):
            path = data / "scenario-controls.json"
            controls = json.loads(path.read_text())
            controls["active_profiles"] = ["booking-failure"]
            path.write_text(json.dumps(controls))
            await assistant.turn(BOOK)
            answer = await assistant.turn("/approve")
            self.assertIn("MOCK_PROVIDER_FAILURE", answer)
            self.assertNotIn("Booked", answer)
            self.assertEqual(self.of(events, "verification_finished")[-1]["result"], "fail")
            self.assertEqual(stored(), [])

    async def test_the_normal_server_refuses_to_book(self):
        args = {
            "request_id": "r",
            "user_id": "U001",
            "flight_id": "F102",
            "passenger_ids": ["P001"],
            "fare_inr_per_passenger": 5000,
        }
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "dataset"
            prepare_dataset(target=data)
            async with connect(load_settings({}).server_python, data) as tools:
                raw = await next(t for t in tools if t.name == "book_flight").ainvoke(args)
            self.assertIn("MUTATION_DISABLED", str(raw))
            self.assertEqual(json.loads((data / "bookings.json").read_text()), [])


if __name__ == "__main__":
    unittest.main()
