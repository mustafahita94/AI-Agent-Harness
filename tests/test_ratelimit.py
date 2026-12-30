"""Rate limit pacing, with a clock that moves only when the limiter sleeps."""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from langchain_core.messages import AIMessage

from tests.fakes import ScriptedModel
from tests.test_phase1 import READ_TOOLS, tool
from travel_assistant.budget import LimitReached, Limits
from travel_assistant.cli import Assistant
from travel_assistant.clock import IST, Clock
from travel_assistant.config import load_settings
from travel_assistant.events import EventLog, Redactor
from travel_assistant.ratelimit import RateLimiter, RateLimits
from travel_assistant.registry import ToolRegistry, load_allowlist


class Fake:
    def __init__(self):
        self.now = datetime(2026, 12, 30, 12, 0, tzinfo=IST)
        self.clock = Clock(lambda: self.now)
        self.waits = []

    async def sleep(self, seconds):
        self.now += timedelta(seconds=seconds)

    def limiter(self, path=None, **limits):
        return RateLimiter(RateLimits(**limits), self.clock, path, self.sleep)

    def on_wait(self, seconds, reason):
        self.waits.append((seconds, reason))


class RateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_tokens_and_for_requests(self):
        for limits, reason in [({"tokens_per_minute": 5000}, "tokens"), ({"requests_per_minute": 2}, "requests")]:
            fake = Fake()
            limiter = fake.limiter(**limits)
            for _ in range(3):
                await limiter.acquire(2000, fake.on_wait)
            self.assertEqual(fake.waits, [(61, reason)])

    async def test_the_reported_count_replaces_the_estimate(self):
        fake = Fake()
        limiter = fake.limiter()
        limiter.settle(await limiter.acquire(7000, fake.on_wait), 1000)
        await limiter.acquire(6000, fake.on_wait)
        self.assertEqual(fake.waits, [])

    async def test_an_oversized_request_still_goes_out(self):
        fake = Fake()
        await fake.limiter().acquire(9000, fake.on_wait)
        self.assertEqual(fake.waits, [])

    async def test_daily_limits_stop_and_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.json"
            fake = Fake()
            await fake.limiter(path, requests_per_day=1).acquire(10, fake.on_wait)
            with self.assertRaises(LimitReached) as stopped:
                await fake.limiter(path, requests_per_day=1).acquire(10, fake.on_wait)
            self.assertEqual(stopped.exception.limit, "requests_per_day")
            self.assertIn("31 December, 12:00", stopped.exception.note)
            with self.assertRaises(LimitReached):
                await fake.limiter(path, tokens_per_day=15).acquire(10, fake.on_wait)
            fake.now += timedelta(days=1)
            await fake.limiter(path, requests_per_day=1).acquire(10, fake.on_wait)

    async def test_waiting_does_not_use_up_the_run_time(self):
        fake = Fake()
        events = EventLog(fake.clock, Redactor(), lambda line: None)
        registry = ToolRegistry(map(tool, READ_TOOLS), load_allowlist())
        model = ScriptedModel(replies=[AIMessage("Hi")])
        assistant = Assistant(
            model, registry, fake.clock, events, "U001", {}, Limits(seconds=30),
            limiter=fake.limiter(requests_per_minute=1),
        )
        self.assertEqual(await assistant.turn("one"), "Hi")
        self.assertEqual(await assistant.turn("two"), "Hi")
        self.assertEqual([r["seconds"] for r in events.records if r["event"] == "rate_limit_wait"], [61])
        self.assertEqual(events.records[-1]["reason"], "answered")

    def test_defaults_and_settings(self):
        self.assertEqual(load_settings({}).rate_limits, RateLimits(10, 8000, 100, 200_000))
        self.assertEqual(load_settings({"TRAVEL_MODEL_TOKENS_PER_MINUTE": "30000"}).rate_limits.tokens_per_minute, 30000)


if __name__ == "__main__":
    unittest.main()
