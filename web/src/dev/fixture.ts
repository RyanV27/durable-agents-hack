// A synthetic run for `?mock=1`: the fixed T6 incident, triage, a 7-way re-plan
// fan-out with a crash after 4 of 7 (demo A), per-order approvals, a second crash
// while approvals are queued (demo B), one revision after a stale proposal, one
// rejection, dispatches, Transfers and deliveries. Times are seconds from start;
// `ts` is stamped by the player at emission. Heartbeats come from the player,
// except during OUTAGES.

import type { FleetEvent } from '../types'

export interface Scripted { t: number; ev: FleetEvent }

const RUN = 'r-inc-T6-1'
const TRACE = 'f-mock-0001'
export const STRANDED = ['O24', 'O25', 'O26', 'O27', 'O28', 'O29', 'O30']

/** Worker outages [from, to) in seconds: no heartbeats, no worker events. */
export const OUTAGES: [number, number][] = [
  [11.6, 18],
  [27, 33.5],
]
export const END_S = 48
export const INCIDENT_AT_S = 3
export const INCIDENT_LOCATION = 'L22'

const RESCUE: Record<string, string> = {
  O24: 'T1', O25: 'T4', O26: 'T2', O27: 'T4', O28: 'T1', O29: 'T3', O30: 'T1',
}

const out: Scripted[] = []
let seq = 0
function at(t: number, type: string, extra: Partial<FleetEvent> = {}) {
  out.push({
    t,
    ev: {
      run_id: type === 'vehicle_status' || type === 'order_transferred' || type === 'order_delivered' ? null : RUN,
      seq: ++seq, ts: null, type, agent: null, step: null, attempt: 1,
      tokens_in: null, tokens_out: null, tool: null, trace_id: null, data: {},
      ...extra,
    },
  })
}

function step(t0: number, t1: number, name: string, agent: string, attempt: number,
              tools: string[], tokIn: number, tokOut: number) {
  const base = { step: name, agent, attempt, trace_id: TRACE }
  at(t0, 'step_started', base)
  tools.forEach((tool, i) => {
    const t = t0 + ((t1 - t0) * (i + 1)) / (tools.length + 2)
    at(t, 'tool_call', { ...base, tool, data: { tool } })
  })
  at(t1 - 0.15, 'llm_call', { ...base, tokens_in: tokIn, tokens_out: tokOut, data: { model: 'gpt-4o-mini' } })
  at(t1, 'step_completed', { ...base, tokens_in: tokIn, tokens_out: tokOut })
}

// --- incident
at(INCIDENT_AT_S, 'vehicle_status', { data: { vehicle_id: 'T6', status: 'broken' } })
at(INCIDENT_AT_S, 'incident', {
  agent: 'simulator',
  data: { incident_id: 'inc-T6-1', vehicle_id: 'T6', location_id: INCIDENT_LOCATION, undelivered_order_ids: STRANDED },
})
at(4, 'workflow_started', { agent: 'orchestrator', trace_id: TRACE, data: { total: STRANDED.length, flow_id: TRACE } })
step(4.2, 6, 'triage', 'triage', 1, ['get_incident', 'list_stranded_orders'], 1200, 340)

// --- fan-out: 4 of 7 finish before the crash at 11.6 s
const firstDone = [8, 9, 10, 11]
STRANDED.forEach((o, i) => {
  const base = { step: `replan:${o}`, agent: 'replanner', attempt: 1, trace_id: TRACE }
  at(6.2 + i * 0.05, 'step_started', base)
  at(6.8 + i * 0.1, 'tool_call', { ...base, tool: 'candidate_vehicles', data: { tool: 'candidate_vehicles' } })
  at(7.2 + i * 0.1, 'tool_call', { ...base, tool: 'route_eta', data: { tool: 'route_eta' } })
  if (i < 4) {
    at(firstDone[i] - 0.15, 'llm_call', { ...base, tokens_in: 640, tokens_out: 260 })
    at(firstDone[i], 'step_completed', { ...base, tokens_in: 640, tokens_out: 260 })
  } else if (i === 4) {
    // got as far as one LLM call before the kill: those tokens are spent, then re-spent
    at(11.2, 'llm_call', { ...base, tokens_in: 610, tokens_out: 0 })
  }
})

