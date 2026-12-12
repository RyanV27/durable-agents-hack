import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, MOCK, PRESENT } from './api'
import { MapView } from './components/MapView'
import { CountersView, Controls, EventLog, StepDetail, TopBar, type Action } from './components/Panels'
import { Pipeline } from './components/Pipeline'
import { counters, isOnline, lastCrash, orderRow, phase, stepCell } from './state'
import { useFleet, useNow } from './useFleet'

export default function App() {
  const { state, snapshot, snapshotError, conn } = useFleet()
  const now = useNow(500)
  const [selected, setSelected] = useState<string | null>(null)
  const [pending, setPending] = useState<Set<string>>(new Set())
  const [error, setError] = useState<string | null>(null)
  const [armed, setArmed] = useState<string | null>(null)

  const online = isOnline(state, now)
  const crash = lastCrash(state, now)
  const rows = useMemo(
    () => state.stranded.map((id) => orderRow(state, id, crash, online)),
    [state, crash, online],
  )
  const triage = stepCell(state.steps['triage'], crash, online)
  const ph = phase(state, rows)
  const ctr = counters(state, crash, online)
  const waiting = rows.some((r) => r.waiting)

  // the armed badge follows the ops server
  useEffect(() => {
    if (MOCK || PRESENT) return
    let stop = false
    const poll = () =>
      api.chaos().then(
        (c) => !stop && setArmed(c?.armed ? String(c.armed.at) : null),
        () => {},
      )
    poll()
    const id = window.setInterval(poll, 1000)
    return () => {
      stop = true
      window.clearInterval(id)
    }
  }, [])

  const run = useCallback(async (key: string, fn: () => Promise<unknown>) => {
    setPending((p) => new Set(p).add(key))
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(`${key}: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setPending((p) => {
        const n = new Set(p)
        n.delete(key)
        return n
      })
    }
  }, [])

  const onAction = (a: Action) => {
    const fns: Record<Action, () => Promise<unknown>> = {
      incident: api.incident,
      'arm-replan': () => api.arm('replan').then(() => setArmed('replan')),
      'arm-approval': () => api.arm('approval').then(() => setArmed('approval')),
      disarm: () => api.disarm().then(() => setArmed(null)),
      kill: api.kill,
      restart: api.restart,
      reset: () => {
        setSelected(null)
        return api.reset()
      },
    }
    void run(a, fns[a])
  }
  const onApprove = (orderId: string, ok: boolean) => void run(orderId, () => api.approve(orderId, ok))
  const onApproveAll = () => void run('all', () => api.approve('all', true))

  return (
    <div className={`app ${PRESENT ? 'present' : ''}`}>
      <TopBar
        runId={state.runId}
        online={online}
        phase={ph}
        conn={conn}
        mock={MOCK}
        lastHbAgo={state.lastHeartbeatMs != null ? now - state.lastHeartbeatMs : null}
      />
      <main className="grid">
        <div className="col-map">
          <MapView snapshot={snapshot} state={state} error={snapshotError} />
          <CountersView c={ctr} />
        </div>
        <div className="col-side">
          <Pipeline
            triage={triage}
            rows={rows}
            total={state.total}
            selected={selected}
            onSelect={setSelected}
            onApprove={onApprove}
            onApproveAll={onApproveAll}
            pendingApprovals={pending}
          />
        </div>
        <div className="col-bottom">
          <Controls
            pending={pending}
            error={error}
            armed={armed}
            onAction={onAction}
            onApproveAll={onApproveAll}
            canApproveAll={waiting}
          />
          <EventLog events={state.log} onSelect={setSelected} />
          <StepDetail step={selected ? state.steps[selected] ?? null : null} onClose={() => setSelected(null)} />
        </div>
      </main>
    </div>
  )
}
