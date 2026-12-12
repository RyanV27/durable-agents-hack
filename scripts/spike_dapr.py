"""Spike 2: Dapr Workflow durability across a hard-killed worker.

Usage (sidecar must already be running, started with no app command):
    dapr run --app-id fleet --app-port 8000 --dapr-http-port 3500 --dapr-grpc-port 50001
    uv run python scripts/spike_dapr.py driver
    uv run python scripts/spike_dapr.py worker      # normally started by the driver

The SDK reads DAPR_GRPC_ENDPOINT / DAPR_API_TOKEN (Catalyst) or falls back to
127.0.0.1:DAPR_GRPC_PORT (OSS). The driver uses DAPR_HTTP_ENDPOINT or
http://localhost:3500 for the raw HTTP workflow API.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPIKE_DIR = ROOT / "run" / "spike"
STEP_LOG = SPIKE_DIR / "dapr_log.txt"  # one line per COMPLETED activity
EVENT_LOG = SPIKE_DIR / "events.txt"  # activity starts + orchestrator (non-replay) lines
WORKER_OUT = SPIKE_DIR / "worker_out.txt"

INSTANCE_ID = "r-spike-1"
EVENT_NAME = "approve-O1-0"
STEP_COUNT = 5
FANOUT_COUNT = 4
APP_PORT = int(os.environ.get("APP_PORT", "8000"))


def _append(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{time.time():.3f} pid={os.getpid()} {line}\n")
        f.flush()


def _load_env() -> None:
    """Load .env into os.environ without overriding existing vars (no deps)."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        if v and k.strip() not in os.environ:
            os.environ[k.strip()] = v


def _apply_mode() -> str:
    """Catalyst only when all three endpoint vars are set; otherwise force OSS."""
    _load_env()
    mode = os.environ.get("DAPR_MODE", "oss").lower()
    has_catalyst = all(
        os.environ.get(k) for k in ("DAPR_GRPC_ENDPOINT", "DAPR_HTTP_ENDPOINT", "DAPR_API_TOKEN")
    )
    if mode == "catalyst" and has_catalyst:
        return "catalyst"
    # The SDK prefers DAPR_GRPC_ENDPOINT over host/port, so clear it for OSS.
    for k in ("DAPR_GRPC_ENDPOINT", "DAPR_HTTP_ENDPOINT", "DAPR_API_TOKEN"):
        os.environ.pop(k, None)
    return "oss"


def _http_base() -> str:
    return os.environ.get("DAPR_HTTP_ENDPOINT") or "http://localhost:3500"


def _http_headers() -> dict:
    tok = os.environ.get("DAPR_API_TOKEN")
    return {"dapr-api-token": tok} if tok else {}


# --------------------------------------------------------------------------- worker


def run_worker() -> None:
    mode = _apply_mode()
    import dapr.ext.workflow as wf

    wfr = wf.WorkflowRuntime(maximum_thread_pool_workers=16)

    def olog(ctx: wf.DaprWorkflowContext, msg: str) -> None:
        if not ctx.is_replaying:
            print(f"[orch] {msg}", flush=True)
            _append(EVENT_LOG, f"orch {msg}")

    @wfr.activity(name="step")
    def step(ctx: wf.WorkflowActivityContext, i: int) -> int:
        _append(EVENT_LOG, f"start step {i} task_id={ctx.task_id}")
        time.sleep(3)
        _append(STEP_LOG, f"step {i} attempt task_id={ctx.task_id}")
        return i

    @wfr.activity(name="fan")
    def fan(ctx: wf.WorkflowActivityContext, j: int) -> int:
        _append(EVENT_LOG, f"start fan {j} task_id={ctx.task_id}")
        time.sleep(2)
        _append(STEP_LOG, f"fan {j} attempt task_id={ctx.task_id}")
        return j * 10

    @wfr.activity(name="final")
    def final(ctx: wf.WorkflowActivityContext, payload: dict) -> str:
        _append(EVENT_LOG, f"start final payload={json.dumps(payload)}")
        _append(STEP_LOG, f"final attempt payload={json.dumps(payload)}")
        return "done"

    @wfr.workflow(name="spike_workflow")
    def spike_workflow(ctx: wf.DaprWorkflowContext, inp: dict | None):
        olog(ctx, "started")
        for i in range(STEP_COUNT):
            yield ctx.call_activity(step, input=i)
            olog(ctx, f"step {i} done")
        results = yield wf.when_all([ctx.call_activity(fan, input=j) for j in range(FANOUT_COUNT)])
        olog(ctx, f"fanout done results={results}")
        olog(ctx, f"waiting for {EVENT_NAME}")
        approval = yield ctx.wait_for_external_event(EVENT_NAME)
        olog(ctx, f"event received {approval}")
        out = yield ctx.call_activity(final, input=approval)
        olog(ctx, "completed")
        return {"approved": (approval or {}).get("approved"), "fan": results, "final": out}

    # Stand-in for the FastAPI app: the sidecar waits for --app-port to be listening.
    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", APP_PORT), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    wfr.start()
    _append(EVENT_LOG, f"worker ready mode={mode}")
    print(f"worker ready mode={mode} pid={os.getpid()}", flush=True)
    try:
        while True:
            time.sleep(1)
    finally:
        wfr.shutdown()


