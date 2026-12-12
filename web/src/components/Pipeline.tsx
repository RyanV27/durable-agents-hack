import type { ReactNode } from 'react'
import type { Cell, OrderRow } from '../state'

interface CellProps {
  name: string
  cell: Cell
  selected: boolean
  onSelect?: (step: string) => void
  children?: ReactNode
}

function CellView({ name, cell, selected, onSelect, children }: CellProps) {
  const clickable = !!cell.step && !!onSelect
  return (
    <div
      className={`cell cell-${cell.kind} ${cell.active ? 'active' : ''} ${selected ? 'selected' : ''} ${clickable ? 'clickable' : ''}`}
      onClick={clickable ? () => onSelect!(cell.step!) : undefined}
      title={[cell.step, cell.label].filter(Boolean).join(' / ') || undefined}
    >
      <span className="cell-name">{name}</span>
      <span className="dot" />
      {cell.label && <span className="cell-label">{cell.label}</span>}
      {children}
    </div>
  )
}

interface Props {
  triage: Cell
  rows: OrderRow[]
  total: number | null
  selected: string | null
  onSelect: (step: string) => void
  onApprove: (orderId: string, approved: boolean) => void
  onApproveAll: () => void
  pendingApprovals: Set<string>
}

export function Pipeline({ triage, rows, total, selected, onSelect, onApprove, onApproveAll, pendingApprovals }: Props) {
  const waiting = rows.filter((r) => r.waiting).length
  return (
    <section className="panel pipeline">
      <header className="panel-head">
        <h2>Pipeline</h2>
        <span className="muted">{total != null ? `N = ${total}` : rows.length ? `N = ${rows.length}` : ''}</span>
        <button
          className="btn btn-approve-all"
          disabled={waiting === 0 || pendingApprovals.has('all')}
          onClick={onApproveAll}
        >
          {pendingApprovals.has('all') ? <span className="spinner" /> : '✓'} Approve all{waiting ? ` (${waiting})` : ''}
        </button>
      </header>

      <div className="row row-triage">
        <span className="row-id">Triage</span>
        <CellView name="triage" cell={triage} selected={selected === 'triage'} onSelect={onSelect} />
      </div>

      <div className="rows">
        {rows.length === 0 && <div className="muted empty">No stranded orders yet.</div>}
        {rows.map((r) => (
          <div key={r.orderId} className={`row ${r.resolved ? 'resolved' : ''}`}>
            <span className="row-id">
              {r.orderId}
              {r.revision > 0 && <span className="rev" title={r.stale ? `revision after stale proposal: ${r.stale}` : 'revision'}>rev {r.revision}</span>}
            </span>
            <CellView name="re-plan" cell={r.replan} selected={!!r.replan.step && selected === r.replan.step} onSelect={onSelect} />
            <span className="arrow">→</span>
            <CellView name="approval" cell={r.approval} selected={false}>
              <span className="approve-btns">
                <button
                  className="btn btn-yes"
                  disabled={!r.waiting || pendingApprovals.has(r.orderId)}
                  onClick={() => onApprove(r.orderId, true)}
                  title="Approve"
                >✓</button>
                <button
                  className="btn btn-no"
                  disabled={!r.waiting || pendingApprovals.has(r.orderId)}
                  onClick={() => onApprove(r.orderId, false)}
                  title="Reject"
                >✗</button>
              </span>
            </CellView>
            <span className="arrow">→</span>
            <CellView name="dispatch" cell={r.dispatch} selected={!!r.dispatch.step && selected === r.dispatch.step} onSelect={onSelect} />
            <span className="proposal">
              {r.proposal && (
                <>
                  <b>{r.proposal.vehicle_id}</b>
                  {r.proposal.eta_min != null && <> · ETA {Math.round(r.proposal.eta_min)} min</>}
                  {r.proposal.late && <span className="late"> · late</span>}
                </>
              )}
              {r.stale && <span className="stale"> · prev. stale: {r.stale}</span>}
            </span>
          </div>
        ))}
      </div>
    </section>
  )
}
