> **Superseded by `PLAN.md`.** Kept as history only. Build from `PLAN.md`, `GLOSSARY.md` and `docs/adr/`.

# Handoff: Fleet Disruption Response (Durable Agents Hackathon)

Starting brief for a coding agent. **Start with §0: it defines the 3-hour MVP scope and the split between two parallel agents, and it wins wherever later sections describe more than the MVP.** It sums up the design decisions made so far. Items marked **VERIFY** are assumptions to check against current docs before relying on them. Tech stack and install steps are in §13. The demo front end (map, agent pipeline, crash and resume view) is in §14. **Submission and judging requirements are in §16; the README and reviewer path are deliverables, not afterthoughts.** Reliable kill timing for the demo is in §17.

---

## 0. 3-hour MVP plan (two coding agents in parallel)

### Scope

**In:**
- Seeded day: ~30 orders **pre-assigned** to 6 trucks by the seed script, with routes (§5). No Planner agent.
- Fleet simulator moving trucks on an SVG map; deliveries tick off (§15).
- **Fixed incident:** T7 breakdown at `INCIDENT_AT_S`, or on a button (§15). No random incidents.
- `disruption_workflow` on Diagrid: Triage → Re-planner ×N → approval → Dispatcher, with duplicate-safe commits (§4, §6).
- Paced re-plans and the armed kill (§17.2–17.4), kill/restart, recovery report (§16.2).
- Front end: map + pipeline chips + counters + controls (§14), fed by the event stream.
- README in the judges' structure, demo video, secret scan, submission (§16).

**Time-boxed:** Nasiko tracing, 30 minutes max; fall back to local token counters (§8).

**Out (stretch only after submitting):** Planner agent, random incidents and road closures, side-by-side plain CrewAI view (one sentence in the README instead), LLM stub, `rehearse.sh`, vector search over past incidents, stale-proposal retry.

### Processes (3 + infra)
1. **Worker** (Agent A): CrewAI + Dapr workflow + Relate. The one you kill.
2. **Ops server** (Agent B): FastAPI with SSE, chaos endpoints, fixed incident, and the simulator loop. Never killed.
3. **Web** (Agent B): Vite + React page.
4. Infra: Redis (from `dapr init`), Dapr sidecar, optionally Nasiko.

### Contracts both agents build against (agree these first)
- **Event schema** (§14.2) on Redis Stream `fleet-events`. Live truck state in Redis hash `fleet-live`.
- **`data/snapshot.json`** written by Agent A's seed script; read by the ops server and web. Shape: `{locations:[{id,x,y}], roads:[{from,to,km}], vehicles:[{id,color,route:[locId…], stops:[orderId…]}], orders:[{id,location,vehicle,priority}]}`. Agent A commits a hand-written sample in the first 15 minutes so Agent B isn't blocked.
- **Worker API** (Agent A, port 8000): `POST /incidents` `{vehicle_id, type, position}` → `{run_id}`; `POST /runs/{run_id}/approve`; `GET /runs/{run_id}`; `GET /health`.
- **Ops server API** (Agent B, port 8100): `GET /events` (SSE), `POST /incident`, `POST /chaos/arm`, `POST /chaos/kill`, `POST /chaos/restart`, `POST /approve`, `POST /reset`.
- **Worker PID** in `run/worker.pid`; worker start command in `scripts/start_worker.sh` (used by `make run` and `/chaos/restart`).
- **Ownership:** Agent A owns `graph/`, `tools/`, `agents/`, `workflow/`, `api/`, `events/publisher.py`, `scripts/` (except `start_ops.sh`). Agent B owns `ui_server/`, `simulator/`, `web/`, `README.md`, `docs/`. Neither edits the other's folders; changes to a contract go through you.

### Timeline

| Time | Agent A: worker and durability | Agent B: ops server, simulator, front end | You |
|---|---|---|---|
| 0:00–0:15 | Repo skeleton, `pyproject.toml`, `.gitignore`, sample `snapshot.json`, event publisher stub | Read contracts; scaffold `ui_server/` and `web/` | `dapr init`, Docker, keys in `.env`; start Nasiko in the background |
| 0:15–0:45 | **Spike:** Relate file DB + Cypher round-trip; Diagrid CrewAI quickstart running locally | Ops server: SSE from the Redis stream, chaos kill/restart via PID file | Confirm both spikes; decide fallbacks if either fails |
| 0:45–1:45 | Seed (pre-assigned orders, routes, snapshot), queries, tools, Triage/Re-planner/Dispatcher agents, `disruption_workflow`, duplicate-safe dispatch, events + heartbeat | Simulator loop + fixed incident; web: SVG map from snapshot, moving trucks, pipeline chips, counters, controls. Then Nasiko wiring (30 min box) | Review PRs; run pieces as they land |
| 1:45 | **Feature freeze.** Only integration and fixes from here | Same | First full end-to-end run |
| 1:45–2:15 | Re-plan pacing, armed-kill support (events with N and k), restart, `recovery_report.py` | Connect armed kill and approve; worker online/offline from heartbeat; README sections 1–5 | Fix contract mismatches |
| 2:15–2:45 | Bug fixes only | README evidence, retries, credits; screenshots without secrets | Rehearse 3 times, record the video (§16.5) |
| 2:45–3:00 | — | — | Secret scan, push public repo, fill the form, **Submit for judging**, check the receipt |

**Fallbacks if a spike fails:**
- Relate's Python package won't install: use the wheel from relatedb.ai. If still stuck after 15 minutes, keep the graph in-process with `networkx` for the demo and say so in the README. Relate is a sponsor tool, so keep trying in the background.
- Diagrid multi-agent wiring fights back: run each agent inside a plain Dapr workflow activity (`dapr-ext-workflow`) with the `diagrid` package still used for the CrewAI runner where it works. The durability story is the same.
- Nasiko doesn't ingest traces within 30 minutes: drop it from the demo, keep local counters, mention it as partial in the README.

