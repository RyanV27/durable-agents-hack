"""The one way to start the worker (PLAN §0, §11). Starts it detached and returns.

DAPR_MODE=catalyst needs DAPR_GRPC_ENDPOINT, DAPR_HTTP_ENDPOINT and DAPR_API_TOKEN;
otherwise OSS: make sure a standalone sidecar (no app command) is running first.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import psutil
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "run"
LOGS = ROOT / "logs"
CATALYST_KEYS = ("DAPR_GRPC_ENDPOINT", "DAPR_HTTP_ENDPOINT", "DAPR_API_TOKEN")


def _detached() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _ensure_sidecar(env: dict) -> None:
    if _port_open(3500):
        return
    dapr = shutil.which("dapr", path=env.get("PATH"))
    if not dapr:
        sys.exit("dapr CLI not found; run `. .\\env.ps1` / `source env.sh` first")
    LOGS.mkdir(exist_ok=True)
    port = env.get("WORKER_PORT", "8000")
    subprocess.Popen([dapr, "run", "--app-id", "fleet", "--app-port", port,
                      "--dapr-http-port", "3500", "--dapr-grpc-port", "50001"],
                     cwd=ROOT, env=env, stdout=open(LOGS / "sidecar.log", "ab"),
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **_detached())
    for _ in range(60):
        if _port_open(3500):
            return
        time.sleep(0.5)
    sys.exit("dapr sidecar did not open port 3500; see logs/sidecar.log")


def main() -> None:
    env = {**os.environ, **{k: v for k, v in dotenv_values(ROOT / ".env").items() if v}}
    pid_file = RUN / "worker.pid"
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            if psutil.pid_exists(pid) and "python" in psutil.Process(pid).name().lower():
                print(f"worker already running pid={pid}")
                return
        except (ValueError, psutil.Error):
            pass

    mode = env.get("DAPR_MODE", "oss").lower()
    if mode == "catalyst" and not all(env.get(k) for k in CATALYST_KEYS):
        print("DAPR_MODE=catalyst but Catalyst endpoints/token are empty; using oss")
        mode = "oss"
    if mode == "oss":
        for k in CATALYST_KEYS:
            env.pop(k, None)
        _ensure_sidecar(env)
    env["DAPR_MODE"] = mode
    env["PYTHONPATH"] = str(ROOT)

    LOGS.mkdir(exist_ok=True)
    RUN.mkdir(exist_ok=True)
    port = env.get("WORKER_PORT", "8000")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.app:app", "--host", "127.0.0.1",
                          "--port", port], cwd=ROOT, env=env,
                         stdout=open(LOGS / "worker.log", "ab"), stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, **_detached())
    print(f"worker started pid={p.pid} mode={mode} port={port} (log: logs/worker.log)")


if __name__ == "__main__":
    main()