// --- restart: the 3 interrupted re-plans run again as attempt 2
STRANDED.slice(4).forEach((o, j) => {
  step(18.3 + j * 0.05, 20 + j, `replan:${o}`, 'replanner', 2, ['candidate_vehicles', 'route_eta'], 640, 260)
})

// --- approvals for all 7
STRANDED.forEach((o, i) => {
  const v = RESCUE[o]
  at(22.5 + i * 0.05, 'approval_requested', {
    agent: 'orchestrator',
    data: {
      order_id: o, revision: 0,
      proposal: { vehicle_id: v, reason: `${v} passes nearby with spare capacity`, eta_min: 20 + i * 6, late: i === 5 },
    },
  })
})

function dispatch(t: number, o: string, rev = 0) {
  const v = RESCUE[o]
  const name = rev ? `dispatch:${o}#${rev}` : `dispatch:${o}`
  const base = { step: name, agent: 'dispatcher', attempt: 1 }
  at(t, 'step_started', base)
  at(t + 0.2, 'dispatch_committed', {
    ...base,
    data: {
      order_id: o, vehicle_id: v,
      route: [INCIDENT_LOCATION],
      stops: [{ location: INCIDENT_LOCATION, action: 'transfer', order_ids: [o] }],
    },
  })
  at(t + 0.3, 'step_completed', base)
}

// O24 approved straight away and dispatched
at(24, 'approval_sent', { agent: 'ops', run_id: RUN, data: { order_id: 'O24', revision: 0, approved: true } })
at(24.3, 'approved', { agent: 'orchestrator', data: { order_id: 'O24', revision: 0 } })
dispatch(24.4, 'O24')

// O26 rejected → held
at(25.5, 'approval_sent', { agent: 'ops', data: { order_id: 'O26', revision: 0, approved: false } })
at(25.8, 'rejected', { agent: 'orchestrator', data: { order_id: 'O26', revision: 0 } })
at(25.9, 'order_held', { agent: 'orchestrator', data: { order_id: 'O26', reason: 'rejected' } })

// --- crash B at 27 s: Approve all while the worker is down → queued
for (const o of ['O25', 'O27', 'O28', 'O29', 'O30']) {
  at(29, 'approval_sent', { agent: 'ops', data: { order_id: o, revision: 0, approved: true } })
}
at(30, 'order_transferred', { data: { order_id: 'O24', from: 'T6', to: 'T1' } })

// --- back at 33.5 s: the queued approvals are consumed
;['O25', 'O27', 'O28', 'O29', 'O30'].forEach((o, i) => {
  at(33.8 + i * 0.1, 'approved', { agent: 'orchestrator', data: { order_id: o, revision: 0 } })
})
dispatch(34.2, 'O25')
dispatch(34.4, 'O27')
dispatch(34.6, 'O29')
dispatch(34.8, 'O30')
// O28's proposal is stale (T1 now full) → revision 1
at(35, 'step_started', { step: 'dispatch:O28', agent: 'dispatcher' })
at(35.2, 'proposal_stale', { agent: 'dispatcher', data: { order_id: 'O28', revision: 0, reason: 'capacity' } })
at(35.25, 'step_completed', { step: 'dispatch:O28', agent: 'dispatcher' })
step(35.4, 38, 'replan:O28#1', 'replanner', 1, ['candidate_vehicles', 'route_eta'], 700, 280)
RESCUE.O28 = 'T4'
at(38.2, 'approval_requested', {
  agent: 'orchestrator',
  data: { order_id: 'O28', revision: 1, proposal: { vehicle_id: 'T4', reason: 'T1 is full; T4 has 300 kg spare', eta_min: 41, late: false } },
})
at(36, 'order_transferred', { data: { order_id: 'O25', from: 'T6', to: 'T4' } })
at(37, 'order_delivered', { data: { order_id: 'O24', vehicle_id: 'T1' } })
at(41, 'approval_sent', { agent: 'ops', data: { order_id: 'O28', revision: 1, approved: true } })
at(41.3, 'approved', { agent: 'orchestrator', data: { order_id: 'O28', revision: 1 } })
dispatch(41.4, 'O28', 1)
at(42, 'order_transferred', { data: { order_id: 'O30', from: 'T6', to: 'T1' } })
at(44, 'order_delivered', { data: { order_id: 'O25', vehicle_id: 'T4' } })

export const SCRIPT: Scripted[] = out.sort((a, b) => a.t - b.t)
export { RESCUE }
