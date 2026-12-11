"""Deterministic world generation (PLAN §5 "Seed"). Pure Python, no I/O, no LLM.

The output is the `data/snapshot.json` contract shape, plus a few graph-only
fields (road congestion, order sequence) that the seed writes into Relate.
"""
from __future__ import annotations

import math
import random

from tools.routing import build_road_graph, path, path_km, stitch

SIM_START_MIN = 480  # 08:00
GRID_W, GRID_H = 5, 5
SPACING = 20  # map units between grid points
KM_PER_UNIT = 0.15  # 20 units ~ 3 km
DEPOT = "L12"  # centre of the 5x5 grid

CARGO = ["general", "chilled", "hazmat"]

VEHICLES = [
    # id, color, capacity_kg, driver, shift_end_min, certified_for
    ("T1", "#1f77b4", 500, "D1", 1080, ["general", "chilled"]),
    ("T2", "#2ca02c", 450, "D2", 1020, ["general", "hazmat"]),
    ("T3", "#9467bd", 160, "D3", 1080, ["general"]),
    ("T4", "#ff7f0e", 500, "D4", 1080, ["general", "chilled", "hazmat"]),
    ("T5", "#8c564b", 400, "D5", 720, ["general", "chilled"]),
    ("T6", "#d62728", 500, "D6", 1080, ["general", "chilled", "hazmat"]),
]


def _locations(rng: random.Random) -> list[dict]:
    locs = []
    for j in range(GRID_H):
        for i in range(GRID_W):
            idx = j * GRID_W + i
            jx = 0 if idx == 12 else rng.randint(-4, 4)
            jy = 0 if idx == 12 else rng.randint(-4, 4)
            locs.append({"id": f"L{idx}", "x": 10 + i * SPACING + jx, "y": 10 + j * SPACING + jy})
    return locs


def _roads(locs: list[dict], rng: random.Random) -> list[dict]:
    by = {l["id"]: l for l in locs}
    roads = []
    for j in range(GRID_H):
        for i in range(GRID_W):
            a = f"L{j * GRID_W + i}"
            for di, dj in ((1, 0), (0, 1)):
                ni, nj = i + di, j + dj
                if ni < GRID_W and nj < GRID_H:
                    b = f"L{nj * GRID_W + ni}"
                    d = math.dist((by[a]["x"], by[a]["y"]), (by[b]["x"], by[b]["y"]))
                    roads.append({
                        "from": a, "to": b,
                        "km": round(d * KM_PER_UNIT, 2),
                        "congestion": rng.choice([1.0, 1.0, 1.0, 1.2, 1.5]),
                    })
    return roads


def _sector(loc: dict, depot: dict) -> float:
    return math.atan2(loc["y"] - depot["y"], loc["x"] - depot["x"]) % (2 * math.pi)


def build_world(seed: int = 7) -> dict:
    rng = random.Random(seed)
    locs = _locations(rng)
    roads = _roads(locs, rng)
    g = build_road_graph(roads)
    by = {l["id"]: l for l in locs}
    depot = by[DEPOT]

    # ~30 orders on non-depot locations, a few locations get two.
    candidates = [l["id"] for l in locs if l["id"] != DEPOT]
    order_locs = candidates + rng.sample(candidates, 6)  # 24 + 6 = 30
    order_locs.sort(key=lambda lid: (_sector(by[lid], depot), lid))

    # Greedy pre-assignment by angular sector: T1..T5 get 4-5 each, T6 gets 8.
    sizes = {"T1": 5, "T2": 5, "T3": 4, "T4": 4, "T5": 4, "T6": 8}
    vorder = ["T6", "T1", "T2", "T3", "T4", "T5"]
    assign: dict[str, list[str]] = {}
    k = 0
    for vid in vorder:
        assign[vid] = order_locs[k:k + sizes[vid]]
        k += sizes[vid]

    orders: list[dict] = []
    vehicles: list[dict] = []
    n = 0
    vspec = {v[0]: v for v in VEHICLES}
    for vid in [v[0] for v in VEHICLES]:
        _, color, cap, did, shift_end, certs = vspec[vid]
        # Nearest-neighbour stop order from the depot (Dijkstra distance).
        remaining = list(assign[vid])
        cur = DEPOT
        seq_locs = []
        while remaining:
            nxt = min(remaining, key=lambda lid: (path_km(g, path(g, cur, lid)), lid))
            remaining.remove(nxt)
            seq_locs.append(nxt)
            cur = nxt
        route, km_at = stitch(g, DEPOT, seq_locs)
        stop_ids = []
        for s, (lid, km) in enumerate(zip(seq_locs, km_at)):
            n += 1
            oid = f"O{n}"
            stop_ids.append(oid)
            eta = SIM_START_MIN + km / 40 * 60
            cargo = "general"
            if vid == "T6" and s in (2, 5):
                cargo = "chilled" if s == 2 else "hazmat"
            elif rng.random() < 0.15:
                cargo = rng.choice([c for c in certs if c != "general"] or ["general"])
            if cargo not in certs:
                cargo = "general"
            priority = rng.choice([1, 2, 2, 3, 3, 3])  # 1 = most urgent
            slack = {1: 25, 2: 60, 3: 120}[priority]
            orders.append({
                "id": oid,
                "location": lid,
                "vehicle": vid,
                "priority": priority,
                "weight_kg": rng.choice([40, 60, 60, 80, 100, 120]),
                "cargo": cargo,
                "window_end_min": int(round(eta + slack)),
                "seq": s,
            })
        vehicles.append({
            "id": vid,
            "color": color,
            "capacity_kg": cap,
            "driver": {"id": did, "shift_end_min": shift_end, "certified_for": certs},
            "route": route,
            "stops": stop_ids,
        })

    return {
        "sim_start_min": SIM_START_MIN,
        "locations": locs,
        "roads": roads,
        "vehicles": vehicles,
        "orders": orders,
    }


def snapshot_view(world: dict) -> dict:
    """Strip graph-only fields to the exact snapshot.json contract shape."""
    return {
        "sim_start_min": world["sim_start_min"],
        "locations": world["locations"],
        "roads": [{"from": r["from"], "to": r["to"], "km": r["km"]} for r in world["roads"]],
        "vehicles": world["vehicles"],
        "orders": [{k: o[k] for k in ("id", "location", "vehicle", "priority", "weight_kg",
                                      "cargo", "window_end_min")} for o in world["orders"]],
    }
