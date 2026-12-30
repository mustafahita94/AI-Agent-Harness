# Architecture: AI Travel Companion

Source: [problem-statement.md](problem-statement.md). Build order: [implementationPlan.md](implementationPlan.md). Growth of each piece: [phase-map.md](phase-map.md).

> **Core rule.** The model proposes. The harness decides. MCP executes. The mock store is the source of truth.

Nothing described here is built yet except `mcp/`. Phase numbers say when each part arrives.

## 1. Goals and constraints

| Goal | Architectural consequence |
| --- | --- |
| Grounded answers, no invented flights | Prices and IDs come only from tool results. Code checks every flight ID in a reply. |
| Follow-ups work ("the next day", "the second one") | Typed session state holds the search constraints, the ordered results and the selected ID. |
| Preferences survive sessions, per user | A preference store keyed by the session's user ID, never by an ID the model supplies. |
| Complex trips stay in budget | An explicit plan, then totals computed in code, then at most 2 replans. |
| No unauthorized or duplicate booking | Allowlist, policy gate, single-use approval, one request ID, then a check of the store. |
| Controlled cost | One run budget shared by every model and tool call in the turn. |
| Evidence for debugging | Printed events with fixed names, plus LangSmith traces. |
| Quality compared from phase to phase | A fixed set of cases, scored in code, with the results kept in Langfuse |
| Same model and tools in both sessions | Both modes use one registry, one dispatch path and one state. |

**Out of scope:** real fares, payments, production identity, identity documents, live bookings, cancellation or refund writes, vector databases, sub-agents, parallel execution, a UI, production deployment, and any change to `mcp/`.

## 2. System diagram

```mermaid
flowchart LR
  user([User]) --> cli[CLI]
  cli --> router[Mode router]
  router --> react[ReAct loop]
  router --> graph1[Plan and Execute graph]
  ctx[Context builder] --> gw[Model gateway]
  react --> gw
  graph1 --> gw
  gw --> groq[(Groq API)]
  react --> disp[Dispatcher and policy gate]
  graph1 --> disp
  cli -->|approve or deny| appr[Approval service]
  appr --> disp
  disp --> air[airline MCP server]
  disp --> itin[itinerary MCP server]
  disp --> state[Session state]
  state --> ctx
  air --> data[(runtime/dataset)]
  itin --> data
  mem[Preference store] --> data
  mem --> ctx
  disp --> mem
```

Left out to keep the picture readable: skills feed the context builder (section 7), the verifier runs inside both modes (section 7), and every component emits events (section 10). The evaluation runner sits outside the agent and drives it like a user would (section 7).

## 3. Runtime contract

**Clock.** `clock.py` is the harness's only time source. It returns the current time in `Asia/Kolkata`. It feeds the prompt, date parsing, past-date checks, booking checks and approval expiry. No other harness module may read the system time. Unit tests inject a fixed clock. The MCP store has its own live clock on the same machine, so the two agree except in the instant around midnight. `created_at` on a booking is written by the MCP store.

**Dates.** Today, tomorrow, and the return day (today + 2). A trip has three days and two nights.

**Past checks work on dates, not hours.** The fixtures always list F102 as leaving today at 14:00, and the servers return it even at 18:00. The harness accepts today's date at any hour so the demo works at any time of day. It marks a flight whose departure time has passed, in the results and in the approval prompt.

**Fixtures used by tests and demos**

| Item | Value |
| --- | --- |
| BLR to GOI, morning | F101 today, F121 tomorrow, F141 return day: ₹8,000 |
| BLR to GOI, 14:00 | F102 today, F122 tomorrow, F142 return day: ₹5,000 |
| BLR to GOI under ₹7,000 today, in time order | F102 ₹5,000, F105 ₹5,800, F103 ₹6,500 |
| GOI to BLR, return day | F201 ₹5,000 at 18:00. Also F203 ₹4,800 at 21:30 and F202 ₹6,100 at 09:30 |
| Stays, today to return day | H101 comfortable ₹12,000, H102 basic ₹7,000 |
| Trip costs per traveler | Food ₹3,000, local transport ₹1,500, activities ₹1,500 |
| Premium candidate | F102 + F201 + H101 + costs = ₹28,000 |
| Alternative candidate | F102 + F201 + H102 + costs = ₹23,000 |
| Cheapest possible trip | F102 + F203 + H102 + costs = ₹22,800 |

A live run may pick F203, so ₹22,800 is also a correct answer. Tests that need ₹28,000 or ₹23,000 name the candidate explicitly.

