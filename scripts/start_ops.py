"""Start the ops server (Agent B) in the foreground: uv run python scripts/start_ops.py"""
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui_server import config  # noqa: E402

if __name__ == "__main__":
    uvicorn.run("ui_server.app:app", host="127.0.0.1", port=config.OPS_PORT, app_dir=str(ROOT))