# --------------------------------------------------------------------------- driver


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _lines_matching(path: Path, prefix: str) -> list[str]:
    return [l for l in _read(path) if l.split(" ", 2)[2].startswith(prefix)]


def _start_worker() -> tuple[subprocess.Popen, float]:
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    out = WORKER_OUT.open("a", encoding="utf-8")
    t0 = time.time()
    p = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "worker"],
        stdout=out,
        stderr=subprocess.STDOUT,
        cwd=str(ROOT),
        **kwargs,
    )
    return p, t0


def _kill(p: subprocess.Popen) -> None:
    import psutil

    proc = psutil.Process(p.pid)
    for c in proc.children(recursive=True):
        c.kill()
    proc.kill()
    proc.wait(10)


def _wait(pred, timeout: float, what: str) -> None:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return
        time.sleep(0.2)
    raise TimeoutError(f"timed out waiting for: {what}")


def _http_status() -> dict:
    import requests

    r = requests.get(
        f"{_http_base()}/v1.0/workflows/dapr/{INSTANCE_ID}", headers=_http_headers(), timeout=10
    )
    try:
        return {"http": r.status_code, **r.json()}
    except ValueError:
        return {"http": r.status_code, "text": r.text}


def _first_start_after(t: float) -> float | None:
    for l in _read(EVENT_LOG):
        ts, _pid, rest = l.split(" ", 2)
        if rest.startswith("start ") and float(ts) >= t:
            return float(ts)
    return None


