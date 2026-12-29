# Phase map: AI Travel Companion

The planning view of [implementationPlan.md](implementationPlan.md). Design: [architecture.md](architecture.md). Requirements: [problem-statement.md](problem-statement.md).

Every phase grows a thin slice of the harness pieces instead of finishing one piece at a time. That is why each phase ends with something you can run.

## Pieces and their jobs

| Piece | Job | Main files |
| --- | --- | --- |
| Orchestrator | Decides what runs next | `cli.py`, `react.py`, `router.py`, `planner.py` |
| Context | Decides what the model sees | `context.py`, `skills.py`, `memory.py` |
| State | Keeps exact values between steps | `state.py` |
| Permissions | Decides which tools may run, and when to ask | `registry.py`, `allowlist.json`, `dispatch.py`, `approval.py` |
| Guardrails | Reject bad input and wrong results | `policy.py`, `budget.py`, `verify.py` |
| Recovery | Handles failure without making it worse | `budget.py`, `planner.py`, `recovery.py` |
| Observability | Shows what happened, and scores it | `events.py`, LangSmith, `evals/` with Langfuse |
| MCP | Runs the tools and owns the data | `mcp_client.py`, `booking.py`, and `mcp/`, which never changes |

## Current starting point

Phase 0. The two MCP servers work and offer seven tools. The mock data passes the smoke test. The three documents exist. There is no `travel_assistant/` package and no agent code.

## Phase 0: Data, documents and diagrams

**Focus:** agree the design and prove the tools work.

| Piece | What changes now |
| --- | --- |
| MCP | Checked, not changed |
| All others | Designed on paper only |

**Demo/test:** `mcp/reset.py`, `list_tools.py --names-only`, `smoke_test.py`.

**Expected result:** seven tools, six `PASS` lines, three documents that agree.

## Phase 1: Chat, clock and tool discovery

**Focus:** a chat that knows the time and which tools are approved.

| Piece | What changes now |
| --- | --- |
| Orchestrator | CLI loop, one model call per turn |
| Context | Travel-only instructions and the India clock |
| State | None between turns |
| Permissions | `allowlist.json` allows the six read tools for `react` |
| Guardrails | Off-topic requests declined, keys redacted |
| Recovery | None |
| Observability | `run_started`, `clock_read`, `tools_discovered`, `model_called`, `run_finished`, LangSmith |
| MCP | Both servers started on `runtime/dataset/`, tools listed but not called |

**Demo/test:** "What is today's date in India?" and `tests.test_phase1`.

**Expected result:** the right date, 7 tools found, 6 allowed.

## Phase 2: ReAct flight search with limits

**Focus:** grounded search that always stops.

| Piece | What changes now |
| --- | --- |
| Orchestrator | ReAct loop |
| Context | Tool results added as untrusted data |
| State | None between turns |
| Permissions | Allowlist checked again at dispatch. Bookings of other users hidden |
| Guardrails | Argument rules, 8 model calls, 10 tool calls, 60 seconds, grounding check |
| Recovery | Partial answer at a limit, repeated calls denied |
| Observability | `policy_decision`, `tool_started`, `tool_finished`, `limit_reached`, `verification_finished` |
| MCP | Read tools called |

**Demo/test:** BLR to GOI today under ₹7,000, morning preferred; `tests.test_phase2`.

**Expected result:** F102 at ₹5,000. No morning option fits.

## After Phase 2: Evaluation add-on (optional)

**Focus:** score the same cases after every phase. This is not a phase and takes no class time.

| Piece | What changes now |
| --- | --- |
| Observability | `evals/run_evals.py` and `evals/evaluators.py` record scores in Langfuse |
| All others | Unchanged. The agent does not depend on Langfuse |

**Demo/test:** `evals.run_evals` run twice, and `tests.test_evaluators`.

**Expected result:** two experiments with six scores per case, ready to compare.

## Phase 3: Session history and flight state

**Focus:** follow-ups that keep exact values.

| Piece | What changes now |
| --- | --- |
| Orchestrator | Unchanged loop, now over many turns |
| Context | Constraints, last options, selection, recent messages |
| State | `SessionState`, `SearchConstraints`, `FlightOption` |
| Permissions | `select_flight` allowed for `react` |
| Guardrails | Only IDs returned in this session can be selected |
| Recovery | Unchanged |
| Observability | `state_changed` |
| MCP | Unchanged |

**Demo/test:** "What about the next day?", "Select the second flight."; `tests.test_phase3`.

**Expected result:** tomorrow's search keeps the ₹7,000 limit. The second flight is F125.

## Phase 4: Preferences and skills

**Focus:** memory across sessions and procedures on demand.

| Piece | What changes now |
| --- | --- |
| Orchestrator | Unchanged |
| Context | Preferences, skill index, one loaded skill |
| State | Preferences saved per user in `runtime/dataset/preferences.json` |
| Permissions | `save_preference`, `forget_preference`, `load_skill` allowed for `react` |
| Guardrails | Only requested saves, four allowed keys, own user only |
| Recovery | Unchanged |
| Observability | `preference_changed`, `skill_loaded` |
| MCP | Unchanged. `get_flight_details` supplies the policy |

**Demo/test:** save the home airport, restart, search; policy of F102; `tests.test_phase4`.

