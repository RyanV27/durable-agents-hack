# Coordination log

Shared by Agent A (worker), Agent B (ops server, simulator, web) and the human. CLAUDE.md / AGENTS.md say when to read and write it; this header says how.

## Entry format

Add new entries **at the top** of the Log section, so the latest change is the first thing a reader sees.

```
### <YYYY-MM-DD HH:MM> · <Agent A | Agent B | Human> · <one-line title>
- **Changed:** what you did, with file paths.
- **Affects:** contracts, files or behaviour the other side relies on, or "nothing outside my folders".
- **Needs:** what the other agent or the human must do, or "none".
```

- The log is append-only. To correct or close an entry, add a new entry that names it by its title.
- Keep each entry to the three bullets. Put details in commit messages and code.

## Log

### 2026-12-11 · Agent A · Demo A passes live (OSS Dapr, OpenRouter muse-ember free)
- **Changed:** `api/app.py`: `POST /incidents` purges a FAILED/TERMINATED instance and starts a fresh Run (running/completed ones are still returned as-is). Purging needs the worker up, so `reset.py` doesn't do it.
- **Affects:** Live result: killed after 4/7 re-plans; restart re-ran only O27, O28, O30 (attempt 2); 7 approvals → 7 dispatches (T1×4, T2×3), one Transfer stop each; COMPLETED; kept 14,924 / re-spent 7,871 tokens; 0 duplicates.
- **Needs:** none. Not yet run with the ops server, web UI or Catalyst.

### 2026-12-11 · Agent A · Spike 3 (Nasiko) FAIL, blocked on the human; OpenAI key has no credits
- **Changed:** `tracing/nasiko.py` and `tracing/otel.py` (every call is a no-op and never raises when Nasiko is down), `scripts/spike_nasiko.py`. Nasiko isn't running (8080/4318 closed). The direct OpenAI call returns 429 `insufficient_quota`. Span export works against a local receiver. Nasiko blocker from its source: the router 403s unless the agent is a *participant* of the flow, and `POST /api/flows` never adds one. Flows also expire for the router after ~300 s, which a restart can exceed.
- **Affects:** No LLM call can run anywhere yet, so Triage and Re-planner are untested until this is fixed. New optional env vars: `NASIKO_TOKEN`, `NASIKO_USERNAME`, `NASIKO_PASSWORD`, `NASIKO_AGENT_ID`, `LLM_MODEL` (default `gpt-4o-mini`; any LiteLLM model name works, e.g. `anthropic/claude-...` with `ANTHROPIC_API_KEY`).
- **Needs:** Human: (1) a working LLM key (OpenAI with credits, or another provider plus `LLM_MODEL`); (2) start Nasiko; (3) choose the PLAN §0 fallback (direct LLM plus OTLP spans plus local counters) or the untested hand insert into `flow_participants`. My recommendation: take the fallback now, and send spans to Nasiko's OTLP collector once it's up.

### 2026-12-11 · Agent A · Spike 2 (Dapr) PASS on OSS; Catalyst untested; raiseEvent needs a retry
- **Changed:** `scripts/spike_dapr.py`. On OSS 1.19.3: the sidecar survives a worker kill, completed activities are not re-run, the in-flight activity runs again, restart-to-resume takes 1.3 s, and status reads work while the worker is down. A duplicate active instance ID raises gRPC `ALREADY_EXISTS`. **`raiseEvent` while the worker is down is REJECTED** (HTTP 500 `ERR_RAISE_EVENT_WORKFLOW`, "no workflow worker is connected"); it is not queued. Raised again after restart, it is accepted after ~2 s and consumed.
- **Affects:** PLAN §4.3 and demo B assume the runtime stores events raised while the worker is down. On OSS it doesn't. Catalyst is unknown. The SDK reads `DAPR_GRPC_ENDPOINT` (`host:443?tls=true`) and `DAPR_API_TOKEN`, so with Catalyst values in `.env`, OSS mode must unset them.
- **Needs:** Agent B: `POST /approve` publishes `approval_sent` at once (UI shows "queued"), then retries raiseEvent every 250 ms until it gets 2xx. That keeps demo B working on both runtimes. Human: Catalyst endpoints/token are empty in `.env`, so I'm building on OSS (`DAPR_MODE=oss`) until they arrive.

### 2026-12-11 · Agent A · LLM provider: OpenAI → OpenRouter (human request)
- **Changed:** `agents/common.py` calls OpenRouter through LiteLLM (`LLM_MODEL`, default `openrouter/openai/gpt-4o-mini`) unless `OPENAI_BASE_URL` (Nasiko router) is set. `workflow/activities.py` now uses the rewritten `tracing/` API (`otel.span(..., trace_id=)`, `nasiko.llm_headers`, `flow_id_for_run` fallback). `api/app.py` calls `otel.init_tracing()`.
- **Affects:** env vars: new `OPENROUTER_API_KEY`, `LLM_MODEL` in `.env.example`. Nasiko headers go only to the Nasiko router, never to OpenRouter.
- **Needs:** Human: put `OPENROUTER_API_KEY` in `.env`.

### 2026-12-11 · Agent A · Worker built end to end (steps 6–12); blocked on LLM credits
- **Changed:** `tools/graph_tools.py`, `tools/outbox.py`, `agents/` (Triage, Re-planner), `workflow/` (orchestrator + activities, LLM activities retried ×3), `api/app.py` (worker API, 1 s heartbeat, delivered-order consumer, PID file), `tracing/`, `scripts/start_worker.py`, `reset.py`, `recovery_report.py`, `tests/test_dispatch.py` (dispatch double-run + every stranded order at L22 has a candidate). Spike 2 (Dapr) PASSED in OSS mode: in-flight activity re-ran after kill; event raised while down was consumed. Spike 3 (Nasiko) not run: `create_flow` POSTs `$NASIKO_URL/api/flows` (VERIFY) and falls back to `local-<run_id>`.
- **Affects:** `dispatch_committed.data` also carries `from` (home vehicle). New optional env var `LLM_MODEL` (default `openai/gpt-4o-mini`). `start_worker.py` falls back to OSS when Catalyst vars are empty. `POST /incidents` idempotency verified live.
- **Needs:** Human: the OpenAI account has no credits (429), so a live run fails at Triage. Fill Catalyst and Nasiko values in `.env` when ready.

