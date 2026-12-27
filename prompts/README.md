# Prompts

Paste them into Claude Code, opened at the repo root. Run `./setup.sh` first.

## Phase 0

Paste [`00-phase-0.md`](00-phase-0.md). It runs prompts 01 to 04 in order. You can also paste those one at a time and read each result before the next.

| Prompt | Makes |
| --- | --- |
| [`01-mcp-server.md`](01-mcp-server.md) | Checks `mcp/` (it is already here) |
| [`02-architecture.md`](02-architecture.md) | `docs/architecture.md` with the diagrams |
| [`03-implementation-plan.md`](03-implementation-plan.md) | `docs/implementationPlan.md` |
| [`04-phase-map.md`](04-phase-map.md) | `docs/phase-map.md` |

Read the three documents before you go on. They are your design, so fix what you disagree with.

## Phases 1 to 8

Use [`05-implement-phase.md`](05-implement-phase.md), one phase at a time.

## Want to build the MCP server too?

Delete `mcp/`, run prompt 01, then run `./setup.sh` and check that `smoke_test.py` passes.