def run_driver() -> None:
    mode = _apply_mode()
    import dapr.ext.workflow as wf
    import requests

    checks: dict[str, str] = {}
    timings: dict[str, float] = {}
    SPIKE_DIR.mkdir(parents=True, exist_ok=True)
    for f in (STEP_LOG, EVENT_LOG, WORKER_OUT):
        f.unlink(missing_ok=True)
    print(f"mode={mode} http={_http_base()}")

    client = wf.DaprWorkflowClient()
    # Worker must be connected before terminate/purge (the sidecar rejects them otherwise).
    worker, t_start = _start_worker()
    _wait(lambda: bool(_lines_matching(EVENT_LOG, "worker ready")), 30, "worker ready")

    # Clean slate: purge a leftover instance from an earlier run.
    st = client.get_workflow_state(INSTANCE_ID, fetch_payloads=False)
    if st is not None:
        print(f"existing instance status={st.runtime_status.name}; terminating+purging")
        try:
            client.terminate_workflow(INSTANCE_ID)
            client.wait_for_workflow_completion(INSTANCE_ID, timeout_in_seconds=10)
        except Exception as e:
            print(f"  terminate: {type(e).__name__}: {e}")
        client.purge_workflow(INSTANCE_ID)
        for f in (STEP_LOG, EVENT_LOG):
            f.unlink(missing_ok=True)

    client.schedule_new_workflow("spike_workflow", input={}, instance_id=INSTANCE_ID)
    print("scheduled", INSTANCE_ID)

    # Duplicate schedule while running -> what exception?
    try:
        client.schedule_new_workflow("spike_workflow", input={}, instance_id=INSTANCE_ID)
        checks["duplicate schedule raises"] = "FAIL (no exception)"
    except Exception as e:
        code = getattr(e, "code", lambda: None)()
        print(f"duplicate schedule -> {type(e).__module__}.{type(e).__name__} code={code} details={getattr(e, 'details', lambda: str(e))()}")
        checks["duplicate schedule raises"] = f"PASS {type(e).__name__} {code}"

    _wait(lambda: len(_lines_matching(STEP_LOG, "step ")) >= 2, 60, "2 steps done")
    _kill(worker)
    t_kill = time.time()
    print("worker KILLED after steps:", [l.split(" ", 2)[2] for l in _read(STEP_LOG)])
    print("status while down (HTTP):", _http_status())
    s = client.get_workflow_state(INSTANCE_ID)
    print("status while down (client):", s.runtime_status.name if s else None)
    time.sleep(2)

    worker, t_restart = _start_worker()
    _wait(lambda: _first_start_after(t_restart) is not None, 60, "activity after restart")
    timings["restart->first activity (s)"] = _first_start_after(t_restart) - t_restart
    ready = [float(l.split()[0]) for l in _lines_matching(EVENT_LOG, "worker ready") if float(l.split()[0]) >= t_restart]
    if ready:
        timings["restart->worker ready (s)"] = ready[0] - t_restart

    _wait(lambda: bool(_lines_matching(EVENT_LOG, f"orch waiting for {EVENT_NAME}")), 90, "waiting for event")
    steps = [l.split(" ", 2)[2].split(" task_id")[0] for l in _lines_matching(STEP_LOG, "step ")]
    dup = len(steps) != len(set(steps))
    print("completed steps:", steps)
    checks["resume after kill, completed steps not re-run"] = (
        "FAIL duplicates" if dup or len(steps) != STEP_COUNT else "PASS"
    )
    fans = _lines_matching(STEP_LOG, "fan ")
    fan_starts = sorted(float(l.split()[0]) for l in _lines_matching(EVENT_LOG, "start fan"))
    parallel = len(fan_starts) == FANOUT_COUNT and fan_starts[-1] - fan_starts[0] < 1.5
    checks["when_all fan-out (4 parallel)"] = f"{'PASS' if len(fans) == FANOUT_COUNT and parallel else 'FAIL'} spread={fan_starts[-1]-fan_starts[0]:.2f}s"
    orch_lines = _lines_matching(EVENT_LOG, "orch ")
    started = [l for l in orch_lines if l.endswith("orch started")]
    checks["is_replaying suppresses replay logs"] = "PASS" if len(started) == 1 else f"FAIL started x{len(started)}"

    # Kill while waiting for the event, raise the event over HTTP while the worker is DOWN.
    _kill(worker)
    print("worker KILLED while waiting for event")
    r = requests.post(
        f"{_http_base()}/v1.0/workflows/dapr/{INSTANCE_ID}/raiseEvent/{EVENT_NAME}",
        json={"approved": True},
        headers=_http_headers(),
        timeout=10,
    )
    print("raiseEvent while down ->", r.status_code, r.text)
    raised = r.status_code in (200, 202, 204)
    checks["raiseEvent HTTP while worker down accepted"] = "PASS" if raised else f"FAIL {r.status_code}"
    try:
        client.raise_workflow_event(INSTANCE_ID, EVENT_NAME, data={"approved": True})
        print("client.raise_workflow_event while down -> accepted")
        raised = True
    except Exception as e:
        code = getattr(e, "code", lambda: None)()
        print(f"client.raise_workflow_event while down -> {type(e).__name__} code={code}")
    print("status while down (HTTP):", _http_status())
    time.sleep(1)

    worker, t_restart2 = _start_worker()
    if not raised:
        # Mitigation: retry the raise until a worker has reconnected to the sidecar.
        while True:
            r = requests.post(
                f"{_http_base()}/v1.0/workflows/dapr/{INSTANCE_ID}/raiseEvent/{EVENT_NAME}",
                json={"approved": True},
                headers=_http_headers(),
                timeout=10,
            )
            if r.status_code in (200, 202, 204):
                break
            if time.time() - t_restart2 > 60:
                raise TimeoutError(f"raiseEvent never accepted: {r.status_code} {r.text}")
            time.sleep(0.25)
        timings["restart->raiseEvent accepted (retry loop) (s)"] = time.time() - t_restart2
        print("raiseEvent retried after restart ->", r.status_code)
    st = client.wait_for_workflow_completion(INSTANCE_ID, timeout_in_seconds=60)
    timings["restart->COMPLETED after event (s)"] = time.time() - t_restart2
    print("final status:", st.runtime_status.name, st.serialized_output)
    finals = _lines_matching(STEP_LOG, "final ")
    checks["event consumed after restart, COMPLETED"] = (
        "PASS" if st.runtime_status.name == "COMPLETED" and len(finals) == 1 else "FAIL"
    )
    print("final HTTP status:", _http_status())

    # Duplicate schedule after COMPLETED: allowed (ID reuse for terminal instances)?
    try:
        client.schedule_new_workflow("spike_workflow", input={}, instance_id=INSTANCE_ID)
        print("re-schedule after COMPLETED: accepted (terminal IDs are reusable)")
        client.terminate_workflow(INSTANCE_ID)
    except Exception as e:
        print(f"re-schedule after COMPLETED -> {type(e).__name__}: {e}")

    _kill(worker)
    print("\n--- dapr_log.txt ---")
    print("\n".join(_read(STEP_LOG)))
    print("\n--- checks ---")
    for k, v in checks.items():
        print(f"{v.split()[0]:5} {k}: {v}")
    print("--- timings ---")
    for k, v in timings.items():
        print(f"{k}: {v:.2f}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "driver"
    {"worker": run_worker, "driver": run_driver}[cmd]()
