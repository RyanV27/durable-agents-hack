"""Cypher queries over the Relate graph (PLAN §5). All go through GraphService."""
from __future__ import annotations

from graph.service import GraphService

# --- world reads ------------------------------------------------------------

def roads(gs: GraphService) -> list[dict]:
    return gs.run(
        "MATCH (a:Location)-[r:ROAD]->(b:Location) "
        "RETURN a.id AS from, b.id AS to, r.km AS km, r.congestion AS congestion")


def locations(gs: GraphService) -> list[dict]:
    return gs.run("MATCH (l:Location) RETURN l.id AS id, l.x AS x, l.y AS y ORDER BY l.id")


def order(gs: GraphService, oid: str) -> dict | None:
    rows = gs.run(
        "MATCH (o:Order {id:$oid})-[:DELIVER_TO]->(l:Location), (o)-[:REQUIRES]->(c:CargoType) "
        "OPTIONAL MATCH (o)-[:ASSIGNED_TO]->(v:Vehicle) "
        "RETURN o.id AS id, o.priority AS priority, o.window_end_min AS window_end_min, "
        "o.weight_kg AS weight_kg, o.status AS status, o.home_vehicle AS home_vehicle, "
        "o.rescue_seq AS rescue_seq, l.id AS location, c.name AS cargo, v.id AS vehicle",
        {"oid": oid})
    return rows[0] if rows else None


def stranded_orders(gs: GraphService, incident_id: str, undelivered_ids: list[str]) -> list[dict]:
    """The intersection of the incident's undelivered list with the graph (PLAN §5)."""
    return gs.run(
        "MATCH (i:Incident {id:$iid})-[:AFFECTS]->(v:Vehicle)<-[:ASSIGNED_TO]-(o:Order) "
        "WHERE o.id IN $undelivered_ids "
        "MATCH (o)-[:DELIVER_TO]->(l:Location), (o)-[:REQUIRES]->(c:CargoType) "
        "RETURN o.id AS id, o.priority AS priority, o.window_end_min AS window_end_min, "
        "o.weight_kg AS weight_kg, l.id AS location, c.name AS cargo, o.seq AS seq "
        "ORDER BY o.seq",
        {"iid": incident_id, "undelivered_ids": list(undelivered_ids)})


def vehicles(gs: GraphService) -> list[dict]:
    rows = gs.run(
        "MATCH (d:Driver)-[:DRIVES]->(v:Vehicle) "
        "OPTIONAL MATCH (d)-[:CERTIFIED_FOR]->(c:CargoType) "
        "RETURN v.id AS id, v.capacity_kg AS capacity_kg, v.status AS status, v.route AS route, "
        "d.id AS driver_id, d.shift_end_min AS shift_end_min, collect(c.name) AS certified_for "
        "ORDER BY v.id")
    for r in rows:
        r["certified_for"] = sorted(r["certified_for"] or [])
    return rows


def assigned_orders(gs: GraphService) -> list[dict]:
    """Every order still assigned (not delivered), with what feasibility needs."""
    return gs.run(
        "MATCH (o:Order)-[:ASSIGNED_TO]->(v:Vehicle), (o)-[:DELIVER_TO]->(l:Location) "
        "RETURN o.id AS id, v.id AS vehicle, o.home_vehicle AS home_vehicle, o.seq AS seq, "
        "o.rescue_seq AS rescue_seq, o.weight_kg AS weight_kg, l.id AS location, "
        "o.status AS status")


# --- incident ----------------------------------------------------------------

def upsert_incident(gs: GraphService, incident_id: str, vehicle_id: str, type_: str,
                    location_id: str) -> None:
    gs.tx([
        ("MERGE (i:Incident {id:$iid}) "
         "ON CREATE SET i.type = $type, i.location_id = $loc, i.vehicle_id = $vid",
         {"iid": incident_id, "type": type_, "loc": location_id, "vid": vehicle_id}),
        ("MATCH (i:Incident {id:$iid}), (v:Vehicle {id:$vid}) "
         "MERGE (i)-[:AFFECTS]->(v) SET v.status = 'broken'",
         {"iid": incident_id, "vid": vehicle_id}),
    ])


def incident(gs: GraphService, incident_id: str) -> dict | None:
    rows = gs.run(
        "MATCH (i:Incident {id:$iid}) RETURN i.id AS id, i.type AS type, "
        "i.location_id AS location_id, i.vehicle_id AS vehicle_id", {"iid": incident_id})
    return rows[0] if rows else None


# --- run / steps (decision graph) ---------------------------------------------

def upsert_run(gs: GraphService, run_id: str, incident_id: str, flow_id: str | None = None) -> None:
    gs.run(
        "MERGE (r:Run {id:$rid}) ON CREATE SET r.incident_id = $iid, r.status = 'running' "
        "SET r.flow_id = coalesce($flow_id, r.flow_id)",
        {"rid": run_id, "iid": incident_id, "flow_id": flow_id})


