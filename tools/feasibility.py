"""Candidate feasibility for stranded orders (PLAN §7). Pure functions over plain dicts.

No Redis, no graph DB: callers build `VehicleState`s from live state and the
graph, then ask `candidates` (Re-planner tool) or `recheck` (Dispatcher).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx

from tools.routing import path_km, rebuild_route


@dataclass
class VehicleState:
    vehicle_id: str
    capacity_kg: float
    shift_end_min: float
    certified_for: list[str]
    position: str
    own_stops: list[tuple[str, str]] = field(default_factory=list)
    rescue_stops: list[tuple[str, str, float]] = field(default_factory=list)
    status: str = "active"


def _route_km(g: nx.Graph, rebuilt: dict) -> float:
    return path_km(g, rebuilt["route"])


def evaluate(
    g: nx.Graph,
    vs: VehicleState,
    order: dict,
    transfer_location: str,
    sim_now_min: float,
    kmh: float,
) -> dict:
    """Score one vehicle for one stranded order, with the order appended last."""
    oid = order["id"]
    existing = [(o, loc) for o, loc, _ in vs.rescue_stops]

    current = rebuild_route(g, vs.position, vs.own_stops,
                            transfer_location if existing else None, existing)
    preview = rebuild_route(g, vs.position, vs.own_stops, transfer_location,
                            existing + [(oid, order["location"])])

    km_to_order = preview["km_at"][oid]
    eta = sim_now_min + km_to_order / kmh * 60
    load = sum(kg for _, _, kg in vs.rescue_stops) + float(order["weight_kg"])
    capacity_left = float(vs.capacity_kg) - load

    violations: list[str] = []
    if vs.status != "active":
        violations.append("status")
    if capacity_left < 0:
        violations.append("capacity")
    if eta > vs.shift_end_min:
        violations.append("shift")
    if order["cargo"] not in vs.certified_for:
        violations.append("certification")

    late_by = eta - float(order["window_end_min"])
    return {
        "vehicle_id": vs.vehicle_id,
        "feasible": not violations,
        "violations": violations,
        "detour_km": round(_route_km(g, preview) - _route_km(g, current), 2),
        "eta_min": round(eta, 1),
        "late": late_by > 0,
        "late_by_min": round(max(late_by, 0.0), 1),
        "capacity_left_kg": round(capacity_left, 2),
        "route_preview": preview,
    }


def candidates(
    g: nx.Graph,
    vehicles: list[VehicleState],
    order: dict,
    transfer_location: str,
    sim_now_min: float,
    kmh: float,
    limit: int = 3,
) -> list[dict]:
    """Feasible vehicles only, best first: (late, detour_km, eta_min, vehicle_id)."""
    results = [evaluate(g, vs, order, transfer_location, sim_now_min, kmh)
               for vs in vehicles if vs.status == "active"]
    feasible = [r for r in results if r["feasible"]]
    feasible.sort(key=lambda r: (r["late"], r["detour_km"], r["eta_min"], r["vehicle_id"]))
    return feasible[:limit]


def recheck(
    g: nx.Graph,
    vs: VehicleState,
    order: dict,
    transfer_location: str,
    sim_now_min: float,
    kmh: float,
) -> dict:
    """Dispatcher re-check. Idempotent: if `order` is already in rescue_stops
    (a re-run after commit), it is dropped first so it is not counted twice."""
    if any(o == order["id"] for o, _, _ in vs.rescue_stops):
        vs = VehicleState(
            vehicle_id=vs.vehicle_id,
            capacity_kg=vs.capacity_kg,
            shift_end_min=vs.shift_end_min,
            certified_for=vs.certified_for,
            position=vs.position,
            own_stops=list(vs.own_stops),
            rescue_stops=[s for s in vs.rescue_stops if s[0] != order["id"]],
            status=vs.status,
        )
    return evaluate(g, vs, order, transfer_location, sim_now_min, kmh)


def vehicle_states_from_world(
    world: dict,
    positions: dict[str, str],
    delivered: set[str],
    rescue: dict[str, list[tuple[str, str, float]]] | None = None,
    exclude: set[str] | frozenset[str] = frozenset({"T6"}),
    status: dict[str, str] | None = None,
) -> list[VehicleState]:
    """Build VehicleStates from a build_world()/snapshot-shaped dict plus live state."""
    rescue = rescue or {}
    status = status or {}
    orders = {o["id"]: o for o in world["orders"]}
    rescue_ids = {oid for stops in rescue.values() for oid, _, _ in stops}
    out: list[VehicleState] = []
    for v in world["vehicles"]:
        vid = v["id"]
        if vid in exclude:
            continue
        own = [(oid, orders[oid]["location"]) for oid in v["stops"]
               if oid not in delivered and oid not in rescue_ids]
        out.append(VehicleState(
            vehicle_id=vid,
            capacity_kg=float(v["capacity_kg"]),
            shift_end_min=float(v["driver"]["shift_end_min"]),
            certified_for=list(v["driver"]["certified_for"]),
            position=positions.get(vid, v["route"][0]),
            own_stops=own,
            rescue_stops=list(rescue.get(vid, [])),
            status=status.get(vid, "active"),
        ))
    return out