**Identity.** Demo users are `U001` (passengers `P001`, `P002`) and `U002` (`P003`). The CLI binds one user to the session at start, default `U001`. The model cannot change it.

**Reset.** `mcp/reset.py` restores bookings, preferences and scenario controls in the seed folder `mcp/dataset/`. The harness runs on a copy, `runtime/dataset/`. `python -m travel_assistant --reset` recreates that copy from the seed.

## 4. Technology choices

| Layer | Choice | Reason |
| --- | --- | --- |
| Language | Python 3.11+ | Required by the starter |
| Simple requests | LangChain ReAct (`langchain`) | Short tool loop, little code |
| Complex requests | LangGraph Plan and Execute (`langgraph`) | Explicit steps, a verify node and a bounded replan edge |
| Model | `openai/gpt-oss-120b` on Groq, through `langchain-openai` and Groq's OpenAI-compatible API | Chosen for this project in place of OpenAI's own API, which the problem statement names. One gateway serves both modes |
| Tools | stdio MCP servers through `langchain-mcp-adapters` | Tools are discovered, not hardcoded |
| Validation | Pydantic | Typed state and typed arguments |
| Tracing | LangSmith and printed events | The two inspectors named in the requirements |
| Evaluation | Langfuse (`langfuse==5.4.0`), used only by `evals/` | Chosen for this project. Keeps cases, runs and scores side by side. It does not replace LangSmith, which the problem statement requires for tracing |
| Tests | `unittest` from the standard library | No extra dependency, no API key |
| Surface | CLI only | No UI is required |

Versions are pinned in `requirements.txt`. The servers have their own environment because they need `mcp` 2.x and the agent needs `mcp` 1.x. The agent runs from `.venv` and starts the servers with `mcp/.venv/bin/python`. On Windows, run everything inside WSL.

## 5. Runtime flow

One user turn. Section 7 describes each step.

```mermaid
flowchart TD
  msg[User message] --> cmd{Approve or deny command?}
  cmd -->|yes| appr[Approval service]
  cmd -->|no| ctx[Build context, start budget]
  ctx --> mode{Mode router}
  mode -->|simple| model[Model call]
  mode -->|trip plan| graph1[Plan and Execute, section 8]
  model --> want{Tool proposed?}
  want -->|yes| gate{Policy gate}
  gate -->|allow| exec[Execute tool]
  gate -->|deny| obs[Return error to model]
  gate -->|ask| pend[Show proposal, wait for user]
  exec --> upd[Trace, update state]
  upd --> model
  obs --> model
  want -->|no| ver[Verify in code]
  graph1 --> ver
  appr -->|approved and valid| book[Book, then verify store]
  appr -->|denied or invalid| reply
  ver --> reply[Reply]
  book --> reply
  pend --> reply
```

Any model or tool call that would pass a limit ends the run. The reply then says what was found and which limit stopped it.

## 6. Package layout

```text
travel_assistant/
  __main__.py      entry point: python -m travel_assistant      Phase 1
  cli.py           chat loop, commands, event printing          Phase 1
  config.py        settings and limits from the environment     Phase 1
  clock.py         the only time source                         Phase 1
  events.py        event names, printing, redaction             Phase 1
  model.py         model gateway                                Phase 1
  mcp_client.py    start servers, discover and call tools       Phase 1
  registry.py      discovered tools filtered by allowlist       Phase 1
  allowlist.json   tool permissions per mode                    Phase 1
  context.py       builds what the model sees                   Phase 1
  dispatch.py      the one path to any tool                     Phase 2
  policy.py        argument rules and allow/ask/deny            Phase 2
  budget.py        run limits                                   Phase 2
  react.py         ReAct loop                                   Phase 2
  verify.py        grounding, trip and booking checks           Phase 2
  state.py         typed records and their updates              Phase 3
  memory.py        per-user preferences                         Phase 4
  skills.py        skill index and loader                       Phase 4
  skills/cancellation-policy/SKILL.md                           Phase 4
  skills/trip-planning/SKILL.md                                 Phase 4
  router.py        picks the mode                               Phase 5
  planner.py       Plan and Execute graph                       Phase 5
  approval.py      approval records and rules                   Phase 7
  booking.py       the only code that can enable a write        Phase 7
  recovery.py      retries and uncertain writes                 Phase 8
tests/             test_phase1.py to test_phase8.py
evals/cases.json   targeted evaluation cases, added per phase
evals/evaluators.py   scores one result, in code              Evaluation add-on
evals/run_evals.py    runs the cases, sends scores to Langfuse Evaluation add-on
runtime/dataset/   working copy of the data, git-ignored        Phase 1
```