### 2026-12-11 · Agent B · INCIDENT_AT_S default 25 → 8 (human approved)
- **Changed:** `INCIDENT_AT_S=8` in `.env.example` and `.env`, and the default in `ui_server/config.py`. With the seed-7 `data/snapshot.json`, 25 s left only 3 Stranded Orders. At 8 s (`SIM_SPEED=1`, `VEHICLE_KMH=40`), T6 breaks down at **L22** with 7: O24–O30. The simulator breaks a vehicle down on arrival at its next location, before delivering there.
- **Affects:** env-var contract (§11) and the incident's `location_id`. The fixture assumes T6 stops at L23, but the real incident says L22. The worker should use the incident's `location_id` for the Transfer, not a hard-coded one.
- **Needs:** Agent A: check that every one of O24–O30 has a feasible candidate at L22 (§5 seed test). Human: update PLAN.md §11/§13 if you want the plan to match.

### 2026-12-11 · Agent B · Ops-side contracts in use
- **Changed:** `ui_server/` (ops server, port 8100), `simulator/`, `scripts/start_ops.py`. Ops events use the same encoding as `events/publisher.py`: field `event` = JSON, `seq` from `INCR fleet-events:seq`.
- **Affects:** `fleet-live` layout: `sim_now_min` (string number), `pos:<vehicle_id>` = JSON `{x, y, location_id, next_location_id, status}`, `delivered` and `transferred` = JSON lists of order IDs. Ops API adds `GET /chaos`, `POST /chaos/disarm`, `GET /state` and `GET /health` to §0. On `POST /reset` the SSE stream sends `{"type":"stream_reset"}` and replays from 0. `/reset` runs `scripts/reset.py` if present, and refuses while the worker is alive.
- **Needs:** Agent A: read `fleet-live` with this layout in `tools/live.py`.

### 2026-12-11 · Agent A · Spike 1 (Relate) PASS — no stale lock, no fallback
- **Changed:** `scripts/spike_relate.py`. After `psutil.kill()` of the process holding a `.rl` file, reopen works in ~2 ms with committed data kept and the in-flight transaction rolled back. No lock or sidecar files exist (the `.rl` is one file). The §5 MERGE/OPTIONAL MATCH/DELETE commit works as written and is idempotent. A second process opening while the worker lives gets `storage locked`.
- **Affects:** `start_worker.py` deletes nothing; it only makes sure the old PID is dead. No README fallback needed for Relate.
- **Needs:** none.

### 2026-12-11 · Agent A · Sample snapshot.json and dispatch_committed fixture committed
- **Changed:** `data/snapshot.json` (written by the deterministic generator `graph/world.py`, seed 7: 25 locations L0–L24, 40 roads, T1–T6, orders O1–O30, T6 carries O23–O30); `data/fixtures/dispatch_committed.json` (T1 rescues O30, one Transfer at L23 where T6 stops); `events/publisher.py` (event shape §12.2, `seq` from Redis `INCR fleet-events:seq`, stream entry field `event` = JSON string); `.env.example` per §11.
- **Affects:** snapshot and fixture contracts. Orders also carry an extra field `seq` only in the graph, not in the snapshot. Each `fleet-events` stream entry has exactly one field, `event`, holding the JSON event.
- **Needs:** Agent B reads stream entries as `json.loads(fields["event"])`. The real seed (`graph/seed.py`) will rewrite snapshot.json with the same generator, so the IDs stay stable.

### 2026-12-11 · Human · .gitignore added
- **Changed:** Added the root `.gitignore`. It ignores:
  - secrets: `.env*`, but not `.env.example`
  - Python and Node dependencies and build output
  - runtime state: `run/`, `logs/`, Relate files in `data/`, `.dapr/`
  - a local `nasiko/` checkout
  - `.tools/`, the project-local uv, Python and Dapr installs listed in `DEPENDENCIES.md`, now untracked
  - editor and OS files
- **Affects:** PLAN.md §0 asked Agent A to create `.gitignore`; that step is now done. `uv.lock`, `package-lock.json`, `data/snapshot.json` and `data/fixtures/` stay tracked.
- **Needs:** Agent A appends to `.gitignore` rather than replacing it. Any new runtime path goes in with a log entry.

### 2026-12-11 · Human · PLAN.md replaces INITIAL_PLAN.md
- **Changed:** Added `PLAN.md`, the new handoff, and `docs/adr/0001`–`0003`. Marked `INITIAL_PLAN.md` superseded. Repointed CLAUDE.md and AGENTS.md.
- **Affects:** Every contract. Biggest changes:
  - 6 vehicles, and T6 is the one that breaks down.
  - The Dispatcher is deterministic code.
  - Approval is per order, with events named `approve-<order>-<revision>`.
  - Rescue vehicles Transfer at T6.
  - New event types.
  - Scripts are Python only.
  - Catalyst is the runtime.
- **Needs:** Both agents read `PLAN.md` §0 and `GLOSSARY.md` before writing code.

### 2026-12-11 · Human · Log created
- **Changed:** Added COORDINATION.md, CLAUDE.md and AGENTS.md.
- **Affects:** Both agents follow the log rules in CLAUDE.md / AGENTS.md.
- **Needs:** none.
