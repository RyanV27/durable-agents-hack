# Fleet Disruption Response

A durable multi-agent response to a vehicle breakdown, built with CrewAI, Relate (Neo4j), Diagrid Catalyst (Dapr Workflow) and Nasiko.

Every run in this README is `r-inc-T6-1`: the Run for Incident `inc-T6-1`. The same ID is shown in the UI top bar, on every event and log line, on the `Run` node, in the recovery report, in the Nasiko flow and in the Catalyst workflow instance.

> **Status:** hackathon build, in progress. Every `TODO:` marks something not verified yet.

---

## 1. Problem and result

**Problem.** Six vehicles, T1–T6, are delivering about 30 orders. T6 breaks down. Its undelivered orders become **Stranded Orders**, and each one needs a new vehicle soon. The response is made of slow LLM steps plus a human Approval, so it has to survive the process running it being killed at any point without:
- sending two vehicles to one order,
- or paying again for work that already finished.

**What the Run does:**
1. **Triage** (CrewAI agent) ranks the Stranded Orders by urgency. The *set* of orders comes from the Incident, not from the LLM.
2. **Re-planner** (CrewAI agent, one per order, in parallel) picks a rescue vehicle from at most 3 feasible candidates and writes a **Proposal** with a reason and ETA.
3. **Approval**: a person approves or rejects each Proposal separately. An **Approve all** button is also available.
4. **Dispatcher** (deterministic code, not an agent) re-checks feasibility, commits a **Decision**, and rebuilds the rescue vehicle's route: its own stops, one **Transfer** at T6, then the stranded deliveries.
5. If a Proposal is no longer feasible, a **Revision** follows (at most 2). After that, or on rejection, the order is **Held**.

**Result (target, see Evidence).** We kill the worker hard (`TerminateProcess` / SIGKILL) partway through the re-plan fan-out and restart it. The same Run continues. Re-plans that finished are kept, and only the unfinished ones get a second **Attempt**. The target is zero duplicate dispatches.

`TODO:` final numbers from a real run (N, kept tokens, re-spent tokens, restart time).

## 2. Architecture

```mermaid
flowchart LR
  subgraph web["Web: Vite + React + TS"]
    UI["Map, one row per order, counters, controls"]
  end

  subgraph ops["Ops server :8100 (never killed)"]
    SSE["FastAPI SSE /events"]
    CHAOS["Chaos controller<br/>arm / kill / restart"]
    APPR["Approvals /approve"]
    SIM["Simulator loop<br/>movement, incident, Transfer, delivery"]
  end

  subgraph worker["Worker :8000 (the process we kill)"]
    API["FastAPI worker API"]
    WF["Dapr workflow runtime<br/>disruption_workflow"]
    CREW["CrewAI: Triage, Re-planner"]
    DISP["Dispatcher (code)"]
    GS["GraphService thread"]
  end

  subgraph redis["Redis"]
    STREAM[("fleet-events stream")]
    LIVE[("fleet-live hash")]
  end

  RT["Workflow runtime<br/>Diagrid Catalyst, or OSS daprd sidecar"]
  RL[("Relate .rl file<br/>data/fleet.rl")]
  NAS["Nasiko<br/>flows, OTLP spans, LLM router"]

  UI <-- "SSE + REST" --> ops
  SSE -- "tail from 0" --> STREAM
  SIM -- "positions, delivered, transferred" --> LIVE
  SIM -- "incident, vehicle events" --> STREAM
  SIM -- "POST /incidents" --> API
  CHAOS -- "kill PID in run/worker.pid<br/>restart via start_worker.py" --> worker
  APPR -- "raiseEvent approve-order-revision" --> RT

  API --> WF
  WF <-- "orchestration, history, events" --> RT
  WF --> CREW
  WF --> DISP
  CREW --> GS
  DISP --> GS
  GS --> RL
  CREW -- "read positions" --> LIVE
  worker -- "step, llm_call, approval_requested,<br/>dispatch_committed, heartbeat" --> STREAM
  CREW -- "LLM calls via router" --> NAS
  worker -- "OTLP spans: run_id, step, attempt" --> NAS
```

- **Approvals go from the ops server straight to the workflow runtime** (`raiseEvent`), not to the worker. They are stored in workflow history while the worker is down and consumed when it returns.
- **Each fact has one owner** (ADR 0002). Redis `fleet-live` owns live state: positions and delivered orders. The Relate graph owns plans and history: assignments, Decisions, Runs, Steps and Notifications. Only the worker opens the `.rl` file, through a single `GraphService` thread.
- **The UI survives the kill.** The ops server serves it and replays `fleet-events` from `0`. The worker shows as offline when no heartbeat arrives for 3 seconds.

Design decisions: [`docs/adr/`](docs/adr/). Domain terms: [`GLOSSARY.md`](GLOSSARY.md).

## 3. Diagrid integration

