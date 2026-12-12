"""Chaos controller: hard-kill the worker, restart it, and the armed kill (PLAN.md §8, §15.3)."""
import asyncio
import re
import subprocess
import sys
import time

import httpx
import psutil

from . import config

REPLAN_STEP = re.compile(r"^replan:[^#]+$")  # attempt-1 re-plans of revision 0 only


def worker_pid() -> int | None:
    try:
        pid = int(config.PID_PATH.read_text().strip())
    except (OSError, ValueError):
        return None
    try:
        p = psutil.Process(pid)
        return pid if p.is_running() and p.status() != psutil.STATUS_ZOMBIE else None
    except psutil.Error:
        return None


def kill_worker() -> dict:
    pid = worker_pid()
    if pid is None:
        return {"killed": False, "reason": "no live worker in run/worker.pid"}
    p = psutil.Process(pid)
    children = p.children(recursive=True)
    p.kill()  # TerminateProcess on Windows, SIGKILL elsewhere
    for c in children:
        try:
            c.kill()
        except psutil.Error:
            pass
    print(f"[chaos] killed worker pid={pid}", flush=True)
    return {"killed": True, "pid": pid}


async def worker_healthy(client: httpx.AsyncClient) -> bool:
    try:
        return (await client.get(f"{config.WORKER_URL}/health", timeout=1.0)).status_code == 200
    except httpx.HTTPError:
        return False


async def restart_worker(timeout_s: float = 30) -> dict:
    started = time.monotonic()
    async with httpx.AsyncClient() as client:
        if worker_pid() is not None and await worker_healthy(client):
            return {"restarted": False, "reason": "worker already running", "pid": worker_pid()}
        script = config.ROOT / "scripts" / "start_worker.py"
        if not script.exists():
            return {"restarted": False, "error": "scripts/start_worker.py not found (Agent A)"}
        proc = await asyncio.to_thread(
            subprocess.run, [sys.executable, str(script)], cwd=config.ROOT,
            capture_output=True, text=True, timeout=timeout_s)
        if proc.returncode != 0:
            return {"restarted": False, "error": f"start_worker.py exited {proc.returncode}",
                    "output": (proc.stdout + proc.stderr)[-2000:]}
        while time.monotonic() - started < timeout_s:
            if await worker_healthy(client):
                el = round(time.monotonic() - started, 2)
                print(f"[chaos] worker healthy after {el}s", flush=True)
                return {"restarted": True, "seconds": el, "pid": worker_pid()}
            await asyncio.sleep(0.2)
    return {"restarted": False, "error": f"/health not OK within {timeout_s}s"}


class ArmedKill:
    """Tracks the run from the stream and fires a kill at the armed point."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.armed: dict | None = None
        self.n: int | None = None
        self.replans_done: set[str] = set()
        self.replans_running: set[str] = set()
        self.approvals: set[str] = set()
        self.last_fired: dict | None = None

    def arm(self, at: str, fraction: float | None, delay_ms: float | None) -> dict:
        if at not in ("replan", "approval"):
            raise ValueError("at must be 'replan' or 'approval'")
        self.armed = {"at": at,
                      "fraction": config.KILL_FRACTION if fraction is None else fraction,
                      "delay_ms": config.KILL_DELAY_MS if delay_ms is None else delay_ms}
        self._check()
        return self.status()

    def disarm(self) -> None:
        self.armed = None

    def k(self) -> int | None:
        if not self.n or not self.armed:
            return None
        if self.n < 2:
            return 1
        return max(1, min(self.n - 1, round(self.n * self.armed["fraction"])))

    def status(self) -> dict:
        return {"armed": self.armed, "n": self.n, "k": self.k(),
                "replans_done": len(self.replans_done), "replans_running": len(self.replans_running),
                "approvals_requested": len(self.approvals), "last_fired": self.last_fired}

    def observe(self, ev: dict) -> None:
        t, d, step = ev.get("type"), ev.get("data") or {}, ev.get("step") or ""
        if t == "incident" and self.n is None:
            self.n = len(d.get("undelivered_order_ids") or []) or None
        elif t == "workflow_started" and d.get("total"):
            self.n = int(d["total"])
        elif t == "step_started" and REPLAN_STEP.match(step):
            self.replans_running.add(step)
        elif t == "step_completed" and REPLAN_STEP.match(step) and (ev.get("attempt") or 1) == 1:
            self.replans_done.add(step)
            self.replans_running.discard(step)
        elif t == "approval_requested" and int(d.get("revision") or 0) == 0:
            self.approvals.add(str(d.get("order_id")))
        else:
            return
        self._check()

    def _check(self) -> None:
        a, k = self.armed, self.k()
        if not a or k is None:
            return
        if a["at"] == "replan":
            hit = len(self.replans_done) >= k
        else:
            hit = len(self.approvals) >= (self.n or 0)
        if not hit:
            return
        self.armed = None
        obs = (f"N={self.n} k={k} done={len(self.replans_done)} "
               f"running={len(self.replans_running)} approvals={len(self.approvals)}")
        print(f"[chaos] armed kill at={a['at']} triggered: {obs}; killing in {a['delay_ms']}ms", flush=True)
        asyncio.get_running_loop().create_task(self._fire(a, obs))

    async def _fire(self, a: dict, obs: str) -> None:
        await asyncio.sleep(a["delay_ms"] / 1000)
        result = kill_worker()
        self.last_fired = {"at": a["at"], "observed": obs, **result}
