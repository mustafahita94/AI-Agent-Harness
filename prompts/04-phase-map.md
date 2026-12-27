# Phase map

```text
Write docs/phase-map.md from docs/problem-statement.md, docs/architecture.md and
docs/implementationPlan.md. Documents only, no code. If the file exists, check it
against this prompt and report gaps. Do not overwrite.

It is the planning view: every phase grows a thin slice of every harness piece,
instead of finishing one piece at a time.

Include:
- Table of pieces and their jobs: orchestrator, context, state, permissions,
  guardrails, recovery, observability, MCP
- Current starting point
- Per phase: one-line focus, table of piece -> what changes now, demo/test,
  expected result
- What to re-test after every phase
- Prompts to: refresh the plan, implement one phase, update one phase card,
  check observability

Then check that phase numbers, file names, tool names, limits and fixture numbers
match across all three documents. Report every mismatch.
```