### Starting prompt for Agent A (paste into the first coding agent)
> Read `HANDOFF.md`, starting with §0. You are Agent A and own the worker: `graph/`, `tools/`, `agents/`, `workflow/`, `api/`, `events/publisher.py`, `scripts/`. Build in this order: (1) repo skeleton, `pyproject.toml` (§13), `.gitignore`, and a hand-written sample `data/snapshot.json` matching the §0 contract, committed within 15 minutes; (2) spike Relate (file-backed `.rl`, one Cypher round-trip) and the Diagrid CrewAI quickstart, and report results before going further; (3) seed script with ~30 orders pre-assigned to 6 trucks (T7 gets 6–8), routes via Dijkstra, writing both the graph and `snapshot.json` (§5); (4) queries and tools (§5); (5) Triage, Re-planner and Dispatcher agents (§3); (6) `disruption_workflow` with fan-out and approval wait, deterministic orchestrator, duplicate-safe dispatch via `MERGE` and the outbox (§4, §6); (7) worker API from the §0 contract, events and 1-second heartbeat to Redis Stream `fleet-events` (§14.2), never emitting from the orchestrator while replaying; (8) demo-mode pacing (§17.2) and `scripts/recovery_report.py` (§16.2). Do not touch `ui_server/`, `simulator/` or `web/`. Never commit secrets. Stop adding features at 1:45 after start; fix only.

### Starting prompt for Agent B (paste into the second coding agent)
> Read `HANDOFF.md`, starting with §0. You are Agent B and own the ops server and front end: `ui_server/`, `simulator/`, `web/`, `README.md`, `docs/`. Agent A is building the worker in parallel and will commit a sample `data/snapshot.json` early; build against the §0 contracts and the §14.2 event schema, not against Agent A's code. Build in this order: (1) FastAPI ops server on port 8100 that tails Redis Stream `fleet-events` from the start and serves it as SSE at `GET /events`; (2) chaos endpoints: kill via `run/worker.pid` with `kill -9`, restart via `scripts/start_worker.sh` and wait for the worker's `/health`, plus the armed kill with `k = clamp(round(N × 0.6), 1, N − 1)` and a 700 ms delay (§17.3); (3) simulator as an asyncio task in the same process: move trucks along snapshot routes, publish `vehicle_position` and `order_delivered`, keep live state in Redis hash `fleet-live`, fire the fixed T7 breakdown at `INCIDENT_AT_S` or on `POST /incident`, then call the worker's `POST /incidents` and retry until it answers (§15); (4) Vite + React + TypeScript page: SVG map from the snapshot with moving trucks, pipeline chips derived from events with the states in §14.3, counters, controls, worker online/offline from the heartbeat (§14); (5) Nasiko wiring, time-boxed to 30 minutes (§8); (6) README in the §16.4 structure. Do not touch Agent A's folders. Never commit secrets. Stop adding features at 1:45 after start; fix only.

---

## 1. Hackathon requirements (must-haves)

- Build an agent or workflow with **CrewAI**.
- Use **Relate by Neo4j** (an open-source graph database that runs inside your process, written in Rust, queried with Cypher, with vector search; launched Nov 11, 2026).
- Make it durable with **Diagrid** (Dapr Workflows / Catalyst). **Required for eligibility.**
- Trace it with **Nasiko** (an open runtime for agents: tracing, tool calls, token usage).
- **Live demo has to answer three questions:**
  1. What did you build?
  2. What went wrong? (Interrupt it mid-run.)
  3. What happened next? Use the Nasiko trace to compare actions, tool calls and tokens before and after the interruption: where it resumed, what progress it kept, what it ran again.

---

## 2. Concept

**Fleet Disruption Response.** The demo runs in three phases:
1. **Start of day:** the seed script loads ~30 orders already assigned to 6 trucks, with routes. (No planning agent in the MVP; see §0.)
2. **Operating:** a fleet simulator moves trucks along their routes and marks orders delivered. At a **fixed time** (or on a button press), a **fixed incident** fires: Truck 7 breaks down.
3. **Disruption response:** agents work out which undelivered orders are affected (multi-hop graph query), re-plan each one onto another vehicle, wait for a human to approve, then commit the new assignments and notify drivers. **This is the workflow that gets interrupted.**

**Why this framing instead of "AI fleet management":**
- It's a **bounded run** (start → steps → done), so "stopped at step 5 of 9, finished 6–9" is easy to show. A continuous monitoring loop isn't.
- It has **real side effects** (dispatching a truck, notifying a driver). The key message: **a crash must never send the same truck to two jobs.**
- It covers three of the hackathon's suggested categories: surviving a crash, waiting for a human, and a team of agents handing off work.

**Design rule:** deterministic work (routing, status lookups, traffic) is a **tool**, not an agent. Shortest path is Dijkstra in Python, never the LLM.

---

## 3. Agents (CrewAI)

| # | Agent | Workflow | Job | Tools | Output |
|---|---|---|---|---|---|
| # | Agent | Job | Tools | Output |
|---|---|---|---|---|
| 1 | **Incident Triage** | Read the incident, find which **undelivered** orders are affected, set priorities | `blast_radius(incident_id)`, `live_status(vehicle_id)`, `similar_incidents(desc)` (vector search; optional) | List of affected orders with priority and deadline |
| 2 | **Re-planner** | Propose a new vehicle and route for **each** affected order (one run per order, in parallel) | `candidate_vehicles(order_id)`, `shortest_path(from,to)`, `traffic(segment)` | Proposed assignment per order, with reasons |
| — | **Human approval gate** (not an agent) | Workflow waits for an `approve` event (button or API) | — | Approved / rejected |
| 3 | **Dispatcher** | **The only component that commits re-assignments.** Re-checks each proposal is still valid (vehicle active, capacity left, traffic), commits it, and notifies drivers. Rejects stale proposals and sends those orders back to be re-planned. | `assign(order_id, vehicle_id)`, `notify_driver(...)` via outbox | Committed `Decision` nodes and `Notification`s |

**Rule: propose vs commit.** The Re-planner only proposes; it never writes `ASSIGNED_TO`. The Dispatcher is the single writer of re-assignments. The initial assignments come from the seed script (§5), not an agent. That keeps one duplicate-safe commit path to build and test (§6).

There is no customer-messaging agent. Driver notifications are handled by the Dispatcher through the outbox.

**Stretch (not in the 3-hour MVP):** a Planner agent that proposes the initial assignment of all orders, committed by the same Dispatcher through a separate `planning_workflow`. If added later, it shares tools and code with the Re-planner.

---

## 4. Workflow (Dapr Workflow)

One durable workflow:

```
disruption_workflow:   Incident → Triage → Re-planner ×N (fan-out) → [wait: human approval] → Dispatcher (commit)
                                                ↑ crash #1                   ↑ crash #2            ↑ crash #3
```

