# Implementation plan

```text
Write docs/implementationPlan.md from docs/problem-statement.md and
docs/architecture.md. Documents only, no code. If the file exists, check it
against this prompt and report gaps. Do not overwrite.

Top of the file:
- How to run a phase: read the card, build only that phase, I run the tests,
  check evidence, git commit, next card
- A reusable "Implement only Phase N" prompt
- How to test: table of surface (CLI, LangSmith, mock store) -> what it proves
- Shared rules table
- Phase flow diagram (Mermaid) and a table of session, minutes, phases, stop line

Phases, exactly these:
  0  MCP and data, documents and diagrams, smoke test with no model
  1  CLI chat, live clock, MCP tool discovery, allowlist, LangSmith tracing
  2  ReAct flight search with run limits
  3  Session history and typed flight state
  4  Saved preferences and skills
  5  Plan and Execute, read-only
  6  Verify the trip in code, at most 2 replans
  7  Approval and one verified mock booking
  8  Recovery, injection defense and hard limits
- Read-only first. Verification before any write. Approval gates the write.
- Each phase fits 20 to 30 minutes and leaves a working demo.
- Two sessions of 120 minutes, each ending at a demo that stands on its own.

Every phase card has exactly: Time, Objective, Build, Do not build yet, Demo
(literal user messages), Test (exact commands, unit tests in tests/ that need no API key, and expected evidence), Done when
(unchecked boxes that can each be observed), Git checkpoint.

End with: deliverable -> phase table, evaluation gate per phase, critical failures.
Check that no phase depends on a later one and no write is possible before approval.
```
