# Plan: Fleet Disruption Response (Durable Agents Hackathon)

This is the handoff for the two coding agents. It supersedes `INITIAL_PLAN.md`, which is kept only as history. Use the terms in `GLOSSARY.md` exactly. The reasons behind the less obvious choices are in `docs/adr/`. Items marked **VERIFY** are assumptions to check in a spike before relying on them.

---

## 0. MVP: scope, contracts, ownership, timeline

### Scope, in priority order

Work top-down. The 1:45 feature freeze cuts everything below the line; the README says what was cut.

1. **Core run.**
   - The seeded day: 6 vehicles T1–T6, ~30 orders, with T6 carrying 6–8.
   - The fixed incident: T6 breaks down and its undelivered list becomes the stranded orders.
   - Triage, then parallel re-plans, then per-order approval (with Approve all), then a deterministic dispatch with a Transfer and a route rebuild.
   - The map updates as dispatches commit.
2. **Demo A:** an armed kill mid-fan-out, restart, and the recovery report.
3. **Nasiko:** OTLP spans carrying `run_id` and `attempt`, then a Nasiko flow per run with LLM calls through the router.
4. **Demo B:** a kill during the approval wait, shown on video.
5. ———— cut line ————
6. **Revisions:** without them, the Dispatcher holds an infeasible order instead of re-planning it.
7. **`order_transferred` animation:** without it, an order's dot just recolors on `dispatch_committed`.

**Out of scope:** a Planner agent, random incidents and road closures, a plain-CrewAI control run (one sentence in the README instead), an LLM stub, `rehearse.py`, vector search over past incidents, and demo C (ADR 0001).

### Processes
1. **Worker** (Agent A): FastAPI with a Dapr workflow runtime, CrewAI and Relate. This is the process you kill.
2. **Ops server** (Agent B): FastAPI with SSE, the chaos controller, approvals, and the simulator loop. It is never killed.
3. **Web** (Agent B): Vite + React + TypeScript.
4. **Infrastructure** (the human): Redis, Nasiko (Docker), and the workflow runtime. The runtime is Diagrid Catalyst for the demo; reviewers can use OSS Dapr with a standalone sidecar.

### Contracts (changes need the human's approval and a `COORDINATION.md` entry)

- **Event schema** (§12.2) on the Redis Stream `fleet-events`.
- **Live state** in the Redis hash `fleet-live`: positions, delivered and transferred order IDs, and `sim_now_min`.
- **`data/snapshot.json`**, written by the seed and read by the ops server and the web page:
  ```
  { sim_start_min,
    locations: [{id, x, y}],
    roads:     [{from, to, km}],
    vehicles:  [{id, color, capacity_kg, driver: {id, shift_end_min, certified_for: [cargo]},
                 route: [locId…], stops: [orderId…]}],
    orders:    [{id, location, vehicle, priority, weight_kg, cargo, window_end_min}] }
  ```
  Agent A commits a hand-written sample within the first 15 minutes.
- **`data/fixtures/dispatch_committed.json`**: a sample `dispatch_committed` event carrying the full rebuilt route (§7). Agent A commits it within the first 15 minutes.
- **Worker API** (Agent A, port 8000):
  - `POST /incidents` `{incident_id, vehicle_id, type, location_id, undelivered_order_ids}` → `{run_id}`. Idempotent: a repeated call returns the same `run_id`.
  - `POST /runs/{run_id}/approve` `{order_id, revision, approved}`. Used by the headless reviewer script.
  - `GET /runs/{run_id}`, `GET /runs/{run_id}/report`, `GET /health`.
- **Ops server API** (Agent B, port 8100):
  - `GET /events` (SSE) and `GET /graph/snapshot` (serves `snapshot.json`).
  - `POST /incident`, `POST /reset`.
  - `POST /chaos/arm` `{at: "replan" | "approval", fraction, delay_ms}`, `POST /chaos/kill`, `POST /chaos/restart`.
  - `POST /approve` `{order_id | "all", approved}`. This raises the workflow event directly against the runtime (§4.3), so approving works while the worker is down.
- **Process control:** the worker writes its own PID to `run/worker.pid`. `scripts/start_worker.py` is the one way to start it, used by humans, `/chaos/restart` and the reviewer script.
- **Env vars and ports:** §11.

### Ownership
- **Agent A** owns:
  - `graph/`, `tools/`, `agents/`, `workflow/`, `api/`, `tracing/`, `events/publisher.py`
  - `scripts/`, except `start_ops.py`
  - `data/fixtures/`
- **Agent B** owns:
  - `ui_server/`, `simulator/`, `web/`, `scripts/start_ops.py`
  - `README.md`, and `docs/` except `docs/adr/`