Implementation notes:
- The **orchestrator function must be deterministic.** No LLM calls, no I/O, no `datetime.now()` or random values in the orchestrator. All LLM and tool work goes in **activities**.
- Activities: `triage_activity` → `replan_order_activity` ×N (fan-out with `when_all`) → `wait_for_external_event("approval")` → `dispatch_order_activity` ×N. It's started by the fixed incident (§15) through the worker API.
- If `dispatch_order_activity` rejects a stale proposal, the orchestrator schedules one more `replan_order_activity` for that order, then dispatches again (cap at 2 retries). Nice-to-have; skip if short on time.
- Each activity updates its `Step` node in the graph (`running` → `done`) so progress is visible.
- Diagrid's `DaprWorkflowAgentRunner` (from `diagrid[crewai]`) wraps **one** CrewAI agent and turns each tool call into a durable activity. Multi-agent handoffs will probably need a **custom Dapr workflow** that calls each agent from an activity or child workflow. **VERIFY** against the current Diagrid docs and quickstarts (`catalyst-quickstarts/agents/crewai`).
- Durability guarantee: completed activities are not re-run. **An activity that was running at crash time will run again** (at-least-once). Every side-effecting activity must therefore be safe to run twice (see §6).

---

## 5. Graph model (Relate)

One Relate database, **file-backed `.rl` file, not memory-only.** Relate runs inside your process, so a kill wipes any memory-only data along with it.

### World graph (current state)
```
(:Incident {id, type, desc, embedding})-[:AFFECTS]->(:Vehicle)   // or (:Location)
(:Driver {id, shift_end})-[:DRIVES]->(:Vehicle {id, capacity_kg, load_kg, status})
(:Driver)-[:CERTIFIED_FOR]->(:CargoType {name})
(:Vehicle)-[:AT]->(:Location {id})
(:Location)-[:ROAD {km, base_min, congestion}]->(:Location)
(:Order {id, weight_kg, window_end, priority})-[:REQUIRES]->(:CargoType)
(:Order)-[:ASSIGNED_TO]->(:Vehicle)
(:Order)-[:DELIVER_TO]->(:Location)
(:Order)-[:PICKUP_AT]->(:Depot {id})-[:LOCATED_AT]->(:Location)
```

### Decision graph (record of what the agents did)
```
(:Run {id})-[:HAS_STEP]->(:Step {name, status})-[:PRODUCED]->(:Decision {id, vehicle_id, eta, reason})
(:Decision)-[:BASED_ON]->(:Order)
(:Decision)-[:NOTIFIED]->(:Notification {id, recipient, status})
```

### Key queries

Blast radius (Triage):
```cypher
MATCH (i:Incident {id:$iid})-[:AFFECTS]->(v:Vehicle)<-[:ASSIGNED_TO]-(o:Order)
RETURN o.id, o.priority, o.window_end ORDER BY o.priority DESC
```

Candidate vehicles (Re-planner):
```cypher
MATCH (o:Order {id:$oid})-[:REQUIRES]->(c:CargoType)
MATCH (d:Driver)-[:CERTIFIED_FOR]->(c), (d)-[:DRIVES]->(v:Vehicle {status:'active'})
WHERE v.capacity_kg - v.load_kg >= o.weight_kg AND d.shift_end > $now
MATCH (v)-[:AT]->(loc:Location)
RETURN v.id, loc.id
```
Routing: pull the `ROAD` subgraph and run Dijkstra in Python with weight `km * congestion`. **VERIFY** whether Relate supports Cypher shortest-path syntax; Python is the fallback either way.

Idempotent commit (Dispatcher):
```cypher
MATCH (o:Order {id:$oid}), (v:Vehicle {id:$vid})
MERGE (dec:Decision {id:$run_id + ':' + $oid})
  ON CREATE SET dec.vehicle_id = $vid, dec.reason = $reason
MERGE (dec)-[:BASED_ON]->(o)
WITH o, v, dec
OPTIONAL MATCH (o)-[old:ASSIGNED_TO]->(:Vehicle)
DELETE old
MERGE (o)-[:ASSIGNED_TO]->(v)
```

Progress check for the demo (after a crash):
```cypher
MATCH (:Run {id:$rid})-[:HAS_STEP]->(s:Step)
OPTIONAL MATCH (s)-[:PRODUCED]->(d:Decision)
RETURN s.name, s.status, count(d) AS decisions
```

### Seed data (deterministic script, no LLM calls)
- About 25 locations, 40 roads (rough grid)
- 6 vehicles, 6 drivers, 2 depots, 3 cargo types
- About 30 orders, **already assigned** by the seed script with a simple greedy rule (nearest vehicle with spare capacity and a certified driver), written as `ASSIGNED_TO`. Each truck gets an ordered stop list and a route (list of `Location` ids) computed with Dijkstra at seed time.
- **Truck 7 gets 6–8 orders**, so the fixed incident (§15) affects a good number of undelivered orders.
- 3–4 past incidents with embeddings for the vector search (optional; skip if short on time)
- `Location` nodes carry `x`, `y` for the SVG map
- The seed script also writes `data/snapshot.json` (locations, roads, vehicles, orders, assignments, routes) for the simulator and UI, so they never open the Relate file.
- `make reset` re-runs the seed from scratch (fast and deterministic) and clears the Redis stream and live state.

---

## 6. Making repeated work safe (critical)

- Every `Decision` gets a **deterministic ID** (`run_id:order_id`) and is written with `MERGE`, never `CREATE`.
- Notifications go through an **outbox**: a `Notification` node with deterministic ID `decision_id:recipient`. A sender only sends rows with `status='pending'` and marks them `sent`. Running twice produces one message.
- The Dispatcher **re-checks freshness** before committing (vehicle still active? congestion changed?), since the world may have changed while the process was down.

---

## 7. Demo script: three interruptions

Use a **hard kill** (`kill -9 <pid>` or `docker kill`), not Ctrl-C. Add a `DEMO_SLOW_MS` env var (sleep per activity) so kill timing is controllable on stage.

| # | When | What to show |
|---|---|---|
| A | During the Re-planner fan-out, after *k* of *N* finished (*N* = affected orders in this scenario; *k* ≈ 60% of *N*, see §17.3) | Restart, and only the *N − k* unfinished re-plans run. Nasiko trace: re-run tokens ≈ (N − k)/N of the original, not all of it. |
| B | While waiting for human approval | Process down for ~1 min, restart, click Approve, workflow continues. Variation: approve while down. |
| C | During dispatch | Be honest: the step that was running **re-runs**. Show the graph: no duplicate `ASSIGNED_TO`, no duplicate `Notification`. |

**Control run:** the same crash with plain CrewAI (no Diagrid). It restarts from zero, spends tokens again, and dispatches twice. End the demo with a table comparing the two:

