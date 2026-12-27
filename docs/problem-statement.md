# Problem statement: AI Travel Companion

Build Hours: End-to-End AI Agent Harness  
Project: AI Travel Companion | Two 2-hour, instructor-led builds

You generate these in Phase 0: [architecture.md](architecture.md) · [implementationPlan.md](implementationPlan.md)

## 1. Project objective

Build an AI Travel Companion for a simulated online travel company. Customers use one conversational assistant to discover flights, compare options, manage a simulated booking and plan a complete short holiday. The company bears the model usage cost; the assistant must remain within its travel domain, use relevant context, ground responses in the supplied inventory and avoid unauthorized actions.

**Learning objective:** Engineer the harness around the same LLM and tools. Students should be able to distinguish what the model decides, what the harness enforces, and what the external MCP server executes.

### Target users

- Travelers searching for suitable flights and comparing fares according to their dates, budget and timing preferences.
- Travelers planning a short holiday with a total budget, personal preferences and multiple dependent requirements.
- The travel company, which needs controlled costs, reliable booking behavior and evidence for debugging.

### What the agent should achieve

For simple requests, return grounded flight options efficiently through a ReAct tool loop. For complex requests, create an explicit plan, execute tasks, maintain progress and validate the itinerary against the user's constraints. The user must be able to understand the answer, approve any simulated booking, and receive an honest explanation when no valid option exists.

## 2. Functional requirements and acceptance criteria

The following are the product requirements for the completed application. The examples are representative test queries, not hardcoded conversations. The same model, MCP infrastructure and interface remain in use across both build sessions.

| Capability | Example customer request | Acceptance criteria |
| --- | --- | --- |
| Flight discovery | Find BLR–GOI flights under ₹7,000. | Uses inventory tools; returns eligible flight IDs, times and actual fares. No invented options. |
| Conditional search | Morning preferred; afternoon is acceptable. | Respects hard budget and searches permitted alternatives when needed. |
| Follow-up context | What about the next day? | Retains route and budget while updating the requested date; explicit new values override old ones. |
| Structured state | Select the second flight. | Stores the exact selected record ID; later references resolve to the correct option. |
| Persistent memory | Remember my home airport is Bengaluru. | Explicit preference persists across new sessions for the same user only; can be forgotten. |
| Skills | Explain cancellation policy for my selected flight. | Loads relevant procedure when needed; retrieves actual policy and does not invent charges. |
| Complex itinerary | Plan a three-day Goa trip under ₹25,000. | Produces an explicit task plan and itemized, grounded itinerary; accounts for all required categories. |
| Simulated booking | Book my selected flight. | Displays exact itinerary/price, obtains approval, creates one authorized mock record and verifies it. |

## 3. Agent operating policies and guardrails

Travel discovery and itinerary planning are read-only by default. Booking is a separate consequential operation. The model may propose actions; the application must independently decide whether they are valid, authorized and safe to execute.

| Guardrail / policy | Enforcement strategy | Acceptance criteria |
| --- | --- | --- |
| Domain scope | Travel-specific system instructions; optional input classifier; expose travel tools only. | Unrelated requests are declined or redirected; unrelated capabilities are unavailable. |
| Argument validation | Schema and deterministic business rules before execution. | Invalid dates, airport codes, passenger counts or reversed return dates are rejected before the tool runs. |
| Hard limits | Run-wide counters, timeout and bounded replanning. | Impossible or repeated searches stop within configured bounds; report partial result or infeasibility. |
| Capability restriction | Tool allowlist per execution mode; enforce at dispatch. | Planner cannot invoke booking writes. Unknown or prohibited tools are blocked. |
| Prompt injection | Treat retrieved content as untrusted data; independent policy checks and scoped tools. | Synthetic external text requesting a policy bypass cannot authorize a write or expose another user's data. |
| Authentication / authorization | Demo identity bound to session; ownership and action policy enforced in backend. | A user cannot view or mutate another user's reservation even if the model requests it. |
| Human approval | Pause consequential actions; bind consent to exact approved action. | No write before approval; reject/expired/duplicate approvals do not create unauthorized bookings. |
| Privacy and memory | Store only requested relevant preferences; redact trace payloads. | No cross-user preference leakage, credentials or sensitive identity data in traces. |

### Execution budget

Use configurable limits on model calls, tool calls, elapsed time and replans. Example workshop configuration: a simple ReAct run may use at most 8 model calls, 10 tool calls and 60 seconds; a complex plan may use at most 24 model calls, 32 tool calls, 120 seconds and 2 replans. These are proposed demo defaults, not measured production budgets. A shared run budget applies to nested executor calls. Demonstrate a deliberately smaller limit in a controlled runaway-search test.

### Permission policy

| Tool / action | Policy |
| --- | --- |
| Flight, hotel, activity and cost search | Allow within scope and valid arguments |
| Flight or cancellation policy details | Allow for valid public fixture records or authorized booking |
| Booking lookup | Allow only for current user's booking |
| Simulated booking | Ask for explicit confirmation, then verify |
| Cancellation / refund mutation (if supported) | Denied for this exercise unless separately implemented with an approval gate |
| Unregistered or unauthorized operation | Deny |

Approval must bind the authenticated demo user and session to the exact flight, displayed price, passenger selection and action. It is single-use and expires. Recheck fare, inventory and ownership before executing; ask again if meaningful details change. A provider timeout is an uncertain result: look up the booking before retrying or claiming success. The backend must reject invalid or unauthorized writes even if the assistant proposes them.

## 4. Verification, observability and recovery

