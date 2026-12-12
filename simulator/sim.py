"""Fleet simulator: moves vehicles, delivers orders, fires the fixed incident (PLAN.md §13, §7).

Runs inside the ops server as one asyncio task. A reset cancels the task and builds a new
`Simulator`. The snapshot is passed in (`data/snapshot.json` shape, PLAN.md §0).

Clock
    Fixed ticks of TICK_S = 0.25 s wall time. Each tick advances the sim by
    TICK_S * SIM_SPEED sim minutes, so sim_now_min = sim_start_min + elapsed_wall_s * SIM_SPEED.
    `elapsed_wall_s` counts ticks (tick * TICK_S), so a run is deterministic for a given
    snapshot and speed; `run()` sleeps to an absolute schedule so it tracks wall time.
    Vehicles move at VEHICLE_KMH km per sim hour along roads (undirected); x, y are
    interpolated by km fraction along the current road.

Redis hash `fleet-live` (config.LIVE_KEY), rewritten every tick:
    sim_now_min       number as string, e.g. "492.5"
    pos:<vehicle_id>  JSON {"x", "y", "location_id", "next_location_id", "status"}
                      location_id = last location visited; next_location_id = null when stopped;
                      status is "driving" | "idle" | "broken"
    delivered         JSON list of delivered order IDs, in delivery order
    transferred       JSON list of order IDs collected at a Transfer, in transfer order

Events published on `fleet-events` (ui_server.bus.publish):
    vehicle_position  {vehicle_id, x, y, location_id}   every vehicle, every tick
    vehicle_status    {vehicle_id, status}              at start and on every change
    order_delivered   {order_id, vehicle_id}
    order_transferred {order_id, from, to}
    incident          {incident_id, vehicle_id, location_id, undelivered_order_ids}, run_id "r-<incident_id>"

Stops
    Internally a vehicle has a list of stops {location, action, order_ids}. Snapshot stops
    become one `deliver` stop per order. On arrival at a location every remaining stop at
    that location is served in stop order, except that a `deliver` waits for an earlier
    `transfer` of the same order. If the route ends while stops remain, the vehicle drives
    (shortest path) to the next remaining stop instead of going idle.

Incident
    Fires once per Simulator when elapsed wall time >= INCIDENT_AT_S (if > 0) or on
    `trigger_incident()`. A vehicle mid-road keeps driving to the next location and breaks
    down on arrival, before serving stops there (status "pending" until then). The incident
    is then POSTed to the worker's /incidents in a background task, retried every 2 s.

dispatch_committed
    Replaces the vehicle's route and stops. If the vehicle is mid-road A->B it finishes to B.
    The new route's prefix up to B is dropped when B is one of its first two entries, or when
    it appears later and the dropped part holds no stop location; otherwise B is joined to
    the new route with a shortest path (weight km), skipping new_route[0] if it equals A.
    Events whose `ts` predates this Simulator are ignored (they belong to an earlier reset).
"""
from __future__ import annotations

import asyncio
import json
import math
from datetime import datetime, timezone

import httpx
import networkx as nx

from ui_server import bus, config

TICK_S = 0.25


def _parse_ts(ts) -> datetime | None:
    if not isinstance(ts, str):
        return None
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


class _Vehicle:
    def __init__(self, vid: str, start: str, path: list[str], stops: list[dict]):
        self.id = vid
        self.at = start              # last location visited
        self.path = path             # upcoming locations; path[0] is the one being driven to
        self.km_on_edge = 0.0        # km travelled from `at` toward path[0]
        self.stops = stops           # [{location, action, order_ids}]
        self.broken = False
        self.status = "driving" if path else "idle"


