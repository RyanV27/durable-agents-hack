"""Approvals raised directly against the workflow runtime (PLAN.md §4.3, ADR 0003)."""
import httpx

from . import bus, config


def raise_url(run_id: str, event: str) -> tuple[str, dict]:
    if config.DAPR_MODE == "oss":
        return f"http://localhost:3500/v1.0/workflows/dapr/{run_id}/raiseEvent/{event}", {}
    base = config.DAPR_HTTP_ENDPOINT.rstrip("/")
    return (f"{base}/v1.0-beta1/workflows/dapr/{run_id}/raiseEvent/{event}",
            {"dapr-api-token": config.DAPR_API_TOKEN})


class Approvals:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        # order_id -> {"run_id", "revision", "sent": approved|None}
        self.waiting: dict[str, dict] = {}

    def observe(self, ev: dict) -> None:
        t, d = ev.get("type"), ev.get("data") or {}
        oid = d.get("order_id")
        if t == "approval_requested":
            self.waiting[oid] = {"run_id": ev.get("run_id"), "revision": int(d.get("revision") or 0),
                                 "sent": None}
        elif t == "approval_sent" and oid in self.waiting:
            if self.waiting[oid]["revision"] == int(d.get("revision") or 0):
                self.waiting[oid]["sent"] = d.get("approved")
        elif t in ("approved", "rejected", "order_held", "dispatch_committed", "proposal_stale"):
            w = self.waiting.get(oid)
            if w and (t in ("order_held", "dispatch_committed") or
                      int(d.get("revision") or 0) == w["revision"]):
                self.waiting.pop(oid, None)

    async def approve(self, r, order_id: str, approved: bool) -> dict:
        if order_id == "all":
            targets = [o for o, w in self.waiting.items() if w["sent"] is None]
        elif order_id in self.waiting:
            targets = [order_id]
        else:
            return {"sent": [], "errors": {order_id: "not waiting for approval"}}
        sent, errors = [], {}
        async with httpx.AsyncClient(timeout=10) as client:
            for oid in sorted(targets):
                w = self.waiting[oid]
                event = f"approve-{oid}-{w['revision']}"
                url, headers = raise_url(w["run_id"], event)
                try:
                    resp = await client.post(url, json={"approved": approved}, headers=headers)
                    if resp.status_code >= 300:
                        errors[oid] = f"{resp.status_code} {resp.text[:200]}"
                        continue
                except httpx.HTTPError as e:
                    errors[oid] = repr(e)
                    continue
                w["sent"] = approved
                await bus.publish(r, "approval_sent",
                                  {"order_id": oid, "revision": w["revision"], "approved": approved},
                                  run_id=w["run_id"])
                sent.append(event)
        return {"sent": sent, "errors": errors}