- Orchestrator: [`workflow/workflow.py`](workflow/workflow.py). Activities: [`workflow/activities.py`](workflow/activities.py). `TODO:` confirm both paths once Agent A lands them.
- Runtime: Diagrid Catalyst for the demo (`DAPR_MODE=catalyst`). Reviewers can use an OSS Dapr standalone sidecar (`DAPR_MODE=oss`).
- The workflow instance ID is the Run ID: `run_id = "r-" + incident_id` = `r-inc-T6-1`. A repeated `POST /incidents` returns the existing Run, so one Incident has exactly one Run.

**Shape:**
```
disruption_workflow(r-inc-T6-1)
  open_trace_activity            -> Nasiko flow_id, kept in history
  triage_activity                -> ranked Stranded Orders (N)
  replan_order_activity x N      -> one Proposal per order      <- demo A kill
  per order: wait_for_external_event("approve-<order>-<revision>")  <- demo B kill
     approved -> dispatch_order_activity -> committed, or a Revision
     rejected -> Held
```

**The recovered steps:**
- `replan_order_activity`: in demo A, the worker dies after *k* of *N* re-plans have finished. On restart, the *k* finished results replay from workflow history. Only the *N − k* unfinished re-plans run again, as attempt 2.
- The approval waits: in demo B, the worker dies while every order waits on `approve-<order_id>-<revision>`. Approvals sent while it is down are stored by the runtime. On restart they are consumed and the orders dispatch.

**The guarantee.** A completed activity never runs again. An activity in flight at crash time runs again, as a new Attempt (at-least-once). Section 5 explains why that second run is harmless.

## 4. Run and recovery

### Prerequisites
- Windows 11, macOS or Linux; Docker; Node 22 for the web build.
- Project-local tools in every new shell:
  - PowerShell: `. .\env.ps1`
  - bash: `source env.sh`
  
  These put uv, Python 3.12 and the Dapr CLI from `.tools/` on `PATH`. See [`DEPENDENCIES.md`](DEPENDENCIES.md).
- Redis on `REDIS_URL`. `dapr init` starts one as `dapr_redis`.
- A Diagrid Catalyst project and API token, or `DAPR_MODE=oss`.
- Nasiko running locally (Docker Compose). `TODO:` Nasiko setup steps and which version we used.
- `.env`, copied from `.env.example` and filled in. Never commit it.

### Setup
```powershell
. .\env.ps1
uv sync
Copy-Item .env.example .env      # then fill in the values
uv run python scripts/verify_setup.py
cd web; npm install; npm run build; cd ..
```
`verify_setup.py` checks Python 3.12, the `crewai` / `dapr.ext.workflow` / `relate` imports, a Relate `RETURN 1`, Redis, the runtime, Nasiko and one completion through the router. Each failure prints a one-line fix.

`TODO:` paste the real `verify_setup.py` output.

### Start a run
```powershell
uv run python scripts/reset.py          # re-seed; refuses while the worker is alive
uv run python scripts/start_worker.py   # worker on :8000, writes run/worker.pid
uv run python scripts/start_ops.py      # ops server + simulator on :8100
```
Open **http://localhost:8100**. The ops server serves the built page from `web/`. For front-end work, run `npm run dev` in `web/` instead.

**The seeded day:** 6 vehicles, T1–T6, with about 30 orders, already routed. T6 carries 6–8. At `INCIDENT_AT_S` (or on **Trigger incident**), T6 breaks down and turns red. Its undelivered orders become the Stranded Orders, and the Run `r-inc-T6-1` starts.

### Kill and restart
From the UI controls, or directly:

| Action | Endpoint |
|---|---|
| Arm a kill after *k* of *N* re-plans (demo A) | `POST /chaos/arm {"at": "replan"}` |
| Arm a kill once all approvals are waiting (demo B) | `POST /chaos/arm {"at": "approval"}` |
| Kill now | `POST /chaos/kill` |
| Restart the worker, waiting for `/health` | `POST /chaos/restart` |
| Approve (works while the worker is down) | `POST /approve {"order_id": "O4" \| "all", "approved": true}` |

```powershell
Invoke-RestMethod -Method Post http://localhost:8100/chaos/arm -ContentType application/json -Body '{"at":"replan"}'
Invoke-RestMethod -Method Post http://localhost:8100/chaos/restart
```
`/chaos/arm` also takes optional `fraction` and `delay_ms`; the defaults come from `KILL_FRACTION` and `KILL_DELAY_MS`. The kill is a real hard kill of the PID in `run/worker.pid`. The ops server, the simulator and the map keep running.

### Recognize the same Run
- The UI top bar still shows `r-inc-T6-1` after the restart. Finished re-plans are marked **kept**, and the retried ones **attempt 2**.
- While the worker is down, the Catalyst console (or the OSS sidecar) shows workflow instance `r-inc-T6-1` as running, not completed.
- The Nasiko flow for the Run continues after the restart; it is not a new flow.
- `uv run python scripts/recovery_report.py r-inc-T6-1` prints attempts, kept and re-spent tokens, and duplicate counts per step.

