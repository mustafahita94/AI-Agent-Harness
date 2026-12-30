"""Phase 6 checks: trip verification and bounded replanning. No API key."""

import unittest
from datetime import timedelta

from tests import test_phase5
from tests.fakes import calls
from tests.test_phase2 import TODAY
from tests.test_phase5 import PLAN, TRIP
from travel_assistant import verify
from travel_assistant.config import load_settings
from travel_assistant.state import TripCandidate, TripPlan

END = TODAY + timedelta(days=2)


def plan(**changes):
    fields = {"origin": "BLR", "destination": "GOI", "start_date": TODAY, "end_date": END, "budget_inr": 25000}
    return TripPlan(**{**fields, **changes})


def flight(origin, destination, day, fare):
    return {
        "origin": origin,
        "destination": destination,
        "departure_at": f"{day}T14:00:00+05:30",
        "fare_inr_per_passenger": fare,
    }


def stay(stay_id, total, check_out=END):
    return {"id": stay_id, "check_in": str(TODAY), "check_out": str(check_out), "max_guests": 2, "total_inr": total}


def sources(**changes):
    found = {
        "flights": {"F102": flight("BLR", "GOI", TODAY, 5000), "F201": flight("GOI", "BLR", END, 5000)},
        "stays": {"H101": stay("H101", 12000), "H102": stay("H102", 7000)},
        "estimates": {"food": 3000, "local_transport": 1500, "activities": 1500},
    }
    return {**found, **changes}


def pick(stay_id="H101", activity_ids=()):
    return TripCandidate(outbound_id="F102", return_id="F201", stay_id=stay_id, activity_ids=list(activity_ids))


def draft(stay_id):
    choice = {"outbound_id": "F102", "return_id": "F201", "stay_id": stay_id, "activity_ids": ["A101"]}
    return calls(("submit_draft", choice))


class VerifierTests(unittest.TestCase):
    def test_premium_fails_by_3000(self):
        result = verify.trip(pick(), plan(), sources())
        self.assertFalse(result.ok)
        self.assertEqual(result.total_inr, 28000)
        self.assertIn("by ₹3,000", result.violations[0])

    def test_alternative_passes_and_items_add_up(self):
        result = verify.trip(pick("H102"), plan(), sources())
        self.assertTrue(result.ok, result.violations)
        self.assertEqual(result.total_inr, 23000)
        self.assertEqual(sum(item.amount_inr for item in result.items), 23000)

    def test_a101_is_not_counted_twice(self):
        self.assertEqual(verify.trip(pick("H102", ["A101"]), plan(), sources()).total_inr, 23000)

    def test_travelers_multiply_everything_but_the_stay(self):
        result = verify.trip(pick("H102"), plan(travelers=2, budget_inr=None), sources())
        self.assertEqual(result.total_inr, 2 * (5000 + 5000 + 6000) + 7000)

    def test_a_missing_category_fails_without_a_total(self):
        for changes in (
            {"estimates": {"food": 3000, "activities": 1500}},
            {"stays": {}},
            {"flights": {"F102": flight("BLR", "GOI", TODAY, 5000)}},
        ):
            result = verify.trip(pick(), plan(), sources(**changes))
            self.assertFalse(result.ok)
            self.assertIsNone(result.total_inr)
            self.assertIn("missing", result.violations[0])

    def test_wrong_nights_dates_and_guests_fail(self):
        short = sources(stays={"H101": stay("H101", 12000, TODAY + timedelta(days=1))})
        self.assertIn("1 night(s), not 2", verify.trip(pick(), plan(), short).violations[0])
        early = sources()
        early["flights"]["F201"] = flight("GOI", "BLR", TODAY, 5000)
        self.assertIn("leaves on", verify.trip(pick(), plan(budget_inr=None), early).violations[0])
        crowd = verify.trip(pick(), plan(travelers=3, budget_inr=None), sources())
        self.assertIn("takes 2 guests", crowd.violations[0])


class ReplanTests(unittest.IsolatedAsyncioTestCase):
    harness = test_phase5.PlannerTests.harness
    of = test_phase5.PlannerTests.of

    def trip_checks(self, events):
        return [r for r in self.of(events, "verification_finished") if r["kind"] == "trip"]

    async def test_a_seeded_run_fails_at_28000_then_passes(self):
        async with self.harness() as (make, _):
            assistant, events, model = make([PLAN, draft("H102")], seed_candidate="premium")
            answer = await assistant.turn(TRIP)
            checks = self.trip_checks(events)
            self.assertEqual([(c["result"], c["total"]) for c in checks], [("fail", 28000), ("pass", 23000)])
            self.assertEqual(len(self.of(events, "replan_started")), 1)
            # The model is asked for the plan and the replan only, and sees the violation.
            self.assertEqual(len(model.seen), 2)
            self.assertIn("over the budget of ₹25,000 by ₹3,000", model.seen[1][0].content)
            self.assertTrue(answer.startswith("Verified trip"))
            self.assertIn("Total ₹23,000 of ₹25,000, ₹2,000 left.", answer)
            self.assertIn("Seeded run", answer)

    async def test_a_third_replan_never_starts(self):
        async with self.harness() as (make, _):
            small = calls(("submit_plan", {"destination": "Goa", "budget_inr": 20000}))
            assistant, events, model = make([small, draft("H101")])
            answer = await assistant.turn(TRIP)
            self.assertEqual([r["replan"] for r in self.of(events, "replan_started")], [1, 2])
            self.assertEqual([c["result"] for c in self.trip_checks(events)], ["fail"] * 3)
            self.assertEqual(len(model.seen), 4)
            self.assertEqual(self.of(events, "limit_reached"), [])
            # The same reads three times over are the harness's own, so none is refused.
            denied = [r for r in self.of(events, "policy_decision") if r["decision"] == "deny"]
            self.assertEqual(denied, [])
            self.assertTrue(answer.startswith("No valid trip found"))
            self.assertIn("after 2 replan(s)", answer)

    async def test_a_replan_without_a_usable_pick_takes_the_cheapest_stay(self):
        async with self.harness() as (make, _):
            comfortable = calls(
                ("submit_plan", {"destination": "Goa", "budget_inr": 25000, "comfort_level": "comfortable"})
            )
            assistant, _, _ = make([comfortable, draft("H101"), calls(("submit_draft", {}))])
            answer = await assistant.turn(TRIP)
            self.assertEqual(assistant.state.trip.candidate.stay_id, "H102")
            self.assertTrue(answer.startswith("Verified trip"))

    async def test_a_limit_during_a_replan_shows_no_stale_check(self):
        async with self.harness() as (make, _):
            limits = load_settings({"TRAVEL_PLAN_MAX_TOOL_CALLS": "10"}).plan_limits
            assistant, events, _ = make([PLAN, draft("H101"), draft("H102")], plan_limits=limits)
            answer = await assistant.turn(TRIP)
            self.assertEqual(self.of(events, "limit_reached")[0]["limit"], "tool_calls")
            self.assertIn("Draft, not verified", answer)
            self.assertNotIn("Total ₹", answer)


if __name__ == "__main__":
    unittest.main()
