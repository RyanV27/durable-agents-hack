"""Triage agent (PLAN §3): ranks the stranded orders. The *set* comes from the incident."""
from __future__ import annotations

import json

from crewai import Agent, Crew, Task
from pydantic import BaseModel

from agents.common import EventTool, StepCtx, make_llm, usage
from graph.service import GraphService
from tools import graph_tools as gt


class Ranked(BaseModel):
    order_id: str
    reason: str


class TriageOut(BaseModel):
    ranking: list[Ranked]


def _fallback_key(o: dict):
    return (-(o.get("priority") or 0), o.get("window_end_min") or 1e9, o["id"])


def run_triage(gs: GraphService, ctx: StepCtx, incident: dict, undelivered_ids: list[str],
               headers: dict | None = None) -> dict:
    """Returns {ranking: [{order_id, reason}], tokens_in, tokens_out}."""
    stranded = gt.stranded_orders(gs, incident["id"], undelivered_ids)
    ids = [o["id"] for o in stranded]
    tools = [
        EventTool(name="stranded_orders", ctx=ctx,
                  description="List the stranded orders of this incident. Argument: the incident id.",
                  fn=lambda _a: stranded),
        EventTool(name="live_status", ctx=ctx,
                  description="Live position and sim clock of a vehicle. Argument: a vehicle id.",
                  fn=lambda a: gt.live_status(a or incident["vehicle_id"])),
    ]
    agent = Agent(
        role="Fleet triage dispatcher",
        goal="Rank stranded delivery orders by urgency",
        backstory="You rank orders by priority (higher is more urgent) and by how soon their "
                  "delivery window ends (window_end_min, minutes since midnight).",
        tools=tools, llm=make_llm(headers), allow_delegation=False, verbose=False, max_iter=4)
    task = Task(
        description=(f"Vehicle {incident['vehicle_id']} broke down at {incident['location_id']} "
                     f"(incident {incident['id']}). Use stranded_orders to see its orders, then rank "
                     f"ALL of them, most urgent first, with a one-line reason each. "
                     f"The orders are exactly: {json.dumps(ids)}."),
        expected_output="Every stranded order, ranked, with a one-line reason each.",
        agent=agent, output_pydantic=TriageOut)
    out = Crew(agents=[agent], tasks=[task], verbose=False).kickoff()
    tin, tout = usage(out)

    # Enforce the set: drop unknown IDs and duplicates, append anything missing.
    ranked: list[dict] = []
    seen: set[str] = set()
    parsed = out.pydantic.ranking if isinstance(out.pydantic, TriageOut) else []
    for r in parsed:
        if r.order_id in ids and r.order_id not in seen:
            ranked.append({"order_id": r.order_id, "reason": r.reason[:200]})
            seen.add(r.order_id)
    for o in sorted(stranded, key=_fallback_key):
        if o["id"] not in seen:
            ranked.append({"order_id": o["id"], "reason": "ranked by priority and window"})
    return {"ranking": ranked, "tokens_in": tin, "tokens_out": tout}