### Reviewer path (headless, no Catalyst account)
```powershell
uv run python scripts/reviewer_demo.py
```
This uses `DAPR_MODE=oss`. It resets, starts the sidecar, worker and ops server, fires the Incident, arms the `replan` kill, and prints the workflow status while the worker is down. It then restarts the worker, approves every order, waits for completion and prints the recovery report. Nasiko is optional on this path; the report uses local token counters.

## 5. Retries and repeated external actions

At-least-once is the honest guarantee: an activity in flight at crash time runs again. These measures make the second run harmless:

- **Deterministic Decision IDs.** A Decision's ID is `run_id:order_id`, for example `r-inc-T6-1:O4`. It is written with `MERGE ... ON CREATE SET`, never `CREATE`. The old `ASSIGNED_TO` is deleted and the new one merged, so a re-run leaves one Decision and one assignment.
- **Notifications go through an outbox.** A `Notification` node has the ID `decision_id:recipient`. The sender sends only rows still `pending`, then marks them `sent`.
- **Feasibility is re-checked at commit.** The Dispatcher checks capacity at the Transfer, the driver's shift end and cargo certification against current state, because the world moves while the worker is down or a person is deciding.
- **Revisions, not silent changes.** If a Proposal is no longer feasible, no Decision is written. A Revision is planned and needs its own Approval (event `approve-<order>-<revision>`), so a late click can never approve a newer Proposal. After 2 Revisions the order is Held. A Revision is not an Attempt, so it never counts as re-spent tokens (ADR 0003).
- **The route rebuild is pure.** It is a function of assignments and live state, so running it twice yields the same route.
- **The orchestrator is deterministic.** It makes no LLM calls, does no I/O and emits no events while replaying.
- **Why demo C (kill during dispatch) was dropped.** The Dispatcher is plain code with no LLM latency, so there is no real window to kill in (ADR 0001). An LLM Dispatcher could choose a different vehicle on its second attempt. Instead, a unit test runs `dispatch_order_activity` twice and asserts one Decision, one `ASSIGNED_TO` and one Notification. `TODO:` link the test file and its result once it exists.

## 6. Evidence

- **Video (3–5 min):** `TODO:` link. It covers demo A live and demo B (approving while the worker is down).
- **Sample recovery report:** `TODO:` paste real `recovery_report.py r-inc-T6-1` output.
- **Screenshots:** `TODO:` add them, with no secrets on screen:
  - the UI before the kill
  - worker offline
  - after the restart, with kept and attempt-2 steps
  - the Catalyst instance `r-inc-T6-1`
  - the Nasiko flow before and after the kill

### Tracing with Nasiko
- `open_trace_activity` creates one Nasiko flow per Run. Its `flow_id` is kept in workflow history and on the `Run` node, so the same flow continues after a restart.
- LLM calls go through Nasiko's OpenAI-compatible router (`OPENAI_BASE_URL`), with the flow's `traceparent`.
- OTLP spans go to `OTEL_EXPORTER_OTLP_ENDPOINT` with `run_id`, `step`, `attempt` and token counts. Each UI step links to its span.
- `TODO:` Nasiko specifics: the flow URL format, screenshots, and whether the router or the direct-LLM fallback was used.

## 7. What a plain-CrewAI run would do

Without a durable runtime, the crew lives in the process's memory. Kill it mid-fan-out and the Run is gone: the Proposals already produced, the tokens spent on them and the place in the approval wait are all lost. A restart begins again from Triage and pays for every re-plan a second time. Approvals clicked while the process was down have nowhere to go. Any dispatch that was half done leaves no record of whether it committed. We did not build this control run; this paragraph is the comparison.

## 8. Dependencies and credits

- [CrewAI](https://github.com/crewAIInc/crewAI): Triage and Re-planner agents.
- [Diagrid Catalyst](https://www.diagrid.io/catalyst) and [Dapr Workflow](https://docs.dapr.io/developing-applications/building-blocks/workflow/) (`dapr-ext-workflow`, `diagrid[crewai]`): durability.
- [Relate by Neo4j](https://pypi.org/project/relate-db/) (`relate-db`): embedded graph, queried with Cypher.
- Nasiko: tracing and the LLM router.
- Python: `networkx`, `fastapi`, `uvicorn`, `sse-starlette`, `redis`, `psutil`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp`, `python-dotenv`, `a2a-sdk`, `pytest`, `ruff`. See [`pyproject.toml`](pyproject.toml).
- Front end: Vite, React, TypeScript. See `web/package.json`.
- Redis.

What is installed where, and how to remove it: [`DEPENDENCIES.md`](DEPENDENCIES.md).

## 9. Pre-existing code

None. Everything in this repository was written during the hackathon, apart from the open-source dependencies listed above. `TODO:` confirm before submission.

Data is synthetic. Secrets live only in `.env`; only `.env.example` is committed.
