"""Runs evals/cases.json through the real agent and scores each case.

    python -m evals.run_evals              record one experiment in Langfuse
    python -m evals.run_evals --offline    print the scores, send nothing to Langfuse
    python -m evals.run_evals --sync-only  update the Langfuse dataset, no model calls

Both kinds of run call the model and use its quota. Each case works on its own
temporary copy of the data, so runtime/dataset is never touched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from travel_assistant import booking, router
from travel_assistant.cli import Assistant
from travel_assistant.clock import Clock
from travel_assistant.config import (
    ROOT,
    RUNTIME_DATASET,
    ConfigError,
    Settings,
    load_settings,
    load_travelers,
    prepare_dataset,
)
from travel_assistant.events import EventLog, Redactor
from travel_assistant.mcp_client import connect
from travel_assistant.memory import PreferenceStore
from travel_assistant.model import Tracing, create_model
from travel_assistant.policy import airport_aliases
from travel_assistant.ratelimit import RateLimiter
from travel_assistant.registry import ToolRegistry, load_allowlist

from .evaluators import SCORES, evaluate

CASES_PATH = ROOT / "evals" / "cases.json"
LOG_DIR = ROOT / "runtime" / "eval"
# Shared with the chat, so both count against the same daily limits.
USAGE_PATH = RUNTIME_DATASET.parent / "model_usage.json"
DATASET = "travel-companion"
USER = "U001"
# F102 leaves at this India time. Later in the day, cases that book or compare
# today's flights cannot pass.
CUTOFF_HOUR = 14
DAY_LIMITS = ("requests_per_day", "tokens_per_day")


class NotRun(Exception):
    """The case could not be judged: the provider or its daily limit got in the way."""


def load_cases(phase: int | None = None, ids: list[str] | None = None) -> list[dict[str, Any]]:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    unknown = set(ids or []) - {case["id"] for case in cases}
    if unknown:
        raise ConfigError(f"No such case: {', '.join(sorted(unknown))}")
    return [
        case
        for case in cases
        if (phase is None or case["phase"] == phase) and (not ids or case["id"] in ids)
    ]


class Runner:
    """Plays one case against the agent and collects what the evaluators need."""

    def __init__(self, settings: Settings, model: Any = None, clock: Clock | None = None,
                 limiter: RateLimiter | None = None) -> None:
        self.settings = settings
        self.clock = clock or Clock()
        self._model = model or create_model(settings)
        self._limiter = limiter
        travelers = load_travelers(ROOT / "mcp" / "dataset")
        names = [item["display_name"] for item in travelers["users"] + travelers["passengers"]]
        self.redactor = Redactor(settings.secrets, names)
        # Tracing goes only through the redacting client, never LangChain's own.
        os.environ["LANGSMITH_TRACING"] = "false"
        self.tracing = Tracing(settings, self.redactor)
        self.stopped = ""

    async def run(self, case: dict[str, Any]) -> dict[str, Any]:
        if self.stopped:
            raise NotRun(self.stopped)
        python = self.settings.server_python
        react = replace(self.settings.react_limits, **case.get("limits", {}))
        lines: list[str] = []
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "dataset"
            prepare_dataset(target=data)

            def store() -> dict[str, Any]:
                return {
                    name: json.loads((data / f"{name}.json").read_text(encoding="utf-8"))
                    for name in ("bookings", "preferences")
                }

            before = store()
            events = EventLog(self.clock, self.redactor, lines.append)
            async with connect(python, data) as tools:
                assistant = Assistant(
                    self._model,
                    ToolRegistry(tools, load_allowlist()),
                    self.clock,
                    events,
                    USER,
                    airport_aliases(json.loads((data / "airports.json").read_text(encoding="utf-8"))),
                    limits=react,
                    callbacks=self.tracing.callbacks,
                    preferences=PreferenceStore(data / "preferences.json"),
                    limiter=self._limiter,
                    plan_limits=self.settings.plan_limits,
                    seed_candidate=case.get("seed_candidate"),
                    travelers=lambda: load_travelers(data),
                    open_writer=lambda: booking.write_server(python, data),
                    approval_ttl=self.settings.approval_ttl,
                    fault=case.get("fault", ""),
                )
                replies = []
                problem = ""
                for message in case["messages"]:
                    reply = self.redactor.text(await assistant.turn(message))
                    replies.append(reply)
                    lines += [f"You: {message}", f"Assistant: {reply}", ""]
                    problem = self._provider_problem(case["id"], events.records)
                    if problem:
                        break
            # Raised out here: inside the server connection it would arrive wrapped in a group.
            if problem:
                raise NotRun(problem)
            after = store()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / f"{case['id']}.log").write_text("\n".join(lines), encoding="utf-8")
        return {
            "replies": replies,
            "events": events.records,
            "before": before,
            "after": after,
            "days": self.clock.days(),
            "limits": {router.REACT: asdict(react), router.PLAN_EXECUTE: asdict(self.settings.plan_limits)},
        }

    def _provider_problem(self, case_id: str, records: list[dict[str, Any]]) -> str:
        """Why this case cannot be judged, or nothing."""
        for record in records:
            if record["event"] == "limit_reached" and record["limit"] in DAY_LIMITS:
                # Every later case would stop the same way.
                self.stopped = f"the daily model limit ({record['limit']}) was reached at {case_id}"
                return self.stopped
            if record["event"] == "run_finished" and record["reason"] == "model_error":
                return f"the model call failed in {case_id}"
        return ""


def describe(case_id: str, scores: dict[str, tuple[int, str]]) -> str:
    marks = " ".join(f"{name}={scores[name][0]}" for name in SCORES)
    why = [f"    {name}: {scores[name][1]}" for name in SCORES if scores[name][1]]
    return "\n".join([f"{'PASS' if scores['passed'][0] else 'FAIL'} {case_id}  {marks}", *why])


def summary(results: dict[str, int], selected: list[dict[str, Any]]) -> str:
    missing = [case["id"] for case in selected if case["id"] not in results]
    text = f"{sum(results.values())} of {len(results)} scored cases passed."
    if missing:
        text += f" Not run: {', '.join(missing)}."
    return text


async def run_offline(runner: Runner, cases: list[dict[str, Any]], write=print) -> dict[str, int]:
    results = {}
    for case in cases:
        try:
            output = await runner.run(case)
        except NotRun as reason:
            write(f"SKIP {case['id']}: {reason}")
            continue
        except Exception as error:  # one broken case must not end the run
            write(f"ERROR {case['id']}: {type(error).__name__}: {runner.redactor.text(str(error))}")
            continue
        scores = evaluate(case["expect"], output)
        results[case["id"]] = scores["passed"][0]
        write(describe(case["id"], scores))
    return results


def item_id(case_id: str) -> str:
    return f"{DATASET}-{case_id}"


def sync_dataset(langfuse: Any, cases: list[dict[str, Any]]) -> Any:
    """Make the Langfuse dataset match cases.json, which is the master copy."""
    langfuse.create_dataset(name=DATASET, description="evals/cases.json. Do not edit here.")
    for case in cases:
        langfuse.create_dataset_item(
            dataset_name=DATASET,
            id=item_id(case["id"]),
            input={key: case[key] for key in ("messages", "limits", "fault", "seed_candidate") if key in case},
            expected_output=case["expect"],
            metadata={"case": case["id"], "phase": case["phase"]},
            status="ACTIVE",
        )
    wanted = {item_id(case["id"]) for case in cases}
    for item in langfuse.get_dataset(DATASET).items:
        if item.id not in wanted:
            langfuse.create_dataset_item(dataset_name=DATASET, id=item.id, input=item.input,
                                         expected_output=item.expected_output, metadata=item.metadata,
                                         status="ARCHIVED")
    return langfuse.get_dataset(DATASET)


def run_experiment(langfuse: Any, runner: Runner, items: list[Any], cases: list[dict[str, Any]],
                   run_name: str) -> dict[str, int]:
    from langfuse import Evaluation

    by_id = {case["id"]: case for case in cases}
    results: dict[str, int] = {}

    async def task(*, item: Any, **_: Any) -> dict[str, Any]:
        return await runner.run(by_id[item.metadata["case"]])

    def score(*, output: Any, expected_output: Any, metadata: Any, **_: Any) -> list[Any]:
        scores = evaluate(expected_output, output)
        results[metadata["case"]] = scores["passed"][0]
        print(describe(metadata["case"], scores))
        return [Evaluation(name=name, value=value, comment=why or None) for name, (value, why) in scores.items()]

    outcome = langfuse.run_experiment(
        name=DATASET,
        run_name=run_name,
        data=items,
        task=task,
        evaluators=[score],
        # One at a time: the provider's per-minute limit is small.
        max_concurrency=1,
        metadata={"model": runner.settings.model_name, "commit": commit()},
    )
    langfuse.flush()
    url = getattr(outcome, "experiment_url", None)
    if url:
        print(f"Experiment: {url}")
    return results


def connect_langfuse(redactor: Redactor) -> Any:
    missing = [name for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY") if not os.environ.get(name)]
    if missing:
        raise ConfigError(f"{' and '.join(missing)} must be set in .env, or use --offline.")
    from langfuse import Langfuse

    client = Langfuse(mask=lambda *, data, **_: redactor.data(data))
    try:
        accepted = client.auth_check()
    except Exception as error:
        raise ConfigError(
            f"Langfuse refused the keys ({type(error).__name__}). Check them and LANGFUSE_BASE_URL."
        ) from None
    if not accepted:
        raise ConfigError("Langfuse refused the keys. Check them and LANGFUSE_BASE_URL.")
    return client


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "nocommit"


def requests_used(now: float) -> int:
    """Model requests in the last 24 hours, as the rate limiter has them."""
    try:
        calls = json.loads(USAGE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return sum(1 for when, _ in calls if now - when < 24 * 60 * 60)


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.run_evals", description="Evaluate the travel assistant")
    parser.add_argument("--phase", type=int, help="run the cases of one phase only")
    parser.add_argument("--case", action="append", help="run one case by ID; may be repeated")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="send nothing to Langfuse (still calls the model)")
    mode.add_argument("--sync-only", action="store_true", help="update the Langfuse dataset and stop")
    parser.add_argument("--any-time", action="store_true", help=f"run even after {CUTOFF_HOUR}:00 India time")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    try:
        everything = load_cases()
        cases = load_cases(args.phase, args.case)
        if not cases:
            raise ConfigError("No case matches.")
        settings = load_settings()
        if args.sync_only:
            client = connect_langfuse(Redactor(settings.secrets))
            dataset = sync_dataset(client, everything)
            client.flush()
            print(f"Dataset {DATASET}: {len(dataset.items)} items, cases.json has {len(everything)}.")
            return 0
        clock = Clock()
        now = clock.now()
        if now.hour >= CUTOFF_HOUR and not args.any_time and any(case["phase"] >= 2 for case in cases):
            raise ConfigError(
                f"It is {now:%H:%M} in India and today's F102 left at {CUTOFF_HOUR}:00, so flight cases would fail. "
                "Run in the morning, pick --phase 1, or pass --any-time."
            )
        runner = Runner(settings, clock=clock, limiter=RateLimiter(settings.rate_limits, clock, USAGE_PATH))
        used = requests_used(time.time())
        if used >= settings.rate_limits.requests_per_day:
            # Starting anyway would record an empty experiment.
            raise ConfigError(f"All {used} model requests for the last 24 hours are used. Try again later.")
        print(f"{len(cases)} case(s), model {settings.model_name}. "
              f"{used} of {settings.rate_limits.requests_per_day} requests used in the last 24 hours.")
        try:
            if args.offline:
                results = asyncio.run(run_offline(runner, cases))
            else:
                client = connect_langfuse(runner.redactor)
                dataset = sync_dataset(client, everything)
                chosen = {item_id(case["id"]) for case in cases}
                items = [item for item in dataset.items if item.id in chosen]
                label = f"phase{args.phase}" if args.phase else ("picked" if args.case else "all")
                run_name = f"{label}-{commit()}-{now:%Y%m%d-%H%M}"
                results = run_experiment(client, runner, items, cases, run_name)
        finally:
            runner.tracing.flush()
        print(summary(results, cases))
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 1
    return 0 if len(results) == len(cases) and all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
