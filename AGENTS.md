# Fleet Disruption Response

A hackathon build in which two coding agents work in parallel on one repo:
- **Agent A** builds the worker: CrewAI, Dapr workflow and Relate.
- **Agent B** builds the ops server, simulator and web UI.

Your starting prompt says which agent you are.

## Read first
- `PLAN.md`: the handoff. Start with §0, which covers scope, timeline, contracts and folder ownership. (`INITIAL_PLAN.md` is superseded history; build from `PLAN.md`.)
- `GLOSSARY.md`: the domain terms. Use these exact words in code, events, logs and docs.
- `docs/adr/`: the decisions behind the design. Where an ADR or the glossary disagrees with `PLAN.md`, the ADR or glossary wins.

## Coordination log: `COORDINATION.md`
The log is how the two agents stay out of each other's way. The entry format is in the file's header.

**Read the log:**
- at the start of every session,
- before you edit a contract,
- before every commit,
- and at least every 30 minutes while you work.

Read entries newest first, down to the last one you've already seen.

Contracts are:
- `data/snapshot.json`
- the event schema on `fleet-events`
- the worker API and the ops server API
- the `dispatch_committed` fixture in `data/fixtures/`
- `run/worker.pid`
- env vars and ports

**Write an entry** in the same commit as any change that:
- changes a contract,
- adds a dependency, an env var, a port or a shared file,
- departs from `PLAN.md`,
- or leaves you blocked on the other agent or the human.

A change confined to your own folders that nobody else relies on needs no entry.

**On conflict:** suppose an entry from the other agent clashes with your work, or a contract change you need touches their side. Add an entry that names the clash and asks the human, tell the human in chat, and keep building against the current contract until the human decides. Contracts change only with the human's approval.

## Working rules
- Stay inside the folders `PLAN.md` §0 "Ownership" gives your agent. `COORDINATION.md` is shared. `PLAN.md`, `GLOSSARY.md` and `docs/adr/` belong to the human, so propose changes to them through the log.
- Load the project-local tools in every new shell before running anything: `. .\env.ps1` in PowerShell, or `source env.sh` in bash. They put uv, Python 3.12 and the Dapr CLI from `.tools/` on PATH. Install anything new into the project (`uv add`, `npm install` in `web/`) and record it in `DEPENDENCIES.md`.
- The dev machine is Windows. Write scripts as `scripts/*.py`, run with `uv run python scripts/<name>.py`, so they also work on macOS and Linux.
- Keep secrets in `.env` only. Commit `.env.example` with empty values.
- `CLAUDE.md` and `AGENTS.md` are identical copies, one for Claude Code and one for opencode. Edit both in the same commit.
