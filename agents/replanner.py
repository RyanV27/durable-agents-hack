"""Re-planner agent (PLAN §3): one run per stranded order; picks one of up to 3 feasible candidates."""
from __future__ import annotations

from crewai import Agent, Crew, Task
from pydantic import BaseModel

from agents.common import EventTool, StepCtx, make_llm, usage
from graph.service import GraphService
from tools import graph_tools as gt


class ProposalOut(BaseModel):
    vehicle_id: str
    reason: str


def run_replanner(gs: GraphService, ctx: StepCtx, order_id: str, incident: dict,
                  headers: dict | None = None) -> dict:
    """Returns a Proposal: {order_id, vehicle_id|None, reason, eta_min, late, tokens_in, tokens_out}.

    No feasible candidate -> skip the LLM and return a `no_candidate` proposal.
    """
    cands = gt.candidate_vehicles(gs, order_id, incident)
    ctx.emit("tool_call", tool="candidate_vehicles", data={"order_id": order_id, "count": len(cands)})
    if not cands:
        return {"order_id": order_id, "vehicle_id": None, "reason": "no_candidate",
                "eta_min": None, "late": None, "tokens_in": 0, "tokens_out": 0}

    tool = EventTool(name="candidate_vehicles", ctx=ctx,
                     description="Feasible rescue vehicles for an order, with detour_km, eta_min, "
                                 "late and capacity_left_kg. Argument: the order id.",
                     fn=lambda _a: cands)
    agent = Agent(
        role="Fleet re-planner",
        goal="Choose the best rescue vehicle for one stranded order",
        backstory="Every candidate already satisfies capacity, shift and certification. "
                  "Weigh a late delivery against detour and the order's priority.",
        tools=[tool], llm=make_llm(headers), allow_delegation=False, verbose=False, max_iter=3)
    task = Task(
        description=(f"Order {order_id} was stranded when {incident['vehicle_id']} broke down. "
                     "Call candidate_vehicles, pick exactly one vehicle_id from its list, and give a "
                     "short reason (one sentence)."),
        expected_output="One vehicle_id from the candidate list and a one-sentence reason.",
        agent=agent, output_pydantic=ProposalOut)
    out = Crew(agents=[agent], tasks=[task], verbose=False).kickoff()
    tin, tout = usage(out)

    by_id = {c["vehicle_id"]: c for c in cands}
    pick = out.pydantic if isinstance(out.pydantic, ProposalOut) else None
    if pick is None or pick.vehicle_id not in by_id:
        chosen, reason = cands[0], "best candidate by lateness and detour"
    else:
        chosen, reason = by_id[pick.vehicle_id], pick.reason[:200]
    return {"order_id": order_id, "vehicle_id": chosen["vehicle_id"], "reason": reason,
            "eta_min": chosen["eta_min"], "late": chosen["late"],
            "tokens_in": tin, "tokens_out": tout}
