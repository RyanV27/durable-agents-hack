"""Print the recovery report for a run (PLAN §14.2): uv run python scripts/recovery_report.py r-inc-T6-1"""
from __future__ import annotations

import json
import os
import sys
import urllib.request


def main() -> None:
    run_id = sys.argv[1] if len(sys.argv) > 1 else "r-inc-T6-1"
    base = f"http://127.0.0.1:{os.getenv('WORKER_PORT', '8000')}"
    with urllib.request.urlopen(f"{base}/runs/{run_id}/report", timeout=10) as r:
        rep = json.loads(r.read())
    print(f"Run {rep['run_id']}  workflow={rep['workflow']}  status={rep['status']}")
    print(f"{'step':<18}{'attempts':<10}{'status':<11}{'before_crash':<14}tokens")
    for s in rep["steps"]:
        att = int(s.get("attempt") or 1)
        kept, respent = int(s.get("tok_kept") or 0), int(s.get("tok_respent") or 0)
        crash = "-" if s["name"].startswith("dispatch") else ("no (retried)" if att > 1 else "yes (kept)")
        print(f"{s['name']:<18}{att:<10}{s['status'] or '-':<11}{crash:<14}{kept + respent:,}")
    print(f"Kept tokens: {rep['kept_tokens']:,}   Re-spent tokens: {rep['respent_tokens']:,}   "
          f"Revisions: {rep['revisions']}   Held: {len(rep['held'])}")
    print(f"Duplicate ASSIGNED_TO: {rep['duplicate_assigned_to']}   "
          f"Duplicate notifications: {rep['duplicate_notifications']}")


if __name__ == "__main__":
    main()
