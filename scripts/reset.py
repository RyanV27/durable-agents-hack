"""Re-seed the graph and clear the event stream and live state (PLAN §5).

Refuses while run/worker.pid points at a live process (it holds the Relate file).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import psutil
import redis
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    load_dotenv(ROOT / ".env")
    pid_file = ROOT / "run" / "worker.pid"
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            if psutil.pid_exists(pid):
                sys.exit(f"worker is running (pid {pid}); kill it first")
        except ValueError:
            pass
    from graph.seed import main as seed_main
    seed_main()
    r = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379"))
    r.delete("fleet-events", "fleet-events:seq", "fleet-live")
    print("cleared fleet-events, fleet-live")


if __name__ == "__main__":
    main()
