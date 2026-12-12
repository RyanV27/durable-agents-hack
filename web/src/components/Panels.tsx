import { nasikoLink, PRESENT } from '../api'
import type { Counters, Phase, StepRec } from '../state'
import type { FleetEvent } from '../types'
import type { Conn } from '../useFleet'

// ------------------------------------------------------------------ top bar

export function TopBar({ runId, online, phase, conn, mock, lastHbAgo }: {
  runId: string | null
  online: boolean
  phase: Phase
  conn: Conn
  mock: boolean
  lastHbAgo: number | null
}) {
  return (
    <header className="topbar">
      <div className="brand">
        <span className="brand-mark" />
        <span>Fleet Disruption Response</span>
      </div>
      <div className="run">
        <span className="kicker">run</span>
        <span className={`run-id ${runId ? '' : 'none'}`}>{runId ?? '—'}</span>
      </div>
      <div className={`phase phase-${phase.replace(/\s+/g, '-')}`}>
        <span className="kicker">phase</span>
        <span className="phase-name">{phase}</span>
      </div>
      <div className={`pill ${online ? 'online' : 'offline'}`} title={lastHbAgo != null ? `last heartbeat ${(lastHbAgo / 1000).toFixed(1)} s ago` : 'no heartbeat yet'}>
        <span className="pill-dot" />
        worker {online ? 'online' : 'offline'}
      </div>
      {mock && <div className="tag">mock</div>}
      {conn !== 'open' && conn !== 'mock' && <div className="tag warn">stream {conn}</div>}
    </header>
  )
}

// ------------------------------------------------------------------ counters

export function CountersView({ c }: { c: Counters }) {
  const fmt = (n: number) => n.toLocaleString('en-US')
  return (
    <section className="panel counters">
      <div className="counter">
        <span className="kicker">tokens spent</span>
        <span className="num">{fmt(c.spent)}</span>
      </div>
      <div className="counter kept">
        <span className="kicker">tokens kept</span>
        <span className="num">{fmt(c.kept)}</span>
      </div>
      <div className="counter respent">
        <span className="kicker">tokens re-spent</span>
        <span className="num">{fmt(c.respent)}</span>
      </div>
      <div className={`counter dup ${c.duplicates > 0 ? 'bad' : 'good'}`}>
        <span className="kicker">duplicate dispatches</span>
        <span className="num">{c.duplicates}</span>
      </div>
    </section>
  )
}

// ------------------------------------------------------------------ controls

export type Action = 'incident' | 'arm-replan' | 'arm-approval' | 'disarm' | 'kill' | 'restart' | 'reset'

export function Controls({ pending, error, armed, onAction, onApproveAll, canApproveAll }: {
  pending: Set<string>
  error: string | null
  armed: string | null
  onAction: (a: Action) => void
  onApproveAll: () => void
  canApproveAll: boolean
}) {
  const btn = (a: Action, label: string, cls = '') => (
    <button className={`btn ${cls}`} disabled={pending.has(a)} onClick={() => onAction(a)}>
      {pending.has(a) && <span className="spinner" />}
      {label}
    </button>
  )
  return (
    <section className="panel controls">
      <header className="panel-head">
        <h2>Controls</h2>
        {armed && !PRESENT && (
          <span className="armed-badge" title="the ops server will kill the worker at this point">
            armed: {armed}
            <button className="link" onClick={() => onAction('disarm')}>disarm</button>
          </span>
        )}
      </header>
      <div className="btn-grid">
        {btn('incident', 'Trigger incident', 'primary')}
        {btn('arm-replan', 'Arm kill (replan)')}
        {btn('arm-approval', 'Arm kill (approval)')}
        {btn('kill', 'Kill now', 'danger')}
        {btn('restart', 'Restart worker', 'good')}
        <button className="btn" disabled={!canApproveAll || pending.has('all')} onClick={onApproveAll}>
          {pending.has('all') && <span className="spinner" />}Approve all
        </button>
        {btn('reset', 'Reset', 'ghost')}
      </div>
      {error && <div className="error">{error}</div>}
    </section>
  )
}

// ------------------------------------------------------------------ event log

