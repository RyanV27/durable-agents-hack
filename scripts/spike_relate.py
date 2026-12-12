"""Spike 1: Relate (relate-db) behaviour checks for the worker.

Run: uv run python scripts/spike_relate.py
Uses throwaway stores under run/spike/.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import relate

ROOT = Path(__file__).resolve().parent.parent
SPIKE = ROOT / "run" / "spike"

RESULTS: list[tuple[str, str, str]] = []


def record(name: str, ok: bool, evidence: str) -> None:
    RESULTS.append((name, "PASS" if ok else "FAIL", evidence))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {evidence}")


def fresh(name: str) -> Path:
    p = SPIKE / name
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()
    for side in SPIKE.glob(name + "*"):
        if side.is_dir():
            shutil.rmtree(side)
        else:
            side.unlink()
    return p


def listing(p: Path) -> str:
    out = []
    for side in sorted(p.parent.glob(p.name + "*")):
        kind = "dir" if side.is_dir() else f"file {side.stat().st_size}B"
        out.append(f"{side.name} ({kind})")
        if side.is_dir():
            for f in sorted(side.rglob("*")):
                k = "dir" if f.is_dir() else f"{f.stat().st_size}B"
                out.append(f"  {f.relative_to(side)} ({k})")
    return "; ".join(out) or "(nothing)"


def count(db, q: str, params: dict | None = None) -> int:
    return db.execute(q, params or {}).single()["c"]


# ---------------------------------------------------------------- 1 + 3
def test_roundtrip() -> None:
    p = fresh("roundtrip.rl")
    db = relate.connect(str(p))
    db.execute("CREATE (:Vehicle {id:'V1'}), (:Vehicle {id:'V2'})")
    db.execute("CREATE (:Order {id:$id, w:$w})", {"id": "O1", "w": 3.5})
    db.close()
    after_create = listing(p)
    db = relate.connect(str(p))
    rows = db.execute("MATCH (n) RETURN labels(n)[0] AS l, n.id AS id ORDER BY id").data()
    db.close()
    ok = [r["id"] for r in rows] == ["O1", "V1", "V2"]
    record("1 round-trip", ok, f"rows={rows}")
    record("3 .rl layout", True, f"is_file={p.is_file()} is_dir={p.is_dir()} files: {after_create}")
    # sidecars while open?
    db = relate.connect(str(p))
    db.execute("CREATE (:Tmp)")
    while_open = listing(p)
    db.close()
    record("3 .rl layout while open", True, while_open)


# ---------------------------------------------------------------- 2
CHILD = r"""
import sys, time, relate
path, mode = sys.argv[1], sys.argv[2]
db = relate.connect(path)
db.execute("CREATE (:Node {id:'committed'})")
if mode == "uncommitted":
    db.autocommit = False
    db.execute("CREATE (:Node {id:'inflight'})")
print("READY", flush=True)
while True:
    time.sleep(1)
"""


def run_child(p: Path, mode: str) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(p), mode],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = proc.stdout.readline().strip()
    if line != "READY":
        raise RuntimeError(f"child failed: {line} {proc.stderr.read()}")
    # sanity: second opener while child alive should be locked
    try:
        relate.connect(str(p)).close()
        record(f"2[{mode}] lock while child alive", False, "parent opened while child held it!")
    except Exception as e:  # noqa: BLE001
        record(f"2[{mode}] lock while child alive", True, f"{type(e).__name__}: {e}")
    alive_listing = listing(p)
    psutil.Process(proc.pid).kill()
    proc.wait()


def try_open(p: Path):
    try:
        return relate.connect(str(p)), None
    except Exception as e:  # noqa: BLE001
        return None, e


def test_kill(mode: str) -> None:
    p = fresh(f"kill_{mode}.rl")
    run_child(p, mode)
    files = listing(p)
    t0 = time.perf_counter()
    db, err = try_open(p)
    dt = (time.perf_counter() - t0) * 1000
    if db is None:
        record(f"2[{mode}] reopen after kill", False, f"{type(err).__name__}: {err} | files: {files}")
        # retry after short waits
        for wait in (0.5, 2.0):
            time.sleep(wait)
            db, err = try_open(p)
            if db:
                record(f"2[{mode}] reopen after +{wait}s", True, "opened")
                break
        if db is None:
            locks = [f for f in p.parent.glob(p.name + "*") if "lock" in f.name.lower()]
            if p.is_dir():
                locks += [f for f in p.rglob("*") if "lock" in f.name.lower()]
            for f in locks:
                f.unlink()
            db, err = try_open(p)
            record(f"2[{mode}] reopen after deleting {[str(f.name) for f in locks]}", db is not None, str(err))
            if db is None:
                return
    else:
        record(f"2[{mode}] reopen after kill", True, f"opened in {dt:.1f} ms; files: {files}")
    ids = sorted(r["id"] for r in db.execute("MATCH (n:Node) RETURN n.id AS id").data())
    expected = ["committed"]
    record(f"2[{mode}] data after kill", ids == expected, f"nodes={ids} (expected {expected})")
    db.execute("CREATE (:Node {id:'after'})")
    db.close()
    db = relate.connect(str(p))
    n = count(db, "MATCH (n:Node) RETURN count(n) AS c")
    db.close()
    record(f"2[{mode}] writable after recovery", n == 2, f"count={n}")


# ---------------------------------------------------------------- 4
COMMIT_ONE = """
MATCH (o:Order {id:$oid}), (v:Vehicle {id:$vid})
MERGE (dec:Decision {id:$decision_id})
  ON CREATE SET dec.vehicle_id = $vid, dec.reason = $reason, dec.eta_min = $eta