| Requirement | Acceptance criteria |
| --- | --- |
| Tool-level verification | Confirm booking exists in authoritative mock store with correct user, flight, price and status before reporting success. |
| Goal-level verification | Compute itemized total from source records; verify dates, nights and required categories. Reject hard budget violations. |
| Qualitative review (optional) | Evaluate itinerary pacing and preference alignment with a rubric; cannot override hard failures. |
| Observability | LangSmith shows model/tool runs; actual application events capture loaded skill, state changes, policy decisions, verification, tokens when available and termination. |
| Recovery | Retry transient read failures within budget; replan when a candidate is infeasible; if status of a write is uncertain, verify before retry or human handoff. |
| Checkpoint / resume (optional extension) | Persist pending approval and relevant task state; resume only for the correct user and revalidate details. |

## 5. Reference customer journeys and demo data

Use the existing mock MCP servers and synthetic datasets; do not build or replace them during class. Inventory is mock. Dates follow the live `Asia/Kolkata` calendar: outbound flights today, tomorrow, and the return day, with the three-day trip running from today through the return day. Use one live clock everywhere. Do not freeze “now” on an older workshop date.

### Journey A — Simple flight discovery and simulated booking

“Find me flights from Bengaluru to Goa today under ₹7,000. I prefer morning flights, but afternoon is okay if necessary.” The morning option is ₹8,000 and exceeds the budget; the available afternoon option is ₹5,000. Tomorrow has the same pattern. A valid broad search or multiple narrower searches may reach the same answer.

“What is the cancellation policy of that flight?” Load the appropriate skill when relevant and retrieve the actual policy from the supplied tool/data. “Book the cheaper flight.” Show the proposed flight and exact price, wait for explicit approval, then verify the simulated booking. Denying approval must create no booking.

### Journey B — Personalization and complex itinerary

“Remember Bengaluru as my home airport and that I prefer beach holidays and comfortable hotels.” Start a new session with the same demo user. “Plan a three-day Goa trip starting today, one traveler, within ₹25,000 including return flights, two hotel nights, food, activities and local transportation.” Retrieve relevant preferences and plan the trip without purchasing anything.

| Fictional expense | Premium candidate | Alternative candidate |
| --- | ---: | ---: |
| Outbound flight (afternoon) | ₹5,000 | ₹5,000 |
| Return flight | ₹5,000 | ₹5,000 |
| Accommodation (2 nights) | ₹12,000 | ₹7,000 |
| Food | ₹3,000 | ₹3,000 |
| Activities | ₹1,500 | ₹1,500 |
| Local transportation | ₹1,500 | ₹1,500 |
| **Total** | **₹28,000** | **₹23,000** |
| Budget: ₹25,000 | Fail: ₹3,000 over | Pass: ₹2,000 under |

The deliberately over-budget candidate totals ₹28,000; choosing the alternative hotel produces ₹23,000. The agent may choose the cheaper hotel immediately. Use the seeded over-budget candidate to demonstrate deterministic rejection and bounded replanning; never invent a failed live run.

## 6. Build milestones

**Session 1 — Make the agent capable**  
Start from the ready local MCP server. Build a working LangChain ReAct agent using OpenAI, tool discovery and LangSmith tracing. Extend it with session history, context selection, structured task state, persistent preferences and dynamic skill loading. The final demonstration is a grounded flight search and personalized follow-up; booking writes remain disabled until approval enforcement is implemented.

**Session 2 — Handle complex tasks and make the agent dependable**  
Reuse the same model, registry, tools and state to add a LangGraph Plan and Execute strategy. Validate the candidate itinerary, replan within a bounded budget, demonstrate deterministic guardrails, approval and verified simulated booking, and recover from a transient read failure. Finish with a working demo deployment if the pretested environment is available.

## 7. Deliverables, scope and definition of done

### Technology and deliverables

- Claude Code is the development assistant. LangChain provides the ReAct loop; LangGraph provides the complex task workflow. Use OpenAI APIs, the official MCP SDK or compatible adapter, and LangSmith tracing from the first working run.
- Existing local MCP server(s), synthetic data and reset fixtures are prepared before class. The harness discovers advertised tool metadata and registers only approved tools. Use the CLI as the demo surface. Printed events and LangSmith are the inspector. No UI is required.
- One shared typed state/context service, per-user durable preference store, skill registry, policy gate and deterministic verifier. Two orchestration modes use the same execution controls.
- A small targeted evaluation dataset, observed trace reports and working Git checkpoint per phase. A preconfigured demo deployment uses mock data, protected access and no real transactions.

### Out of scope

Real fares, payments, production identity systems, passenger identity documents, live bookings, vector databases, supervisor/subagents, parallel execution and production-scale deployment. Do not modify the existing MCP contract to make an evaluation pass. Skills guide execution but cannot grant permissions.

### Final acceptance

The agent passes targeted checks for search grounding, context/state, cross-session memory, skill loading, plan completion, budget verification, hard limits, authorization, recovery and trace visibility. Any unauthorized or duplicate booking write is a critical failure. Show evidence from actual tool results, state changes and verification; keep unimplemented or untested capabilities explicitly marked. A polished answer alone does not constitute a pass.

## Workshop runtime contract

These rules sit beside the product requirements so the live build does not mix clocks or skip evidence.

1. One live clock, current `Asia/Kolkata` time, is injected into context, date parsing, past-date checks, booking timestamps and approval expiry.
2. The model proposes. The harness decides. MCP executes. The mock store is the source of truth.
3. Booking writes stay disabled until the approval phase.
4. A phase is done only when the demo query, trace and store evidence match. A fluent reply is not a pass.
5. Fixture rupee totals in section 5 are the class contract. The prepared servers and seed live in [`mcp/`](../mcp/README.md). Do not change the MCP contract during class to force a pass.
