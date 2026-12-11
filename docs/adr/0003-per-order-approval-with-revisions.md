# Per-order approval, with revisions

A person approves or rejects each stranded order's proposal separately. We chose this over one batch gate for the whole run. Each order runs its own pipeline (propose → wait for `approve-<order_id>` → dispatch) inside one `when_all`, so an approved order dispatches without waiting for the others. An **Approve all** button sends every event, so the demo stays one click.

If the Dispatcher finds a proposal no longer feasible (capacity or shift end), it writes no decision. The orchestrator then schedules a **revision**: a fresh re-plan against current state, which needs its own approval. After 2 revisions the order is **held**. A rejected proposal is also held, with no automatic re-plan.

## Consequences

- A revision is not an attempt. Attempts come only from crashes, so the recovery report's "re-spent tokens" still means crash cost alone.
- Approvals are raised against the workflow runtime (Catalyst, or the sidecar in OSS mode), not the worker. They are stored while the worker is down and consumed when it returns.
- Event names must match `^[a-zA-Z0-9_-]+$` (a Catalyst rule), hence `approve-O4` and not `approve:O4`.
- The UI shows one row per stranded order instead of a single chain.