class Simulator:
    def __init__(self, snapshot: dict, r, *, speed: float | None = None,
                 incident_at_s: float | None = None, worker_url: str | None = None,
                 vehicle_kmh: float | None = None):
        self.snap = snapshot
        self.r = r
        self.speed = config.SIM_SPEED if speed is None else speed
        self.incident_at_s = config.INCIDENT_AT_S if incident_at_s is None else incident_at_s
        self.worker_url = worker_url or config.WORKER_URL
        self.kmh = config.VEHICLE_KMH if vehicle_kmh is None else vehicle_kmh
        self.started_at = datetime.now(timezone.utc)

        self.loc = {l["id"]: (float(l["x"]), float(l["y"])) for l in snapshot["locations"]}
        self.g = nx.Graph()
        for rd in snapshot["roads"]:
            self.g.add_edge(rd["from"], rd["to"], km=float(rd["km"]))
        order_loc = {o["id"]: o["location"] for o in snapshot.get("orders", [])}

        self.vehicles: dict[str, _Vehicle] = {}
        for v in snapshot["vehicles"]:
            route = list(v.get("route") or [])
            stops = [{"location": order_loc.get(oid), "action": "deliver", "order_ids": [oid]}
                     for oid in v.get("stops") or [] if order_loc.get(oid)]
            start = route[0] if route else (stops[0]["location"] if stops else snapshot["locations"][0]["id"])
            self.vehicles[v["id"]] = _Vehicle(v["id"], start, self._connect(start, route[1:]), stops)

        self.tick = 0
        self.delivered: list[str] = []
        self.transferred: list[str] = []
        self._delivered_set: set[str] = set()
        self._transferred_set: set[str] = set()
        self._started = False

        self.incident_vehicle = config.INCIDENT_VEHICLE
        self.incident_id = f"inc-{self.incident_vehicle}-1"
        self.incident_state = "none"   # none | pending | fired
        self.incident: dict | None = None
        self._post_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    # ---------- public interface ----------

    @property
    def sim_now_min(self) -> float:
        return float(self.snap.get("sim_start_min", 0)) + self.tick * TICK_S * self.speed

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        try:
            await self.start()
            while True:
                await self.step()
                delay = t0 + self.tick * TICK_S - loop.time()
                await asyncio.sleep(max(0.0, delay))
        finally:
            if self._post_task and not self._post_task.done():
                self._post_task.cancel()

    async def start(self) -> None:
        """Clear `fleet-live`, publish initial statuses and positions. Called by run()."""
        if self._started:
            return
        self._started = True
        await self.r.delete(config.LIVE_KEY)
        for v in self.vehicles.values():
            await self._serve_stops(v)
            await bus.publish(self.r, "vehicle_status", {"vehicle_id": v.id, "status": v.status})
        await self._write_live()

    async def step(self) -> None:
        """Advance one tick: auto-incident, movement, events, `fleet-live`."""
        async with self._lock:
            self.tick += 1
            if (self.incident_at_s and self.incident_at_s > 0 and self.incident_state == "none"
                    and self.tick * TICK_S >= self.incident_at_s):
                await self._request_incident()
            km = self.kmh / 60.0 * TICK_S * self.speed
            for v in self.vehicles.values():
                await self._move(v, km)
            for v in self.vehicles.values():
                x, y = self._xy(v)
                await bus.publish(self.r, "vehicle_position",
                                  {"vehicle_id": v.id, "x": x, "y": y, "location_id": v.at})
            await self._write_live()

    async def on_event(self, ev: dict) -> None:
        if not isinstance(ev, dict) or ev.get("type") != "dispatch_committed":
            return
        ts = _parse_ts(ev.get("ts"))
        if ts is not None and ts < self.started_at:
            return
        data = ev.get("data") or {}
        vid = data.get("vehicle_id")
        if vid not in self.vehicles:
            print(f"[sim] dispatch_committed for unknown vehicle {vid!r}, ignored")
            return
        async with self._lock:
            await self._apply_dispatch(self.vehicles[vid], data)

    async def trigger_incident(self) -> dict:
        async with self._lock:
            before = self.incident_state
            if before == "fired":
                return {"incident_id": self.incident_id, "status": "already_fired"}
            await self._request_incident()
            return {"incident_id": self.incident_id, "status": self.incident_state}

    def state(self) -> dict:
        out = {}
        for v in self.vehicles.values():
            x, y = self._xy(v)
            out[v.id] = {
                "x": round(x, 2), "y": round(y, 2), "location_id": v.at,
                "next_location_id": v.path[0] if v.path else None, "status": v.status,
                "remaining_stops": [s for s in v.stops if not self._stop_done(s)],
            }
        return {"sim_now_min": self.sim_now_min, "tick": self.tick, "vehicles": out,
                "delivered": list(self.delivered), "transferred": list(self.transferred),
                "incident": self.incident, "incident_state": self.incident_state}

    # ---------- incident ----------

    async def _request_incident(self) -> None:
        if self.incident_state != "none":
            return
        v = self.vehicles.get(self.incident_vehicle)
        if v is None:
            print(f"[sim] incident vehicle {self.incident_vehicle} not in snapshot")
            return
        self.incident_state = "pending"
        if v.km_on_edge <= 0 or not v.path:
            await self._break_down(v)
        # else: breaks down on arrival at v.path[0], in _move

    async def _break_down(self, v: _Vehicle) -> None:
        v.broken = True
        v.path = []
        v.km_on_edge = 0.0
        await self._set_status(v, "broken")
        undelivered: list[str] = []
        for s in v.stops:
            if s["action"] != "deliver":
                continue
            for oid in s["order_ids"]:
                if oid not in self._delivered_set and oid not in undelivered:
                    undelivered.append(oid)
        self.incident_state = "fired"
        self.incident = {"incident_id": self.incident_id, "vehicle_id": v.id,
                         "location_id": v.at, "undelivered_order_ids": undelivered}
        print(f"[sim] incident {self.incident_id}: {v.id} broken at {v.at}, "
              f"{len(undelivered)} stranded: {undelivered}")
        await bus.publish(self.r, "incident", dict(self.incident), run_id="r-" + self.incident_id)
        self._post_task = asyncio.create_task(self._post_incident(dict(self.incident)))

    async def _post_incident(self, inc: dict) -> None:
        body = {"incident_id": inc["incident_id"], "vehicle_id": inc["vehicle_id"],
                "type": config.INCIDENT_TYPE, "location_id": inc["location_id"],
                "undelivered_order_ids": inc["undelivered_order_ids"]}
        url = f"{self.worker_url}/incidents"
        attempt = 0
        async with httpx.AsyncClient(timeout=5.0) as client:
            while True:
                attempt += 1
                try:
                    resp = await client.post(url, json=body)
                    if 200 <= resp.status_code < 300:
                        print(f"[sim] POST {url} ok on attempt {attempt}: {resp.text[:200]}")
                        return
                    print(f"[sim] POST {url} attempt {attempt}: HTTP {resp.status_code}, retrying in 2 s")
                except httpx.HTTPError as e:
                    print(f"[sim] POST {url} attempt {attempt}: {type(e).__name__}, retrying in 2 s")
                await asyncio.sleep(2)

    # ---------- movement ----------

    def _edge_km(self, a: str, b: str) -> float:
        if a == b:
            return 0.0
        if self.g.has_edge(a, b):
            return self.g[a][b]["km"]
        return 0.0  # _connect guarantees adjacency; defensive

    def _shortest(self, a: str, b: str) -> list[str] | None:
        if a == b:
            return [a]
        try:
            return nx.shortest_path(self.g, a, b, weight="km")
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    def _connect(self, start: str, path: list[str]) -> list[str]:
        """Return `path` with any non-adjacent hop filled in by a shortest path."""
        out: list[str] = []
        prev = start
        for nxt in path:
            if nxt == prev:
                continue
            if self.g.has_edge(prev, nxt):
                out.append(nxt)
            else:
                sp = self._shortest(prev, nxt)
                if sp is None:
                    print(f"[sim] no road from {prev} to {nxt}, skipped")
                    continue
                out.extend(sp[1:])
            prev = nxt
        return out

    def _xy(self, v: _Vehicle) -> tuple[float, float]:
        ax, ay = self.loc[v.at]
        if not v.path or v.km_on_edge <= 0:
            return ax, ay
        bx, by = self.loc[v.path[0]]
        total = self._edge_km(v.at, v.path[0])
        f = min(1.0, v.km_on_edge / total) if total > 0 else 1.0
        return ax + (bx - ax) * f, ay + (by - ay) * f

    async def _move(self, v: _Vehicle, km: float) -> None:
        if v.broken:
            return
        while km > 1e-12 or (v.path and self._edge_km(v.at, v.path[0]) - v.km_on_edge <= 1e-12):
            if not v.path:
                if not await self._extend_to_next_stop(v):
                    break
                continue
            left = self._edge_km(v.at, v.path[0]) - v.km_on_edge
            if km < left - 1e-12:
                v.km_on_edge += km
                break
            km -= max(0.0, left)
            v.at = v.path.pop(0)
            v.km_on_edge = 0.0
            if v.id == self.incident_vehicle and self.incident_state == "pending":
                await self._break_down(v)
                return
            await self._serve_stops(v)
        if not v.path and not v.broken:
            await self._extend_to_next_stop(v)
            if not v.path:
                await self._set_status(v, "idle")

    async def _extend_to_next_stop(self, v: _Vehicle) -> bool:
        """Route end with stops left: head for the next one. Returns True if a path was set."""
        await self._serve_stops(v)
        for s in v.stops:
            if self._stop_done(s):
                continue
            sp = self._shortest(v.at, s["location"])
            if sp is None:
                print(f"[sim] {v.id}: no road to stop at {s['location']}, dropping it")
                s["dropped"] = True
                continue
            if len(sp) > 1:
                v.path = sp[1:]
                await self._set_status(v, "driving")
                return True
        return False

    # ---------- stops ----------

    def _stop_done(self, s: dict) -> bool:
        if s.get("done") or s.get("dropped"):
            return True
        if s["action"] == "deliver":
            return all(o in self._delivered_set for o in s["order_ids"])
        return False

    async def _serve_stops(self, v: _Vehicle) -> None:
        pending_transfer: set[str] = set()
        for s in v.stops:
            if self._stop_done(s):
                continue
            if s["location"] != v.at:
                if s["action"] == "transfer":
                    pending_transfer.update(s["order_ids"])
                continue
            if s["action"] == "transfer":
                for oid in s["order_ids"]:
                    if oid not in self._transferred_set:
                        self._transferred_set.add(oid)
                        self.transferred.append(oid)
                        await bus.publish(self.r, "order_transferred",
                                          {"order_id": oid, "from": self.incident_vehicle, "to": v.id})
                s["done"] = True
            else:
                if any(o in pending_transfer for o in s["order_ids"]):
                    continue
                for oid in s["order_ids"]:
                    if oid not in self._delivered_set:
                        self._delivered_set.add(oid)
                        self.delivered.append(oid)
                        await bus.publish(self.r, "order_delivered", {"order_id": oid, "vehicle_id": v.id})
                s["done"] = True

    # ---------- dispatch ----------

    async def _apply_dispatch(self, v: _Vehicle, data: dict) -> None:
        if v.broken:
            print(f"[sim] dispatch_committed for broken vehicle {v.id}, ignored")
            return
        new_route = [x for x in (data.get("route") or []) if x in self.loc]
        new_stops = [{"location": s.get("location"), "action": s.get("action", "deliver"),
                      "order_ids": list(s.get("order_ids") or [])}
                     for s in data.get("stops") or [] if s.get("location") in self.loc]
        stop_locs = {s["location"] for s in new_stops}

        mid_road = bool(v.path) and v.km_on_edge > 0
        anchor = v.path[0] if mid_road else v.at
        prefix = [anchor] if mid_road else []

        if anchor in new_route[:2]:
            rest = new_route[new_route.index(anchor) + 1:]
        elif anchor in new_route and not (set(new_route[:new_route.index(anchor)]) & stop_locs):
            rest = new_route[new_route.index(anchor) + 1:]
        elif new_route:
            j = 1 if (new_route[0] == v.at and len(new_route) > 1 and mid_road) else 0
            rest = new_route[j:]
        else:
            rest = []

        v.path = prefix + self._connect(anchor, rest)
        v.stops = new_stops
        print(f"[sim] {v.id} rerouted for {data.get('order_id')}: {[v.at] + v.path}")
        if not mid_road:
            await self._serve_stops(v)   # stops at the current location
        if not v.path:
            await self._extend_to_next_stop(v)
        await self._set_status(v, "driving" if v.path else "idle")

    # ---------- output ----------

    async def _set_status(self, v: _Vehicle, status: str) -> None:
        if v.status == status:
            return
        v.status = status
        await bus.publish(self.r, "vehicle_status", {"vehicle_id": v.id, "status": status})

    async def _write_live(self) -> None:
        fields = {"sim_now_min": str(self.sim_now_min),
                  "delivered": json.dumps(self.delivered),
                  "transferred": json.dumps(self.transferred)}
        for v in self.vehicles.values():
            x, y = self._xy(v)
            fields[f"pos:{v.id}"] = json.dumps({
                "x": x, "y": y, "location_id": v.at,
                "next_location_id": v.path[0] if v.path else None, "status": v.status})
        await self.r.hset(config.LIVE_KEY, mapping=fields)
