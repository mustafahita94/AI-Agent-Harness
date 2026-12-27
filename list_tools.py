#!/usr/bin/env python3
"""Discover tools advertised by the prepared MCP servers.

These servers use stdio. This command starts each server, lists tools, then exits.
It prints only what the servers advertise. Deciding what a model may call is your harness's job.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HARNESS_ROOT = Path(__file__).resolve().parent
MCP_ROOT = HARNESS_ROOT / "mcp"
# The servers need mcp 2.x, so they have their own environment.
SERVER_PYTHON = os.environ.get("MCP_SERVER_PYTHON") or str(MCP_ROOT / ".venv/bin/python")
SERVERS = {
    "airline": MCP_ROOT / "servers" / "airline.py",
    "itinerary": MCP_ROOT / "servers" / "itinerary.py",
}


async def _list_server(name: str) -> dict:
    env = os.environ.copy()
    env.setdefault("TRAVEL_DATASET_DIR", str(MCP_ROOT / "dataset"))
    params = StdioServerParameters(
        command=SERVER_PYTHON,
        args=[str(SERVERS[name])],
        env=env,
        cwd=str(MCP_ROOT),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.list_tools()
            tools = []
            for tool in result.tools:
                tools.append(
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "input_schema": getattr(tool, "input_schema", None)
                        or getattr(tool, "inputSchema", None),
                    }
                )
            return {"server": name, "transport": "stdio", "tool_count": len(tools), "tools": tools}


async def _run(selected: list[str]) -> list[dict]:
    rows = []
    for name in selected:
        rows.append(await _list_server(name))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="List MCP tools with no model call.")
    parser.add_argument(
        "--server",
        choices=["airline", "itinerary", "all"],
        default="all",
        help="Which stdio server to discover.",
    )
    parser.add_argument(
        "--names-only",
        action="store_true",
        help="Print tool names only.",
    )
    args = parser.parse_args()
    selected = list(SERVERS) if args.server == "all" else [args.server]
    payload = asyncio.run(_run(selected))

    if args.names_only:
        for row in payload:
            print(f"{row['server']}: {', '.join(tool['name'] for tool in row['tools'])}")
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