| | Plain CrewAI | CrewAI + Diagrid |
|---|---|---|
| Tokens spent | | |
| Tool calls repeated | | |
| Duplicate dispatches | | |

---

## 8. Tracing (Nasiko)

- Nasiko routes agent-to-agent traffic through its gateway and traces with OpenTelemetry.
- **VERIFY early (biggest integration risk):** Nasiko reportedly expects agents that speak **A2A spec v1.0 exactly**. The CrewAI service will likely need an A2A wrapper. Confirm how Nasiko ingests traces and token counts for a Dapr-hosted CrewAI app.
- **Fallback:** also log your own counters (tokens and tool calls per activity, tagged with `run_id` and `attempt`) so the before/after comparison works even if Nasiko integration is partial.

---

## 9. Suggested repo layout

```
fleet-recovery/
├── components/statestore.yaml      # Dapr state store (Redis)
├── graph/
│   ├── schema.cypher
│   ├── seed.py                     # deterministic seed data
│   └── queries.py                  # all Cypher in one place
├── tools/
│   ├── graph_tools.py              # blast_radius, candidate_vehicles, similar_incidents
│   ├── routing.py                  # Dijkstra over ROAD edges
│   ├── traffic.py                  # simulated congestion updates
│   └── outbox.py                   # idempotent notifications
├── agents/                         # triage.py, replanner.py, dispatcher.py
├── simulator/                      # truck movement + fixed incident (§15); runs inside the ops/UI server process
├── workflow/
│   ├── workflow.py                 # deterministic orchestrator
│   └── activities.py               # LLM and tool work
├── api/app.py                      # worker API: POST /runs, POST /runs/{id}/approve, GET /runs/{id}
├── events/publisher.py             # writes events + heartbeat to the Redis stream (see §14)
├── ui_server/app.py                # ops server (separate process): SSE /events, chaos, /incident, /approve; runs the simulator loop
├── web/                            # Vite + React + TypeScript front end (see §14)
├── a2a/                            # A2A wrapper for Nasiko
├── control/plain_crewai_run.py     # stretch: non-durable baseline (emits the same events, run_id prefixed "ctl-")
├── scripts/                        # reset.sh, chaos.sh (kill -9), demo.sh
│   ├── reviewer_demo.sh            # headless reproduction of the recovery (§16)
│   └── recovery_report.py          # prints the before/after table for one run_id (§16)
├── llm_stub/                       # stretch: deterministic fake LLM for keyless reproduction (§16)
├── docs/                           # architecture diagram, screenshots (no secrets)
├── README.md                       # structured for judges (§16)
├── LICENSE
└── .gitignore                      # .env, data/*.rl, run/, logs/
```

---

## 10. Build order (milestones)

1. **Spike the risky integrations (day one):** a Relate Python embedded file DB with a Cypher round-trip; the Diagrid CrewAI quickstart running locally; a trivial agent visible in the Nasiko dashboard.
2. Graph schema, seed and reset scripts, and `queries.py`, with tests for each query.
3. Tools (graph, routing, traffic, outbox) as plain Python with unit tests. Seed script with greedy pre-assignment and routes.
4. CrewAI agents using those tools: Triage, Re-planner, Dispatcher.
5. Dapr workflow: `disruption_workflow` (fan-out, approval wait, Step status writes; stale-proposal retry if time).
6. Worker API for starting workflows, approve and status.
7. Fleet simulator and incident generator (§15).
8. Nasiko tracing, plus your own token and tool-call counters.
9. Crash scripts and slow mode; rehearse demo A (B and C if time).
10. Control run without Diagrid, and the comparison table.
11. Reviewer path (§16) and reliable timing (§17): `recovery_report.py`, paced re-plans, armed kill, `reviewer_demo.sh`. (LLM stub and `rehearse.sh` are stretch.)
12. Front end (§14): event publisher and heartbeat first, then UI server with SSE and kill/restart, then the pipeline view, then the map, then the side-by-side control view.
13. README, demo video, secret scan, submit (§16). Submit early; resubmit before the deadline if things improve.

## 11. Done when

- After `make reset`, the seeded trucks drive their routes on the map and deliveries tick off.
- The fixed incident fires at `INCIDENT_AT_S` (or on the button) and starts `disruption_workflow` automatically.
- A full disruption run completes end to end: affected undelivered orders re-planned, approved and committed.
- Demo A: after a kill mid-fan-out, the restart re-runs only the unfinished re-plans (shown in the trace).
- Demo B: a kill during the approval wait, then restart and approve, completes the run.
- Demo C: a kill during dispatch produces zero duplicate assignments or notifications.
- The control run visibly repeats work and duplicates side effects.
- The graph resets to a clean state in under 10 seconds.
- A reviewer with Docker, uv, the repo and an LLM API key can run `scripts/reviewer_demo.sh` and get a recovery report showing the same run ID before and after, kept steps, retried steps and zero duplicate dispatches.
- The repo passes a secret scan and contains no keys, tokens or personal data.
- The UI stays up through a worker kill, shows "worker offline" within 3 seconds, and marks steps correctly as kept, interrupted or ran again after restart.

## 12. Backup ideas (if the concept changes)

Supply-chain disruption analyst (strongest graph fit) · flight-cancellation rebooking · on-call incident responder · KYC/ownership investigator · dungeon master with a world graph.

---

## 13. Tech stack and setup

### Stack

| Layer | Choice | Notes |
|---|---|---|
| Language | **Python 3.12** | Diagrid's quickstarts require 3.12 or 3.13. 3.12 is the safest for wheels. |
| Package manager | **uv** | One lockfile, fast installs; Diagrid's quickstarts use it. |
| Agents | `crewai` (1.15.x) | LLM provider via LiteLLM (OpenAI or Anthropic). |
| Durability | `diagrid[crewai]` + Dapr Workflows | Run locally with **Diagrid Catalyst** (`diagrid dev run`) or **OSS Dapr** (`dapr init`). Diagrid is required for eligibility, so use the `diagrid` SDK either way. |
| Workflow state | Redis | Created by `dapr init`, or managed KV in Catalyst. |
| Graph | `relate-db` (embedded, file-backed `.rl`) | Optional `relate` CLI for inspecting the file. **VERIFY:** that the wheel is on PyPI (one early report said download the `.whl` manually). |
| Routing | `networkx` | Dijkstra over the `ROAD` subgraph. |
| API | `fastapi` + `uvicorn` | Start run, approve, status. |
| A2A wrapper | `a2a-sdk` | **VERIFY:** it speaks A2A v1.0, which Nasiko requires. |
| Tracing | **Nasiko** (Docker Compose) + `opentelemetry-sdk`, `opentelemetry-exporter-otlp` | Route LLM calls through Nasiko's LLM Router (`OPENAI_BASE_URL`) so tokens are counted per hop. CrewAI pins OpenTelemetry (~=1.42), so let uv resolve; don't pin OTel yourself. |
| Testing | `pytest` | Unit tests for queries, tools, outbox. |
| Front end | Vite + React + TypeScript, SVG map (MapLibre GL optional), Server-Sent Events | See §14. Framer Motion optional for smoother truck motion. |
| Event bus | Redis Streams (`redis` Python client) | Reuses the Redis that Dapr already runs. |
| Containers | Docker Desktop / Docker Engine with Compose V2 | Needed by `dapr init` and Nasiko. |