## 7. Components

### Interfaces

| Interface | Input | Output |
| --- | --- | --- |
| `clock.now()` | none | Aware `datetime` in `Asia/Kolkata` |
| `model.call(messages, tools, budget)` | Context, visible tools, run budget | Model message |
| `registry.tools(mode)` | Mode name | Tools the model may see |
| `dispatch.call(tool, args, run)` | Proposed call, run context | Dict with `ok`, or `ok: false` with `error_code` and `error` |
| `policy.decide(tool, args, run)` | Validated call | `allow`, `ask` or `deny`, with a reason |
| `context.build(state, prefs, skill)` | Stored records | Messages for the model |
| `verify.trip(candidate, constraints)` | Record IDs and limits | `VerificationResult` |
| `approval.resolve(command, session)` | `/approve` or `/deny` | Approved action or refusal |

### Model gateway

All model calls pass through `model.py`. It counts each call against the budget, applies the remaining time as a timeout, and emits `model_called` with token counts when the provider returns them.

### Tool registry

At start the harness launches both servers and asks them for their tools. It keeps only names in `allowlist.json`. A new tool on a server stays invisible until someone adds it there.

| Server | Tools |
| --- | --- |
| airline | `search_flights`, `get_flight_details`, `book_flight`, `get_booking` |
| itinerary | `search_hotels`, `search_activities`, `get_destination_estimates` |

Four small local tools are part of the harness, not of MCP: `select_flight` (Phase 3), `save_preference`, `forget_preference` and `load_skill` (Phase 4). They use the same dispatch path.

| Mode in `allowlist.json` | `allow` | `ask` |
| --- | --- | --- |
| `react` | The six read tools, plus the local tools as their phases arrive | `book_flight`, added in Phase 7 only |
| `plan_execute` (Phase 5) | `search_flights`, `get_flight_details`, `search_hotels`, `search_activities`, `get_destination_estimates` | Nothing, ever |

Anything not listed is denied.

### One dispatch path

Every call takes these steps in this order. No module calls a tool in any other way.

1. **Resolve** the name in the registry. Unknown names are denied.
2. **Allowlist** check for the current mode.
3. **Validate** arguments with Pydantic and the rules in the guardrails table.
4. **Policy** decision: allow, ask or deny.
5. **Execute** against the MCP server or local function, inside the budget.
6. **Trace** the call and its result, redacted.
7. **State** update from the result.

A refusal goes back to the model as an error result, so it can correct itself within the budget.

### Context builder

Sends only what the turn needs: travel-only instructions, the clock, the search constraints, the last shown options, the selected flight, this user's preferences, the skill index, one loaded skill if any, and recent messages. Tool results are wrapped and labelled as untrusted data.

### Typed state

State lives in memory for one session. Only code changes it, using accepted arguments and tool results.

```mermaid
classDiagram
  class SessionState {
    session_id: str
    user_id: str
    messages: list
    selected_flight_id: str
    last_booking_ref: str
  }
  class SearchConstraints {
    origin: str
    destination: str
    departure_date: date
    max_fare_inr: int
    time_of_day: str
  }
  class FlightOption {
    id: str
    departure_at: datetime
    fare_inr_per_passenger: int
    policy_id: str
  }
  class TripPlan {
    start_date: date
    end_date: date
    travelers: int
    budget_inr: int
    replans: int
  }
  class PlanTask {
    kind: str
    status: str
    result_ids: list
  }
  class TripCandidate {
    outbound_id: str
    return_id: str
    stay_id: str
    activity_ids: list
  }
  class VerificationResult {
    ok: bool
    items: list
    total_inr: int
    violations: list
  }
  class Approval {
    approval_id: str
    session_id: str
    user_id: str
    flight_id: str
    passenger_ids: list
    fare_inr_per_passenger: int
    expires_at: datetime
    status: str
  }
  SessionState --> SearchConstraints
  SessionState --> "0..*" FlightOption : last results
  SessionState --> "0..1" TripPlan
  SessionState --> "0..1" Approval : pending
  TripPlan --> "1..*" PlanTask
  TripPlan --> TripCandidate
  TripPlan --> VerificationResult
```

