"""Small sync client for Nasiko's Flows API and LLM router headers.

Every public function degrades gracefully: when Nasiko is down, unconfigured or refuses
the call, it returns None / False / {} and never raises.

Nasiko facts this relies on (docs.nasiko.com, server/src/flows.rs):
- A flow's `flow_id` IS a W3C trace id (32 lowercase hex). The caller chooses it.
  We derive it from run_id, so a replayed `open_trace_activity` gets the same id back
  (POST /api/flows answers 409 for an existing id, which we treat as success).
- /api/flows* take a *session* JWT (POST /api/auth/login), not the agent JWT.
- Steps can be appended (POST /api/flows/{id}/steps) but there is no route to update or
  close one. close_step() is therefore a local no-op; complete_flow() uses the
  undocumented POST /api/flows/{id}/complete.
- The LLM router (/v1/*) takes the agent JWT plus a `traceparent` whose trace id is a
  live (status=running) flow, and the agent must be a recorded flow participant.

Env: NASIKO_URL (default http://localhost:8080), NASIKO_TOKEN (session JWT) or
NASIKO_USERNAME / NASIKO_PASSWORD (default admin / changeme, the local Compose login),
NASIKO_AGENT_TOKEN (agent JWT for the router) or NASIKO_AGENT_ID (mint one via
POST /api/agents/{id}/llm-token).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from datetime import datetime

import httpx

log = logging.getLogger("tracing.nasiko")

TIMEOUT = httpx.Timeout(3.0, connect=1.5)
DOWN_BACKOFF_S = 30.0
_HEX32 = re.compile(r"^[0-9a-f]{32}$")
_TRACEPARENT = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")

_lock = threading.Lock()
_state: dict = {
    "down_until": 0.0,
    "session_token": None,
    "login_failed": False,
    "agent_token": None,
    "agent_token_exp": 0.0,
    "last_error": None,
}


def base_url() -> str:
    return (os.environ.get("NASIKO_URL") or "http://localhost:8080").rstrip("/")


def last_error() -> str | None:
    """Why the most recent call returned None, for logs and the spike report."""
    return _state["last_error"]


def _fail(msg: str) -> None:
    _state["last_error"] = msg
    log.debug("nasiko: %s", msg)


def _mark_down(err: Exception) -> None:
    _state["down_until"] = time.monotonic() + DOWN_BACKOFF_S
    _fail(f"unreachable at {base_url()}: {type(err).__name__}: {err}")


def is_up() -> bool:
    """True if the server answers /health. A failure is cached for DOWN_BACKOFF_S."""
    if time.monotonic() < _state["down_until"]:
        return False
    try:
        r = httpx.get(base_url() + "/health", timeout=TIMEOUT)
        return r.status_code < 500
    except Exception as e:  # noqa: BLE001
        _mark_down(e)
        return False


def _session_token() -> str | None:
    """Session JWT for /api/*. Logs in once; a failed login is not retried (3 failures lock the account)."""
    explicit = os.environ.get("NASIKO_TOKEN")
    if explicit:
        return explicit
    with _lock:
        if _state["session_token"]:
            return _state["session_token"]
        if _state["login_failed"]:
            return None
        body = {
            "username": os.environ.get("NASIKO_USERNAME") or "admin",
            "password": os.environ.get("NASIKO_PASSWORD") or "changeme",
        }
        try:
            r = httpx.post(base_url() + "/api/auth/login", json=body, timeout=TIMEOUT)
        except Exception as e:  # noqa: BLE001
            _mark_down(e)
            return None
        if r.status_code != 200:
            _state["login_failed"] = True
            _fail(f"login HTTP {r.status_code}: {r.text[:200]}")
            return None
        _state["session_token"] = r.json().get("token")
        return _state["session_token"]


def _api(method: str, path: str, json: dict | None = None) -> httpx.Response | None:
    if time.monotonic() < _state["down_until"]:
        _fail("skipped: server marked down")
        return None
    token = _session_token()
    if not token:
        return None
    try:
        return httpx.request(method, base_url() + path, json=json, timeout=TIMEOUT,
                             headers={"Authorization": f"Bearer {token}"})
    except Exception as e:  # noqa: BLE001
        _mark_down(e)
        return None


def flow_id_for_run(run_id: str) -> str:
    """Deterministic 32-hex trace id for a run (non-zero, as W3C requires)."""
    h = hashlib.sha256(f"fleet-run:{run_id}".encode()).hexdigest()[:32]
    return h if int(h, 16) else "0" * 31 + "1"


def create_flow(run_id: str, title: str | None = None, flow_id: str | None = None) -> str | None:
    """Record a Nasiko flow for the run. Returns its flow_id (a trace id), or None.

    Idempotent across workflow replays: an existing flow with the same id (409) counts as success.
    """
    try:
        fid = (flow_id or flow_id_for_run(run_id)).lower()
        if not _HEX32.match(fid):
            _fail(f"flow_id {fid!r} is not a 32-hex trace id")
            return None
        body = {
            "flow_id": fid,
            "root_agent_name": "fleet-worker",
            "title": title or f"Disruption run {run_id}",
            "metadata": {"run_id": run_id, "source": "fleet-worker"},
        }
        r = _api("POST", "/api/flows", body)
        if r is None:
            return None
        if r.status_code in (200, 201, 409):
            return fid
        _fail(f"create_flow HTTP {r.status_code}: {r.text[:200]}")
        return None
    except Exception as e:  # noqa: BLE001
        _fail(f"create_flow: {type(e).__name__}: {e}")
        return None


def open_step(flow_id: str | None, name: str, attempt: int = 1,
              input_summary: str | None = None) -> str | None:
    """Append a step (status running) to the flow. Returns the step id, or None."""
    if not flow_id:
        return None
    try:
        body = {
            "agent_name": name,
            "caller_agent_name": "fleet-worker",
            "depth": 0,
            "input_summary": input_summary or f"{name} (attempt {attempt})",
        }
        r = _api("POST", f"/api/flows/{flow_id}/steps", body)
        if r is None:
            return None
        if r.status_code in (200, 201):
            return r.json().get("id")
        _fail(f"open_step HTTP {r.status_code}: {r.text[:200]}")
        return None
    except Exception as e:  # noqa: BLE001
        _fail(f"open_step: {type(e).__name__}: {e}")
        return None


def close_step(flow_id: str | None, step_id: str | None, status: str = "completed",
               tokens_used: int | None = None, output_summary: str | None = None,
               error: str | None = None) -> bool:
    """Nasiko has no route to update or close a step, so this records nothing remotely.

    Kept so callers have one place to change if Nasiko adds the route. Step outcome and
    token counts live on the OTLP span and the local llm_call events. Always returns False.
    """
    _fail("close_step: Nasiko has no step update route; outcome kept on the OTLP span")
    return False


def complete_flow(flow_id: str | None, status: str = "completed", total_tokens: int | None = None,
                  error: str | None = None) -> bool:
    """Mark the flow ended (undocumented POST /api/flows/{id}/complete). Returns True on success.

    Call only at the end of the run: the router refuses LLM calls on a flow that isn't running.
    """
    if not flow_id:
        return False
    try:
        body = {"status": status, "total_tokens_used": total_tokens, "error_message": error}
        r = _api("POST", f"/api/flows/{flow_id}/complete", body)
        if r is None:
            return False
        if r.status_code == 200:
            return True
        _fail(f"complete_flow HTTP {r.status_code}: {r.text[:200]}")
        return False
    except Exception as e:  # noqa: BLE001
        _fail(f"complete_flow: {type(e).__name__}: {e}")
        return False


def agent_token() -> str | None:
    """Agent JWT for the router: NASIKO_AGENT_TOKEN, else minted for NASIKO_AGENT_ID and cached."""
    explicit = os.environ.get("NASIKO_AGENT_TOKEN")
    if explicit:
        return explicit
    agent_id = os.environ.get("NASIKO_AGENT_ID")
    if not agent_id:
        return None
    if _state["agent_token"] and time.time() < _state["agent_token_exp"] - 60:
        return _state["agent_token"]
    try:
        r = _api("POST", f"/api/agents/{agent_id}/llm-token")
        if r is None:
            return None
        if r.status_code != 200:
            _fail(f"llm-token HTTP {r.status_code}: {r.text[:200]}")
            return None
        data = r.json().get("data") or {}
        exp = data.get("expires_at")
        _state["agent_token"] = data.get("token")
        _state["agent_token_exp"] = (
            datetime.fromisoformat(exp.replace("Z", "+00:00")).timestamp() if exp else time.time() + 600
        )
        return _state["agent_token"]
    except Exception as e:  # noqa: BLE001
        _fail(f"agent_token: {type(e).__name__}: {e}")
        return None


def traceparent_for_flow(flow_id: str, traceparent: str | None = None) -> str | None:
    """A traceparent whose trace id is flow_id, keeping the span id of `traceparent` if given."""
    if not flow_id or not _HEX32.match(flow_id):
        return None
    span_id, flags = hashlib.sha256(flow_id.encode()).hexdigest()[:16], "01"
    m = _TRACEPARENT.match(traceparent or "")
    if m and int(m.group(3), 16):
        span_id, flags = m.group(3), m.group(4)
    return f"00-{flow_id}-{span_id}-{flags}"


def llm_headers(flow_id: str | None, traceparent: str | None = None) -> dict:
    """Extra headers for an LLM call through the Nasiko router, or {} if not configured.

    The trace id of the returned traceparent is always flow_id (the router resolves the
    flow from it). Authorization carries the agent JWT and overrides the client's api_key.
    """
    try:
        if not flow_id:
            return {}
        tp = traceparent_for_flow(flow_id, traceparent)
        token = agent_token()
        if not tp or not token:
            if not token:
                _fail("llm_headers: no NASIKO_AGENT_TOKEN / NASIKO_AGENT_ID")
            return {}
        return {"traceparent": tp, "Authorization": f"Bearer {token}"}
    except Exception as e:  # noqa: BLE001
        _fail(f"llm_headers: {type(e).__name__}: {e}")
        return {}


def router_base_url() -> str | None:
    """OPENAI_BASE_URL if it points at Nasiko (or is set at all); None means call OpenAI directly."""
    return os.environ.get("OPENAI_BASE_URL") or None
