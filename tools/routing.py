"""Dijkstra routing and the deterministic route rebuild (PLAN §7)."""
from __future__ import annotations

import networkx as nx


def build_road_graph(roads: list[dict]) -> nx.Graph:
    """roads: [{from, to, km, congestion?}] -> undirected graph weighted km x congestion."""
    g = nx.Graph()
    for r in roads:
        cong = float(r.get("congestion", 1.0))
        g.add_edge(r["from"], r["to"], km=float(r["km"]), w=float(r["km"]) * cong)
    return g


def path(g: nx.Graph, a: str, b: str) -> list[str]:
    if a == b:
        return [a]
    return nx.dijkstra_path(g, a, b, weight="w")


def path_km(g: nx.Graph, p: list[str]) -> float:
    return sum(g[u][v]["km"] for u, v in zip(p, p[1:]))


def stitch(g: nx.Graph, start: str, waypoints: list[str]) -> tuple[list[str], list[float]]:
    """Full location path from start through each waypoint in order.

    Returns (route, km_at_waypoint) where km_at_waypoint[i] is the cumulative
    road km from start to waypoint i.
    """
    route = [start]
    km_at: list[float] = []
    total = 0.0
    cur = start
    for wp in waypoints:
        seg = path(g, cur, wp)
        total += path_km(g, seg)
        route.extend(seg[1:])
        km_at.append(total)
        cur = wp
    return route, km_at


def rebuild_route(
    g: nx.Graph,
    start: str,
    own_stops: list[tuple[str, str]],
    transfer_location: str | None,
    rescue_stops: list[tuple[str, str]],
) -> dict:
    """Pure route rebuild for a rescue vehicle (PLAN §7).

    own_stops / rescue_stops: [(order_id, location_id)] in order.
    Returns {route, stops, km_at: {order_id: km}, transfer_km}.
    Order: own undelivered stops, one Transfer collecting every rescue order,
    then those deliveries in commit order.
    """
    stops: list[dict] = []
    waypoints: list[str] = []
    keys: list[str] = []
    for oid, loc in own_stops:
        stops.append({"location": loc, "action": "deliver", "order_ids": [oid]})
        waypoints.append(loc)
        keys.append(oid)
    if rescue_stops and transfer_location:
        stops.append({
            "location": transfer_location,
            "action": "transfer",
            "order_ids": [oid for oid, _ in rescue_stops],
        })
        waypoints.append(transfer_location)
        keys.append("__transfer__")
        for oid, loc in rescue_stops:
            stops.append({"location": loc, "action": "deliver", "order_ids": [oid]})
            waypoints.append(loc)
            keys.append(oid)
    route, km_at = stitch(g, start, waypoints)
    kmap = dict(zip(keys, km_at))
    return {
        "route": route,
        "stops": stops,
        "km_at": {k: round(v, 2) for k, v in kmap.items() if k != "__transfer__"},
        "transfer_km": round(kmap["__transfer__"], 2) if "__transfer__" in kmap else None,
    }