MERGE (dec)-[:BASED_ON]->(o)
WITH o, v
OPTIONAL MATCH (o)-[old:ASSIGNED_TO]->(:Vehicle)
DELETE old
MERGE (o)-[:ASSIGNED_TO]->(v)
"""

COMMIT_SPLIT = [
    """
MATCH (o:Order {id:$oid})
MERGE (dec:Decision {id:$decision_id})
  ON CREATE SET dec.vehicle_id = $vid, dec.reason = $reason, dec.eta_min = $eta
MERGE (dec)-[:BASED_ON]->(o)
""",
    """
MATCH (o:Order {id:$oid})-[old:ASSIGNED_TO]->(v:Vehicle)
WHERE v.id <> $vid
DELETE old
""",
    """
MATCH (o:Order {id:$oid}), (v:Vehicle {id:$vid})
MERGE (o)-[:ASSIGNED_TO]->(v)
""",
]


def seed_dispatch(db) -> None:
    db.execute(
        "CREATE (:Order {id:'O1'}), (:Order {id:'O2'}), "
        "(:Vehicle {id:'V1'}), (:Vehicle {id:'V2'})"
    )
    db.execute(
        "MATCH (o:Order {id:'O1'}), (v:Vehicle {id:'V1'}) CREATE (o)-[:ASSIGNED_TO]->(v)"
    )


def check_dispatch(db, label: str) -> tuple[bool, str]:
    dec = count(db, "MATCH (d:Decision) RETURN count(d) AS c")
    based = count(db, "MATCH (:Decision)-[r:BASED_ON]->(:Order {id:'O1'}) RETURN count(r) AS c")
    rows = db.execute(
        "MATCH (:Order {id:'O1'})-[r:ASSIGNED_TO]->(v:Vehicle) RETURN v.id AS vid"
    ).data()
    props = db.execute("MATCH (d:Decision) RETURN d.vehicle_id AS v, d.eta_min AS e").data()
    ok = dec == 1 and based == 1 and [r["vid"] for r in rows] == ["V2"]
    return ok, f"{label}: decisions={dec} based_on={based} assigned_to={rows} dec={props}"


def test_dispatch() -> None:
    params = {"oid": "O1", "vid": "V2", "decision_id": "D1", "reason": "closer", "eta": 12}
    # single statement
    p = fresh("dispatch_one.rl")
    db = relate.connect(str(p))
    seed_dispatch(db)
    try:
        evid = []
        ok_all = True
        for i in (1, 2):
            db.execute(COMMIT_ONE, params).consume()
            ok, ev = check_dispatch(db, f"run{i}")
            ok_all &= ok
            evid.append(ev)
        record("4 dispatch single statement x2", ok_all, " | ".join(evid))
    except Exception as e:  # noqa: BLE001
        record("4 dispatch single statement x2", False, f"{type(e).__name__}: {e}")
    db.close()

    # split variant in one explicit transaction
    p = fresh("dispatch_split.rl")
    db = relate.connect(str(p))
    seed_dispatch(db)
    try:
        evid = []
        ok_all = True
        db.autocommit = False
        for i in (1, 2):
            for stmt in COMMIT_SPLIT:
                db.execute(stmt, params).consume()
            db.commit()
            ok, ev = check_dispatch(db, f"run{i}")
            ok_all &= ok
            evid.append(ev)
        db.autocommit = True
        record("4 dispatch split (3 stmts, 1 tx) x2", ok_all, " | ".join(evid))
    except Exception as e:  # noqa: BLE001
        record("4 dispatch split (3 stmts, 1 tx) x2", False, f"{type(e).__name__}: {e}")
    db.close()


# ---------------------------------------------------------------- 5
def test_misc() -> None:
    p = fresh("misc.rl")
    db = relate.connect(str(p))

    def attempt(name: str, fn) -> None:
        try:
            ok, ev = fn()
            record(name, ok, ev)
        except Exception as e:  # noqa: BLE001
            record(name, False, f"{type(e).__name__}: {e}")

    def on_create_match():
        q = ("MERGE (n:X {id:$id}) ON CREATE SET n.created = true, n.hits = 1 "
             "ON MATCH SET n.hits = n.hits + 1 RETURN n.created AS c, n.hits AS h")
        r1 = db.execute(q, {"id": "x1"}).single()
        r2 = db.execute(q, {"id": "x1"}).single()
        return (r1["h"] == 1 and r2["h"] == 2), f"first={dict(r1)} second={dict(r2)}"

    attempt("5 MERGE ON CREATE/ON MATCH", on_create_match)

    def unwind():
        rows = [{"id": f"O{i}", "w": float(i), "tags": ["a", "b"]} for i in range(5)]
        q = "UNWIND $rows AS r MERGE (o:Order {id:r.id}) SET o.w = r.w, o.tags = r.tags"
        db.execute(q, {"rows": rows}).consume()
        db.execute(q, {"rows": rows}).consume()
        c = count(db, "MATCH (o:Order) RETURN count(o) AS c")
        t = db.execute("MATCH (o:Order {id:'O3'}) RETURN o.w AS w, o.tags AS t").single()
        return c == 5, f"count={c} O3={dict(t)}"

    attempt("5 UNWIND list-of-dicts MERGE", unwind)

    def in_ids():
        r = db.execute(
            "MATCH (o:Order) WHERE o.id IN $ids RETURN count(o) AS c, collect(o.id) AS ids",
            {"ids": ["O1", "O3", "nope"]},
        ).single()
        return r["c"] == 2 and sorted(r["ids"]) == ["O1", "O3"], f"{dict(r)}"

    attempt("5 WHERE IN $ids + count() + collect()", in_ids)

    for ddl in [
        "CREATE CONSTRAINT order_id IF NOT EXISTS FOR (o:Order) REQUIRE o.id IS UNIQUE",
        "CREATE CONSTRAINT vehicle_id IF NOT EXISTS FOR (v:Vehicle) REQUIRE v.id IS UNIQUE",
        "CREATE INDEX order_status IF NOT EXISTS FOR (o:Order) ON (o.status)",
        "CREATE INDEX FOR (d:Decision) ON (d.id)",
        "CREATE INDEX ON :Event(id)",
    ]:
        attempt(f"5 DDL `{ddl}`", lambda ddl=ddl: (db.execute(ddl).consume() is not None, "ok"))
    # idempotent re-run
    attempt("5 DDL re-run IF NOT EXISTS",
            lambda: (db.execute("CREATE CONSTRAINT order_id IF NOT EXISTS FOR (o:Order) REQUIRE o.id IS UNIQUE").consume() is not None, "ok"))

    def uniq():
        try:
            db.execute("CREATE (:Order {id:'O1'})").consume()
        except Exception as e:  # noqa: BLE001
            return True, f"duplicate rejected: {type(e).__name__}: {e}"
        return False, "duplicate Order O1 accepted"

    attempt("5 unique constraint enforced", uniq)

    for q in ["SHOW CONSTRAINTS", "SHOW INDEXES"]:
        attempt(f"5 `{q}`", lambda q=q: (True, str([
            {k: r.get(k) for k in ("name", "type", "labelsOrTypes", "properties") if k in r}
            for r in db.execute(q).data()])))

    # timing
    n = 200
    t0 = time.perf_counter()
    for i in range(n):
        db.execute("CREATE (:T1 {i:$i})", {"i": i})
    auto = time.perf_counter() - t0
    t0 = time.perf_counter()
    db.autocommit = False
    for i in range(n):
        db.execute("CREATE (:T2 {i:$i})", {"i": i})
    db.commit()
    db.autocommit = True
    tx = time.perf_counter() - t0
    c1 = count(db, "MATCH (n:T1) RETURN count(n) AS c")
    c2 = count(db, "MATCH (n:T2) RETURN count(n) AS c")
    record("5 timing 200 writes", c1 == n and c2 == n,
           f"autocommit {auto*1000:.0f} ms ({auto/n*1000:.2f} ms/write); "
           f"one tx {tx*1000:.0f} ms ({tx/n*1000:.2f} ms/write)")
    db.close()


def main() -> int:
    SPIKE.mkdir(parents=True, exist_ok=True)
    print(f"relate {getattr(relate, '__version__', '?')}, python {sys.version.split()[0]}, {os.name}")
    test_roundtrip()
    test_kill("committed")
    test_kill("uncommitted")
    test_dispatch()
    test_misc()
    print("\n==== SUMMARY ====")
    for name, status, _ in RESULTS:
        print(f"{status}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
