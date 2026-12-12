// All UI state is a pure fold over the `fleet-events` stream (PLAN.md §12).
// `reduce` builds facts from events; the `derive*` functions turn those facts
// plus the wall clock into what the UI shows (step states, phase, counters).

import type { FleetEvent } from './types'

/** Heartbeat gap (ms) after which the worker counts as offline / crashed. */
export const OFFLINE_AFTER_MS = 3000
/** The worker heartbeats every second, so a kill lands within this long after the last one. */
const HEARTBEAT_MS = 1000

export interface Attempt {
  attempt: number
  startedMs: number | null
  completedMs: number | null
}

export interface StepRec {
  name: string
  kind: string // triage | replan | dispatch | ...
  orderId: string | null
  revision: number
  attempts: Record<number, Attempt>
  latestAttempt: number
  tokens: number
  tokensByAttempt: Record<number, number>
  traceId: string | null
  agent: string | null
  events: FleetEvent[]
}

export interface Proposal {
  vehicle_id?: string
  reason?: string
  eta_min?: number
  late?: boolean
}

export interface ApprovalRec {
  revision: number
  requested: boolean
  proposal: Proposal | null
  sent: { approved: boolean } | null
  consumed: 'approved' | 'rejected' | null
}

export interface OrderRun {
  id: string
  revision: number
  approvals: Record<number, ApprovalRec>
  stale: { revision: number; reason: string }[]
  held: string | null
  committedVehicle: string | null
  dispatchCount: number
}

export interface Crash {
  /** ts of the last heartbeat before the gap */
  downMs: number
  /** ts of the first heartbeat after the gap (Infinity while still down) */
  upMs: number
}

export interface Incident {
  incidentId: string | null
  vehicleId: string | null
  locationId: string | null
  orderIds: string[]
}

export interface Position { x?: number; y?: number; loc?: string }

export interface FleetState {
  runId: string | null
  flowId: string | null
  total: number | null
  incident: Incident | null
  stranded: string[]
  orders: Record<string, OrderRun>
  steps: Record<string, StepRec>
  lastHeartbeatMs: number | null
  crashes: Crash[]
  /** current carrier for orders whose assignment changed during the run */
  orderVehicle: Record<string, string>
  /** orders physically on a rescue vehicle after a Transfer */
  riding: Record<string, string>
  delivered: Record<string, true>
  vehicleStatus: Record<string, string>
  positions: Record<string, Position>
  /** routes replaced by dispatch_committed */
  routes: Record<string, string[]>
  log: FleetEvent[]
  tokensSpent: number
  tokensRespent: number
  lastId: string | null
  eventCount: number
}

export const initialState: FleetState = {
  runId: null,
  flowId: null,
  total: null,
  incident: null,
  stranded: [],
  orders: {},
  steps: {},
  lastHeartbeatMs: null,
  crashes: [],
  orderVehicle: {},
  riding: {},
  delivered: {},
  vehicleStatus: {},
  positions: {},
  routes: {},
  log: [],
  tokensSpent: 0,
  tokensRespent: 0,
  lastId: null,
  eventCount: 0,
}

const LOG_KEEP = 40
const QUIET = new Set(['vehicle_position', 'heartbeat'])

/** Parse an ISO timestamp (Python isoformat with microseconds included). */
export function tsMs(ts: string | null | undefined, fallback: number): number {
  if (!ts) return fallback
  const fixed = ts.replace(/(\.\d{3})\d+/, '$1')
  const ms = Date.parse(fixed)
  return Number.isFinite(ms) ? ms : fallback
}