def set_run_status(gs: GraphService, run_id: str, status: str) -> None:
    gs.run("MATCH (r:Run {id:$rid}) SET r.status = $s", {"rid": run_id, "s": status})


def run_node(gs: GraphService, run_id: str) -> dict | None:
    rows = gs.run("MATCH (r:Run {id:$rid}) RETURN r.id AS id, r.flow_id AS flow_id, "
                  "r.status AS status, r.incident_id AS incident_id", {"rid": run_id})
    return rows[0] if rows else None


def start_step(gs: GraphService, run_id: str, name: str) -> int:
    """Mark a step running and return its attempt number.

    attempt is incremented when the step starts while its node already says
    `running` (it was interrupted). A step already `done` keeps its attempt;
    that only happens if an activity is re-run after completion, which Dapr
    doesn't do.
    """
    sid = f"{run_id}:{name}"

    def _do(db):
        db.execute("MERGE (r:Run {id:$rid})", {"rid": run_id})
        row = db.execute("MATCH (s:Step {id:$sid}) RETURN s.status AS status, s.attempt AS attempt",
                         {"sid": sid}).fetch(1)
        if not row:
            db.execute(
                "MATCH (r:Run {id:$rid}) "
                "CREATE (r)-[:HAS_STEP]->(:Step {id:$sid, run_id:$rid, name:$name, "
                "status:'running', attempt:1, tokens_in:0, tokens_out:0, attempt_tokens: 0})",
                {"rid": run_id, "sid": sid, "name": name})
            return 1
        status, attempt = row[0]["status"], int(row[0]["attempt"] or 1)
        if status == "running":
            attempt += 1
            db.execute("MATCH (s:Step {id:$sid}) SET s.attempt = $a", {"sid": sid, "a": attempt})
        elif status != "done":
            db.execute("MATCH (s:Step {id:$sid}) SET s.status = 'running'", {"sid": sid})
        return attempt

    return gs.submit(_do)


def complete_step(gs: GraphService, run_id: str, name: str, tokens_in: int = 0,
                  tokens_out: int = 0, status: str = "done") -> None:
    gs.run(
        "MATCH (s:Step {id:$sid}) SET s.status = $status, "
        "s.tokens_in = coalesce(s.tokens_in, 0) + $ti, s.tokens_out = coalesce(s.tokens_out, 0) + $to",
        {"sid": f"{run_id}:{name}", "status": status, "ti": int(tokens_in), "to": int(tokens_out)})


def add_step_tokens(gs: GraphService, run_id: str, name: str, attempt: int,
                    tokens_in: int, tokens_out: int) -> None:
    """Accumulate tokens per step, split into first-attempt and re-spent buckets."""
    field = "kept" if attempt <= 1 else "respent"
    gs.run(
        f"MATCH (s:Step {{id:$sid}}) SET s.tok_{field} = coalesce(s.tok_{field}, 0) + $t",
        {"sid": f"{run_id}:{name}", "t": int(tokens_in) + int(tokens_out)})


def steps(gs: GraphService, run_id: str) -> list[dict]:
    return gs.run(
        "MATCH (:Run {id:$rid})-[:HAS_STEP]->(s:Step) "
        "RETURN s.name AS name, s.status AS status, s.attempt AS attempt, "
        "s.tokens_in AS tokens_in, s.tokens_out AS tokens_out, "
        "s.tok_kept AS tok_kept, s.tok_respent AS tok_respent ORDER BY s.name",
        {"rid": run_id})


# --- dispatch (idempotent) ------------------------------------------------------

