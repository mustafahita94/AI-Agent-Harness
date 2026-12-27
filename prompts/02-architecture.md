# Architecture and diagrams

```text
Write docs/architecture.md from docs/problem-statement.md. Documents only, no code.
If the file exists, check it against this prompt and report gaps. Do not overwrite.

SETTINGS
Python 3.11+, LangChain ReAct, LangGraph Plan and Execute, OpenAI, LangSmith,
stdio MCP servers in mcp/, CLI only.
The agent is the package travel_assistant/, run from .venv. It starts the MCP
servers with mcp/.venv/bin/python. Tool permissions live in allowlist.json,
per mode. Versions are pinned in requirements.txt.

Look at mcp/ first. Use its real tool names, paths and data. Never invent them.
If something that changes the design is missing or contradictory, ask me once.

Core rule, state it in the document: the model proposes, the harness decides,
MCP executes, the mock store is the source of truth.

Sections:
1. Goals and constraints (table: goal -> architectural consequence), out of scope
2. System diagram
3. Runtime contract: one clock as the only time source, fixtures, identity, reset
4. Technology choices (layer, choice, reason)
5. Runtime flow diagram
6. Package layout
7. Components: interfaces, model gateway, tool registry, one dispatch path
   (resolve -> allowlist -> validate -> policy -> execute -> trace -> state),
   context builder, typed state, memory, skills, guardrails (table), verification
   in code, recovery and budgets (table)
8. Orchestration modes, with a diagram
9. Data boundary: what exists before class, what the harness may write, fixtures
10. Observability: exact event names
11. Configuration
12. Session checkpoints
13. Design rule for extending it

Diagrams, Mermaid inside the markdown:
- System: user -> CLI -> harness -> components -> MCP servers -> data
- Runtime flow: one turn, with mode choice, policy gate and verification
- State: class diagram of the typed records
- Modes: ReAct, plan, verify, replan and failure exits
Under about 20 nodes each. Every box must match something in the text. Add no
component that no requirement needs. Check that every diagram renders.
```