- **The human** owns:
  - `docs/adr/`, `GLOSSARY.md`, `PLAN.md`
  - every contract change
- **Shared by everyone:** `COORDINATION.md`. Both agents read and write it as `CLAUDE.md` / `AGENTS.md` describe.

### Timeline

| Time | Agent A: worker and durability | Agent B: ops server, simulator, front end | Human |
|---|---|---|---|
| 0:00–0:15 | Repo skeleton, `pyproject.toml`, `.gitignore`, sample `snapshot.json` and `dispatch_committed.json`, event publisher stub | Read the contracts; scaffold `ui_server/` and `web/` | Docker, Catalyst project and token, Nasiko up, keys in `.env` |
| 0:15–0:45 | **Spikes, in this order:** (1) Relate: file round-trip, then `kill -9` the process holding it and reopen (a stale lock would break every demo); (2) Catalyst: a trivial workflow with one activity, kill the worker, restart, confirm it resumes; (3) Nasiko: create a flow, make one router call, see the span | SSE from the stream; chaos kill and restart through `start_worker.py` and the PID file | Confirm spikes; pick fallbacks |
| 0:45–1:45 | Seed, `GraphService`, queries, feasibility and route rebuild, tools, Triage and Re-planner, `disruption_workflow`, Dispatcher, worker API, events and heartbeat, delivered-order consumer, `tracing/` | Simulator with the fixed incident and route replacement; web: map, one row per order, counters, controls, Approve all; approvals through the runtime | Review; run pieces as they land |
| 1:45 | **Feature freeze.** Integration and fixes only from here | Same | First full end-to-end run |
| 1:45–2:15 | Demo pacing, armed-kill support, `GET /runs/{id}/report`, `recovery_report.py` | Armed kill (`replan` and `approval`), worker online/offline from the heartbeat, README §1–5 | Fix contract mismatches |
| 2:15–2:45 | Bug fixes only | README evidence, screenshots without secrets | Rehearse demo A 3×; record the video, with B (§8) |
| 2:45–3:00 | — | — | Secret scan, push the public repo, submit, check the receipt |

### Fallbacks
- **Relate leaves a stale lock after a hard kill:** `start_worker.py` removes the lock file before starting, if Relate exposes one; say so in the README. If the file still won't reopen, copy the `.rl` file on clean shutdown and keep the graph in `networkx` for the demo, also stated in the README.
- **Catalyst fights back:** switch to `DAPR_MODE=oss` with a local standalone sidecar. The durability story is unchanged.
- **The Nasiko router is still refusing calls (403) at 60 minutes:** call the LLM directly and keep the OTLP spans plus local token counters. Say so in the README.

### Starting prompt for Agent A
> Read `CLAUDE.md`, then `PLAN.md` from §0, then `GLOSSARY.md` and `docs/adr/`. You are Agent A and own the worker. The folders are listed in PLAN.md §0 "Ownership". Build in this order:
> 1. Repo skeleton, `pyproject.toml` (§11), `.gitignore`, and sample `data/snapshot.json` and `data/fixtures/dispatch_committed.json`, committed within 15 minutes.
> 2. The three spikes in §0's timeline, in order. Report the results in `COORDINATION.md` before going further.
> 3. Seed (§5).
> 4. `GraphService` and queries (§5).
> 5. Feasibility and the route rebuild (§7).
> 6. Tools (§3).
> 7. The Triage and Re-planner agents (§3).
> 8. `disruption_workflow` and the deterministic Dispatcher (§4, §6).
> 9. The worker API, events and a 1-second heartbeat (§12.2). Emit nothing from the orchestrator while it is replaying.
> 10. The delivered-order consumer (ADR 0002).
> 11. `tracing/` (§9).
> 12. Demo pacing (§15) and `recovery_report.py` (§14.2).
>
> Stop adding features at 1:45; fix only.

### Starting prompt for Agent B
> Read `CLAUDE.md`, then `PLAN.md` from §0, then `GLOSSARY.md` and `docs/adr/`. You are Agent B and own the ops server, simulator and front end. Build against the contracts in §0 and the event schema in §12.2, not against Agent A's code. Build in this order:
> 1. The ops server on port 8100, tailing `fleet-events` from `0` as SSE.
> 2. Chaos: kill via `run/worker.pid` with `psutil`; restart via `scripts/start_worker.py`, waiting for `/health`; the armed kill (§15.3).
> 3. The simulator as an asyncio task (§13): the fixed T6 incident, route replacement on `dispatch_committed`, and Transfer and delivery events.
> 4. `POST /approve`, raised against the workflow runtime (§4.3).
> 5. The web page (§12).
> 6. README (§14.4).
>
> Stop adding features at 1:45; fix only.

