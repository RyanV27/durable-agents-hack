"""Reads live state from the Redis hash `fleet-live` (owned by the simulator, ADR 0002).

Proposed layout (COORDINATION.md):
  sim_now_min  -> number
  pos:<vid>    -> JSON {x, y, location_id}
  delivered    -> JSON list of order IDs
  transferred  -> JSON list of order IDs
The reader is tolerant of a few alternatives so a small mismatch doesn't break the run.
"""
from __future__ import annotations

import json
import os

import redis

LIVE_KEY = "fleet-live"
_client: redis.Redis | None = None


def _r() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379"),
                                       decode_responses=True)
    return _client


def _loads(v, default):
    if v is None:
        return default
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return v


def read_live() -> dict:
    """{sim_now_min: float|None, positions: {vid: {x,y,location_id}}, delivered: set, transferred: set}"""
    try:
        h = _r().hgetall(LIVE_KEY)
    except Exception as e:  # noqa: BLE001
        print(f"[live] redis read failed: {e}", flush=True)
        h = {}
    positions: dict[str, dict] = {}
    for k, v in h.items():
        if k.startswith("pos:") or k.startswith("position:"):
            vid = k.split(":", 1)[1]
            p = _loads(v, {})
            if isinstance(p, dict):
                positions[vid] = p
    if "positions" in h:
        p = _loads(h["positions"], {})
        if isinstance(p, dict):
            for vid, val in p.items():
                positions.setdefault(vid, val)

    def _set(name):
        v = _loads(h.get(name), [])
        if isinstance(v, str):
            v = [x for x in v.split(",") if x]
        return set(v or [])

    now = h.get("sim_now_min")
    return {
        "sim_now_min": float(now) if now not in (None, "") else None,
        "positions": positions,
        "delivered": _set("delivered"),
        "transferred": _set("transferred"),
        "raw_keys": sorted(h.keys()),
    }


def vehicle_location(live: dict, vid: str) -> str | None:
    p = live["positions"].get(vid) or {}
    return p.get("location_id") or p.get("location")