/** `replan:O4#1` → {kind: replan, orderId: O4, revision: 1}; `triage` → {kind: triage}. */
export function parseStep(name: string): { kind: string; orderId: string | null; revision: number } {
  const m = /^([^:#]+)(?::([^#]+))?(?:#(\d+))?$/.exec(name)
  if (!m) return { kind: name, orderId: null, revision: 0 }
  return { kind: m[1], orderId: m[2] ?? null, revision: m[3] ? Number(m[3]) : 0 }
}

/** Stream IDs look like `1734000000000-0`; compare numerically. */
export function streamIdAfter(a: string, b: string): boolean {
  const [am, as] = a.split('-').map(Number)
  const [bm, bs] = b.split('-').map(Number)
  if (!Number.isFinite(am) || !Number.isFinite(bm)) return a !== b
  return am !== bm ? am > bm : (as || 0) > (bs || 0)
}

function emptyOrder(id: string): OrderRun {
  return { id, revision: 0, approvals: {}, stale: [], held: null, committedVehicle: null, dispatchCount: 0 }
}

function emptyApproval(revision: number): ApprovalRec {
  return { revision, requested: false, proposal: null, sent: null, consumed: null }
}

function withOrder(s: FleetState, id: string, f: (o: OrderRun) => OrderRun): FleetState {
  const prev = s.orders[id] ?? emptyOrder(id)
  const stranded = s.stranded.includes(id) ? s.stranded : [...s.stranded, id]
  return { ...s, stranded, orders: { ...s.orders, [id]: f(prev) } }
}

function withApproval(o: OrderRun, rev: number, f: (a: ApprovalRec) => ApprovalRec): OrderRun {
  const prev = o.approvals[rev] ?? emptyApproval(rev)
  return { ...o, revision: Math.max(o.revision, rev), approvals: { ...o.approvals, [rev]: f(prev) } }
}

function withStep(s: FleetState, ev: FleetEvent, f: (st: StepRec) => StepRec): FleetState {
  const name = ev.step
  if (!name) return s
  const p = parseStep(name)
  const prev: StepRec = s.steps[name] ?? {
    name, kind: p.kind, orderId: p.orderId, revision: p.revision,
    attempts: {}, latestAttempt: 0, tokens: 0, tokensByAttempt: {},
    traceId: null, agent: null, events: [],
  }
  const next = f({
    ...prev,
    traceId: ev.trace_id ?? prev.traceId,
    agent: ev.agent ?? prev.agent,
    events: [...prev.events, ev],
  })
  let out: FleetState = { ...s, steps: { ...s.steps, [name]: next } }
  if (p.orderId && p.kind !== 'triage') {
    out = withOrder(out, p.orderId, (o) => ({ ...o, revision: Math.max(o.revision, p.revision) }))
  }
  return out
}

function setAttempt(st: StepRec, n: number, f: (a: Attempt) => Attempt): StepRec {
  const prev = st.attempts[n] ?? { attempt: n, startedMs: null, completedMs: null }
  return { ...st, attempts: { ...st.attempts, [n]: f(prev) }, latestAttempt: Math.max(st.latestAttempt, n) }
}

/** Fold one event into the state. Pure: `now` is only a fallback for events without `ts`. */
export function reduce(s: FleetState, ev: FleetEvent, now: number = Date.now()): FleetState {
  if (ev.type === 'stream_reset') return initialState
  if (ev._id) {
    if (s.lastId && !streamIdAfter(ev._id, s.lastId)) return s // already folded (SSE reconnect)
  }
  const ms = tsMs(ev.ts, now)
  const d = ev.data ?? {}
  let n: FleetState = { ...s, lastId: ev._id ?? s.lastId, eventCount: s.eventCount + 1 }
  if (ev.run_id && !n.runId) n.runId = ev.run_id
  if (!QUIET.has(ev.type)) n.log = [...n.log.slice(-(LOG_KEEP - 1)), ev]

  switch (ev.type) {
    case 'heartbeat': {
      const last = n.lastHeartbeatMs
      if (last != null && ms - last > OFFLINE_AFTER_MS) n.crashes = [...n.crashes, { downMs: last, upMs: ms }]
      n.lastHeartbeatMs = last == null ? ms : Math.max(last, ms)
      return n
    }
    case 'incident': {
      const ids: string[] = d.undelivered_order_ids ?? []
      n.incident = {
        incidentId: d.incident_id ?? null,
        vehicleId: d.vehicle_id ?? null,
        locationId: d.location_id ?? null,
        orderIds: ids,
      }
      n.stranded = [...ids, ...n.stranded.filter((x) => !ids.includes(x))]
      const orders = { ...n.orders }
      for (const id of ids) orders[id] = orders[id] ?? emptyOrder(id)
      n.orders = orders
      if (d.vehicle_id) n.vehicleStatus = { ...n.vehicleStatus, [d.vehicle_id]: 'broken' }
      if (!n.runId && d.incident_id) n.runId = `r-${d.incident_id}`
      return n
    }
    case 'workflow_started':
      n.total = d.total ?? n.total
      n.flowId = d.flow_id ?? n.flowId
      if (ev.run_id) n.runId = ev.run_id
      return n
    case 'step_started': {
      const a = ev.attempt ?? 1
      return withStep(n, ev, (st) => setAttempt(st, a, (x) => ({ ...x, startedMs: ms, completedMs: null })))
    }
    case 'step_completed': {
      const a = ev.attempt ?? 1
      return withStep(n, ev, (st) =>
        setAttempt(st, a, (x) => ({ ...x, startedMs: x.startedMs ?? ms, completedMs: ms })))
    }
    case 'tool_call':
      return withStep(n, ev, (st) => st)
    case 'llm_call': {
      const t = (ev.tokens_in ?? 0) + (ev.tokens_out ?? 0)
      const a = ev.attempt ?? 1
      n.tokensSpent += t
      if (a >= 2) n.tokensRespent += t
      return withStep(n, ev, (st) => ({
        ...st,
        tokens: st.tokens + t,
        tokensByAttempt: { ...st.tokensByAttempt, [a]: (st.tokensByAttempt[a] ?? 0) + t },
      }))
    }
    case 'approval_requested': {
      if (!d.order_id) return n
      const rev = d.revision ?? 0
      return withOrder(n, d.order_id, (o) =>
        withApproval(o, rev, (a) => ({ ...a, requested: true, proposal: d.proposal ?? null })))
    }
    case 'approval_sent': {
      const approved = !!d.approved
      const targets: string[] =
        d.order_id === 'all' || !d.order_id
          ? n.stranded.filter((id) => {
              const o = n.orders[id]
              const a = o?.approvals[o.revision]
              return a?.requested && !a.consumed && !a.sent
            })
          : [d.order_id]
      for (const id of targets) {
        const rev = d.order_id === 'all' || d.revision == null ? (n.orders[id]?.revision ?? 0) : d.revision
        n = withOrder(n, id, (o) => withApproval(o, rev, (a) => ({ ...a, sent: { approved } })))
      }
      return n
    }
    case 'approved':
    case 'rejected': {
      if (!d.order_id) return n
      const rev = d.revision ?? n.orders[d.order_id]?.revision ?? 0
      const consumed = ev.type as 'approved' | 'rejected'
      return withOrder(n, d.order_id, (o) => withApproval(o, rev, (a) => ({ ...a, consumed })))
    }
    case 'dispatch_committed': {
      if (!d.order_id) return n
      if (d.vehicle_id) {
        n.orderVehicle = { ...n.orderVehicle, [d.order_id]: d.vehicle_id }
        if (Array.isArray(d.route)) n.routes = { ...n.routes, [d.vehicle_id]: d.route }
      }
      n = withOrder(n, d.order_id, (o) => ({
        ...o, committedVehicle: d.vehicle_id ?? o.committedVehicle, dispatchCount: o.dispatchCount + 1,
      }))
      return ev.step ? withStep(n, ev, (st) => st) : n
    }
    case 'proposal_stale': {
      if (!d.order_id) return n
      const rev = d.revision ?? 0
      return withOrder(n, d.order_id, (o) => ({
        ...o,
        revision: Math.max(o.revision, rev + 1),
        stale: [...o.stale, { revision: rev, reason: d.reason ?? 'stale' }],
      }))
    }
    case 'order_held':
      if (!d.order_id) return n
      return withOrder(n, d.order_id, (o) => ({ ...o, held: d.reason ?? 'held' }))
    case 'order_transferred':
      if (!d.order_id || !d.to) return n
      n.riding = { ...n.riding, [d.order_id]: d.to }
      n.orderVehicle = { ...n.orderVehicle, [d.order_id]: d.to }
      return n
    case 'order_delivered': {
      if (!d.order_id) return n
      n.delivered = { ...n.delivered, [d.order_id]: true }
      if (n.riding[d.order_id]) {
        const riding = { ...n.riding }
        delete riding[d.order_id]
        n.riding = riding
      }
      return n
    }
    case 'vehicle_position':
      if (!d.vehicle_id) return n
      n.positions = { ...n.positions, [d.vehicle_id]: { x: d.x, y: d.y, loc: d.location_id } }
      return n
    case 'vehicle_status':
      if (!d.vehicle_id) return n
      n.vehicleStatus = { ...n.vehicleStatus, [d.vehicle_id]: d.status }
      return n
    default:
      return n
  }
}

export function reduceAll(s: FleetState, evs: FleetEvent[], now: number = Date.now()): FleetState {
  let out = s
  for (const ev of evs) out = reduce(out, ev, now)
  return out
}

// ---------------------------------------------------------------- derived

export function isOnline(s: FleetState, now: number): boolean {
  return s.lastHeartbeatMs != null && now - s.lastHeartbeatMs <= OFFLINE_AFTER_MS
}

/** The last crash: an ongoing outage (worker offline now) or the last recorded heartbeat gap. */
export function lastCrash(s: FleetState, now: number): Crash | null {
  if (s.lastHeartbeatMs != null && !isOnline(s, now)) return { downMs: s.lastHeartbeatMs, upMs: Infinity }
  return s.crashes.length ? s.crashes[s.crashes.length - 1] : null
}

export type CellKind =
  | 'pending' | 'running' | 'done' | 'kept' | 'interrupted' | 'again'
  | 'waiting' | 'queued' | 'held'

export interface Cell {
  kind: CellKind
  /** short text under the dot, e.g. "attempt 2", "kept", "queued", "capacity" */
  label?: string
  /** `again` while still running */
  active?: boolean
  step?: string
}

export function stepCell(st: StepRec | undefined, crash: Crash | null, online: boolean): Cell {
  if (!st || st.latestAttempt === 0) return { kind: 'pending' }
  const a = st.attempts[st.latestAttempt]
  const cut = crash ? crash.downMs + HEARTBEAT_MS : null
  const step = st.name
  if (a.completedMs != null) {
    if (cut != null && a.completedMs <= cut) {
      return { kind: 'kept', label: st.latestAttempt >= 2 ? `kept · att ${st.latestAttempt}` : 'kept', step }
    }
    if (st.latestAttempt >= 2) return { kind: 'again', label: `attempt ${st.latestAttempt}`, step }
    return { kind: 'done', step }
  }
  const started = a.startedMs ?? 0
  if ((cut != null && started <= cut) || !online) return { kind: 'interrupted', label: 'interrupted', step }
  if (st.latestAttempt >= 2) return { kind: 'again', label: `attempt ${st.latestAttempt}`, active: true, step }
  return { kind: 'running', step }
}

function stepFor(s: FleetState, kind: string, orderId: string, rev: number): StepRec | undefined {
  const exact = s.steps[rev > 0 ? `${kind}:${orderId}#${rev}` : `${kind}:${orderId}`]
  if (exact) return exact
  // fall back to the newest step of this kind for the order
  let best: StepRec | undefined
  for (const st of Object.values(s.steps)) {
    if (st.kind === kind && st.orderId === orderId && (!best || st.revision > best.revision)) best = st
  }
  return best && best.revision <= rev ? best : undefined
}

export interface OrderRow {
  orderId: string
  revision: number
  stale: string | null
  replan: Cell
  approval: Cell
  dispatch: Cell
  waiting: boolean
  proposal: Proposal | null
  resolved: boolean
}

export function orderRow(s: FleetState, orderId: string, crash: Crash | null, online: boolean): OrderRow {
  const o = s.orders[orderId] ?? emptyOrder(orderId)
  const rev = o.revision
  const replanSt = stepFor(s, 'replan', orderId, rev)
  const dispatchSt = stepFor(s, 'dispatch', orderId, rev)
  const replan = stepCell(replanSt, crash, online)
  const ap = o.approvals[rev]
  const lastStale = o.stale.length ? o.stale[o.stale.length - 1] : null

  let approval: Cell = { kind: 'pending' }
  let waiting = false
  if (ap?.consumed === 'approved') approval = { kind: 'done', label: 'approved' }
  else if (ap?.consumed === 'rejected') approval = { kind: 'held', label: 'rejected' }
  else if (ap?.sent) approval = { kind: 'queued', label: ap.sent.approved ? 'queued ✓' : 'queued ✗' }
  else if (ap?.requested) {
    approval = { kind: 'waiting', label: 'waiting' }
    waiting = true
  }

  let dispatch: Cell = stepCell(dispatchSt, crash, online)
  if (o.committedVehicle && (o.dispatchCount > 0)) {
    const base = dispatch.kind === 'pending' || dispatch.kind === 'running' ? { kind: 'done' as CellKind } : dispatch
    dispatch = { ...base, label: `→ ${o.committedVehicle}${base.label ? ' · ' + base.label : ''}`, step: dispatchSt?.name }
  }
  if (o.held) {
    dispatch = { kind: 'held', label: o.held.replace(/_/g, ' '), step: dispatchSt?.name }
    if (approval.kind === 'waiting') {
      approval = { kind: 'held', label: 'held' }
      waiting = false
    }
  }
  return {
    orderId,
    revision: rev,
    stale: lastStale && lastStale.revision === rev - 1 ? lastStale.reason : null,
    replan,
    approval,
    dispatch,
    waiting,
    proposal: ap?.proposal ?? null,
    resolved: !!o.held || !!o.committedVehicle,
  }
}

export type Phase =
  | 'operating' | 'incident' | 'triage' | 're-planning'
  | 'awaiting approval' | 'dispatching' | 'complete'

export function phase(s: FleetState, rows: OrderRow[]): Phase {
  if (!s.incident && Object.keys(s.steps).length === 0) return 'operating'
  if (rows.length > 0 && rows.every((r) => r.resolved)) return 'complete'
  const triage = s.steps['triage']
  if (!triage) return Object.keys(s.steps).length ? 're-planning' : 'incident'
  if (triage.attempts[triage.latestAttempt]?.completedMs == null) return 'triage'
  if (rows.some((r) => r.approval.kind === 'waiting' || r.approval.kind === 'queued')) return 'awaiting approval'
  const replanDone = (c: Cell) => c.kind === 'done' || c.kind === 'kept' || (c.kind === 'again' && !c.active)
  if (rows.some((r) => !r.resolved && (!replanDone(r.replan) || r.approval.kind === 'pending'))) return 're-planning'
  return 'dispatching'
}

export interface Counters {
  spent: number
  kept: number
  respent: number
  duplicates: number
}

export function counters(s: FleetState, crash: Crash | null, online: boolean): Counters {
  let kept = 0
  for (const st of Object.values(s.steps)) {
    if (stepCell(st, crash, online).kind === 'kept') kept += st.tokens
  }
  let duplicates = 0
  for (const o of Object.values(s.orders)) duplicates += Math.max(0, o.dispatchCount - 1)
  return { spent: s.tokensSpent, kept, respent: s.tokensRespent, duplicates }
}
