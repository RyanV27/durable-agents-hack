"""PLAN §8/§16: running dispatch_order_activity twice gives one Decision, one ASSIGNED_TO,
one Notification per recipient. Also: every demo stranded order has a feasible candidate."""
import pytest

from graph import queries as q
from graph.seed import seed_db
from graph.service import GraphService
from graph.world import build_world
from tools import graph_tools as gt

RUN = "r-inc-T6-1"
STRANDED = ["O24", "O25", "O26", "O27", "O28", "O29", "O30"]
INCIDENT = {"id": "inc-T6-1", "vehicle_id": "T6", "type": "breakdown", "location_id": "L22"}
LIVE = {"sim_now_min": None, "positions": {}, "delivered": set(), "transferred": set()}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    s = GraphService(str(tmp_path / "t.rl"))
    s.submit(lambda db: seed_db(db, build_world()))
    events = []
    import workflow.activities as acts
    monkeypatch.setattr(acts, "get_graph", lambda: s)
    monkeypatch.setattr("tools.live.read_live", lambda: LIVE)
    monkeypatch.setattr(acts.live_mod, "read_live", lambda: LIVE)
    monkeypatch.setattr("agents.common.publish", lambda t, *a, **k: events.append((t, k)))
    monkeypatch.setattr("tools.outbox.LOG", tmp_path / "n.log")
    q.upsert_incident(s, INCIDENT["id"], "T6", "breakdown", "L22")
    yield s, acts, events
    s.close()


def test_every_stranded_order_has_a_candidate(env):
    s, _, _ = env
    assert [o["id"] for o in gt.stranded_orders(s, INCIDENT["id"], STRANDED)] == STRANDED
    for oid in STRANDED:
        assert gt.candidate_vehicles(s, oid, INCIDENT), oid


def test_dispatch_twice_is_one_commit(env):
    s, acts, events = env
    vid = gt.candidate_vehicles(s, "O30", INCIDENT)[0]["vehicle_id"]
    inp = {"run_id": RUN, "incident": INCIDENT, "order_id": "O30", "vehicle_id": vid,
           "reason": "test", "revision": 0}
    r1 = acts.dispatch_order_activity(None, inp)
    r2 = acts.dispatch_order_activity(None, inp)
    assert r1 == r2 == {"status": "committed", "vehicle_id": vid}
    n = lambda cy: s.run(cy)[0]["n"]  # noqa: E731
    assert n("MATCH (d:Decision) RETURN count(d) AS n") == 1
    assert n("MATCH (:Order {id:'O30'})-[r:ASSIGNED_TO]->() RETURN count(r) AS n") == 1
    assert n("MATCH (x:Notification) RETURN count(x) AS n") == 2  # driver + ops, once each
    assert n("MATCH (x:Notification {status:'sent'}) RETURN count(x) AS n") == 2
    assert q.duplicate_counts(s, RUN) == {"duplicate_assigned_to": 0, "duplicate_decisions": 0,
                                          "duplicate_notifications": 0}
    dc = [k["data"] for t, k in events if t == "dispatch_committed"]
    assert len(dc) == 2 and dc[0]["route"] == dc[1]["route"]
    assert [st["action"] for st in dc[0]["stops"]].count("transfer") == 1
    assert s.run("MATCH (s:Step {name:'dispatch:O30'}) RETURN s.attempt AS a")[0]["a"] == 1
