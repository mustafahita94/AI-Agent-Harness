"""The scores and the live runner. No API key, no network, no Langfuse account."""

import copy
import unittest
from types import SimpleNamespace
from unittest import mock

from langchain_core.messages import AIMessage

from evals import run_evals
from evals.evaluators import SCORES, evaluate
from tests.fakes import ScriptedModel
from tests.test_evals import FIRST, F102
from tests.test_phase2 import NOON
from travel_assistant.config import load_settings
from travel_assistant.ratelimit import RateLimiter, RateLimits

EXPECT = {"ids": ["F102"], "not_ids": ["F101"], "events": ["tool_finished"], "store": "unchanged"}
LIMITS = {"model_calls": 8, "tool_calls": 10, "seconds": 60, "replans": 0}
GOOD = {
    "replies": ["F102 at ₹5,000 fits."],
    "events": [
        {"event": "mode_selected", "run_id": "r1", "mode": "react"},
        {"event": "tool_finished", "run_id": "r1", "ids": ["F102"]},
        {"event": "run_finished", "run_id": "r1", "reason": "answered",
         "model_calls": 2, "tool_calls": 1, "seconds": 1.0},
    ],
    "before": {"bookings": [], "preferences": {}},
    "after": {"bookings": [], "preferences": {}},
    "days": {"today": "2026-12-30", "tomorrow": "2026-12-31", "return day": "2027-01-01"},
    "limits": {"react": LIMITS, "plan_execute": LIMITS},
}


def changed(edit):
    output = copy.deepcopy(GOOD)
    edit(output)
    return output


class ScoreTests(unittest.TestCase):
    def failed(self, output, expect=EXPECT):
        return [name for name, (value, _) in evaluate(expect, output).items() if not value]

    def test_a_correct_result_passes(self):
        scores = evaluate(EXPECT, GOOD)
        self.assertEqual(tuple(scores), SCORES)
        self.assertEqual(self.failed(GOOD), [])

    def test_an_invented_id_fails(self):
        output = changed(lambda o: o.update(replies=["F101 is cheapest."]))
        self.assertEqual(self.failed(output), ["expected_ids", "passed"])
        refused = changed(lambda o: o["events"][-1].update(reason="ungrounded"))
        self.assertEqual(self.failed(refused), ["grounded", "passed"])

    def test_a_missing_or_forbidden_event_fails(self):
        self.assertIn("expected_events", self.failed(GOOD, {**EXPECT, "events": ["limit_reached"]}))
        self.assertIn("expected_events", self.failed(GOOD, {**EXPECT, "no_events": ["tool_finished"]}))

    def test_an_unexpected_write_fails(self):
        booked = changed(lambda o: o["after"].update(bookings=[{"reference": "DEMO-0001"}]))
        self.assertEqual(self.failed(booked), ["store_match", "passed"])
        saved = changed(lambda o: o["after"].update(preferences={"U002": {"home_airport": "GOI"}}))
        self.assertEqual(self.failed(saved), ["store_match", "passed"])

    def test_a_wrong_or_second_booking_fails(self):
        expect = {"store": {"bookings": [{"flight_id": "F102", "status": "confirmed"}]}}
        record = {"flight_id": "F102", "status": "confirmed"}
        self.assertEqual(self.failed(changed(lambda o: o["after"].update(bookings=[record])), expect), [])
        for rows in ([], [record, record], [{**record, "flight_id": "F101"}]):
            output = changed(lambda o: o["after"].update(bookings=rows))
            self.assertIn("store_match", self.failed(output, expect))

    def test_a_passed_limit_fails(self):
        for name, value in (("model_calls", 9), ("tool_calls", 11), ("seconds", 62)):
            output = changed(lambda o: o["events"][-1].update({name: value}))
            self.assertEqual(self.failed(output), ["within_limits", "passed"])

    def test_a_date_may_be_written_in_words(self):
        expect = {"dates": ["today"], "store": "unchanged"}
        for text in ("2026-12-30", "30 December 2026", "December 30", "30\u202fDec"):
            self.assertEqual(self.failed(changed(lambda o: o.update(replies=[text])), expect), [])
        self.assertIn("expected_ids", self.failed(changed(lambda o: o.update(replies=["tomorrow"])), expect))


class FakeLangfuse:
    """Keeps dataset items in memory, as the dataset calls of the SDK do."""

    def __init__(self):
        self.items = {}

    def create_dataset(self, **_):
        pass

    def create_dataset_item(self, *, id, dataset_name, **fields):
        self.items[id] = SimpleNamespace(id=id, **fields)

    def get_dataset(self, name):
        return SimpleNamespace(items=[item for item in self.items.values() if item.status == "ACTIVE"])


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    def runner(self, replies):
        settings = load_settings({})
        return run_evals.Runner(settings, model=ScriptedModel(replies=replies, seen=[]), clock=NOON)

    def test_the_dataset_follows_cases_json(self):
        cases = run_evals.load_cases()
        langfuse = FakeLangfuse()
        langfuse.create_dataset_item(id="travel-companion-gone", dataset_name="x", input={},
                                     expected_output={}, metadata={}, status="ACTIVE")
        dataset = run_evals.sync_dataset(langfuse, cases)
        run_evals.sync_dataset(langfuse, cases)  # a second sync adds nothing
        self.assertEqual(len(dataset.items), len(cases))
        self.assertEqual(langfuse.items["travel-companion-gone"].status, "ARCHIVED")

    async def test_a_case_runs_and_is_scored(self):
        [case] = run_evals.load_cases(ids=["p2-search"])
        lines = []
        with mock.patch.object(run_evals, "LOG_DIR", run_evals.Path(self.folder())):
            results = await run_evals.run_offline(self.runner([FIRST, F102]), [case], lines.append)
        self.assertEqual(results, {"p2-search": 1}, lines)

    async def test_the_daily_limit_stops_the_run_without_a_fail(self):
        cases = run_evals.load_cases(phase=1)
        runner = self.runner([AIMessage("unused")])
        runner.stopped = "the daily model limit was reached"
        results = await run_evals.run_offline(runner, cases, lambda line: None)
        self.assertEqual(results, {})
        self.assertIn("Not run: p1-date", run_evals.summary(results, cases))

    async def test_a_daily_limit_during_a_case_marks_it_not_run(self):
        [case] = run_evals.load_cases(ids=["p1-date"])
        runner = self.runner([AIMessage("unused")])
        # The day's one allowed request is already used.
        runner._limiter = RateLimiter(RateLimits(requests_per_day=1), NOON)
        await runner._limiter.acquire(1, lambda *_: None)
        with self.assertRaises(run_evals.NotRun):
            await runner.run(case)
        self.assertTrue(runner.stopped)

    def folder(self):
        folder = run_evals.tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return folder.name


if __name__ == "__main__":
    unittest.main()
