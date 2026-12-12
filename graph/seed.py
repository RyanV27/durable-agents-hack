"""Deterministic seed (PLAN §5): writes the world graph to Relate and data/snapshot.json.

Opens the Relate file directly, so the worker must not be running
(scripts/reset.py checks that).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from graph.world import build_world, snapshot_view

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = ROOT / "data" / "snapshot.json"

SEED_STATEMENTS = [
    ("UNWIND $rows AS r CREATE (:CargoType {name: r})", "cargo"),
    ("UNWIND $rows AS r CREATE (:Location {id: r.id, x: r.x, y: r.y})", "locations"),
    ("UNWIND $rows AS r MATCH (a:Location {id: r.from}), (b:Location {id: r.to}) "
     "CREATE (a)-[:ROAD {km: r.km, congestion: r.congestion}]->(b)", "roads"),
    ("UNWIND $rows AS r CREATE (:Vehicle {id: r.id, capacity_kg: r.capacity_kg, status: 'active', "
     "color: r.color, route: r.route})", "vehicles"),
    ("UNWIND $rows AS r MATCH (v:Vehicle {id: r.vid}) "
     "CREATE (d:Driver {id: r.id, shift_end_min: r.shift_end_min})-[:DRIVES]->(v)", "drivers"),
    ("UNWIND $rows AS r MATCH (d:Driver {id: r.did}), (c:CargoType {name: r.cargo}) "
     "CREATE (d)-[:CERTIFIED_FOR]->(c)", "certs"),
    ("UNWIND $rows AS r MATCH (v:Vehicle {id: r.vehicle}), (l:Location {id: r.location}), "
     "(c:CargoType {name: r.cargo}) "
     "CREATE (o:Order {id: r.id, weight_kg: r.weight_kg, window_end_min: r.window_end_min, "
     "priority: r.priority, status: 'assigned', seq: r.seq, home_vehicle: r.vehicle}) "
     "CREATE (o)-[:ASSIGNED_TO]->(v) CREATE (o)-[:DELIVER_TO]->(l) CREATE (o)-[:REQUIRES]->(c)",
     "orders"),
]


def seed_rows(world: dict) -> dict[str, list]:
    cargo = sorted({c for v in world["vehicles"] for c in v["driver"]["certified_for"]}
                   | {o["cargo"] for o in world["orders"]})
    return {
        "cargo": cargo,
        "locations": world["locations"],
        "roads": world["roads"],
        "vehicles": [{"id": v["id"], "capacity_kg": v["capacity_kg"], "color": v["color"],
                      "route": v["route"]} for v in world["vehicles"]],
        "drivers": [{"id": v["driver"]["id"], "vid": v["id"],
                     "shift_end_min": v["driver"]["shift_end_min"]} for v in world["vehicles"]],
        "certs": [{"did": v["driver"]["id"], "cargo": c}
                  for v in world["vehicles"] for c in v["driver"]["certified_for"]],
        "orders": world["orders"],
    }


def seed_db(db, world: dict) -> None:
    """Wipe and write the world graph using an open relate connection."""
    db.execute("MATCH (n) DETACH DELETE n", {})
    rows = seed_rows(world)
    for cypher, key in SEED_STATEMENTS:
        db.execute(cypher, {"rows": rows[key]})


def write_snapshot(world: dict, path: Path = SNAPSHOT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot_view(world), indent=1), encoding="utf-8")


def main() -> None:
    import relate
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    world = build_world()
    db_path = os.getenv("RELATE_DB_PATH", "./data/fleet.rl")
    if not os.path.isabs(db_path):
        db_path = str(ROOT / db_path)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    db = relate.connect(db_path)
    try:
        seed_db(db, world)
        n = db.execute("MATCH (o:Order) RETURN count(o) AS n", {}).single()["n"]
    finally:
        db.close()
    write_snapshot(world)
    print(f"seeded {db_path}: {n} orders; wrote {SNAPSHOT_PATH}")


if __name__ == "__main__":
    main()
