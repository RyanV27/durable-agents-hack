import asyncio

from ui_server import chaos
from ui_server.approvals import Approvals, raise_url


def ev(type_, step=None, attempt=1, **data):
    return {"type": type_, "step": step, "attempt": attempt, "run_id": "r-inc-T6-1", "data": data}


def test_armed_replan_kill_fires_on_kth_completion(monkeypatch):
    fired = []
    monkeypatch.setattr(chaos, "kill_worker", lambda: fired.append(1) or {"killed": True})

    async def run():
        a = chaos.ArmedKill()
        a.observe(ev("workflow_started", total=8))
        a.arm("replan", 0.6, 0)
        assert a.k() == 5
        for i in range(1, 9):
            a.observe(ev("step_started", step=f"replan:O{i}"))
        for i in range(1, 5):
            a.observe(ev("step_completed", step=f"replan:O{i}"))
        a.observe(ev("step_completed", step="replan:O9#1"))  # revision: ignored
        assert a.armed is not None
        a.observe(ev("step_completed", step="replan:O5"))
        assert a.armed is None
        await asyncio.sleep(0.01)
        assert fired == [1] and "N=8 k=5 done=5 running=3" in a.last_fired["observed"]

    asyncio.run(run())


def test_k_clamped():
    a = chaos.ArmedKill()
    a.n = 2
    a.armed = {"at": "replan", "fraction": 0.99, "delay_ms": 0}
    assert a.k() == 1


def test_approvals_track_latest_revision():
    ap = Approvals()
    ap.observe(ev("approval_requested", order_id="O4", revision=0, proposal={}))
    ap.observe(ev("proposal_stale", order_id="O4", revision=0, reason="capacity"))
    assert "O4" not in ap.waiting
    ap.observe(ev("approval_requested", order_id="O4", revision=1, proposal={}))
    assert ap.waiting["O4"]["revision"] == 1
    ap.observe(ev("approved", order_id="O4", revision=0))  # late, older revision
    assert "O4" in ap.waiting
    ap.observe(ev("dispatch_committed", order_id="O4"))
    assert "O4" not in ap.waiting


def test_raise_url_oss(monkeypatch):
    monkeypatch.setattr(chaos.config, "DAPR_MODE", "oss")
    url, headers = raise_url("r-inc-T6-1", "approve-O4-0")
    assert url == "http://localhost:3500/v1.0/workflows/dapr/r-inc-T6-1/raiseEvent/approve-O4-0"