- An omitted search field keeps its stored value. A new value replaces it. An explicit null clears it.
- "The second flight" means the second item of the last shown list. `select_flight` stores its exact ID and rejects IDs that were never returned in this session.

### Memory

`memory.py` reads and writes `preferences.json` in `runtime/dataset/`, keyed by user ID. Allowed keys: `home_airport`, `trip_theme`, `comfort_level`, `time_of_day`. A save or forget is accepted only when the user's current message asks for it. The user ID always comes from the session.

### Skills

The model sees each skill's name and one-line description. `load_skill` adds the full text for the current turn. A skill is guidance only: it cannot add tools, change the allowlist or approve anything.

| Skill | Use |
| --- | --- |
| `cancellation-policy` | Read the actual policy with `get_flight_details`, state the fee, and say which rule applies at the current time |
| `trip-planning` | Required categories, date rules and how to use preferences |

### Guardrails

| Guardrail | Enforced in | Rule |
| --- | --- | --- |
| Domain scope | `context.py`, `registry.py` | Travel-only instructions, and no non-travel tools exist |
| Arguments | `policy.py` | Real `YYYY-MM-DD` date, not in the past; known airport; origin differs from destination; end after start; 1 or more travelers |
| Capability | `registry.py`, `dispatch.py` | Allowlist checked when listing tools and again when calling |
| Prompt injection | `context.py`, `policy.py` | Tool text is data. Policy never reads model or tool text as permission |
| Identity | `dispatch.py` | User ID, passengers and request ID are filled in by the harness |
| Booking ownership | `dispatch.py` | A `get_booking` result for another user becomes `PERMISSION_DENIED` before the model sees it |
| Approval | `approval.py` | Exact action, single use, expires, only from the `/approve` command |
| Hard limits | `budget.py` | Shared counters and timeout |
| Privacy | `events.py` | Keys, tokens and names are removed before printing or tracing |

Two of these exist because of how the servers behave. `get_booking` does not check who is asking, and `search_flights` answers a malformed date with an empty list instead of an error.

### Verification in code

| Check | Phase | How |
| --- | --- | --- |
| Grounding | 2 | Every flight ID in the reply appears in this session's tool results, or in the user's own message. One correction attempt, then the harness prints the tool results itself. |
| Trip | 6 | Re-read source records: `get_flight_details` for both flights, `search_hotels` with `refresh=true`, `get_destination_estimates`. Then check dates, two nights, required categories, guests and total against the budget. |
| Booking | 7 | `get_booking` by request ID. User, flight, passengers, fare and `confirmed` status must match the approval. |

**Trip total** = both fares × travelers + stay total + (food + local transport + activities) × travelers. The activities estimate already covers the listed activities, so A101's ₹1,500 is not added again. The model never does this sum.

### Booking path (Phase 7)

1. The model proposes `book_flight` with a flight ID. The policy gate answers `ask`.
2. The harness reads the current fare and seats and stores an `Approval`. It shows the flight, passengers and exact price. The turn ends.
3. The user types `/approve` or `/deny`. The CLI handles this without a model call. A chat message such as "yes" approves nothing.
4. The harness checks session, user, expiry, single use, fare, seats and passenger ownership again. If the fare changed, it asks again with a new approval.
5. The approval is marked used. `booking.py` starts a short-lived airline server with `TRAVEL_ALLOW_BOOKING_MUTATIONS=1` and calls `book_flight` once, with the approval ID as `request_id`. The normal server never has this setting.
6. The harness verifies the store before it reports success.

### Recovery and budgets

| Limit | ReAct | Plan and Execute |
| --- | ---: | ---: |
| Model calls | 8 | 24 |
| Tool calls | 10 | 32 |
| Seconds | 60 | 120 |
| Replans | 0 | 2 |

These are demo defaults, not measured production values. Retries and verification reads count too. Waiting for the user's approval does not, and neither does waiting for the provider's rate limit. The approval step makes no model call and has its own fixed sequence.

| Problem | Response | Phase |
| --- | --- | ---: |
| Limit reached | Stop, report the partial result and the limit | 2 |
| Same call with the same arguments a third time | Deny it and tell the model | 2 |
| Trip breaks a rule | Replan with the exact violations, at most twice, then say no valid trip was found | 6 |
| Booking call times out | Look it up by request ID, never claim success without a record | 7 |
| Read fails or times out | Retry once, inside the budget. One call gets at most 15 seconds | 8 |
| Timed-out booking is not in the store | Retry once with the same request ID, then hand over to the user | 8 |

### Evaluation with Langfuse

