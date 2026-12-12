"""Ops server (port 8100): SSE over `fleet-events`, chaos, approvals, simulator host.

It is never killed. The browser replays the stream from 0 on every connect.
"""
import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from . import bus, chaos, config
from .approvals import Approvals


class Ops:
    def __init__(self) -> None:
        self.r = bus.redis_client()
        self.approvals = Approvals()
        self.armed = chaos.ArmedKill()
        self.sim = None
        self.sim_task: asyncio.Task | None = None
        self.tail_task: asyncio.Task | None = None
        self.generation = 0  # bumped on reset; SSE clients restart from 0
        self.snapshot: dict | None = None
        self.snapshot_source: str | None = None

    def load_snapshot(self) -> None:
        for path in (config.SNAPSHOT_PATH, config.DEV_SNAPSHOT_PATH):
            if path.exists():
                self.snapshot = json.loads(path.read_text(encoding="utf-8"))
                self.snapshot_source = str(path.relative_to(config.ROOT))
                return
        self.snapshot, self.snapshot_source = None, None

    def start_sim(self) -> None:
        if self.snapshot is None:
            print("[ops] no snapshot; simulator not started", flush=True)
            return
        try:
            from simulator.sim import Simulator
        except ImportError as e:
            print(f"[ops] simulator unavailable: {e}", flush=True)
            return
        self.sim = Simulator(self.snapshot, self.r)
        self.sim_task = asyncio.create_task(self.sim.run())
        print(f"[ops] simulator started from {self.snapshot_source}", flush=True)

    async def stop_sim(self) -> None:
        if self.sim_task:
            self.sim_task.cancel()
            try:
                await self.sim_task
            except (asyncio.CancelledError, Exception):
                pass
        self.sim, self.sim_task = None, None

    async def tail(self) -> None:
        """Feed every stream event to approvals, the armed kill and the simulator."""
        last = "0"
        while True:
            try:
                resp = await self.r.xread({config.STREAM: last}, block=1000, count=500)
            except Exception as e:  # Redis blip: keep going
                print(f"[ops] tail error: {e!r}", flush=True)
                await asyncio.sleep(1)
                continue
            for _, entries in resp or []:
                for eid, fields in entries:
                    last = eid
                    ev = bus.parse_entry(fields)
                    if not ev:
                        continue
                    self.approvals.observe(ev)
                    self.armed.observe(ev)
                    if self.sim is not None:
                        try:
                            await self.sim.on_event(ev)
                        except Exception as e:
                            print(f"[ops] sim.on_event error: {e!r}", flush=True)

    def start_tail(self) -> None:
        self.tail_task = asyncio.create_task(self.tail())

    async def stop_tail(self) -> None:
        if self.tail_task:
            self.tail_task.cancel()
            try:
                await self.tail_task
            except (asyncio.CancelledError, Exception):
                pass


ops = Ops()


@asynccontextmanager
async def lifespan(app: FastAPI):
    ops.load_snapshot()
    ops.start_tail()
    ops.start_sim()
    yield
    await ops.stop_sim()
    await ops.stop_tail()
    await ops.r.aclose()


app = FastAPI(title="Fleet ops server", lifespan=lifespan)


def _decode(x):
    return x.decode() if isinstance(x, bytes) else x


@app.get("/events")
async def events(request: Request):
    async def gen():
        gen_at_start = ops.generation
        last = "0"
        # Backlog: replay everything, but only the latest vehicle_position per vehicle.
        while True:
            resp = await ops.r.xread({config.STREAM: last}, count=1000)
            entries = resp[0][1] if resp else []
            if not entries:
                break
            positions: dict[str, tuple[str, dict]] = {}
            for eid, fields in entries:
                last = _decode(eid)
                ev = bus.parse_entry(fields)
                if not ev:
                    continue
                if ev.get("type") == "vehicle_position":
                    positions[(ev.get("data") or {}).get("vehicle_id")] = (last, ev)
                    continue
                yield {"id": last, "data": json.dumps(ev)}
            for eid, ev in positions.values():
                yield {"id": eid, "data": json.dumps(ev)}
            if len(entries) < 1000:
                break
        # Live tail.
        while True:
            if await request.is_disconnected():
                return
            if ops.generation != gen_at_start:
                yield {"data": json.dumps({"type": "stream_reset"})}
                gen_at_start, last = ops.generation, "0"
            resp = await ops.r.xread({config.STREAM: last}, block=1000, count=500)
            for _, entries in resp or []:
                for eid, fields in entries:
                    last = _decode(eid)
                    ev = bus.parse_entry(fields)
                    if ev:
                        yield {"id": last, "data": json.dumps(ev)}

    return EventSourceResponse(gen(), ping=10)


