"""Worker API (PLAN §0, port 8000). Hosts the Dapr workflow runtime; this is the process we kill.

Run via scripts/start_worker.py, which sets the Dapr mode before this module imports the SDK.
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

import dapr.ext.workflow as wf  # noqa: E402
import redis  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from events.publisher import STREAM, publish  # noqa: E402
from graph import queries as q  # noqa: E402
from graph.service import get_graph  # noqa: E402
from tracing import otel  # noqa: E402
from workflow.workflow import wfr  # noqa: E402

PID_FILE = ROOT / "run" / "worker.pid"
_last_run: dict = {"run_id": None}
_client: wf.DaprWorkflowClient | None = None


def client() -> wf.DaprWorkflowClient:
    global _client
    if _client is None:
        _client = wf.DaprWorkflowClient()
    return _client


def _heartbeat() -> None:
    while True:
        publish("heartbeat", _last_run["run_id"], agent="worker")
        time.sleep(1)


def _delivered_consumer() -> None:
    """ADR 0002: the simulator never opens Relate; the worker mirrors deliveries into the graph.
    Reads from 0 on every start; mark_delivered is idempotent."""
    r = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379"), decode_responses=True)
    last = "0"
    while True:
        try:
            resp = r.xread({STREAM: last}, block=2000, count=200)
            for _stream, entries in resp or []:
                for eid, fields in entries:
                    last = eid
                    ev = json.loads(fields.get("event", "{}"))
                    if ev.get("type") == "order_delivered":
                        q.mark_delivered(get_graph(), ev["data"]["order_id"])
        except Exception as e:  # noqa: BLE001
            print(f"[consumer] {e}", flush=True)
            time.sleep(1)


@asynccontextmanager
async def lifespan(_app):
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()))
    get_graph()
    otel.init_tracing()
    wfr.start()
    for fn in (_heartbeat, _delivered_consumer):
        threading.Thread(target=fn, daemon=True, name=fn.__name__).start()
    print(f"[worker] ready pid={os.getpid()} mode={os.getenv('DAPR_MODE')}", flush=True)
    yield
    wfr.shutdown()


app = FastAPI(title="fleet worker", lifespan=lifespan)


class IncidentIn(BaseModel):
    incident_id: str
    vehicle_id: str
    type: str = "breakdown"
    location_id: str
    undelivered_order_ids: list[str]


class ApproveIn(BaseModel):
    order_id: str
    revision: int = 0
    approved: bool = True


@app.get("/health")
def health():
    return {"ok": True, "pid": os.getpid()}


@app.post("/incidents")
def post_incident(inc: IncidentIn):
    run_id = f"r-{inc.incident_id}"
    _last_run["run_id"] = run_id
    # One Incident, one Run: a terminal instance ID can be reused by Dapr, so check first.
    st = client().get_workflow_state(run_id, fetch_payloads=False)
    if st is not None and st.runtime_status.name in ("FAILED", "TERMINATED"):
        # A dead Run (e.g. from before a reset) is replaced; a running or completed one is kept.
        client().purge_workflow(run_id)
        st = None
    if st is not None:
        return {"run_id": run_id, "created": False}
    try:
        client().schedule_new_workflow(
            "disruption_workflow", instance_id=run_id,
            input={"incident": {"id": inc.incident_id, "vehicle_id": inc.vehicle_id,
                                "type": inc.type, "location_id": inc.location_id},
                   "undelivered_order_ids": inc.undelivered_order_ids})
    except Exception as e:  # noqa: BLE001
        if "exist" not in str(e).lower():
            raise HTTPException(500, str(e)) from e
        return {"run_id": run_id, "created": False}
    return {"run_id": run_id, "created": True}


@app.post("/runs/{run_id}/approve")
def approve(run_id: str, body: ApproveIn):
    ev = f"approve-{body.order_id}-{body.revision}"
    client().raise_workflow_event(run_id, ev, data={"approved": body.approved})
    return {"run_id": run_id, "event": ev}


def _status(run_id: str) -> str | None:
    st = client().get_workflow_state(run_id, fetch_payloads=False)
    return st.runtime_status.name if st else None


@app.get("/runs/{run_id}")
def get_run(run_id: str):
    status = _status(run_id)
    if status is None:
        raise HTTPException(404, "unknown run")
    gs = get_graph()
    return {"run_id": run_id, "workflow": "disruption_workflow", "status": status,
            "run": q.run_node(gs, run_id), "steps": q.steps(gs, run_id)}


@app.get("/runs/{run_id}/report")
def report(run_id: str):
    gs = get_graph()
    steps = q.steps(gs, run_id)
    decisions = q.run_decisions(gs, run_id)
    kept = sum(int(s.get("tok_kept") or 0) for s in steps)
    respent = sum(int(s.get("tok_respent") or 0) for s in steps)
    held = gs.run("MATCH (o:Order {status:'held'}) RETURN o.id AS id, o.held_reason AS reason")
    return {"run_id": run_id, "workflow": "disruption_workflow", "status": _status(run_id),
            "steps": steps, "decisions": decisions, "held": held,
            "kept_tokens": kept, "respent_tokens": respent,
            "revisions": sum(1 for s in steps if "#" in (s["name"] or "")),
            **q.duplicate_counts(gs, run_id)}
