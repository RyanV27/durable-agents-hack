"""Notification outbox (PLAN §6): send only rows still `pending`, then mark them `sent`.

"Sending" appends a line to logs/notifications.log (the demo has no real
driver channel). A crash between send and mark re-sends that one row on the
next attempt, which is the at-least-once edge the README states.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from graph import queries as q
from graph.service import GraphService

LOG = Path(__file__).resolve().parent.parent / "logs" / "notifications.log"


def _send(row: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), **row}) + "\n")


def flush(gs: GraphService, decision_id: str) -> int:
    sent = 0
    for row in q.pending_notifications(gs, decision_id):
        _send(row)
        q.mark_notification_sent(gs, row["id"])
        sent += 1
    return sent
