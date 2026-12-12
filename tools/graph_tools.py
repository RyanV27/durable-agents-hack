"""Tool logic for the agents and the Dispatcher (PLAN §3): graph + live state -> plain dicts.

These are plain functions. `agents/` wraps the agent-facing ones as CrewAI tools;
the Dispatcher calls `fleet_states` / `order_for_feasibility` directly.
"""
from __future__ import annotations

import os

import networkx as nx

from graph import queries as q
from graph.service import GraphService
from tools import live as live_mod
from tools.feasibility import VehicleState, candidates, recheck
from tools.routing import build_road_graph


def kmh() -> float:
    return float(os.getenv("VEHICLE_KMH", "40"))


def road_graph(gs: GraphService) -> nx.Graph:
    return build_road_graph(q.roads(gs))


def sim_now(live: dict) -> float:
    if live.get("sim_now_min") is not None:
        return float(live["sim_now_min"])
    return float(os.getenv("SIM_START_MIN", "480"))


def _position(live: dict, vid: str, fallback: str) -> str:
    p = live["positions"].get(vid) or {}
    # A moving vehicle is planned from the location it is heading to.
    return p.get("next_location_id") or p.get("location_id") or p.get("location") or fallback


def fleet_states(gs: GraphService, live: dict, exclude: set[str]) -> list[VehicleState]:
    """VehicleStates from the graph's assignments plus live positions.

    own_stops: orders whose home vehicle is this one, undelivered, in seed order.
    rescue_stops: stranded orders re-assigned here and not yet transferred, in commit order.
    Rescue orders already transferred ride along and are delivered after own stops.
    """
    delivered, transferred = live["delivered"], live["transferred"]
    by_vehicle: dict[str, list[dict]] = {}
    for o in q.assigned_orders(gs):
        if o["id"] in delivered or o.get("status") == "delivered":
            continue
        by_vehicle.setdefault(o["vehicle"], []).append(o)
    out: list[VehicleState] = []
    for v in q.vehicles(gs):
        vid = v["id"]
        if vid in exclude:
            continue
        mine = by_vehicle.get(vid, [])
        own = sorted([o for o in mine if o["home_vehicle"] == vid], key=lambda o: o["seq"] or 0)
        rescue = sorted([o for o in mine if o["home_vehicle"] != vid],
                        key=lambda o: (o["rescue_seq"] if o["rescue_seq"] is not None else 1e9, o["id"]))
        aboard = [o for o in rescue if o["id"] in transferred]
        pending = [o for o in rescue if o["id"] not in transferred]
        route = v.get("route") or []
        out.append(VehicleState(
            vehicle_id=vid,
            capacity_kg=float(v["capacity_kg"]),
            shift_end_min=float(v["shift_end_min"]),
            certified_for=list(v["certified_for"]),
            position=_position(live, vid, route[0] if route else "L0"),
            own_stops=[(o["id"], o["location"]) for o in own + aboard],
            rescue_stops=[(o["id"], o["location"], float(o["weight_kg"])) for o in pending],
            status="active" if v.get("status") in (None, "active") else v["status"],
        ))
    return out


def order_for_feasibility(gs: GraphService, order_id: str) -> dict:
    o = q.order(gs, order_id)
    if o is None:
        raise KeyError(f"unknown order {order_id}")
    return o


# --- agent-facing tools --------------------------------------------------------

def stranded_orders(gs: GraphService, incident_id: str, undelivered_ids: list[str]) -> list[dict]:
    return [{k: o[k] for k in ("id", "priority", "window_end_min", "weight_kg", "cargo", "location")}
            for o in q.stranded_orders(gs, incident_id, undelivered_ids)]


def live_status(vehicle_id: str) -> dict:
    live = live_mod.read_live()
    return {"vehicle_id": vehicle_id, "sim_now_min": sim_now(live),
            "position": live["positions"].get(vehicle_id),
            "delivered_count": len(live["delivered"])}


def candidate_vehicles(gs: GraphService, order_id: str, incident: dict, limit: int = 3) -> list[dict]:
    """Up to `limit` feasible candidates; hard rules filtered before the LLM sees them."""
    live = live_mod.read_live()
    g = road_graph(gs)
    order = order_for_feasibility(gs, order_id)
    states = fleet_states(gs, live, exclude={incident["vehicle_id"]})
    cands = candidates(g, states, order, incident["location_id"], sim_now(live), kmh(), limit)
    return [{k: c[k] for k in ("vehicle_id", "detour_km", "eta_min", "late", "late_by_min",
                               "capacity_left_kg")} for c in cands]


def recheck_vehicle(gs: GraphService, order_id: str, vehicle_id: str, incident: dict) -> dict:
    """Dispatcher re-check against current state (PLAN §6). Includes route_preview."""
    live = live_mod.read_live()
    g = road_graph(gs)
    order = order_for_feasibility(gs, order_id)
    states = {s.vehicle_id: s for s in fleet_states(gs, live, exclude={incident["vehicle_id"]})}
    vs = states.get(vehicle_id)
    if vs is None:
        return {"feasible": False, "violations": ["status"], "vehicle_id": vehicle_id}
    return recheck(g, vs, order, incident["location_id"], sim_now(live), kmh())
