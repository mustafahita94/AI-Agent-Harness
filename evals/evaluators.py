"""Scores one case result, in code. No model judges anything.

`expect` is the case's "expect" block. `output` is what the runner collected:
replies, events, the store before and after, the three live dates and the limits.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from typing import Any

SCORES = ("expected_ids", "expected_events", "grounded", "store_match", "within_limits", "passed")
DAY_NAMES = {"today": "today", "tomorrow": "tomorrow", "return": "return day"}
# A run is timed to 0.1 s and may finish just as its time runs out.
SECONDS_SLACK = 1.0

Problems = list[str]


def day_spellings(iso: str) -> list[str]:
    """The ways a reply may write one date."""
    day = date.fromisoformat(iso)
    month, short = day.strftime("%B"), day.strftime("%b")
    spellings = [iso]
    for name in (month, short):
        spellings += [f"{day.day} {name}", f"{name} {day.day}"]
    return spellings


def expected_ids(expect: Mapping[str, Any], output: Mapping[str, Any]) -> Problems:
    """Required IDs and dates are in the replies and forbidden IDs are not."""
    said = "\n".join(output["replies"])
    harness = json.dumps(output["events"], default=str)
    problems = []
    for record_id in expect.get("ids", []):
        if record_id not in said:
            problems.append(f"{record_id} is in no reply")
        # It must also come from the harness, not only from the model's words.
        elif record_id not in harness:
            problems.append(f"{record_id} is in no event")
    problems += [f"{record_id} must not be in a reply" for record_id in expect.get("not_ids", []) if record_id in said]
    for name in expect.get("dates", []):
        iso = output["days"][DAY_NAMES[name]]
        # Models write narrow and non-breaking spaces between day and month.
        plain = " ".join(said.split())
        if not any(spelling in plain for spelling in day_spellings(iso)):
            problems.append(f"{name} ({iso}) is in no reply")
    return problems


def expected_events(expect: Mapping[str, Any], output: Mapping[str, Any]) -> Problems:
    names = {record["event"] for record in output["events"]}
    problems = [f"missing event {name}" for name in expect.get("events", []) if name not in names]
    return problems + [f"event {name} must not happen" for name in expect.get("no_events", []) if name in names]


def grounded(expect: Mapping[str, Any], output: Mapping[str, Any]) -> Problems:
    """The harness's own check covers flight IDs. Fares and totals are not judged here."""
    refused = any(
        record["event"] == "run_finished" and record.get("reason") == "ungrounded" for record in output["events"]
    )
    return ["a reply failed the grounding check twice"] if refused else []


def store_match(expect: Mapping[str, Any], output: Mapping[str, Any]) -> Problems:
    store = expect["store"]
    if store == "unchanged":
        store = {}
    before, after = output["before"], output["after"]
    problems = []
    wanted_preferences = store.get("preferences", before["preferences"])
    if after["preferences"] != wanted_preferences:
        problems.append(f"preferences are {after['preferences']}, not {wanted_preferences}")
    if "bookings" not in store:
        if after["bookings"] != before["bookings"]:
            problems.append(f"bookings changed: {len(before['bookings'])} before, {len(after['bookings'])} after")
    elif len(after["bookings"]) != len(store["bookings"]):
        problems.append(f"{len(after['bookings'])} bookings, not {len(store['bookings'])}")
    else:
        for record, wanted in zip(after["bookings"], store["bookings"]):
            problems += [
                f"booking {key} is {record.get(key)}, not {value}"
                for key, value in wanted.items()
                if record.get(key) != value
            ]
    return problems


def within_limits(expect: Mapping[str, Any], output: Mapping[str, Any]) -> Problems:
    """Each run's counters stay inside the limits of its mode. Stopping at a limit is fine."""
    modes = {r["run_id"]: r["mode"] for r in output["events"] if r["event"] == "mode_selected"}
    problems = []
    for record in output["events"]:
        if record["event"] != "run_finished":
            continue
        # /approve and /deny pick no mode and run under the ReAct limits.
        limits = output["limits"][modes.get(record["run_id"], "react")]
        for name in ("model_calls", "tool_calls", "seconds"):
            allowed = limits[name] + (SECONDS_SLACK if name == "seconds" else 0)
            if record[name] > allowed:
                problems.append(f"{name} was {record[name]}, the limit is {limits[name]}")
    return problems


def evaluate(expect: Mapping[str, Any], output: Mapping[str, Any]) -> dict[str, tuple[int, str]]:
    """Every score as (0 or 1, why)."""
    checks = (expected_ids, expected_events, grounded, store_match, within_limits)
    scores = {}
    failed = []
    for check in checks:
        problems = check(expect, output)
        scores[check.__name__] = (0 if problems else 1, "; ".join(problems))
        if problems:
            failed.append(check.__name__)
    note = f"failed: {', '.join(failed)}" if failed else ""
    if expect.get("declined"):
        note = f"{note}. Read the reply: declining is not scored".lstrip(". ")
    scores["passed"] = (0 if failed else 1, note)
    return scores