### System prerequisites (once per machine)
```bash
# Docker with Compose V2 must already be installed and running
curl -LsSf https://astral.sh/uv/install.sh | sh                                   # uv
curl -fsSL https://raw.githubusercontent.com/dapr/cli/master/install/install.sh | bash   # Dapr CLI (OSS path)
# OR the Diagrid CLI (Catalyst path), per docs.diagrid.io, then: diagrid login
curl -sSfL https://relatedb.ai/install.sh | bash                                  # relate CLI (optional)
curl -fsSL https://registry.nasiko.com/r/nasiko/install | bash                    # nasiko CLI
```

### pyproject.toml (dependencies)
```toml
[project]
name = "fleet-recovery"
requires-python = ">=3.12,<3.14"
dependencies = [
  "crewai>=1.15",
  "diagrid[crewai]",
  "relate-db",
  "networkx",
  "fastapi",
  "uvicorn[standard]",
  "a2a-sdk",
  "opentelemetry-sdk",
  "opentelemetry-exporter-otlp",
  "python-dotenv",
  "redis",
  "sse-starlette",
]
[dependency-groups]
dev = ["pytest", "ruff"]
```

### Makefile (single entry point)
```make
setup:            ## one-time: python deps + local infra
	uv python install 3.12
	uv sync
	dapr init                       # or: diagrid login && diagrid project create ...
	./scripts/nasiko_up.sh          # clone Nasiko, cp .env.example .env, docker compose up -d
	cp -n .env.example .env || true
	uv run python scripts/verify_setup.py

reset:            ## re-seed the graph with pre-assigned orders + routes; clear events and live state
	uv run python -m graph.seed --reset && redis-cli DEL fleet-events fleet-live

incident:         ## fire the fixed incident now (same as the UI button)
	curl -s -X POST localhost:8100/incident

run:              ## start the workflow app with a Dapr sidecar
	dapr run --app-id fleet --resources-path ./components -- uv run uvicorn api.app:app --port 8000

chaos:            ## hard-kill the app mid-run
	./scripts/chaos.sh

ui:               ## ops server (UI server + simulator; survives worker kills) + web dev server
	uv run uvicorn ui_server.app:app --port 8100 &
	cd web && npm install && npm run dev

control:          ## non-durable baseline run
	uv run python -m control.plain_crewai_run

test:
	uv run pytest -q
```

### .env.example
```
OPENAI_API_KEY=            # or ANTHROPIC_API_KEY
OPENAI_BASE_URL=           # Nasiko LLM Router URL (VERIFY value from Nasiko dashboard)
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
RELATE_DB_PATH=./data/fleet.rl
DEMO_SLOW_MS=0
INCIDENT_VEHICLE=T7
INCIDENT_TYPE=breakdown
INCIDENT_AT_S=25          # seconds after trucks start; 0 = button only
SIM_SPEED=1.0
```

### scripts/verify_setup.py should check
1. Python version is 3.12.x.
2. `import crewai`, `from diagrid.agent.crewai import DaprWorkflowAgentRunner` succeed.
3. `import relate`; `relate.connect(RELATE_DB_PATH)` opens a file DB and a trivial Cypher query returns (**VERIFY** the query method name in the Relate Python API).
4. `dapr --version` works and the Redis container is running (or `diagrid whoami` succeeds).
5. Nasiko dashboard responds on `http://localhost:8080` and OTLP is reachable on `:4318`.
6. An LLM key is set and one tiny completion succeeds through `OPENAI_BASE_URL`.

Fail loudly with a one-line fix for each check.

---

## 14. Demo front end

Goal: a map where Truck 7 is driving, breaks down, and gets stopped by an incident, next to a live view of the workflow moving through the agents. When the worker is killed, the agents visibly freeze. After restart, the screen shows exactly what was kept, what was interrupted and what ran again.

### 14.1 Process split (most important)

The UI must survive the kill. If it's served by the process you kill, the screen goes blank.

```
[ Worker ]  CrewAI + Dapr workflows + Relate     ← the process you kill -9
     │  publishes events + heartbeat
     ▼
[ Redis Stream "fleet-events" ]
     ▼
[ Ops server ]  FastAPI: GET /events (SSE), POST /chaos/kill, POST /chaos/restart, POST /approve, POST /incident
                + simulator loop (asyncio task): truck movement + fixed incident (§15)
                keeps running while the worker is dead
     ▼
[ Browser ]  React: map + agent pipeline + counters
```

- **Worker:** publishes an event at every step start or finish, tool call and LLM call. Sends a `heartbeat` event every 1 s. Writes its PID to `./run/worker.pid`.
- **Ops server (UI server + simulator):** a separate process that never gets killed. Reads the Redis stream from the start (`XREAD` from `0`), so a browser refresh replays the whole run. Pushes events to the browser over SSE.
  - `/chaos/kill` runs `kill -9 $(cat run/worker.pid)`. The Kill button is a real kill, not an animation.
  - `/chaos/restart` restarts the worker with the same command as `make run`.
- **Approve:** the UI server forwards approval to the worker API (`POST /runs/{id}/approve`), which raises the Dapr external event. For the "approve while the worker is down" variation, raise the event through a Dapr sidecar that's still running, or queue it in the UI server and forward it on restart. **VERIFY** which works with the chosen Dapr/Catalyst setup: an event raised while the app is down should persist in the workflow state store.
- **Worker offline:** the browser marks the worker offline when no heartbeat arrives for 3 s. Never fake this state.

### 14.2 Event schema (one shape for everything)

