"""Phase 1 checks. No API key, no network, no cost."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from openai import RateLimitError

from tests.fakes import ScriptedModel

from travel_assistant import context
from travel_assistant.cli import Assistant, chat
from travel_assistant.clock import Clock
from travel_assistant.config import (
    SEED_DATASET, ConfigError, check_user, load_settings, load_travelers, prepare_dataset, server_env,
)
from travel_assistant.events import EventLog, Redactor
from travel_assistant.model import Tracing, create_model
from travel_assistant.registry import ToolRegistry, load_allowlist

# 20:00 UTC on the 28th is already 01:30 on the 29th in India.
FIXED = Clock(lambda: datetime(2026, 12, 28, 20, 0, tzinfo=timezone.utc))
READ_TOOLS = {
    "search_flights", "get_flight_details", "get_booking",
    "search_hotels", "search_activities", "get_destination_estimates",
}
FAKE_KEY = "gsk_" + "a1B2" * 8


def tool(name):
    return StructuredTool.from_function(func=lambda: "", name=name, description=name)


class ClockTests(unittest.TestCase):
    def test_uses_india_time_and_date(self):
        self.assertEqual(FIXED.now().isoformat(), "2026-12-29T01:30:00+05:30")
        self.assertEqual(
            FIXED.days(),
            {"today": "2026-12-29", "tomorrow": "2026-12-30", "return day": "2026-12-31"},
        )

    def test_rejects_a_time_without_zone(self):
        with self.assertRaises(ValueError):
            Clock(lambda: datetime(2026, 1, 1)).now()

    def test_no_other_module_reads_the_time(self):
        package = Path(context.__file__).parent
        for path in package.glob("*.py"):
            if path.name != "clock.py":
                source = path.read_text(encoding="utf-8")
                for call in ("datetime.now", "date.today", "time.time("):
                    self.assertNotIn(call, source, path.name)


class RegistryTests(unittest.TestCase):
    def test_allows_the_read_tools_and_asks_for_booking(self):
        registry = ToolRegistry(map(tool, [*READ_TOOLS, "book_flight"]), load_allowlist())
        # Phase 7 adds book_flight, under "ask".
        self.assertEqual(set(registry.names("react")), {*READ_TOOLS, "book_flight"})
        self.assertIn("book_flight", registry.found())

    def test_a_new_server_tool_stays_hidden(self):
        registry = ToolRegistry([tool("search_flights"), tool("refund_all")], load_allowlist())
        self.assertEqual(registry.names("react"), ["search_flights"])

    def test_an_unknown_mode_gets_nothing(self):
        registry = ToolRegistry([tool("search_flights")], load_allowlist())
        self.assertEqual(registry.names("other"), [])

    def test_duplicate_names_are_refused(self):
        with self.assertRaises(ValueError):
            ToolRegistry([tool("search_flights"), tool("search_flights")], load_allowlist())


class ConfigTests(unittest.TestCase):
    def test_server_env_has_no_booking_switch_and_no_keys(self):
        shell = {
            "PATH": "/bin", "TRAVEL_ALLOW_BOOKING_MUTATIONS": "1",
            "OPENAI_API_KEY": FAKE_KEY, "LANGSMITH_API_KEY": "x", "TRAVEL_DATASET_DIR": "/other",
        }
        self.assertEqual(
            server_env(Path("/data"), shell), {"PATH": "/bin", "TRAVEL_DATASET_DIR": "/data"}
        )

    def test_missing_key_gives_a_clear_error(self):
        with self.assertRaisesRegex(ConfigError, "Groq key"):
            create_model(load_settings({}))

    def test_tracing_needs_a_key(self):
        self.assertFalse(load_settings({"LANGSMITH_TRACING": "true"}).tracing)
        self.assertTrue(load_settings({"LANGSMITH_API_KEY": "x"}).tracing)

    def test_settings_do_not_print_keys(self):
        self.assertNotIn(FAKE_KEY, repr(load_settings({"OPENAI_API_KEY": FAKE_KEY})))

    def test_dataset_is_copied_once_and_reset_on_request(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "runtime" / "dataset"
            self.assertTrue(prepare_dataset(target=target))
            (target / "bookings.json").write_text('["changed"]')
            self.assertFalse(prepare_dataset(target=target))
            self.assertIn("changed", (target / "bookings.json").read_text())
            self.assertTrue(prepare_dataset(reset=True, target=target))
            self.assertEqual(json.loads((target / "bookings.json").read_text()), [])

    def test_unknown_user_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "U001, U002"):
            check_user("U999", load_travelers(SEED_DATASET))


class RedactionTests(unittest.TestCase):
    def test_removes_keys_and_names_at_any_depth(self):
        redactor = Redactor(["my-odd-secret"], ["Asha Rao"])
        cleaned = json.dumps(
            redactor.data({"a": [f"key {FAKE_KEY}", {"b": "my-odd-secret for asha rao"}], "n": 1})
        )
        for private in (FAKE_KEY, "my-odd-secret", "asha rao"):
            self.assertNotIn(private, cleaned)
        self.assertIn("[name]", cleaned)

    def test_events_are_redacted_and_names_are_fixed(self):
        lines = []
        events = EventLog(FIXED, Redactor([FAKE_KEY]), lines.append)
        events.emit("run_started", "run", note=FAKE_KEY)
        self.assertNotIn(FAKE_KEY, lines[0] + str(events.records))
        with self.assertRaises(ValueError):
            events.emit("made_up_event", "run")

    def test_the_trace_client_uses_the_redactor(self):
        settings = load_settings({"LANGSMITH_API_KEY": "x"})
        with patch("travel_assistant.model.Client") as client, patch(
            "travel_assistant.model.LangChainTracer"
        ):
            redactor = Redactor([FAKE_KEY])
            Tracing(settings, redactor)
        self.assertEqual(client.call_args.kwargs["anonymizer"]({"k": FAKE_KEY}), {"k": "[key]"})


class ContextTests(unittest.TestCase):
    def test_prompt_has_the_clock_and_no_booking_tool(self):
        system, human = context.build(FIXED, sorted(READ_TOOLS), "hello")
        self.assertIn("29 December 2026, 01:30", system.content)
        self.assertNotIn("book_flight", system.content)
        self.assertEqual(human.content, "hello")


class TurnTests(unittest.IsolatedAsyncioTestCase):
    def assistant(self, model):
        events = EventLog(FIXED, Redactor(), lambda line: None)
        registry = ToolRegistry(map(tool, READ_TOOLS), load_allowlist())
        return Assistant(model, registry, FIXED, events, "U001", {}), events

    async def test_event_order(self):
        assistant, events = self.assistant(ScriptedModel(replies=[AIMessage("Hi")]))
        self.assertEqual(await assistant.turn("hello"), "Hi")
        self.assertEqual(
            [r["event"] for r in events.records],
            ["run_started", "clock_read", "mode_selected", "model_called", "verification_finished", "run_finished"],
        )
        self.assertEqual(len({r["run_id"] for r in events.records}), 1)

    async def test_rate_limit_is_explained_and_the_run_finishes(self):
        response = httpx.Response(429, request=httpx.Request("POST", "https://example.test"))

        class Limited(ScriptedModel):
            async def _agenerate(self, *args, **kwargs):
                raise RateLimitError(f"secret {FAKE_KEY}", response=response, body=None)

        assistant, events = self.assistant(Limited(replies=[]))
        answer = await assistant.turn("hello")
        self.assertIn("rate limit", answer)
        self.assertNotIn(FAKE_KEY, answer)
        self.assertEqual(events.records[-1]["reason"], "model_error")


class RealServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_discovers_and_allows_seven_tools(self):
        lines, inputs = [], iter(["hello", "/quit"])
        shell = {"TRAVEL_ALLOW_BOOKING_MUTATIONS": "1"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, shell):
            target = Path(folder) / "dataset"
            events = await chat(
                load_settings({"LANGSMITH_TRACING": "false"}),
                "U001",
                dataset=target,
                model=ScriptedModel(replies=[AIMessage("Hello there")]),
                clock=FIXED,
                read=lambda prompt: next(inputs),
                write=lines.append,
            )
            self.assertEqual(json.loads((target / "bookings.json").read_text()), [])
        found = events.records[0]
        self.assertEqual((found["event"], found["found"], found["allowed"]), ("tools_discovered", 7, 7))
        self.assertEqual(found["not_allowed"], [])
        self.assertTrue(any("Hello there" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