@app.get("/graph/snapshot")
async def graph_snapshot():
    if ops.snapshot is None:
        ops.load_snapshot()
    if ops.snapshot is None:
        raise HTTPException(404, "data/snapshot.json not found")
    return JSONResponse(ops.snapshot, headers={"X-Snapshot-Source": ops.snapshot_source or ""})


@app.get("/health")
async def health():
    return {"ok": True, "snapshot": ops.snapshot_source, "sim": ops.sim is not None,
            "worker_pid": chaos.worker_pid()}


@app.get("/state")
async def state():
    return {"snapshot": ops.snapshot_source,
            "sim": ops.sim.state() if ops.sim else None,
            "approvals_waiting": ops.approvals.waiting,
            "chaos": ops.armed.status(),
            "worker_pid": chaos.worker_pid()}


@app.post("/incident")
async def incident():
    if ops.sim is None:
        raise HTTPException(503, "simulator not running")
    return await ops.sim.trigger_incident()


@app.post("/reset")
async def reset():
    if chaos.worker_pid() is not None:
        raise HTTPException(409, "worker is running; kill it first (reset refuses while run/worker.pid is live)")
    await ops.stop_sim()
    await ops.stop_tail()
    script = config.ROOT / "scripts" / "reset.py"
    out = ""
    if script.exists():
        proc = await asyncio.to_thread(subprocess.run, [sys.executable, str(script)],
                                       cwd=config.ROOT, capture_output=True, text=True, timeout=120)
        out = (proc.stdout + proc.stderr)[-2000:]
        if proc.returncode != 0:
            ops.start_tail()
            ops.start_sim()
            raise HTTPException(500, f"scripts/reset.py failed: {out}")
    # reset.py deletes these too; deleting again is harmless and covers its absence.
    await ops.r.delete(config.STREAM, config.LIVE_KEY, config.SEQ_KEY)
    ops.approvals.reset()
    ops.armed.reset()
    ops.generation += 1
    ops.load_snapshot()
    ops.start_tail()
    ops.start_sim()
    return {"reset": True, "snapshot": ops.snapshot_source, "reset_py": bool(script.exists()), "output": out}


@app.get("/chaos")
async def chaos_status():
    return {**ops.armed.status(), "worker_pid": chaos.worker_pid()}


@app.post("/chaos/arm")
async def chaos_arm(body: dict = Body(...)):
    try:
        return ops.armed.arm(body.get("at"), body.get("fraction"), body.get("delay_ms"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/chaos/disarm")
async def chaos_disarm():
    ops.armed.disarm()
    return ops.armed.status()


@app.post("/chaos/kill")
async def chaos_kill():
    return chaos.kill_worker()


@app.post("/chaos/restart")
async def chaos_restart():
    result = await chaos.restart_worker()
    return JSONResponse(result, status_code=200 if result.get("restarted") or "reason" in result else 502)


@app.post("/approve")
async def approve(body: dict = Body(...)):
    oid, approved = body.get("order_id"), body.get("approved", True)
    if not oid:
        raise HTTPException(400, "order_id required")
    result = await ops.approvals.approve(ops.r, str(oid), bool(approved))
    return JSONResponse(result, status_code=200 if not result["errors"] else 502)


if config.WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.WEB_DIST / "assets", check_dir=False), name="assets")


@app.get("/{path:path}")
async def web(path: str):
    target = config.WEB_DIST / path
    if path and target.is_file():
        return FileResponse(target)
    index = config.WEB_DIST / "index.html"
    if index.exists():
        return FileResponse(index)
    return JSONResponse({"error": "web/dist not built; run npm run build in web/"}, status_code=404)
