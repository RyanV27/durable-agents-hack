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