function summary(ev: FleetEvent): string {
  const d = ev.data ?? {}
  switch (ev.type) {
    case 'incident': return `${d.vehicle_id} at ${d.location_id} · ${(d.undelivered_order_ids ?? []).length} stranded`
    case 'workflow_started': return `N = ${d.total}`
    case 'step_started':
    case 'step_completed': return ev.step ?? ''
    case 'tool_call': return `${ev.step ?? ''} · ${ev.tool ?? d.tool ?? ''}`
    case 'llm_call': return `${ev.step ?? ''} · ${(ev.tokens_in ?? 0) + (ev.tokens_out ?? 0)} tok`
    case 'approval_requested': return `${d.order_id} rev ${d.revision ?? 0} → ${d.proposal?.vehicle_id ?? '?'}`
    case 'approval_sent': return `${d.order_id} ${d.approved ? '✓' : '✗'}`
    case 'approved':
    case 'rejected': return `${d.order_id} rev ${d.revision ?? 0}`
    case 'dispatch_committed': return `${d.order_id} → ${d.vehicle_id}`
    case 'proposal_stale': return `${d.order_id} rev ${d.revision ?? 0} · ${d.reason}`
    case 'order_held': return `${d.order_id} · ${d.reason}`
    case 'order_transferred': return `${d.order_id} ${d.from} → ${d.to}`
    case 'order_delivered': return `${d.order_id} by ${d.vehicle_id}`
    case 'vehicle_status': return `${d.vehicle_id} ${d.status}`
    default: return ev.step ?? ''
  }
}

function clock(ts: string | null | undefined): string {
  if (!ts) return ''
  const m = /T(\d\d:\d\d:\d\d)/.exec(ts)
  return m ? m[1] : ''
}

export function EventLog({ events, onSelect }: { events: FleetEvent[]; onSelect: (step: string) => void }) {
  const last = events.slice(-15).reverse()
  return (
    <section className="panel log">
      <header className="panel-head"><h2>Events</h2></header>
      <ol>
        {last.map((ev, i) => (
          <li
            key={`${ev._id ?? ev.seq ?? ''}-${i}`}
            className={`ev ev-${ev.type} ${ev.step ? 'clickable' : ''}`}
            onClick={ev.step ? () => onSelect(ev.step!) : undefined}
          >
            <span className="ev-ts">{clock(ev.ts)}</span>
            <span className="ev-type">{ev.type}</span>
            <span className="ev-sum">{summary(ev)}</span>
            {(ev.attempt ?? 1) >= 2 && <span className="attempt">attempt {ev.attempt}</span>}
          </li>
        ))}
      </ol>
    </section>
  )
}

// ------------------------------------------------------------------ step detail

export function StepDetail({ step, onClose }: { step: StepRec | null; onClose: () => void }) {
  if (!step) {
    return (
      <section className="panel detail">
        <header className="panel-head"><h2>Step detail</h2></header>
        <div className="muted empty">Click a step to see its tool calls, tokens and trace.</div>
      </section>
    )
  }
  const link = step.traceId ? nasikoLink(step.traceId) : null
  const attempts = Object.values(step.attempts).sort((a, b) => a.attempt - b.attempt)
  return (
    <section className="panel detail">
      <header className="panel-head">
        <h2>{step.name}</h2>
        <span className="muted">{step.agent}</span>
        <button className="link" onClick={onClose}>close</button>
      </header>
      <div className="detail-meta">
        <span><span className="kicker">tokens</span> {step.tokens.toLocaleString('en-US')}</span>
        <span><span className="kicker">attempts</span> {attempts.map((a) => (
          <span key={a.attempt} className={`att ${a.completedMs != null ? 'ok' : 'cut'}`}>
            #{a.attempt}{a.completedMs == null ? ' ✕' : ''} {step.tokensByAttempt[a.attempt] ? `(${step.tokensByAttempt[a.attempt]} tok)` : ''}
          </span>
        ))}</span>
        {step.traceId && (
          <span><span className="kicker">trace</span>{' '}
            {link ? <a href={link} target="_blank" rel="noreferrer">{step.traceId} ↗</a> : <code>{step.traceId}</code>}
          </span>
        )}
      </div>
      <ol className="detail-events">
        {step.events.map((ev, i) => (
          <li key={i} className={`ev ev-${ev.type}`}>
            <span className="ev-ts">{clock(ev.ts)}</span>
            <span className="ev-type">{ev.type}</span>
            <span className="ev-sum">
              {ev.type === 'tool_call' && (ev.tool ?? ev.data?.tool)}
              {ev.type === 'llm_call' && `${ev.tokens_in ?? 0} in / ${ev.tokens_out ?? 0} out`}
              {ev.type === 'dispatch_committed' && `→ ${ev.data?.vehicle_id}`}
            </span>
            <span className={`attempt ${(ev.attempt ?? 1) >= 2 ? '' : 'dim'}`}>attempt {ev.attempt ?? 1}</span>
          </li>
        ))}
      </ol>
    </section>
  )
}
