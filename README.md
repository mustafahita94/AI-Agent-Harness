# Build an agent harness: AI Travel Companion

Build a travel assistant in 8 phases with Claude Code. The mock flight and hotel tools are ready. You write the harness: everything around the model that decides what it may see and do.

All flights, bookings and people are made up. Nothing connects to a real service.

## You need

- Python 3.11 or newer, and git
- macOS or Linux (on Windows, use WSL)
- [Claude Code](https://claude.com/claude-code)
- An OpenAI API key and a LangSmith API key, from Phase 1. Model calls cost money.

## Setup

```bash
git clone https://github.com/Adm28/BuildAgentHarness-Starter.git
```

```bash
cd BuildAgentHarness-Starter && ./setup.sh
```

Then put your keys in `.env`. It is never committed.

## Build

Follow [`prompts/README.md`](prompts/README.md).

| Phase | You build |
| --- | --- |
| 0 | Architecture, diagrams, implementation plan and phase map |
| 1 | Chat, live clock, tool discovery, tracing |
| 2 | ReAct flight search with limits |
| 3 | Chat history and task state |
| 4 | Saved preferences and skills |
| 5 | Plan and Execute |
| 6 | Verify and replan |
| 7 | Approval and booking |
| 8 | Recovery and limits |

## Web interface

A browser UI for the same harness, built from the designs in `stitch_ai_travel_harness/`. On Windows, run these in WSL.

```bash
.venv/bin/python -m webapp --scripted
```

Then open http://localhost:8000. `--scripted` replaces only the model with a small script, so it needs no key, uses no quota and works at any time of day (its clock starts at 10:42 India time). Tools, policy, approval, booking and verification are the real ones. It understands only the demo requests. Its data is in `runtime/scripted/` and is reset at each start.

To use your model from `.env`:

```bash
.venv/bin/python -m webapp
```

This uses `runtime/dataset/` and the same rate limits as the terminal chat. After 14:00 India time, today's afternoon flight shows as departed.

The server listens on this computer only and has no login. Do not expose it to a network as it is.

## What's here

| Path | What it is |
| --- | --- |
| [`docs/problem-statement.md`](docs/problem-statement.md) | What to build. Start here. |
| [`prompts/`](prompts/README.md) | Prompts for every phase |
| [`mcp/`](mcp/README.md) | Two ready MCP servers and their mock data. MCP is a standard way to give a model tools. |
| `setup.sh` | Installs everything and checks it |
| `list_tools.py` | Shows the tools, without a model |
| `smoke_test.py` | Checks the mock data |
