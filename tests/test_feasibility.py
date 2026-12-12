import pytest

from graph.world import DEPOT, build_world
from tools.feasibility import (
    VehicleState,
    candidates,
    evaluate,
    recheck,
    vehicle_states_from_world,
)
from tools.routing import build_road_graph, path_km, rebuild_route, stitch

KMH = 40.0
NOW = 480.0


@pytest.fixture
def line():
    # A - B - C - D, 10 km each (15 min each at 40 km/h)
    return build_road_graph([
        {"from": "A", "to": "B", "km": 10},
        {"from": "B", "to": "C", "km": 10},
        {"from": "C", "to": "D", "km": 10},
    ])


def _vs(**kw):
    base = dict(vehicle_id="V1", capacity_kg=100, shift_end_min=1000,
                certified_for=["general"], position="A")
    base.update(kw)
    return VehicleState(**base)


def _order(**kw):
    base = dict(id="X1", location="D", weight_kg=50, cargo="general", window_end_min=1000)
    base.update(kw)
    return base


def test_feasible_baseline(line):
    r = evaluate(line, _vs(), _order(), "B", NOW, KMH)
    assert r["feasible"] and r["violations"] == []
    # A->B transfer (10) -> D (20) = 30 km = 45 min
    assert r["eta_min"] == 525.0
    assert r["detour_km"] == 30.0
    assert r["capacity_left_kg"] == 50.0
    assert r["late"] is False and r["late_by_min"] == 0


def test_capacity_counts_rescue_load_not_own(line):
    vs = _vs(own_stops=[("OWN", "C")], rescue_stops=[("R1", "D", 60)])
    # own order weight is irrelevant; 60 + 50 > 100
    r = evaluate(line, vs, _order(), "B", NOW, KMH)
    assert "capacity" in r["violations"] and not r["feasible"]
    assert r["capacity_left_kg"] == -10.0
    r_ok = evaluate(line, vs, _order(weight_kg=40), "B", NOW, KMH)
    assert r_ok["feasible"] and r_ok["capacity_left_kg"] == 0.0


def test_shift(line):
    assert "shift" in evaluate(line, _vs(shift_end_min=524), _order(), "B", NOW, KMH)["violations"]
    assert evaluate(line, _vs(shift_end_min=525), _order(), "B", NOW, KMH)["feasible"]


def test_shift_counts_own_stops_first(line):
    # own stop at D first, then back to transfer at B, then D: 30 + 20 + 20 = 70 km = 105 min
    vs = _vs(own_stops=[("OWN", "D")], shift_end_min=584)
    r = evaluate(line, vs, _order(), "B", NOW, KMH)
    assert r["eta_min"] == 585.0 and r["violations"] == ["shift"]


def test_certification(line):
    r = evaluate(line, _vs(), _order(cargo="hazmat"), "B", NOW, KMH)
    assert r["violations"] == ["certification"]
    assert evaluate(line, _vs(certified_for=["general", "hazmat"]),
                    _order(cargo="hazmat"), "B", NOW, KMH)["feasible"]


def test_status_and_late(line):
    r = evaluate(line, _vs(status="broken"), _order(), "B", NOW, KMH)
    assert r["violations"] == ["status"]
    late = evaluate(line, _vs(), _order(window_end_min=500), "B", NOW, KMH)
    assert late["feasible"] and late["late"] and late["late_by_min"] == 25.0


def test_candidates_filter_and_sort(line):
    vs = [
        _vs(vehicle_id="V3", position="C"),          # 10 + 20 = 30 km detour
        _vs(vehicle_id="V2", position="B"),          # 20 km
        _vs(vehicle_id="V1", position="B"),          # 20 km, tie -> by id
        _vs(vehicle_id="V4", position="B", certified_for=[]),
        _vs(vehicle_id="V5", position="B", status="broken"),
    ]
    got = candidates(line, vs, _order(), "B", NOW, KMH)
    assert [c["vehicle_id"] for c in got] == ["V1", "V2", "V3"]
    assert len(candidates(line, vs, _order(), "B", NOW, KMH, limit=1)) == 1
    # late candidates sort after on-time ones
    vs2 = [_vs(vehicle_id="FAST", position="B"), _vs(vehicle_id="SLOW", position="A")]
    got2 = candidates(line, vs2, _order(window_end_min=500), "B", NOW, KMH)
    assert [c["late"] for c in got2] == [True, True]
    assert got2[0]["vehicle_id"] == "FAST"


