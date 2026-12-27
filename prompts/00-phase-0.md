# Phase 0: MCP, data, documents and diagrams

```text
Do Phase 0 only. Do not write any agent code and do not start Phase 1.
Read docs/problem-statement.md first.

1. MCP server and data: follow prompts/01-mcp-server.md.
2. Architecture and diagrams: follow prompts/02-architecture.md.
3. Implementation plan: follow prompts/03-implementation-plan.md.
4. Phase map: follow prompts/04-phase-map.md.

Rule for every step: if the output already exists, do not overwrite it. Check it
against that prompt and the problem statement, list the gaps, and ask me before
changing anything.

Then run the smoke test with no model:
  .venv/bin/python mcp/reset.py
  .venv/bin/python list_tools.py --names-only
  mcp/.venv/bin/python smoke_test.py

Finish with a short table: item, created or already there, check passed or failed,
and anything you could not verify. Then stop.
```
