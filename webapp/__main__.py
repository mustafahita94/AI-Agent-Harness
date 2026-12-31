"""Entry point: python -m webapp"""

from __future__ import annotations

import argparse
import os
import sys

import uvicorn
from dotenv import load_dotenv

from travel_assistant.config import DEFAULT_USER, ROOT, ConfigError, load_settings

from .server import create_app


def main() -> int:
    parser = argparse.ArgumentParser(prog="webapp", description="AI Travel Companion in the browser")
    parser.add_argument("--scripted", action="store_true", help="demo without a model: no key, no quota, any time of day")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--user", default=DEFAULT_USER, help="demo user, U001 or U002")
    args = parser.parse_args()
    if not args.scripted:
        load_dotenv(ROOT / ".env")
    try:
        # The scripted demo reads no settings, so it needs no keys and sends no traces.
        settings = load_settings({} if args.scripted else None)
        # Tracing goes only through the redacting client, never LangChain's own.
        os.environ["LANGSMITH_TRACING"] = "false"
        app = create_app(settings, args.user, args.scripted)
    except ConfigError as error:
        print(f"{error}\nTo run without a model: python -m webapp --scripted", file=sys.stderr)
        return 1
    print(f"Open http://localhost:{args.port}  ({'scripted model' if args.scripted else settings.model_name})", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
