"""Entry point: python -m travel_assistant"""

from __future__ import annotations

import argparse
import asyncio
import sys

from dotenv import load_dotenv

from .cli import chat
from .config import DEFAULT_USER, ROOT, RUNTIME_DATASET, ConfigError, load_settings, prepare_dataset
from .planner import SEEDS


def main() -> int:
    parser = argparse.ArgumentParser(prog="travel_assistant", description="AI Travel Companion")
    parser.add_argument("--user", default=DEFAULT_USER, help="demo user, U001 or U002")
    parser.add_argument("--reset", action="store_true", help="restore the working data and exit")
    parser.add_argument(
        "--seed-candidate", choices=sorted(SEEDS), help="demo: start every trip plan from a fixed pick"
    )
    args = parser.parse_args()
    if args.reset:
        prepare_dataset(reset=True)
        print(f"Restored {RUNTIME_DATASET.relative_to(ROOT)} from the seed data.")
        return 0
    load_dotenv(ROOT / ".env")
    try:
        asyncio.run(chat(load_settings(), args.user, seed_candidate=args.seed_candidate))
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
