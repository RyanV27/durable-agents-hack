"""Simulator tests against an in-memory Redis fake (fakeredis is not a dependency)."""
import asyncio
import json
from pathlib import Path

import pytest

from simulator.sim import TICK_S, Simulator
from ui_server import config

SNAP = json.loads((Path(__file__).parent / "dev_snapshot.json").read_text())


class FakeRedis:
    def __init__(self):
        self.counters, self.hashes, self.streams = {}, {}, {}

    async def incr(self, key):
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    async def xadd(self, key, fields):
        self.streams.setdefault(key, []).append(fields)
        return f"{len(self.streams[key])}-0"

    async def hset(self, key, mapping=None, **kw):
        self.hashes.setdefault(key, {}).update(mapping or {})

    async def delete(self, *keys):
        for k in keys:
            self.hashes.pop(k, None)

    def events(self, type_=None):
        evs = [json.loads(f["event"]) for f in self.streams.get(config.STREAM, [])]
        return [e for e in evs if type_ is None or e["type"] == type_]


def run(coro):
    return asyncio.run(coro)


async def make(incident_at_s=0.0, **kw):
    r = FakeRedis()
    sim = Simulator(SNAP, r, speed=1.0, incident_at_s=incident_at_s, vehicle_kmh=40,
                    worker_url="http://127.0.0.1:9", **kw)
    await sim.start()
    return sim, r


async def steps(sim, seconds):
    for _ in range(int(seconds / TICK_S)):
        await sim.step()


def test_deliveries_and_live_state():
    async def go():
        sim, r = await make()
        await steps(sim, 120)
        delivered = [e["data"]["order_id"] for e in r.events("order_delivered")]
        assert len(delivered) == len(set(delivered)) == len(SNAP["orders"])
        live = r.hashes[config.LIVE_KEY]
        assert json.loads(live["delivered"]) == delivered
        assert float(live["sim_now_min"]) == SNAP["sim_start_min"] + 120
        pos = json.loads(live["pos:T6"])
        assert pos["status"] == "idle" and pos["next_location_id"] is None
        assert len(r.events("vehicle_position")) == 6 * int(120 / TICK_S)
    run(go())


def test_incident_fires_once_with_stranded_orders():
    async def go():
        sim, r = await make(incident_at_s=25)
        await steps(sim, 24.75)
        assert sim.incident_state == "none"
        await sim.step()                           # t = 25 s: T6 is mid-road
        assert sim.incident_state == "pending"
        assert (await sim.trigger_incident())["status"] == "pending"
        await steps(sim, 10)
        assert sim.incident_state == "fired"
        incs = r.events("incident")
        assert len(incs) == 1
        d = incs[0]["data"]
        t6_orders = [o["id"] for o in SNAP["orders"] if o["vehicle"] == "T6"]
        delivered = {e["data"]["order_id"] for e in r.events("order_delivered")}
        assert d["undelivered_order_ids"] == [o for o in t6_orders if o not in delivered]
        assert 6 <= len(d["undelivered_order_ids"]) <= 8
        assert d["incident_id"] == "inc-T6-1" and incs[0]["run_id"] == "r-inc-T6-1"
        assert d["location_id"] == "L13"
        assert (await sim.trigger_incident())["status"] == "already_fired"
        before = sim.state()["vehicles"]["T6"]
        await steps(sim, 5)
        assert sim.state()["vehicles"]["T6"]["x"] == before["x"]
        assert json.loads(r.hashes[config.LIVE_KEY]["pos:T6"])["status"] == "broken"
        assert len(r.events("incident")) == 1
        sim._post_task.cancel()
    run(go())


def test_dispatch_transfer_then_deliver():
    async def go():
        sim, r = await make()
        await sim.trigger_incident()               # T6 at its depot: breaks immediately
        stranded = sim.incident["undelivered_order_ids"]
        oid = stranded[0]
        dest = next(o["location"] for o in SNAP["orders"] if o["id"] == oid)
        await steps(sim, 2)                        # T3 is mid-road L7 -> L8
        ev = {"type": "dispatch_committed", "ts": "2999-01-01T00:00:00Z",
              "data": {"order_id": oid, "vehicle_id": "T3",
                       "route": ["L7", "L8", "L7"] + ([dest] if dest != "L7" else []),
                       "stops": [{"location": "L7", "action": "transfer", "order_ids": [oid]},
                                 {"location": dest, "action": "deliver", "order_ids": [oid]}]}}
        old = dict(ev, ts="2000-01-01T00:00:00Z")
        await sim.on_event(old)                    # predates the simulator: ignored
        assert sim.vehicles["T3"].stops[0]["order_ids"] != [oid]
        await sim.on_event(ev)
        await steps(sim, 120)
        evs = [e for e in r.events() if e["type"] in ("order_transferred", "order_delivered")
               and e["data"]["order_id"] == oid]
        assert [e["type"] for e in evs] == ["order_transferred", "order_delivered"]
        assert evs[0]["data"] == {"order_id": oid, "from": "T6", "to": "T3"}
        assert evs[1]["data"] == {"order_id": oid, "vehicle_id": "T3"}
        assert json.loads(r.hashes[config.LIVE_KEY]["transferred"]) == [oid]
        assert sim.vehicles["T3"].status == "idle"
        sim._post_task.cancel()
    run(go())


def test_real_snapshot_loads_if_present():
    p = config.SNAPSHOT_PATH
    if not p.exists():
        pytest.skip("no data/snapshot.json")

    async def go():
        r = FakeRedis()
        sim = Simulator(json.loads(p.read_text()), r, incident_at_s=25, speed=1.0)
        await sim.start()
        await steps(sim, 40)
        assert sim.incident_state == "fired"
        print("real snapshot incident:", sim.incident)
        sim._post_task.cancel()
    run(go())
