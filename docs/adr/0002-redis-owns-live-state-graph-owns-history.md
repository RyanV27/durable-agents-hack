# Redis owns live state; the graph owns plans and history

Every fact has exactly one owner, so a crash can never leave two stores disagreeing:
- **Redis `fleet-live`** owns live state: vehicle positions and which orders are delivered. The simulator in the ops server writes it.
- **The Relate graph** owns plans and history: assignments, proposals that were committed (decisions), runs, steps and notifications.

Only the worker opens the Relate file. Relate allows one writer per file across all processes, and a connection is bound to the thread that opened it. Inside the worker, every query goes through a single graph-owner thread with a queue. Scripts reach graph data through the worker API instead of opening the file.

## Consequences

- Worker tools read vehicle positions from Redis. The graph has no `Vehicle-[:AT]->Location` edge.
- The incident carries the simulator's list of undelivered orders, so the set of stranded orders is fixed when the incident fires, not looked up later.
- Delivered orders are the one fact copied into the graph. The worker consumes `order_delivered` from the stream through a consumer group, so it catches up after a restart. It removes the `ASSIGNED_TO` edge and sets `status='delivered'`, and keeps the Order node for history.
- `reset.py` refuses to run while the worker is alive. `recovery_report.py` calls `GET /runs/{id}/report` on the worker.