`evals/run_evals.py` copies `evals/cases.json` into a Langfuse dataset called `travel-companion`. It then runs each case through the real agent and records one experiment per run, named after the phase and git commit. Compare experiments in Langfuse to see whether a change helped or broke something.

Each case holds the user messages, including `/approve` or `/deny` where needed, and the expected record IDs, events and store result. Dates are written as `today`, `tomorrow` or `return`, because the fixtures move every day.

| Score (0 or 1) | Passes when |
| --- | --- |
| `expected_ids` | The required flights and stays appear and forbidden ones do not |
| `expected_events` | The required events were emitted, for example `limit_reached` |
| `grounded` | The grounding check in `verify.py` passes |
| `store_match` | Preferences and bookings hold exactly what the case expects |
| `within_limits` | No run limit was passed |
| `passed` | All of the scores above are 1 |

- Code gives every score. No model judges the results. A model rating of trip pacing would be an optional extra and could never turn a failed case into a pass.
- `cases.json` is the master copy. Do not edit the dataset in Langfuse.
- Cases run one at a time, each on its own temporary copy of the data. This also helps with Groq rate limits.
- `travel_assistant/` never imports Langfuse. The agent and the unit tests work without a Langfuse account.
- `tests/test_evals.py` (Phase 8) stays the offline check. It replays the same cases with a scripted model.

## 8. Orchestration modes

`router.py` picks the mode in code. A request to plan a trip, holiday or itinerary uses Plan and Execute. Everything else uses ReAct, including booking.

```mermaid
flowchart TD
  start([Turn]) --> route{Trip plan request?}
  route -->|no| react[ReAct: model and tools]
  react --> ground[Grounding check]
  ground --> done([Answer])
  route -->|yes| plan[Plan: typed tasks]
  plan --> exec[Execute next task]
  exec --> more{Tasks left?}
  more -->|yes| exec
  more -->|no| verify{Verify in code}
  verify -->|pass| done
  verify -->|fail, replans under 2| replan[Replan with violations]
  replan --> exec
  verify -->|fail, replans used| none([No valid trip])
  react -->|limit| stop([Partial result])
  exec -->|limit| stop
```

Plan tasks have a fixed set of kinds: `outbound_flight`, `return_flight`, `stay`, `estimates`, `activities`. The model fills in arguments and picks among returned records. Code runs the tasks one at a time, in order. In Phase 5 the graph stops after the last task and labels the draft as unverified. Phase 6 adds the verify and replan nodes.

A live run may pick the cheaper hotel at once. To show a rejection reliably, `--seed-candidate premium` starts from F102 + F201 + H101. The CLI labels that run as seeded.

## 9. Data boundary

| Data | Exists before class | Harness may write |
| --- | --- | --- |
| `mcp/` code and `mcp/dataset/` seed | Yes | Never |
| `runtime/dataset/` flights, stays, costs, policies, travelers | Copied from the seed | Never after the copy |
| `runtime/dataset/preferences.json` | Copied, `{}` | Yes, through `memory.py`, own user only |
| `runtime/dataset/bookings.json` | Copied, `[]` | Never directly. Only the MCP `book_flight` tool writes it |
| `runtime/dataset/scenario-controls.json` | Copied, all profiles off | Only a tester edits it. The itinerary server also records a marker there when `hotel-reprice` is on |
| Session state | No | Yes, in memory only |

Both servers receive `TRAVEL_DATASET_DIR` pointing at `runtime/dataset/`. The evaluation runner points it at a temporary copy instead, so evaluations never touch your chat data.

**What the fixtures cannot do.** The seed has profiles for a booking provider error (`booking-failure`) and a hotel price change (`hotel-reprice`). It has no transient read failure and no injected text, and no server code reads its `reprice_f102` control. Phase 8 therefore simulates faults inside the harness, and changed-fare tests edit a temporary copy of the data. `mcp/` stays unchanged.

## 10. Observability

Each event is one printed line with time, run ID, name and short details. LangSmith records model and tool runs under the same run ID.

| Tool | Question it answers | When it is used |
| --- | --- | --- |
| Printed events | What did the harness decide? | Every turn |
| LangSmith | Which steps did this run take? | Every turn |
| Langfuse | Are the answers right, and better than last time? | Evaluation runs only |

Redaction applies to Langfuse as well. It receives the case messages, final replies, event names and scores, never keys.

