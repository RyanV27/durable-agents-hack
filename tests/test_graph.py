import os

import pytest

from graph import queries as q
from graph.seed import seed_db
from graph.service import GraphService
from graph.world import build_world

RUN = "r-inc-T6-1"


@pytest.fixture()
def gs(tmp_path):
    s = GraphService(str(tmp_path / "t.rl"))
    world = build_world()
    s.submit(lambda db: seed_db(db, world))
    yield s
    s.close()


def test_seed_counts(gs):
    assert gs.run("MATCH (o:Order) RETURN count(o) AS n")[0]["n"] == 30
    assert gs.run("MATCH (:Location)-[r:ROAD]->(:Location) RETURN count(r) AS n")[0]["n"] == 40
    vs = q.vehicles(gs)
    assert [v["id"] for v in vs] == ["T1", "T2", "T3", "T4", "T5", "T6"]
    assert all(v["certified_for"] for v in vs)


def test_stranded_orders(gs):
    q.upsert_incident(gs, "inc-T6-1", "T6", "breakdown", "L23")
    s = q.stranded_orders(gs, "inc-T6-1", ["O26", "O27", "O28", "O3"])
    assert [o["id"] for o in s] == ["O26", "O27", "O28"]  # O3 is not on T6


def test_step_attempts(gs):
    assert q.start_step(gs, RUN, "replan:O26") == 1
    assert q.start_step(gs, RUN, "replan:O26") == 2  # was still running: interrupted
    q.complete_step(gs, RUN, "replan:O26")
    assert q.steps(gs, RUN)[0]["status"] == "done"


def test_commit_decision_twice_is_one(gs):
    q.start_step(gs, RUN, "dispatch:O26")
    for vid in ("T1", "T2"):  # second run tries another vehicle: the first Decision wins
        r = q.commit_decision(gs, RUN, "dispatch:O26", "O26", vid, "close", 600, ["driver:T1"])
    assert r["vehicle_id"] == "T1" and r["created"] is False
    assert gs.run("MATCH (d:Decision) RETURN count(d) AS n")[0]["n"] == 1
    a = gs.run("MATCH (:Order {id:'O26'})-[:ASSIGNED_TO]->(v) RETURN v.id AS v")
    assert a == [{"v": "T1"}]
    assert gs.run("MATCH (n:Notification) RETURN count(n) AS n")[0]["n"] == 1
    assert q.duplicate_counts(gs, RUN) == {"duplicate_assigned_to": 0, "duplicate_decisions": 0,
                                           "duplicate_notifications": 0}


def test_mark_delivered(gs):
    q.mark_delivered(gs, "O1")
    o = q.order(gs, "O1")
    assert o["status"] == "delivered" and o["vehicle"] is None