```json
{ "run_id": "r-0142", "seq": 57, "ts": "2026-12-11T14:05:12Z", "type": "step_completed",
  "agent": "replanner", "step": "replan:O4", "attempt": 1,
  "tokens_in": 640, "tokens_out": 260, "tool": null, "trace_id": "…", "data": {} }
```

Types: `workflow_started` (data: `workflow` = `disruption`, `total` = N), `incident`, `step_started`, `tool_call`, `llm_call`, `step_completed`, `approval_requested`, `approved`, `dispatch_committed` (data: `order_id`, `vehicle_id`, `route` as a list of `Location` ids), `proposal_rejected`, `vehicle_position` (from the simulator), `order_delivered` (from the simulator), `vehicle_status`, `heartbeat`.

Rules:
- `attempt` comes from the `Step` node in the graph. Increment it when a step starts and it was already `running` (meaning the previous attempt was interrupted).
- Dapr replays the orchestrator from history on restart. **Only emit events from orchestrator code when `ctx.is_replaying` is false.** Otherwise replay produces duplicate "started" events that look like repeated work.
- Events from activities are fine as they are. An activity only runs again if it really is running again.
- Include `trace_id` so each step in the UI can link to its span in Nasiko.

### 14.3 Deriving step states in the browser

| State | Rule | Look |
|---|---|---|
| Pending | No events yet | Gray |
| Running | `step_started` without `step_completed` and worker online | Blue, pulsing |
| Done | `step_completed`, attempt 1, no crash since | Green |
| Kept | Completed before the last crash, no new `step_started` after restart | Green with "kept" tag |
| Interrupted | Started but not completed when the heartbeat stopped | Red, struck through |
| Ran again | `step_started` with `attempt >= 2` | Amber, "attempt 2" |
| Waiting for human | `approval_requested` without `approved` | Dashed blue, Approve button enabled |

Counters, all summed from `llm_call` events:
- **Tokens spent:** all tokens in the run.
- **Tokens kept:** tokens of steps that were kept after the crash, so not spent again.
- **Tokens re-spent:** tokens from attempts of 2 or more.

### 14.4 Map

- **Default:** a stylized city grid in SVG, drawn from the Relate graph. `Location` nodes need `x`, `y` properties for layout; `ROAD` edges are the streets. Color streets by `congestion`. No map tiles or API keys needed.
- **Optional:** MapLibre GL with a free tile style and real `lat`/`lng` on `Location` nodes. Only if time allows, since straight segments between intersections look wrong on real streets without a routing engine.
- **Truck positions come from the simulator's `vehicle_position` events.** The browser interpolates between them for smooth motion. Delivered orders fade out on `order_delivered`. The map keeps moving while the worker is dead: stranded orders sit waiting and other trucks keep driving.
- **At start,** each order dot has its seeded truck's color. Re-assigned orders change to their new truck's color as each `dispatch_committed` arrives.
- **The incident:** the affected truck stops where the `incident` event happens and turns red, with a pulsing marker (or the closed road turns red). Its undelivered orders are highlighted as orphaned until they're reassigned.
- **Seed API:** add `GET /graph/snapshot` to the UI server, returning locations, roads, vehicles and orders. To avoid sharing the embedded Relate file between processes, have the worker export the snapshot to JSON at seed time.

### 14.5 Layout

- **Top bar:** run id, worker status pill (online / offline), phase.
- **Main area:** map on the left, agent pipeline on the right or below. The pipeline is idle ("Trucks on route") until the incident, then shows Triage → Re-planner (one chip per affected order) → Approval → Dispatcher.
- **Counters:** tokens spent, kept, re-spent; duplicate dispatches (should be 0).
- **Controls:** Start trucks, Trigger incident, Arm kill, Kill now, Restart worker, Approve, Reset.
- **Incident countdown:** optional, a subtle "incident in Ns" hint for the presenter only (hide it in presentation mode).
- **Event log:** the last few events in monospace, with attempt markers.
- **Step detail:** click a step to see its tool calls and tokens, with a link to the Nasiko span.

### 14.6 Side-by-side control view (stretch; not in the 3-hour MVP)

Render the same UI twice: **CrewAI + Diagrid** on the left, **plain CrewAI** on the right (the control run publishes the same events, with `run_id` prefixed `ctl-`). Kill both at the same moment. On the right, every re-planner chip turns amber, and after dispatch **two trucks drive to the same order**. That duplicate dispatch on the map is the closing visual of the demo.

### 14.7 Front-end stack

- Vite + React + TypeScript
- SVG map (MapLibre GL optional)
- `EventSource` for SSE (one-way updates; no WebSockets needed)
- Plain CSS; Framer Motion optional
- A reference mockup of the interaction (trigger, kill, restart, approve) was prototyped in chat. Match its states and colors. (The mockup still shows a Comms stage; that agent has been removed.)

---

## 15. Live operations: simulator and fixed incident

Neither is an agent. Both run as an asyncio task **inside the ops server** (§14.1), not the worker, so trucks keep moving and the incident can still fire while the worker is dead. Code lives in `simulator/`.

