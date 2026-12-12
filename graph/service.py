"""GraphService: the only way the worker touches the Relate file (PLAN §5, ADR 0002).

One dedicated thread opens the connection and serves Cypher from a queue.
Callers on any thread submit work and block on a future. Relate connections
are thread-affine, and the .rl file allows one process at a time.
"""
from __future__ import annotations

import os
import queue
import threading
from concurrent.futures import Future
from typing import Any, Callable

import relate


def _plain(v: Any) -> Any:
    if isinstance(v, relate.Node):
        return dict(v.properties)
    if isinstance(v, relate.Relationship):
        return dict(v.properties)
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


class GraphService:
    def __init__(self, path: str | None = None):
        self.path = path or os.getenv("RELATE_DB_PATH", "./data/fleet.rl")
        self._q: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._open_error: BaseException | None = None
        self._thread = threading.Thread(target=self._loop, name="graph-owner", daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._open_error:
            raise self._open_error

    # --- owner thread -----------------------------------------------------
    def _loop(self) -> None:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            db = relate.connect(self.path)
        except BaseException as e:  # noqa: BLE001
            self._open_error = e
            self._ready.set()
            return
        self._ready.set()
        while True:
            item = self._q.get()
            if item is None:
                break
            fn, fut = item
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(db))
            except BaseException as e:  # noqa: BLE001
                try:
                    if not db.autocommit:
                        db.rollback()
                        db.autocommit = True
                except Exception:  # noqa: BLE001
                    pass
                fut.set_exception(e)
        db.close()

    # --- public API (any thread) -----------------------------------------
    def submit(self, fn: Callable[[Any], Any]) -> Any:
        """Run fn(db) on the owner thread and return its result."""
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut.result()

    def run(self, cypher: str, params: dict | None = None) -> list[dict]:
        def _do(db):
            cur = db.execute(cypher, params or {})
            return [{k: _plain(row[k]) for k in row.keys()} for row in cur]
        return self.submit(_do)

    def tx(self, statements: list[tuple[str, dict]]) -> list[list[dict]]:
        """Run several statements in one transaction; all or nothing."""
        def _do(db):
            db.autocommit = False
            try:
                out = []
                for cy, p in statements:
                    cur = db.execute(cy, p or {})
                    out.append([{k: _plain(row[k]) for k in row.keys()} for row in cur])
                db.commit()
                return out
            finally:
                db.autocommit = True
        return self.submit(_do)

    def close(self) -> None:
        self._q.put(None)
        self._thread.join(timeout=5)


_instance: GraphService | None = None
_lock = threading.Lock()


def get_graph() -> GraphService:
    global _instance
    with _lock:
        if _instance is None:
            _instance = GraphService()
        return _instance
