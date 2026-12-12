"""Publishing and parsing events on the `fleet-events` stream (PLAN.md §12.2).

Each stream entry carries one field, `event`, holding the event as JSON.
`parse_entry` also accepts flat field maps so a differently-encoded producer still reads.
"""
import json
from datetime import datetime, timezone

import redis.asyncio as aioredis

from . import config


def make_event(type_: str, data: dict | None = None, *, run_id: str | None = None,
               agent: str | None = None, step: str | None = None) -> dict:
    return {
        "run_id": run_id, "seq": None, "ts": datetime.now(timezone.utc).isoformat(),
        "type": type_, "agent": agent, "step": step, "attempt": None,
        "tokens_in": None, "tokens_out": None, "tool": None, "trace_id": None,
        "data": data or {},
    }


async def publish(r: aioredis.Redis, type_: str, data: dict | None = None, **kw) -> dict:
    ev = make_event(type_, data, **kw)
    ev["seq"] = await r.incr(config.SEQ_KEY)
    await r.xadd(config.STREAM, {"event": json.dumps(ev)})
    return ev


def parse_entry(fields: dict) -> dict | None:
    f = {(k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
         for k, v in fields.items()}
    for key in ("event", "json", "payload"):
        if key in f:
            try:
                return json.loads(f[key])
            except ValueError:
                return None
    if "type" in f:
        ev = dict(f)
        if isinstance(ev.get("data"), str):
            try:
                ev["data"] = json.loads(ev["data"])
            except ValueError:
                pass
        return ev
    return None


def redis_client() -> aioredis.Redis:
    return aioredis.from_url(config.REDIS_URL)
