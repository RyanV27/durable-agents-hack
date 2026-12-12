"""disruption_workflow: the durable orchestrator (PLAN §4.1).

Deterministic: no LLM, no clock, no randomness. The only side effect is
publishing UI events, and only when `ctx.is_replaying` is false (PLAN §12.2).
"""
from __future__ import annotations

from datetime import timedelta

import dapr.ext.workflow as wf

from events.publisher import publish
from workflow import activities as a

MAX_REVISIONS = 2
# A transient LLM/API error retries the activity instead of failing the Run.
LLM_RETRY = wf.RetryPolicy(first_retry_interval=timedelta(seconds=2), max_number_of_attempts=3,
                           backoff_coefficient=2.0)

wfr = wf.WorkflowRuntime(maximum_thread_pool_workers=16)

open_trace = wfr.activity(name="open_trace_activity")(a.open_trace_activity)
triage = wfr.activity(name="triage_activity")(a.triage_activity)
replan = wfr.activity(name="replan_order_activity")(a.replan_order_activity)
dispatch = wfr.activity(name="dispatch_order_activity")(a.dispatch_order_activity)
hold = wfr.activity(name="hold_order_activity")(a.hold_order_activity)
finish = wfr.activity(name="finish_run_activity")(a.finish_run_activity)


def _emit(ctx, type_: str, run_id: str, **data) -> None:
    if not ctx.is_replaying:
        publish(type_, run_id, agent="orchestrator", data=data)


@wfr.workflow(name="disruption_workflow")
def disruption_workflow(ctx: wf.DaprWorkflowContext, inp: dict):
    run_id = ctx.instance_id
    incident = inp["incident"]
    base = {"run_id": run_id, "incident": incident}

    trace = yield ctx.call_activity(open_trace, input=base)
    flow_id = trace.get("flow_id")
    base["flow_id"] = flow_id

    tri = yield ctx.call_activity(triage, retry_policy=LLM_RETRY, input={
        **base, "undelivered_order_ids": inp["undelivered_order_ids"]})
    ranking = tri["ranking"]
    n = len(ranking)
    _emit(ctx, "workflow_started", run_id, total=n, flow_id=flow_id)

    proposals = yield wf.when_all([
        ctx.call_activity(replan, retry_policy=LLM_RETRY, input={**base, "order_id": r["order_id"], "index": i,
                                         "total": n, "revision": 0})
        for i, r in enumerate(ranking)])

    pending: dict = {}  # approval task -> (order_id, proposal)

    def request(p: dict):
        oid, rev = p["order_id"], p["revision"]
        _emit(ctx, "approval_requested", run_id, order_id=oid, revision=rev, proposal={
            "vehicle_id": p["vehicle_id"], "reason": p["reason"],
            "eta_min": p["eta_min"], "late": p["late"]})
        pending[ctx.wait_for_external_event(f"approve-{oid}-{rev}")] = (oid, p)

    for p in proposals:
        if p["vehicle_id"] is None:
            yield ctx.call_activity(hold, input={**base, "order_id": p["order_id"],
                                                 "reason": "no_candidate"})
        else:
            request(p)

    committed, held = [], []
    while pending:
        done = yield wf.when_any(list(pending.keys()))
        oid, p = pending.pop(done)
        approved = bool((done.get_result() or {}).get("approved"))
        _emit(ctx, "approved" if approved else "rejected", run_id,
              order_id=oid, revision=p["revision"])
        if not approved:
            yield ctx.call_activity(hold, input={**base, "order_id": oid, "reason": "rejected"})
            held.append(oid)
            continue
        res = yield ctx.call_activity(dispatch, input={
            **base, "order_id": oid, "vehicle_id": p["vehicle_id"], "reason": p["reason"],
            "revision": p["revision"]})
        if res["status"] == "committed":
            committed.append(oid)
            continue
        _emit(ctx, "proposal_stale", run_id, order_id=oid, revision=p["revision"],
              reason=res["reason"])
        if p["revision"] >= MAX_REVISIONS:
            yield ctx.call_activity(hold, input={**base, "order_id": oid,
                                                 "reason": "revisions_exhausted"})
            held.append(oid)
            continue
        np_ = yield ctx.call_activity(replan, retry_policy=LLM_RETRY, input={
            **base, "order_id": oid, "index": 0, "total": n, "revision": p["revision"] + 1})
        if np_["vehicle_id"] is None:
            yield ctx.call_activity(hold, input={**base, "order_id": oid, "reason": "no_candidate"})
            held.append(oid)
        else:
            request(np_)

    yield ctx.call_activity(finish, input=base)
    return {"committed": committed, "held": held + [p["order_id"] for p in proposals
                                                     if p["vehicle_id"] is None]}