def test_recheck_idempotent(line):
    order = _order()
    vs_before = _vs(own_stops=[("OWN", "C")], rescue_stops=[("R1", "C", 30)])
    vs_after = _vs(own_stops=[("OWN", "C")],
                   rescue_stops=[("R1", "C", 30), ("X1", "D", 50)])
    a = evaluate(line, vs_before, order, "B", NOW, KMH)
    b = recheck(line, vs_after, order, "B", NOW, KMH)
    c = recheck(line, vs_before, order, "B", NOW, KMH)
    assert a == b == c
    # input not mutated
    assert vs_after.rescue_stops[-1][0] == "X1"


def test_two_stranded_orders_one_transfer(line):
    vs = _vs(own_stops=[("OWN", "C")], rescue_stops=[("R1", "C", 30)])
    r = evaluate(line, vs, _order(), "B", NOW, KMH)
    stops = r["route_preview"]["stops"]
    transfers = [s for s in stops if s["action"] == "transfer"]
    assert len(transfers) == 1
    assert transfers[0]["location"] == "B" and transfers[0]["order_ids"] == ["R1", "X1"]
    assert [s["order_ids"] for s in stops] == [["OWN"], ["R1", "X1"], ["R1"], ["X1"]]
    # A->C (20) ->B (10) ->C (10) ->D (10)
    assert r["route_preview"]["km_at"] == {"OWN": 20.0, "R1": 40.0, "X1": 50.0}


def test_rebuild_route_deterministic():
    w = build_world()
    g = build_road_graph(w["roads"])
    args = (g, "L0", [("a", "L4"), ("b", "L20")], "L24", [("c", "L6"), ("d", "L18")])
    assert rebuild_route(*args) == rebuild_route(*args)
    g2 = build_road_graph(build_world()["roads"])
    assert rebuild_route(g2, *args[1:]) == rebuild_route(*args)


# ---------------------------------------------------------------- seed test

def simulate(world: dict, elapsed_min: float, kmh: float = KMH):
    """Positions and delivered orders after `elapsed_min` sim minutes from the depot."""
    g = build_road_graph(world["roads"])
    orders = {o["id"]: o for o in world["orders"]}
    travelled = elapsed_min / 60 * kmh
    positions: dict[str, str] = {}
    delivered: set[str] = set()
    for v in world["vehicles"]:
        _, km_at = stitch(g, DEPOT, [orders[o]["location"] for o in v["stops"]])
        for oid, km in zip(v["stops"], km_at):
            if km <= travelled:
                delivered.add(oid)
        route = v["route"]
        pos, cum = route[0], 0.0
        for a, b in zip(route, route[1:]):
            cum += path_km(g, [a, b])
            if cum > travelled:
                break
            pos = b
        positions[v["id"]] = pos
    return g, positions, delivered


ELAPSED = [0, 5, 10, 15, 20, 25, 30]


def _seed_state(elapsed):
    w = build_world()
    g, positions, delivered = simulate(w, elapsed)
    t6 = next(v for v in w["vehicles"] if v["id"] == "T6")
    stranded = [o for o in w["orders"] if o["id"] in t6["stops"] and o["id"] not in delivered]
    vehicles = vehicle_states_from_world(w, positions, delivered, {})
    return w, g, positions["T6"], stranded, vehicles


@pytest.mark.parametrize("elapsed", ELAPSED)
def test_seed_every_stranded_order_has_candidate(elapsed):
    w, g, transfer, stranded, vehicles = _seed_state(elapsed)
    now = w["sim_start_min"] + elapsed
    problems = []
    for o in stranded:
        if not candidates(g, vehicles, o, transfer, now, KMH):
            why = {vs.vehicle_id: evaluate(g, vs, o, transfer, now, KMH)["violations"]
                   for vs in vehicles}
            problems.append((o["id"], o["cargo"], o["weight_kg"], why))
    assert not problems, f"elapsed={elapsed}: no candidate for {problems}"


def test_seed_n_in_range_for_some_elapsed():
    table = {e: len(_seed_state(e)[3]) for e in ELAPSED}
    print("elapsed -> N:", table)
    assert any(6 <= n <= 8 for n in table.values()), table

