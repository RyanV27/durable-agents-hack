// Feeds events into the reducer: SSE from the ops server, or the mock player.
// Events are buffered and folded every 100 ms so the position stream (~24/s)
// doesn't re-render per event.

import { useEffect, useRef, useState } from 'react'
import { MOCK } from './api'
import { startMock } from './dev/mock'
import { MOCK_SNAPSHOT } from './dev/snapshot'
import { initialState, reduceAll, type FleetState } from './state'
import type { FleetEvent, Snapshot } from './types'

export type Conn = 'connecting' | 'open' | 'error' | 'mock'

export function useFleet() {
  const [state, setState] = useState<FleetState>(initialState)
  const [snapshot, setSnapshot] = useState<Snapshot | null>(MOCK ? MOCK_SNAPSHOT : null)
  const [snapshotError, setSnapshotError] = useState<string | null>(null)
  const [conn, setConn] = useState<Conn>(MOCK ? 'mock' : 'connecting')
  const queue = useRef<FleetEvent[]>([])
  const [snapshotNonce, setSnapshotNonce] = useState(0)

  // fold buffered events
  useEffect(() => {
    const id = window.setInterval(() => {
      if (!queue.current.length) return
      const batch = queue.current
      queue.current = []
      setState((s) => reduceAll(s, batch))
    }, 100)
    return () => window.clearInterval(id)
  }, [])

  // event source
  useEffect(() => {
    if (MOCK) return startMock((ev) => queue.current.push(ev))
    const es = new EventSource('events')
    es.onopen = () => setConn('open')
    es.onerror = () => setConn(es.readyState === EventSource.CLOSED ? 'error' : 'connecting')
    es.onmessage = (m) => {
      let ev: FleetEvent
      try {
        ev = JSON.parse(m.data)
      } catch {
        return
      }
      if (!ev || typeof ev !== 'object' || !ev.type) return
      if (m.lastEventId) ev._id = m.lastEventId
      if (ev.type === 'stream_reset') setSnapshotNonce((n) => n + 1)
      queue.current.push(ev)
    }
    return () => es.close()
  }, [])

  // snapshot (re-fetched after a reset, since the seed may have been re-run)
  useEffect(() => {
    if (MOCK) return
    let cancelled = false
    let retry: number | undefined
    const load = () => {
      fetch('graph/snapshot')
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${r.status}`))))
        .then((s: Snapshot) => {
          if (cancelled) return
          setSnapshot(s)
          setSnapshotError(null)
        })
        .catch((e) => {
          if (cancelled) return
          setSnapshotError(`snapshot: ${e.message ?? e}`)
          retry = window.setTimeout(load, 2000)
        })
    }
    load()
    return () => {
      cancelled = true
      window.clearTimeout(retry)
    }
  }, [snapshotNonce])

  return { state, snapshot, snapshotError, conn }
}

/** Re-render every `ms` (for the online pill and live crash state). */
export function useNow(ms = 500): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms)
    return () => window.clearInterval(id)
  }, [ms])
  return now
}
