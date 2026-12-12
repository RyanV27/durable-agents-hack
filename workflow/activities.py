"""Workflow activities (PLAN §4). Sync functions, run by Dapr on a thread pool.

Every activity may run more than once (at-least-once). Each records its Step
node so a re-run after a crash shows `attempt >= 2`, and the Dispatcher's
writes are idempotent (PLAN §6).
"""
from __future__ import annotations

import os
import time

from agents.common import StepCtx
from graph import queries as q
from graph.service import get_graph
from tools import graph_tools as gt
from tools import live as live_mod
from tools import outbox
from tools.routing import rebuild_route
from tracing import nasiko, otel


def _env_f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def replan_gap_s(n: int) -> float:
    if n <= 1:
        return 0.0
    return min(_env_f("REPLAN_MAX_GAP_S", 3), max(_env_f("REPLAN_MIN_GAP_S", 2),
                                                 _env_f("REPLAN_SPREAD_S", 20) / (n - 1)))


def _begin(run_id: str, step: str, agent: str, flow_id: str | None) -> StepCtx:
    attempt = q.start_step(get_graph(), run_id, step)
    ctx = StepCtx(run_id=run_id, step=step, attempt=attempt, agent=agent,
                  trace_id=flow_id)  # a Nasiko flow_id IS the trace id
    ctx.emit("step_started")
    return ctx


def _end(ctx: StepCtx, tin: int = 0, tout: int = 0, status: str = "done") -> None:
    gs = get_graph()
    if tin or tout:
        ctx.emit("llm_call", tokens_in=tin, tokens_out=tout)
        q.add_step_tokens(gs, ctx.run_id, ctx.step, ctx.attempt, tin, tout)
    q.complete_step(gs, ctx.run_id, ctx.step, tin, tout, status)
    ctx.emit("step_completed", tokens_in=tin, tokens_out=tout)


def _span(ctx: StepCtx):
    return otel.span(ctx.step, trace_id=ctx.trace_id, run_id=ctx.run_id, step=ctx.step,
                     attempt=ctx.attempt, agent=ctx.agent)


# --- activities -----------------------------------------------------------------

def open_trace_activity(actx, inp: dict) -> dict:
    gs = get_graph()
    inc = inp["incident"]
    q.upsert_incident(gs, inc["id"], inc["vehicle_id"], inc.get("type", "breakdown"), inc["location_id"])
    existing = q.run_node(gs, inp["run_id"])
    # Fall back to the same derived id when Nasiko is down, so spans still share one trace.
    flow_id = ((existing or {}).get("flow_id") or nasiko.create_flow(inp["run_id"])
               or nasiko.flow_id_for_run(inp["run_id"]))
    q.upsert_run(gs, inp["run_id"], inc["id"], flow_id)
    return {"flow_id": flow_id}


def triage_activity(actx, inp: dict) -> dict:
    from agents.triage import run_triage
    ctx = _begin(inp["run_id"], "triage", "triage", inp.get("flow_id"))
    with _span(ctx):
        out = run_triage(get_graph(), ctx, inp["incident"], inp["undelivered_order_ids"],
                         nasiko.llm_headers(inp.get("flow_id")))
    _end(ctx, out["tokens_in"], out["tokens_out"])
    return {"ranking": out["ranking"]}


def replan_order_activity(actx, inp: dict) -> dict:
    from agents.replanner import run_replanner
    oid, rev = inp["order_id"], int(inp.get("revision", 0))
    step = f"replan:{oid}" if rev == 0 else f"replan:{oid}#{rev}"
    ctx = _begin(inp["run_id"], step, "replanner", inp.get("flow_id"))
    started = time.monotonic()
    with _span(ctx):
        p = run_replanner(get_graph(), ctx, oid, inp["incident"], nasiko.llm_headers(inp.get("flow_id")))
    if os.getenv("DEMO_MODE") == "1" and ctx.attempt == 1 and rev == 0:
        target = _env_f("REPLAN_BASE_S", 6) + int(inp["index"]) * replan_gap_s(int(inp["total"]))
        time.sleep(max(0.0, target - (time.monotonic() - started)))
    _end(ctx, p.pop("tokens_in"), p.pop("tokens_out"))
    p["revision"] = rev
    return p


def _rebuilt_route(gs, incident: dict, vehicle_id: str) -> dict:
    live = live_mod.read_live()
    states = {s.vehicle_id: s for s in gt.fleet_states(gs, live, exclude={incident["vehicle_id"]})}
    vs = states[vehicle_id]
    rescue = [(o, loc) for o, loc, _ in vs.rescue_stops]
    return rebuild_route(gt.road_graph(gs), vs.position, vs.own_stops,
                         incident["location_id"] if rescue else None, rescue)


def dispatch_order_activity(actx, inp: dict) -> dict:
    """Re-check, commit idempotently, rebuild the route, flush the outbox.

    Returns {status: "committed", vehicle_id} or {status: "stale", reason}.
    """
    gs = get_graph()
    run_id, oid, inc = inp["run_id"], inp["order_id"], inp["incident"]
    ctx = _begin(run_id, f"dispatch:{oid}", "dispatcher", inp.get("flow_id"))

    already = q.decision(gs, run_id, oid)
    if already is None:
        chk = gt.recheck_vehicle(gs, oid, inp["vehicle_id"], inc)
        if not chk["feasible"]:
            reason = "capacity" if "capacity" in chk["violations"] else "shift"
            _end(ctx, status="stale")
            return {"status": "stale", "reason": reason, "violations": chk["violations"]}
        eta = chk["eta_min"]
    else:
        eta = already["eta_min"]

    home = (q.order(gs, oid) or {}).get("home_vehicle")
    res = q.commit_decision(gs, run_id, f"dispatch:{oid}", oid, inp["vehicle_id"], inp["reason"],
                            eta, recipients=[f"driver:{inp['vehicle_id']}", "ops"])
    vid = res["vehicle_id"]
    outbox.flush(gs, res["decision_id"])
    rebuilt = _rebuilt_route(gs, inc, vid)
    ctx.emit("dispatch_committed", data={"order_id": oid, "vehicle_id": vid, "from": home,
                                         "route": rebuilt["route"], "stops": rebuilt["stops"]})
    _end(ctx, status="done")
    return {"status": "committed", "vehicle_id": vid}


def hold_order_activity(actx, inp: dict) -> dict:
    q.hold_order(get_graph(), inp["order_id"], inp["reason"])
    StepCtx(run_id=inp["run_id"], step=f"dispatch:{inp['order_id']}", agent="dispatcher").emit(
        "order_held", data={"order_id": inp["order_id"], "reason": inp["reason"]})
    return {"status": "held"}


def finish_run_activity(actx, inp: dict) -> dict:
    q.set_run_status(get_graph(), inp["run_id"], "completed")
    return {"status": "completed"}
