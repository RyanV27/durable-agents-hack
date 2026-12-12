"""Ops server settings, read once from .env (PLAN.md §11)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _f(name: str, default: float) -> float:
    v = os.getenv(name, "")
    return float(v) if v.strip() else default


def _s(name: str, default: str) -> str:
    v = os.getenv(name, "")
    return v.strip() or default


REDIS_URL = _s("REDIS_URL", "redis://localhost:6379")
STREAM = "fleet-events"
LIVE_KEY = "fleet-live"
SEQ_KEY = "fleet-events:seq"  # INCR counter for ops-side `seq`

WORKER_PORT = int(_f("WORKER_PORT", 8000))
OPS_PORT = int(_f("OPS_PORT", 8100))
WORKER_URL = f"http://localhost:{WORKER_PORT}"

DAPR_MODE = _s("DAPR_MODE", "catalyst")
DAPR_HTTP_ENDPOINT = _s("DAPR_HTTP_ENDPOINT", "")
DAPR_API_TOKEN = os.getenv("DAPR_API_TOKEN", "").strip()

INCIDENT_VEHICLE = _s("INCIDENT_VEHICLE", "T6")
INCIDENT_TYPE = _s("INCIDENT_TYPE", "breakdown")
INCIDENT_AT_S = _f("INCIDENT_AT_S", 8)
SIM_SPEED = _f("SIM_SPEED", 1.0)
VEHICLE_KMH = _f("VEHICLE_KMH", 40)

KILL_FRACTION = _f("KILL_FRACTION", 0.6)
KILL_DELAY_MS = _f("KILL_DELAY_MS", 700)

SNAPSHOT_PATH = ROOT / "data" / "snapshot.json"
DEV_SNAPSHOT_PATH = ROOT / "simulator" / "dev_snapshot.json"
PID_PATH = ROOT / "run" / "worker.pid"
WEB_DIST = ROOT / "web" / "dist"