---

## 1. Hackathon requirements

- Build an agent or workflow with **CrewAI**.
- Use **Relate by Neo4j**: an embedded graph database queried with Cypher (`relate-db` on PyPI, imported as `relate`).
- Make it durable with **Diagrid**. This is required for eligibility. The demo runs on Catalyst.
- Trace it with **Nasiko**. This is required.
- The live demo answers three questions:
  1. What did you build?
  2. What went wrong? (Interrupt it mid-run.)
  3. What happened next? Use the Nasiko trace to compare actions, tool calls and tokens before and after: where it resumed, what progress it kept, and what it ran again.

## 2. Concept

The demo runs in three phases:
1. **Start of day:** the seed loads ~30 orders already assigned to T1–T6, with routes.
2. **Operating:** the simulator drives the vehicles and orders are delivered. At `INCIDENT_AT_S`, or on a button press, **T6 breaks down**.
3. **Response:**
   - Triage ranks the stranded orders.
   - A Re-planner proposes a rescue vehicle for each one, in parallel.
   - A person approves each proposal.
   - The Dispatcher commits it: the rescue vehicle finishes its own stops, does a **Transfer** at T6, then delivers.

**This run is what we interrupt.** Key message: a crash never sends two vehicles to one order and never repeats completed work.

**Design rule:** deterministic work is code, not an agent. That covers routing (Dijkstra in Python), feasibility and committing (ADR 0001).

## 3. Agents and tools

| Agent | Job | Tools | Output |
|---|---|---|---|
| **Triage** (CrewAI) | Rank the stranded orders by urgency (priority, `window_end`). The *set* of orders comes from the incident, not the LLM. | `stranded_orders(incident_id)`, `live_status(vehicle_id)` | The stranded orders in ranked order, with a one-line reason each |
| **Re-planner** (CrewAI, one run per order, in parallel) | Pick one of the top 3 feasible candidates, weighing a late delivery against detour and priority, and give a short reason | `candidate_vehicles(order_id)` → up to 3 candidates, each with detour km, ETA against `window_end`, and capacity left at the Transfer | A Proposal: vehicle, reason, ETA |
| **Dispatcher** (deterministic activity, not an agent) | Re-check feasibility against current state, commit, rebuild the route, notify through the outbox | (code) | A Decision, `ASSIGNED_TO`, the rebuilt route, a Notification |

- `candidate_vehicles` filters out every vehicle failing a hard rule (§7) *before* the LLM sees the list.
- If no vehicle is feasible, the activity skips the LLM and returns a `no_candidate` proposal. The UI shows it, and the order is held.
- The seed guarantees, and a test asserts, that every stranded order in the demo has at least one candidate.

## 4. Workflow (Dapr Workflow on Catalyst)

### 4.1 Shape

```
disruption_workflow(run_id = "r-" + incident_id)
  open_trace_activity                       → nasiko flow_id (kept in history)
  triage_activity                           → ranked stranded orders (index, total = N)
  replan_order_activity × N  (when_all)     → one proposal per order        ← crash A
  for each order, independently:
     wait_for_external_event("approve-<order>-<revision>")                  ← crash B
     approved   → dispatch_order_activity
                    feasible   → committed
                    infeasible → revision: replan again, wait again (≤ 2 revisions, then held)
     rejected   → held
  finish when every stranded order is committed or held
```