| Event | Phase | Shows |
| --- | ---: | --- |
| `run_started` | 1 | Run, session and user ID |
| `clock_read` | 1 | Current India time |
| `tools_discovered` | 1 | Names found and names allowed |
| `model_called` | 1 | Call number, tokens if available |
| `run_finished` | 1 | Reason, counters, elapsed time |
| `policy_decision` | 2 | Tool, allow/ask/deny, reason |
| `tool_started` | 2 | Tool and redacted arguments |
| `tool_finished` | 2 | `ok`, count or error code, duration |
| `limit_reached` | 2 | Which limit and its value |
| `verification_finished` | 2 | Kind: `grounding`, later `trip` (6) and `booking` (7); result |
| `state_changed` | 3 | Field, old and new value |
| `skill_loaded` | 4 | Skill name |
| `rate_limit_wait` | 4 | Seconds waited and which per-minute limit |
| `preference_changed` | 4 | Key, saved or forgotten |
| `mode_selected` | 5 | `react` or `plan_execute` |
| `plan_created` | 5 | Task kinds |
| `task_updated` | 5 | Task and status |
| `replan_started` | 6 | Replan number and violations |
| `approval_requested` | 7 | Approval ID, flight, price, expiry |
| `approval_resolved` | 7 | Approved, denied, expired or rejected |
| `retry_scheduled` | 8 | Tool, attempt, reason |
| `write_uncertain` | 8 | Request ID and lookup result |

## 11. Configuration

| Variable | Default | Use |
| --- | --- | --- |
| `OPENAI_API_KEY` | none | The Groq key. The `OPENAI_` names stay because the OpenAI packages read them |
| `OPENAI_BASE_URL` | `https://api.groq.com/openai/v1` | Model API address |
| `OPENAI_MODEL` | `openai/gpt-oss-120b` | Model name |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT` | `true`, none, `travel-companion`, unset | Tracing |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | none | Evaluation runs only |
| `LANGFUSE_BASE_URL` | `https://cloud.langfuse.com` (EU) | Must match the region of the Langfuse account, for example `https://us.cloud.langfuse.com` |
| `MCP_SERVER_PYTHON` | `mcp/.venv/bin/python` | Python that runs the servers |
| `TRAVEL_REACT_MAX_MODEL_CALLS`, `TRAVEL_REACT_MAX_TOOL_CALLS`, `TRAVEL_REACT_MAX_SECONDS` | 8, 10, 60 | ReAct limits |
| `TRAVEL_PLAN_MAX_MODEL_CALLS`, `TRAVEL_PLAN_MAX_TOOL_CALLS`, `TRAVEL_PLAN_MAX_SECONDS`, `TRAVEL_PLAN_MAX_REPLANS` | 24, 32, 120, 2 | Plan limits |
| `TRAVEL_MODEL_REQUESTS_PER_MINUTE`, `TRAVEL_MODEL_TOKENS_PER_MINUTE`, `TRAVEL_MODEL_REQUESTS_PER_DAY`, `TRAVEL_MODEL_TOKENS_PER_DAY` | 10, 8000, 100, 200000 | Provider rate limits. The gateway waits before a call that would pass a per-minute limit and stops at a daily one |
| `TRAVEL_APPROVAL_TTL_SECONDS` | 300 | Approval expiry |
| `TRAVEL_FAULT` | unset | Phase 8 tests: `read_timeout_once`, `book_timeout_after_write` |

The harness sets `TRAVEL_DATASET_DIR` and `TRAVEL_ALLOW_BOOKING_MUTATIONS` for the server processes. It removes any inherited value of the second one, so a stray shell setting cannot enable bookings.

CLI options: `--user U001`, `--reset`, and from Phase 6 `--seed-candidate premium`. Chat commands: `/quit`, and from Phase 7 `/approve` and `/deny`.

## 12. Session checkpoints

| Checkpoint | After | Must work on its own |
| --- | --- | --- |
| Session 1 | Phase 4 | Grounded search, follow-up, selection, saved preference in a new session, policy question. No booking possible. |
| Session 2 | Phase 8 | Verified trip within ₹25,000, one approved and verified mock booking, recovery and limits. |

Each phase also ends with a git commit. Saving a pending approval across restarts is an optional extension and is not planned. A demo deployment depends on a prepared environment and is not planned either.

## 13. Design rule for extending it

Add a capability by adding a tool to a server and a line to `allowlist.json`, plus a policy rule if it can change anything. It must use the existing dispatch path, budget, events and state. If a feature needs a second path to a tool, change the design first. If no requirement needs a component, do not add it.