### Fleet simulator
- On "Start trucks" (or startup), reads seeded assignments and routes from `data/snapshot.json` and moves each truck along its route at `SIM_SPEED`. Deterministic: same snapshot and speed give the same positions at the same time.
- Keeps **live state in Redis** (hash `fleet-live`): vehicle position, current route index, delivered order ids. This changes many times a second, so it does not go in the graph.
- Publishes `vehicle_position` (about 4 per second per truck) and `order_delivered` events to `fleet-events`.
- Picks up new routes from `dispatch_committed` events during the disruption workflow.
- **Never writes to the Relate file.** Only the worker opens it, which avoids two processes sharing one embedded database. Worker tools that need live status (`live_status(vehicle_id)`, used by Triage and the Dispatcher's re-check) read it from Redis.

### Fixed incident (no randomness)
- One configured incident: `INCIDENT_TYPE=breakdown` on `INCIDENT_VEHICLE=T7`.
- Fires automatically at `INCIDENT_AT_S` after trucks start (set `0` for button only), or on **Trigger incident** (`POST /incident`).
- Because the simulator is deterministic, firing at a fixed time gives the **same undelivered orders, so the same *N*, every run.** Pressing the button at a different moment changes *N* (fewer or more already delivered); for repeatable rehearsals, use the timer.
- Effect: stops T7 in the simulator, sets its live status to `broken`, publishes an `incident` event, and calls the worker API to create the `Incident` node and start `disruption_workflow`.
- **If the worker is down when the incident fires,** retry the API call until it's back. Don't drop the incident.
- Stretch: a `road_closure` variant (one `ROAD` edge closes; the blast-radius query finds every truck routed through it) and seeded random incidents.

---

## 16. Submission and judging requirements

Submission is through the HackerSquad project form: project name, description, **public GitHub repo link**, technologies used, the "Pre-existing code" field, required consent, demo video, then **Submit for judging**. Confirm "Entered for judging" and the receipt timestamp. Late submissions are marked late and may be missed; changes saved after the cutoff may be missed too. **Submit early, then update.** Check the published judging criteria on the event tab when they appear and adjust the README to match.

Judges want the recovery to be **easy to verify and reproduce**. Everything below serves that.

### 16.1 Run ID is the thread through everything
- `run_id` = the Dapr workflow instance ID for `disruption_workflow` (for example `r-0142`). Generate it once; never change it on restart.
- Show it in: the UI top bar, every log line, every event, the Nasiko trace (span attribute `run_id`), the `Run` node in the graph, the recovery report, and on screen in the video.
- "Same run before and after" is proved by: the same instance ID in the Dapr/Catalyst workflow status (`dapr workflow get` or the Catalyst console) before the kill and after restart, plus the graph's `Run` node, plus the Nasiko trace filtered by `run_id`.

### 16.2 `scripts/recovery_report.py <run_id>`
Prints a table judges can read in the video and reproduce themselves. Example for a scenario with 8 affected orders, killed after 5 (the counts follow the scenario):

```
Run r-0142  workflow=disruption_workflow  status=COMPLETED
step                  attempts  status   before_crash  tokens
triage                1         done     yes           1,180
replan:O1..O5         1         done     yes (kept)    4,410
replan:O6..O8         2         done     no  (retried) 2,690
approval              -         done     -             -
dispatch:O1..O8       1–2       done     -             1,020
Kept tokens: 5,590   Re-spent tokens: 2,690 (interrupted attempts)
Duplicate ASSIGNED_TO: 0   Duplicate notifications: 0
```

Sources: `Step` nodes (attempt counts), the event stream (tokens, timestamps), and two graph queries for duplicates.

### 16.3 Reviewer path: `scripts/reviewer_demo.sh`
Headless, no UI needed. It:
1. runs `make reset` (deterministic seed with pre-assigned orders),
2. starts the worker and simulator,
3. forces an incident (`breakdown` of a vehicle with at least 5 undelivered orders),
4. arms the kill (§17.3): once *k* of the scenario's *N* re-plans have completed, runs `kill -9` on the worker,
5. prints the workflow status (run ID, status) while the worker is down,
6. restarts the worker, auto-approves, waits for completion,
7. runs `recovery_report.py` for that run ID.

**LLM stub (`LLM_MODE=stub`, stretch, not in the 3-hour MVP):** a tiny local OpenAI-compatible endpoint that returns deterministic, recorded responses, with a fixed delay so the kill timing is reliable. Reviewers can verify durability **without an API key or token cost**. `LLM_MODE=live` uses the real model. Make it clear in the README that the recovery mechanics (Diagrid/Dapr) are identical in both modes; only the model is stubbed.

Nasiko is optional for the reviewer path. If it's not running, the report falls back to the project's own token counters.

### 16.4 README structure (mirror the judging guidance)
1. **Problem and result:** who it's for (dispatchers and fleet operators), what it does, what output to expect (a recovery report and map where stranded orders are reassigned without duplicates).
2. **Architecture:** one diagram (worker, simulator, UI server, Redis, Dapr/Catalyst, Relate, Nasiko).
3. **Diagrid integration:** direct links to `workflow/workflow.py` (orchestrators) and `workflow/activities.py`. **Name the recovered step:** `replan_order_activity`, the parallel re-planning. Also the approval wait and `dispatch_order_activity`. State the guarantee plainly: completed activities are not re-run; an activity in flight at crash time is retried.
4. **Run and recovery steps:** prerequisites (Docker, uv, Python 3.12, Dapr or Diagrid CLI), `make setup`, sample input (the seeded day and the fixed T7 breakdown at `INCIDENT_AT_S=25`), how to interrupt (`make chaos` or the Kill button), how to restart, how to identify the same run (§16.1). Then the one-command path: `scripts/reviewer_demo.sh`.
5. **Retries and repeated external actions:** deterministic decision IDs with `MERGE`; the notification outbox; the Dispatcher's freshness re-check; stale-proposal retry cap; at-least-once explained honestly.
6. **Evidence:** link to the demo video, a sample recovery report, screenshots.
7. **Control comparison:** what plain CrewAI did with the same crash.
8. **Dependencies and credits:** CrewAI, Relate, Diagrid, Dapr, Nasiko, and anything adapted from quickstarts. Optional integrations: Nasiko (falls back to local counters), MapLibre.
9. **Pre-existing code:** match the form field. State what existed before the hack day (if anything) and what was built during it.

### 16.5 Demo video checklist (keep it short, about 3–5 minutes)
- [ ] Run ID visible on screen before the kill
- [ ] At least one step shown **completed before** the interruption
- [ ] The kill itself (terminal showing `kill -9`, or the Kill button and "worker offline")
- [ ] Workflow status while down: same run ID, not completed
- [ ] Restart, with kept steps and retried steps visible
- [ ] Outcome after recovery: completed run, map updated, recovery report on screen
- [ ] Nasiko trace before and after (tokens, tool calls), if integrated
- [ ] Plain CrewAI comparison (duplicate dispatch)
- [ ] Spoken explanation: what was retried and how repeated external actions are handled

### 16.6 Secrets and data hygiene
- `.env` in `.gitignore`; commit only `.env.example` with empty values.
- Run a secret scanner before pushing (for example `gitleaks detect`) and as a pre-commit hook.
- All data is synthetic: fake driver names, no real addresses or phone numbers.
- Before recording: change Nasiko's default `admin`/`changeme` password and keep it off screen; never show `.env`, API keys, the Nasiko secrets or the Diagrid API key; clear terminals and browser tabs; check logs and screenshots in `docs/` for tokens.
- Check that the repo is public and that every link in the README opens for a logged-out user.

---

## 17. Reliable kill timing (demo mode)

Goal: every rehearsal and the live demo show the same kind of moment: **most re-plans done, the rest in flight**, then the kill. The number of re-plans is **not fixed**: it's *N*, the number of undelivered orders the incident actually affects, which depends on the scenario (which vehicle or road, and how far into the day). Kill point and pacing scale with *N*. Three layers make it deterministic for a given scenario. All are switched on by `DEMO_MODE=1` and off for normal runs.

### 17.1 Same incident, same orders, every time
- Always start from `make reset` (deterministic seed). Same assignments, same routes.
- Fixed incident: T7 breakdown at `INCIDENT_AT_S=25`, fixed `SIM_SPEED`. The simulator is deterministic given these, so the same undelivered orders are affected every run.
- `disruption_workflow` re-plans **every affected undelivered order**: *N* comes from Triage's blast-radius query, not from a setting. A road closure can hit several vehicles, so *N* can be larger than any single truck's load.
- *N* is deterministic for a given scenario: the affected set comes from a graph query (not the LLM), and the simulator is deterministic given the seed and timing. The LLM only sets priority order, which changes which orders finish first, not how many.
- To choose the scenario, tune the seed (T7's order count) and `INCIDENT_AT_S` (how many it has delivered before the breakdown). For a clear split on stage, *N* of 4 or more works best; 6–8 is ideal.

### 17.2 Re-plans finish on a fixed schedule (paced completion)
Inside `replan_order_activity` (activities may sleep; the orchestrator must not):

```python
async def replan_order_activity(ctx, inp):
    started = time.monotonic()
    result = await run_replanner(inp.order_id)              # real LLM + tools
    if DEMO_MODE and inp.attempt == 1:
        gap = replan_gap_s(inp.total)                         # adapts to N, see below
        target = REPLAN_BASE_S + inp.index * gap
        await asyncio.sleep(max(0, target - (time.monotonic() - started)))
    return result

def replan_gap_s(n):
    # spread all N completions over about REPLAN_SPREAD_S, but never closer than MIN_GAP_S
    if n <= 1:
        return 0
    return min(REPLAN_MAX_GAP_S, max(REPLAN_MIN_GAP_S, REPLAN_SPREAD_S / (n - 1)))
```

- The orchestrator passes each re-plan its `index` (position in the priority list) and `total` (*N*). Both come from the Triage result stored in workflow history, so they're deterministic on replay.
- All *N* start together. Order *i* finishes at about `base + i × gap`. The gap adapts: few orders get the full 3 s spacing; many orders get squeezed toward 2 s so the fan-out doesn't drag (for example, *N* = 5 finishes over 12 s; *N* = 12 over 22 s).
- **Never below 2 s** (`REPLAN_MIN_GAP_S`): the kill needs a window of at least `KILL_DELAY_MS` plus margin between the *k*-th and (*k*+1)-th completions.
- `REPLAN_BASE_S` must exceed the slowest real LLM call, or that order finishes late and the sequence drifts. Use 6–8 s with a live model, 3 s with the stub.
- **On attempt ≥ 2 (after restart), skip pacing** so the 3 retries finish quickly and the demo keeps moving.
- `inp.index` comes from the orchestrator (the order's position in the priority list), so it's deterministic on replay.
- **Live model:** the MVP uses the real model with a generous `REPLAN_BASE_S` (6–8 s). If the stretch LLM stub exists, use it for rehearsals and as a one-switch fallback.

### 17.3 Armed kill: fire on an event, not on a click
The UI server has a chaos controller that watches the event stream.

- `POST /chaos/arm {"after": "replan_completed", "fraction": 0.6, "delay_ms": 700}`
- The controller reads *N* from the `workflow_started` / Triage events for the current run and computes the kill point:
  `k = clamp(round(N × fraction), 1, N − 1)`. For example: *N* = 3 → *k* = 2; *N* = 5 → 3; *N* = 8 → 5; *N* = 12 → 7. This always leaves at least one re-plan **kept** and at least one **in flight**.
- When the *k*-th `step_completed` for `replan:*` (attempt 1) arrives, wait `delay_ms`, then run `kill -9` on the worker PID.
- **If *N* = 1** there's nothing to split. The controller falls back to killing mid-way through that single re-plan, and the demo story becomes "Triage was kept, the one re-plan ran again". Avoid such scenarios on stage (tune `INCIDENT_AT_S` so *N* ≥ 4).
- **Why the 700 ms delay:** the activity publishes "completed" just before returning, so Dapr may not have saved the result yet. Killing in that gap would make step *k* re-run even though the UI showed it done. 700 ms is well past Dapr's save time (tens of ms) and still at least 1.3 s before the next completion (gap ≥ 2 s).
- At kill time, the controller logs what it expected and what it saw (`N=8 k=5 done=5 running=3`). If `done ≠ k` or `running ≠ N − k`, the rehearsal script flags it.
- **On stage:** you press **Arm kill** (or a keyboard shortcut) any time after the incident. It's a real `kill -9`; you've just chosen *when* in advance. The presenter view shows a small "armed" badge; hide it in presentation mode. A manual **Kill now** button stays available.
- The same controller backs `scripts/reviewer_demo.sh` (§16.3), so reviewers get the identical moment.

### 17.4 Fast, predictable restart
- `POST /chaos/restart` (and `make restart`) starts the worker with the same command and app ID, then **waits until the Dapr sidecar health check passes** before reporting "online". Target under 5 s.
- Keep the Dapr sidecar and Redis running across the kill (kill only the app process), unless deliberately demoing a full sidecar crash.
- Leave the worker down for a set pause (about 10 s) on stage: show the workflow still running under the same run ID, and the map still moving.

### 17.5 Rehearse until boring
*Stretch; in the MVP, rehearse by hand with `make reset` and watch the recovery report.* `scripts/rehearse.sh N` runs the full cycle N times (reset → start → incident → armed kill → restart → auto-approve → recovery report) and prints one line per run:

```
run r-0201  N=8 k=5  kill_at done=5 running=3  retried=3  kept=5  dup_dispatch=0  total=74s  OK
```

Target **10/10 OK** with stub and with live before demo day. A run is OK when `done = k`, `running = N − k`, `retried = N − k` and `dup_dispatch = 0`. Anything else means pacing (base or gap) needs adjusting. Rehearse each scenario you might show (for example one breakdown and one road closure), since *N* differs between them.

### Settings (`.env`, demo mode)
```
DEMO_MODE=1
REPLAN_BASE_S=6          # first completion; must exceed the slowest real LLM call
REPLAN_MAX_GAP_S=3
REPLAN_MIN_GAP_S=2
REPLAN_SPREAD_S=20       # target spread of all completions when N is large
KILL_FRACTION=0.6        # k = clamp(round(N * 0.6), 1, N - 1)
KILL_DELAY_MS=700
INCIDENT_VEHICLE=T7
INCIDENT_AT_S=25
LLM_MODE=live          # stub only if the stretch LLM stub exists
```
