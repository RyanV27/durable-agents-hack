"""Publishes events to the Redis Stream `fleet-events` in the §12.2 shape."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone

import redis

STREAM = "fleet-events"
SEQ_KEY = "fleet-events:seq"

_lock = threading.Lock()
_client: redis.Redis | None = None


def _r() -> redis.Redis:
    global _client
    with _lock:
        if _client is None:
            _client = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379"),
                                           decode_responses=True)
        return _client


def publish(type: str, run_id: str | None = None, *, agent: str | None = None,
            step: str | None = None, attempt: int | None = None, tokens_in: int = 0,
            tokens_out: int = 0, tool: str | None = None, trace_id: str | None = None,
            data: dict | None = None) -> dict:
    """Append one event. Never raises: a Redis hiccup must not fail an activity."""
    ev = {
        "run_id": run_id,
        "seq": None,
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "type": type,
        "agent": agent,
        "step": step,
        "attempt": attempt,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tool": tool,
        "trace_id": trace_id,
        "data": data or {},
    }
    try:
        r = _r()
        ev["seq"] = int(r.incr(SEQ_KEY))
        r.xadd(STREAM, {"event": json.dumps(ev)})
    except Exception as e:  # noqa: BLE001
        print(f"[publisher] failed to publish {type}: {e}", flush=True)
    return ev
