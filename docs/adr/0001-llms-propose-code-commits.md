# LLMs propose, code commits

The Re-planner agent (an LLM) only produces proposals. The Dispatcher is a plain, deterministic activity and the only writer of re-assignments: it re-checks feasibility, commits with `MERGE` on the decision ID `run_id:order_id`, rebuilds the vehicle's route, and sends notifications through the outbox. The plan originally made the Dispatcher a CrewAI agent. We rejected that because dispatch is the step that runs again after a crash, and an LLM there could decide differently on the second attempt. `MERGE ... ON CREATE SET` would then keep attempt 1's vehicle on the Decision while `ASSIGNED_TO` followed attempt 2's choice.

## Consequences

- The crew is Triage and the Re-planner. "A team of agents handing off work" is still true; it now hands off to code.
- Dispatch has no LLM latency, so there is nothing to interrupt during it. Demo C (kill during dispatch) was dropped. The README explains the guarantee instead.