**Expected result:** the new session starts from BLR. F102 costs ₹1,000 to cancel before departure. **Session 1 ends here.**

## Phase 5: Plan and Execute, read-only

**Focus:** visible tasks for a complex request.

| Piece | What changes now |
| --- | --- |
| Orchestrator | Mode router and LangGraph graph |
| Context | `trip-planning` skill and preferences given to the planner |
| State | `TripPlan`, `PlanTask`, `TripCandidate` |
| Permissions | Mode `plan_execute` with five read tools |
| Guardrails | 24 model calls, 32 tool calls, 120 seconds, shared |
| Recovery | Partial plan at a limit |
| Observability | `mode_selected`, `plan_created`, `task_updated` |
| MCP | Hotels, activities and estimates used |

**Demo/test:** the three-day Goa trip within ₹25,000; `tests.test_phase5`.

**Expected result:** five finished tasks and a draft labelled as not verified.

## Phase 6: Verify the trip in code

**Focus:** code decides whether a trip fits.

| Piece | What changes now |
| --- | --- |
| Orchestrator | Verify and replan nodes |
| Context | Exact violations passed to the replan |
| State | `VerificationResult`, replan count |
| Permissions | Unchanged, still read-only |
| Guardrails | Dates, nights, categories, guests and total checked |
| Recovery | At most 2 replans, then an honest "no valid trip" |
| Observability | `replan_started`, `verification_finished` for trips |
| MCP | Records read again before the check |

**Demo/test:** `--seed-candidate premium`, then a ₹20,000 budget; `tests.test_phase6`.

**Expected result:** ₹28,000 rejected, then a trip at ₹23,000 or ₹22,800. ₹20,000 is not possible.

## Phase 7: Approval and one verified booking

**Focus:** one write, approved exactly.

| Piece | What changes now |
| --- | --- |
| Orchestrator | Pauses at a proposal. `/approve` and `/deny` skip the model |
| Context | Pending proposal shown to the user |
| State | `Approval` and the last booking reference |
| Permissions | `book_flight` under `ask` for `react` only |
| Guardrails | Single use, 300 seconds, fare, seats and ownership rechecked |
| Recovery | After a timeout, look up before reporting. No retry |
| Observability | `approval_requested`, `approval_resolved`, `verification_finished` for bookings |
| MCP | Short-lived airline server with `TRAVEL_ALLOW_BOOKING_MUTATIONS=1` |

**Demo/test:** book F102, deny, book again, approve; `tests.test_phase7`.

**Expected result:** no record after the denial, exactly one (`DEMO-0001`) after the approval.

## Phase 8: Recovery, injection defense and hard limits

**Focus:** correct behavior when things go wrong.

| Piece | What changes now |
| --- | --- |
| Orchestrator | Unchanged |
| Context | Hostile tool text tested |
| State | Unchanged |
| Permissions | Proven against injected instructions |
| Guardrails | Every limit tested in both modes |
| Recovery | One read retry. Uncertain writes looked up, then retried once with the same request ID |
| Observability | `retry_scheduled`, `write_uncertain` |
| MCP | Unchanged. Faults are simulated in the harness with `TRAVEL_FAULT` |

**Demo/test:** both faults and a hostile message; `tests.test_phase8` and `tests.test_evals`.

**Expected result:** one visible retry, one booking record, no leak. **Session 2 ends here.**

## Re-test after every phase

- All unit tests: `.venv/bin/python -m unittest discover -s tests -v`
- Smoke test: `mcp/.venv/bin/python smoke_test.py`
- After the evaluation add-on: `.venv/bin/python -m evals.run_evals` shows no new failures in Langfuse.
- From Phase 2: the BLR to GOI search still returns F102.
- From Phase 3: the follow-up still keeps the budget.
- From Phase 4: a saved preference still survives a restart.
- From Phase 5: a simple search still uses `react`, and the planner still cannot book.
- From Phase 6: the premium candidate is still rejected at ₹28,000.
- Before Phase 7: `runtime/dataset/bookings.json` is `[]`. From Phase 7: one approval gives one record.
- `git status` shows no change in `mcp/`.

## Prompts

### Refresh the plan

```text
Read docs/problem-statement.md, docs/architecture.md, docs/implementationPlan.md
and docs/phase-map.md. Compare them with the code. List what is done, what is
different from the plan and what is blocked. Propose document changes.
Do not change any file until I agree.
```

### Implement one phase

```text
Implement only Phase N from docs/implementationPlan.md.
Read docs/problem-statement.md, docs/architecture.md and docs/phase-map.md first.
Keep earlier phases working. Add only this phase's slice of each piece.
Do not change mcp/. Add unit tests that need no API key.
Run the Test commands, show the events, say what passed, what failed and what
you did not check. Then stop.
```

### Update one phase card

```text
Update only the Phase N card in docs/implementationPlan.md and its section in
docs/phase-map.md. Reason: <what changed>. Keep the card's fields. Check that
file names, tool names, limits, events and fixture numbers still match
docs/architecture.md. Show me the difference. Write no code.
```

### Check observability

```text
Run the Phase N demo. List the events in order and compare them with section 10
of docs/architecture.md. Report missing, extra or misnamed events, and any key or
personal data in the output. Compare one run with its LangSmith trace.
Change nothing.
```