- **A single orchestrator.** After the fan-out, it keeps one approval task per order pending and loops on `when_any`. When an approval arrives, it dispatches that order and, if needed, schedules a revision and a new wait. There are no child workflows, so all events target one instance ID.
- **The orchestrator is deterministic:** no LLM calls, no I/O, no `datetime.now()`, no randomness. Use `ctx.current_utc_datetime` when time is needed.
- **Activities are sync functions** (Dapr's Python SDK runs them on a thread pool). Create `WorkflowRuntime(maximum_thread_pool_workers=16)` explicitly so all N re-plans start together; the default is CPU count + 4.
- **Completed activities never run again.** An activity in flight at crash time runs again; that is a new attempt.

### 4.2 Run identity
- The incident ID is deterministic: `inc-T6-1`.
- `run_id = "r-" + incident_id` is passed as the workflow instance ID.
- If `POST /incidents` hits "instance already exists", it returns that `run_id`. One Incident has exactly one Run, even when the simulator retries the call.
- Instance IDs and event names must match `^[a-zA-Z0-9_-]+$`.

### 4.3 Approvals
- **Event name:** `approve-<order_id>-<revision>`, for example `approve-O4-0`. A late click can then never approve a newer proposal.
- **Payload:** `{approved: bool}`.
- **The ops server raises the event against the runtime, not the worker:**
  - Catalyst: `POST $DAPR_HTTP_ENDPOINT/v1.0-beta1/workflows/dapr/{run_id}/raiseEvent/{event}`, header `dapr-api-token: $DAPR_API_TOKEN`. **VERIFY** the host and header in the spike.
  - OSS: `POST http://localhost:3500/v1.0/workflows/dapr/{run_id}/raiseEvent/{event}`.
- Events raised while the worker is down are kept in workflow history and consumed on resume.
- Approve all sends one event per order still waiting, each with that order's current revision (from the `approval_requested` events).

## 5. Graph model (Relate)

A single file-backed `.rl` database, at `RELATE_DB_PATH`.

**Only the worker opens it, and only through `GraphService`.** That is one dedicated thread holding the connection, serving queries from a queue; activities submit Cypher and block on a future. Relate connections are thread-bound, and the file allows one writer across all processes (ADR 0002).

### World graph (plans)
```
(:Incident {id, type, location_id})-[:AFFECTS]->(:Vehicle)
(:Driver {id, shift_end_min})-[:DRIVES]->(:Vehicle {id, capacity_kg, status})
(:Driver)-[:CERTIFIED_FOR]->(:CargoType {name})
(:Location {id, x, y})-[:ROAD {km, congestion}]->(:Location)
(:Order {id, weight_kg, window_end_min, priority, status})-[:REQUIRES]->(:CargoType)
(:Order)-[:ASSIGNED_TO]->(:Vehicle)          // removed when delivered
(:Order)-[:DELIVER_TO]->(:Location)
```
- There is no `Vehicle-[:AT]->Location` edge. Positions come from Redis.
- `Order.status` is `assigned`, `delivered` or `held`.

### Decision graph (history)
```
(:Run {id, flow_id})-[:HAS_STEP]->(:Step {name, status, attempt})
(:Step)-[:PRODUCED]->(:Decision {id, vehicle_id, reason, eta_min})
(:Decision)-[:BASED_ON]->(:Order)
(:Decision)-[:NOTIFIED]->(:Notification {id, recipient, status})
```
- Step names are `triage`, `replan:O4`, `replan:O4#1` (revision 1) and `dispatch:O4`.
- `attempt` is incremented when a step starts while its node already says `running`.

### Key queries

**Stranded orders:** the intersection of the incident's undelivered list with the graph.
```cypher
MATCH (i:Incident {id:$iid})-[:AFFECTS]->(v:Vehicle)<-[:ASSIGNED_TO]-(o:Order)
WHERE o.id IN $undelivered_ids
RETURN o.id, o.priority, o.window_end_min, o.weight_kg
```

**Idempotent commit (Dispatcher):**
```cypher
MATCH (o:Order {id:$oid}), (v:Vehicle {id:$vid})
MERGE (dec:Decision {id:$decision_id})            // run_id + ':' + order_id
  ON CREATE SET dec.vehicle_id = $vid, dec.reason = $reason, dec.eta_min = $eta
MERGE (dec)-[:BASED_ON]->(o)
WITH o, v
OPTIONAL MATCH (o)-[old:ASSIGNED_TO]->(:Vehicle)
DELETE old
MERGE (o)-[:ASSIGNED_TO]->(v)
```
**VERIFY** in the spike that Relate supports this `MERGE`/`OPTIONAL MATCH`/`DELETE` combination.

### Seed (deterministic, no LLM)
- ~25 locations on a rough grid with `x` and `y`, and ~40 roads.
- 6 vehicles (T1–T6), 6 drivers, 3 cargo types, ~30 orders.
- Greedy pre-assignment, with T6 given 6–8 orders. Routes come from Dijkstra.
- It writes the graph and `data/snapshot.json`.
- **A test asserts** that, with the demo's `INCIDENT_AT_S`, every stranded order has at least one feasible candidate (§7).
- `scripts/reset.py` refuses to run while `run/worker.pid` points at a live process. It re-seeds and deletes `fleet-events` and `fleet-live`.

## 6. Making repeated work safe

- **Decision IDs are deterministic** (`run_id:order_id`) and written with `MERGE`, never `CREATE`.
- **Notifications go through an outbox:** a `Notification` node with ID `decision_id:recipient`. The sender sends only rows still `pending`, then marks them `sent`.
- **The Dispatcher re-checks feasibility** (§7) against current state before committing, because the world may have moved while the worker was down or the person was deciding.
- **The route rebuild is a pure function of assignments and live state**, so running it twice gives the same route.
- **Revisions are capped** at 2, then the order is held.
- **At-least-once, stated honestly:** an activity that was running at crash time runs again. The steps above make that second run harmless.

## 7. Routing and feasibility

**The route rebuild runs after every commit, for the rescue vehicle.** The full remaining route is built in this order:
1. The vehicle's own undelivered stops, in their current order.
2. **One Transfer** at T6's breakdown location, collecting every stranded order now assigned to this vehicle and not yet transferred.
3. Those deliveries, in commit order.

The path between consecutive stops comes from Dijkstra with weight `km × congestion`. `dispatch_committed` carries the full result and the simulator replaces the vehicle's route with it. A rescue vehicle with two stranded orders visits T6 once.

**A candidate vehicle is feasible when all three hold:**
- **Capacity at the Transfer:** the stranded orders already re-assigned to it, plus this one, fit in `capacity_kg`. Its own deliveries are done by then.
- **Shift:** this delivery's ETA on the rebuilt route is no later than the driver's `shift_end_min`.
- **Certification:** the driver is certified for the order's cargo type.

**Soft constraint:** missing `window_end_min` is allowed but reported. This is the trade-off the Re-planner LLM weighs.

**ETA:** `sim_now_min` from `fleet-live`, plus route km ÷ `VEHICLE_KMH`.

## 8. Demo

Use a real hard kill: `psutil.Process(pid).kill()`, which is `TerminateProcess` on Windows and SIGKILL elsewhere.

| # | When | Shown | What to show |
|---|---|---|---|
| A | During the re-plan fan-out, after *k* of *N* finished (§15) | **Live** | Restart; only the *N − k* unfinished re-plans run again. Nasiko: the same flow continues and re-spent tokens are about (N − k)/N of the fan-out. |
| B | While waiting for approvals | **Video** | The worker is down for about a minute. Approve while it's down (the ops server raises the events), then restart. The run continues and dispatches. |

Demo C (kill during dispatch) is dropped (ADR 0001). README §5 explains how dispatch stays duplicate-safe, backed by a unit test that runs `dispatch_order_activity` twice and asserts one Decision, one `ASSIGNED_TO` and one Notification.

## 9. Tracing (Nasiko)

**Agent A owns `tracing/`.** The human brings Nasiko up at 0:00. The box is 60 minutes, starting at the 0:15 spike.

- `open_trace_activity` is the run's first activity. It creates a Nasiko flow through the Flows API and returns `flow_id`. Workflow history keeps it, so **the same flow continues after a restart**. It is also stored on the `Run` node.
- Each activity opens a step in that flow. LLM calls go through Nasiko's OpenAI-compatible router (`OPENAI_BASE_URL`) with the flow's `traceparent` and an agent JWT. Without them, the router returns 403.
- Regardless of the router, OTLP spans go to `OTEL_EXPORTER_OTLP_ENDPOINT`, with the attributes `run_id`, `step` and `attempt`, plus token counts.
- **Local counters:** every LLM call also emits an `llm_call` event with tokens in and out. The recovery report and the UI counters use these, so they work without Nasiko.
- Agent B links each UI step to its Nasiko span or step and writes the Nasiko section of the README.

## 10. Repo layout

```
├── CLAUDE.md, AGENTS.md            # identical agent instructions
├── COORDINATION.md                 # shared change log
├── GLOSSARY.md, PLAN.md
├── docs/adr/                       # decisions (human)
├── graph/      seed.py, queries.py, service.py (GraphService)
├── tools/      graph_tools.py, routing.py (Dijkstra, route rebuild), feasibility.py, outbox.py, live.py (Redis reads)
├── agents/     triage.py, replanner.py
├── workflow/   workflow.py (orchestrator), activities.py
├── api/        app.py (worker API)
├── tracing/    nasiko.py, otel.py
├── events/     publisher.py
├── ui_server/  app.py (SSE, chaos, approve, snapshot)
├── simulator/  sim.py, incident.py
├── web/        Vite + React + TS
├── scripts/    start_worker.py, start_ops.py, reset.py, chaos.py, reviewer_demo.py, recovery_report.py, verify_setup.py
├── data/       snapshot.json, fixtures/, fleet.rl (ignored)
├── run/        worker.pid (ignored)
└── .env.example
```

## 11. Stack, setup, configuration

- **Development machine:** Windows 11, native, not WSL.
- **Scripts:** every script is Python, run as `uv run python scripts/<name>.py`, so reviewers on macOS and Linux need nothing extra. There is no Makefile and there are no shell scripts.

| Layer | Choice |
|---|---|
| Language and packages | Python 3.12, `uv` |
| Agents | `crewai` (via LiteLLM, pointed at the Nasiko router) |
| Durability | `dapr-ext-workflow` (≥ 1.18) on Diagrid Catalyst; OSS Dapr standalone sidecar for reviewers; the `diagrid` SDK where it helps |
| Graph | `relate-db` (abi3 wheel; works on Windows) |
| Routing | `networkx` |
| APIs | `fastapi`, `uvicorn`, `sse-starlette` |
| Event bus and live state | Redis (`redis`) |
| Process control | `psutil` |
| Tracing | Nasiko (Docker Compose), `opentelemetry-sdk`, `opentelemetry-exporter-otlp` (let uv resolve versions) |
| Front end | Vite + React + TypeScript, SVG map, `EventSource` |
| Tests | `pytest` |

**`scripts/start_worker.py`:**
- Loads `.env` and starts uvicorn on port 8000 as a detached process.
- With `DAPR_MODE=catalyst`, it passes `DAPR_GRPC_ENDPOINT`, `DAPR_HTTP_ENDPOINT` and `DAPR_API_TOKEN` through. It does **not** use `diagrid dev run`, whose behaviour when its child is killed is unknown.
- With `DAPR_MODE=oss`, it first makes sure a standalone sidecar is running: `dapr run --app-id fleet --app-port 8000 --dapr-http-port 3500 --dapr-grpc-port 50001`, with no app command, so a worker kill leaves the sidecar alive.
- The worker writes `os.getpid()` to `run/worker.pid` at startup.

**`.env.example`:**
```
OPENAI_API_KEY=
OPENAI_BASE_URL=              # Nasiko LLM router
NASIKO_URL=http://localhost:8080
NASIKO_AGENT_TOKEN=
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
DAPR_MODE=catalyst            # catalyst | oss
DAPR_HTTP_ENDPOINT=
DAPR_GRPC_ENDPOINT=
DAPR_API_TOKEN=
REDIS_URL=redis://localhost:6379
RELATE_DB_PATH=./data/fleet.rl
WORKER_PORT=8000
OPS_PORT=8100
INCIDENT_VEHICLE=T6
INCIDENT_TYPE=breakdown
INCIDENT_AT_S=25              # 0 = button only
SIM_SPEED=1.0
VEHICLE_KMH=40
DEMO_MODE=1
REPLAN_BASE_S=6
REPLAN_MAX_GAP_S=3
REPLAN_MIN_GAP_S=2
REPLAN_SPREAD_S=20
KILL_FRACTION=0.6
KILL_DELAY_MS=700
```

**`scripts/verify_setup.py`** checks each of the following and fails with a one-line fix for each:
- Python 3.12.
- These imports work: `crewai`, `dapr.ext.workflow`, `relate`.
- A Relate file opens and runs `RETURN 1`.
- Redis responds.
- The runtime is reachable (Catalyst token, or the OSS sidecar on 3500).
- Nasiko responds on `NASIKO_URL`.
- One tiny completion succeeds through `OPENAI_BASE_URL`.

## 12. Front end

### 12.1 Process split
The UI is served by the ops server and survives the kill:
- The ops server reads the stream from `0`, so a refresh replays the whole run.
- **Worker offline:** the browser marks the worker offline when no heartbeat has arrived for 3 seconds. This is never faked.

### 12.2 Event schema (one shape)
```json
{ "run_id": "r-inc-T6-1", "seq": 57, "ts": "…", "type": "step_completed",
  "agent": "replanner", "step": "replan:O4", "attempt": 1,
  "tokens_in": 640, "tokens_out": 260, "tool": null, "trace_id": "…", "data": {} }
```

| Type | From | `data` |
|---|---|---|
| `incident` | simulator | `incident_id, vehicle_id, location_id, undelivered_order_ids` |
| `workflow_started` | worker | `total` (N), `flow_id` |
| `step_started`, `step_completed` | worker | — |
| `tool_call`, `llm_call` | worker | tool name; tokens |
| `approval_requested` | worker | `order_id, revision, proposal: {vehicle_id, reason, eta_min, late}` |
| `approval_sent` | ops server | `order_id, revision, approved` (sent on the click, even while the worker is down) |
| `approved`, `rejected` | worker | `order_id, revision` (when the workflow consumes it) |
| `dispatch_committed` | worker | `order_id, vehicle_id, route: [locId…], stops: [{location, action: "deliver" \| "transfer", order_ids}]` |
| `proposal_stale` | worker | `order_id, revision, reason` (`capacity` \| `shift`) → a revision follows |
| `order_held` | worker | `order_id, reason` (`rejected` \| `no_candidate` \| `revisions_exhausted`) |
| `order_transferred` | simulator | `order_id, from, to` |
| `vehicle_position` | simulator | `vehicle_id, x, y, location_id` |
| `order_delivered` | simulator | `order_id, vehicle_id` |
| `vehicle_status` | simulator | `vehicle_id, status` |
| `heartbeat` | worker | — |

**Rules:**
- Emit from orchestrator code only when `ctx.is_replaying` is false.
- `attempt` comes from the `Step` node.
- `trace_id` links to Nasiko.

### 12.3 Step states (per cell)

| State | Rule | Look |
|---|---|---|
| Pending | No events | Gray |
| Running | `step_started`, no `step_completed`, worker online | Blue, pulsing |
| Done | `step_completed`, attempt 1, no crash since | Green |
| Kept | Completed before the last crash, not started again after it | Green, "kept" |
| Interrupted | Started, not completed when the heartbeat stopped | Red, struck through |
| Ran again | `step_started` with `attempt ≥ 2` | Amber, "attempt 2" |
| Waiting for approval | `approval_requested`, no `approved`/`rejected` | Dashed blue, ✓/✗ enabled |
| Approval queued | `approval_sent`, not yet consumed (worker down) | Dashed blue, "queued" |
| Held | `order_held` | Gray with reason |

**Counters,** summed from `llm_call` events:
- **Tokens spent:** all tokens in the run.
- **Tokens kept:** tokens of steps kept across the crash.
- **Tokens re-spent:** tokens from attempts of 2 or more. Revisions are not re-spent tokens (ADR 0003).
- **Duplicate dispatches:** should be 0.

### 12.4 Layout
- **Top bar:** run ID, worker online/offline pill, phase.
- **Map** (SVG from the snapshot):
  - Vehicles interpolate between `vehicle_position` events.
  - T6 turns red at the incident, and its stranded orders are highlighted.
  - An order recolors to its rescue vehicle on `dispatch_committed`, then rides with it after `order_transferred`.
  - Delivered orders fade.
  - The map keeps moving while the worker is dead.
- **Pipeline:**
  - Triage on its own line.
  - Then **one row per stranded order:** `O4  re-plan ● → approval ● [✓][✗] → dispatch ●`.
  - **Approve all** at the top.
- **Counters** (§12.3).
- **Controls:** Trigger incident, Arm kill (replan / approval), Kill now, Restart worker, Approve all, Reset. The "armed" badge is hidden in presentation mode.
- **Event log:** the last few events, with attempt markers.
- **Step detail:** clicking a step shows its tool calls, tokens and Nasiko link.

## 13. Simulator and fixed incident (ops server, Agent B)

- **Movement:** reads `snapshot.json` and moves vehicles along their routes at `SIM_SPEED`. It is deterministic for a given snapshot and speed.
- **Live state:** writes `fleet-live` (positions, delivered and transferred IDs, `sim_now_min`). It never opens the Relate file.
- **Events:** publishes `vehicle_position` (about 4 per second per vehicle), `order_delivered`, `order_transferred` (when a rescue vehicle reaches a Transfer stop) and `vehicle_status`.
- **Rerouting:** on `dispatch_committed`, it replaces that vehicle's route and stops with the ones in the event.
- **The incident** fires at `INCIDENT_AT_S`, or on `POST /incident`. It is idempotent: once per reset. It:
  1. stops T6 and sets it to `broken`,
  2. captures T6's undelivered order IDs,
  3. publishes `incident`,
  4. calls the worker's `POST /incidents`, retrying until the worker answers. The idempotent `run_id` makes those retries safe.
- **Tuning:** choose `INCIDENT_AT_S` so that N is 6–8. Use the timer, not the button, for repeatable rehearsals.

## 14. Submission and judging

### 14.1 The run ID is the thread through everything
`r-inc-T6-1` appears in:
- the UI top bar, every event and every log line,
- the `Run` node and the recovery report,
- the Nasiko flow and spans,
- and the Catalyst console's workflow instance.

Show it on screen before and after the kill.

### 14.2 `scripts/recovery_report.py <run_id>`
This calls `GET /runs/{id}/report` and prints a table like this one:
```
Run r-inc-T6-1  workflow=disruption_workflow  status=COMPLETED
step              attempts  status     before_crash  tokens
triage            1         done       yes           1,180
replan:O1..O5     1         done       yes (kept)    4,410
replan:O6..O8     2         done       no (retried)  2,690
approve-O1..O8    -         approved   -             -
dispatch:O1..O8   1         committed  -             0
Kept tokens: 5,590   Re-spent tokens: 2,690   Revisions: 0   Held: 0
Duplicate ASSIGNED_TO: 0   Duplicate notifications: 0
```

### 14.3 Reviewer path: `uv run python scripts/reviewer_demo.py`
This is headless and uses `DAPR_MODE=oss`, so no Catalyst account is needed. It:
1. resets,
2. starts the sidecar, worker and ops server,
3. fires the incident,
4. arms the `replan` kill,
5. prints the workflow status while the worker is down,
6. restarts the worker, approves every order through `POST /runs/{id}/approve`, and waits for the run to complete,
7. prints the recovery report.

Nasiko is optional on this path; the report uses the local counters.

### 14.4 README structure (Agent B)
1. **Problem and result.**
2. **Architecture diagram:** worker, ops server and simulator, Redis, Catalyst, Relate, Nasiko.
3. **Diagrid integration:**
   - Link `workflow/workflow.py` and `workflow/activities.py`.
   - Name the recovered step, `replan_order_activity`, and the approval waits.
   - State the guarantee plainly.
4. **Run and recovery steps:** prerequisites, `verify_setup.py`, the seeded day and the T6 breakdown, how to kill and restart, and how to recognize the same run. Then the reviewer path.
5. **Retries and repeated external actions:** `MERGE` on decision IDs, the outbox, the feasibility re-check, revisions, at-least-once, and why demo C was dropped.
6. **Evidence:** the video, a sample report, screenshots.
7. **What a plain-CrewAI run would do:** one paragraph.
8. **Dependencies and credits.**
9. **Pre-existing code.**

### 14.5 Video checklist (3–5 minutes)
- [ ] The run ID is on screen before the kill.
- [ ] Some steps are completed before the kill.
- [ ] The kill itself, then "worker offline".
- [ ] The workflow status while the worker is down: same run, not completed.
- [ ] The restart, with kept and retried steps visible.
- [ ] Demo B: approve while the worker is down, restart, dispatch.
- [ ] The completed run, the map updated, the recovery report.
- [ ] The Nasiko flow before and after.
- [ ] A spoken explanation of retries and repeated actions.

### 14.6 Secrets
- Only `.env.example` is committed.
- Run `gitleaks detect` before pushing.
- Data is synthetic.
- Change Nasiko's default password.
- Keep `.env`, the Catalyst token and keys off screen.
- Check that the repo is public and its links work for a logged-out visitor.

## 15. Reliable kill timing (`DEMO_MODE=1`)

### 15.1 Same incident, same N
Reset, the fixed seed, `INCIDENT_AT_S` and `SIM_SPEED` give the same stranded orders every time. N comes from the incident's undelivered list, never from the LLM.

### 15.2 Paced re-plans (inside `replan_order_activity`, which is sync)
```python
started = time.monotonic()
result = run_replanner(inp.order_id)                       # real LLM + tools
if DEMO_MODE and inp.attempt == 1 and inp.revision == 0:
    target = REPLAN_BASE_S + inp.index * replan_gap_s(inp.total)
    time.sleep(max(0, target - (time.monotonic() - started)))
return result

def replan_gap_s(n):
    if n <= 1:
        return 0
    return min(REPLAN_MAX_GAP_S, max(REPLAN_MIN_GAP_S, REPLAN_SPREAD_S / (n - 1)))
```
- `index` and `total` come from Triage's result in workflow history, so they are deterministic on replay.
- `REPLAN_BASE_S` must exceed the slowest real LLM call.
- Skip pacing on attempts of 2 or more, and on revisions.

### 15.3 Armed kill (ops server)
- **`at: "replan"`:**
  - `k = clamp(round(N × KILL_FRACTION), 1, N − 1)`.
  - On the *k*-th `step_completed` for `replan:*` (attempt 1), wait `KILL_DELAY_MS`, then kill.
  - Log what was expected and what was observed, for example `N=8 k=5 done=5 running=3`.
- **`at: "approval"`:** once all N `approval_requested` events have arrived, wait `KILL_DELAY_MS`, then kill.
- **Kill now** stays available as a manual override.

### 15.4 Restart
- `/chaos/restart` runs `start_worker.py` and waits for `/health`. Target: under 5 seconds.
- On stage, leave the worker down for about 10 seconds. Show the same run ID in the Catalyst console, and the map still moving.

## 16. Done when
- After reset, the vehicles drive and deliveries tick off.
- The incident fires and starts exactly one run, even when its API call is retried.
- A full run completes: every stranded order is committed (or held, with a reason). Rescue vehicles visit T6 once each and deliver.
- **Demo A:** after a kill mid-fan-out, only the unfinished re-plans run again, and the same Nasiko flow continues.
- **Demo B:** approving while the worker is down, then restarting, completes the run.
- The dispatch double-run test passes: one Decision, one `ASSIGNED_TO`, one Notification.
- The reviewer script prints a report with the same run ID, kept and retried steps, and zero duplicates.
- The UI stays up through a kill and shows "worker offline" within 3 seconds.
- The repo passes a secret scan.
