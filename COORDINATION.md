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