def commit_decision(gs: GraphService, run_id: str, step_name: str, order_id: str,
                    vehicle_id: str, reason: str, eta_min: float, recipients: list[str]) -> dict:
    """Idempotent commit (PLAN §5, §6). Safe to run any number of times.

    Writes the Decision (MERGE on run_id:order_id), moves ASSIGNED_TO, stamps
    the rescue commit order once, and creates outbox Notifications. Returns
    {decision_id, vehicle_id, created}.
    """
    decision_id = f"{run_id}:{order_id}"
    sid = f"{run_id}:{step_name}"

    def _do(db):
        db.autocommit = False
        try:
            existing = db.execute("MATCH (d:Decision {id:$did}) RETURN d.vehicle_id AS vid",
                                  {"did": decision_id}).fetch(1)
            created = not existing
            # The vehicle on an existing Decision wins (ADR 0001): never re-point.
            vid = existing[0]["vid"] if existing else vehicle_id
            db.execute(
                "MATCH (o:Order {id:$oid}), (v:Vehicle {id:$vid}) "
                "MERGE (dec:Decision {id:$did}) "
                "ON CREATE SET dec.vehicle_id = $vid, dec.reason = $reason, dec.eta_min = $eta, "
                "dec.run_id = $rid, dec.order_id = $oid "
                "MERGE (dec)-[:BASED_ON]->(o)",
                {"oid": order_id, "vid": vid, "did": decision_id, "reason": reason,
                 "eta": float(eta_min), "rid": run_id})
            db.execute(
                "MATCH (o:Order {id:$oid})-[old:ASSIGNED_TO]->(x:Vehicle) WHERE x.id <> $vid DELETE old",
                {"oid": order_id, "vid": vid})
            db.execute(
                "MATCH (o:Order {id:$oid}), (v:Vehicle {id:$vid}) MERGE (o)-[:ASSIGNED_TO]->(v)",
                {"oid": order_id, "vid": vid})
            # Commit order on the rescue vehicle: stamped once, kept on re-runs.
            n = db.execute(
                "MATCH (x:Order)-[:ASSIGNED_TO]->(:Vehicle {id:$vid}) "
                "WHERE x.rescue_seq IS NOT NULL RETURN count(x) AS n", {"vid": vid}).single()["n"]
            db.execute(
                "MATCH (o:Order {id:$oid}) SET o.rescue_seq = coalesce(o.rescue_seq, $n)",
                {"oid": order_id, "n": int(n)})
            db.execute(
                "MATCH (s:Step {id:$sid}), (dec:Decision {id:$did}) MERGE (s)-[:PRODUCED]->(dec)",
                {"sid": sid, "did": decision_id})
            for rcp in recipients:
                db.execute(
                    "MATCH (dec:Decision {id:$did}) "
                    "MERGE (n:Notification {id:$nid}) "
                    "ON CREATE SET n.recipient = $rcp, n.status = 'pending', n.order_id = $oid "
                    "MERGE (dec)-[:NOTIFIED]->(n)",
                    {"did": decision_id, "nid": f"{decision_id}:{rcp}", "rcp": rcp, "oid": order_id})
            db.commit()
        finally:
            db.autocommit = True
        return {"decision_id": decision_id, "vehicle_id": vid, "created": created}

    return gs.submit(_do)


def decision(gs: GraphService, run_id: str, order_id: str) -> dict | None:
    rows = gs.run("MATCH (d:Decision {id:$did}) RETURN d.id AS id, d.vehicle_id AS vehicle_id, "
                  "d.reason AS reason, d.eta_min AS eta_min", {"did": f"{run_id}:{order_id}"})
    return rows[0] if rows else None


def hold_order(gs: GraphService, order_id: str, reason: str) -> None:
    gs.run("MATCH (o:Order {id:$oid}) WHERE o.status <> 'delivered' "
           "SET o.status = 'held', o.held_reason = $r", {"oid": order_id, "r": reason})


# --- outbox ------------------------------------------------------------------

def pending_notifications(gs: GraphService, decision_id: str) -> list[dict]:
    return gs.run(
        "MATCH (:Decision {id:$did})-[:NOTIFIED]->(n:Notification) WHERE n.status = 'pending' "
        "RETURN n.id AS id, n.recipient AS recipient, n.order_id AS order_id ORDER BY n.id",
        {"did": decision_id})


def mark_notification_sent(gs: GraphService, nid: str) -> None:
    gs.run("MATCH (n:Notification {id:$nid}) SET n.status = 'sent'", {"nid": nid})


# --- delivered-order consumer (ADR 0002) ----------------------------------------

def mark_delivered(gs: GraphService, order_id: str) -> None:
    gs.tx([
        ("MATCH (o:Order {id:$oid})-[a:ASSIGNED_TO]->(:Vehicle) DELETE a", {"oid": order_id}),
        ("MATCH (o:Order {id:$oid}) SET o.status = 'delivered'", {"oid": order_id}),
    ])


# --- report ------------------------------------------------------------------

def duplicate_counts(gs: GraphService, run_id: str) -> dict:
    a = gs.run(
        "MATCH (o:Order)-[r:ASSIGNED_TO]->(:Vehicle) WITH o, count(r) AS c WHERE c > 1 "
        "RETURN count(o) AS n")
    d = gs.run(
        "MATCH (d:Decision) WHERE d.run_id = $rid WITH d.order_id AS oid, count(d) AS c WHERE c > 1 "
        "RETURN count(oid) AS n", {"rid": run_id})
    n = gs.run(
        "MATCH (n:Notification) WITH n.id AS nid, count(n) AS c WHERE c > 1 RETURN count(nid) AS n")
    return {"duplicate_assigned_to": a[0]["n"] if a else 0,
            "duplicate_decisions": d[0]["n"] if d else 0,
            "duplicate_notifications": n[0]["n"] if n else 0}


def run_decisions(gs: GraphService, run_id: str) -> list[dict]:
    return gs.run(
        "MATCH (d:Decision) WHERE d.run_id = $rid "
        "OPTIONAL MATCH (d)-[:NOTIFIED]->(n:Notification) "
        "RETURN d.order_id AS order_id, d.vehicle_id AS vehicle_id, d.eta_min AS eta_min, "
        "d.reason AS reason, collect(n.status) AS notifications ORDER BY d.order_id",
        {"rid": run_id})
