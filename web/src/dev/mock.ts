// Plays the fixture on a timer for `?mock=1`, with a tiny movement simulator
// standing in for the ops server's vehicle_position stream.

import type { FleetEvent } from '../types'
import { END_S, INCIDENT_AT_S, INCIDENT_LOCATION, OUTAGES, SCRIPT } from './fixture'
import { MOCK_SNAPSHOT } from './snapshot'

type Pt = { x: number; y: number }

const loc: Record<string, Pt> = Object.fromEntries(MOCK_SNAPSHOT.locations.map((l) => [l.id, { x: l.x, y: l.y }]))
const SPEED = 2.5 // map units per second

interface Mover { path: Pt[]; dist: number; speed: number; frozen: boolean }

function pointAt(path: Pt[], dist: number): Pt {
  let left = dist
  for (let i = 1; i < path.length; i++) {
    const a = path[i - 1]
    const b = path[i]
    const seg = Math.hypot(b.x - a.x, b.y - a.y)
    if (left <= seg) {
      const f = seg === 0 ? 0 : left / seg
      return { x: a.x + (b.x - a.x) * f, y: a.y + (b.y - a.y) * f }
    }
    left -= seg
  }
  return path[path.length - 1]
}

function pathLen(path: Pt[]): number {
  let n = 0
  for (let i = 1; i < path.length; i++) n += Math.hypot(path[i].x - path[i - 1].x, path[i].y - path[i - 1].y)
  return n
}

export function startMock(push: (ev: FleetEvent) => void): () => void {
  const movers: Record<string, Mover> = {}
  for (const v of MOCK_SNAPSHOT.vehicles) {
    const path = v.route.map((id) => loc[id]).filter(Boolean)
    movers[v.id] = { path, dist: 0, speed: SPEED, frozen: false }
  }
  // T6 reaches the incident location exactly when it breaks down
  const t6 = movers['T6']
  if (t6) {
    t6.path = [loc['L17'], loc[INCIDENT_LOCATION]]
    t6.speed = pathLen(t6.path) / INCIDENT_AT_S
  }

  const t0 = performance.now()
  let cursor = 0
  let lastHb = -1
  let lastPos = 0
  let lastTick = 0
  const inOutage = (t: number) => OUTAGES.some(([a, b]) => t >= a && t < b)
  const stamp = (ev: FleetEvent): FleetEvent => ({ ...ev, ts: new Date().toISOString() })

  const tick = () => {
    const t = (performance.now() - t0) / 1000
    const dt = t - lastTick
    lastTick = t

    while (cursor < SCRIPT.length && SCRIPT[cursor].t <= t) {
      const ev = stamp(SCRIPT[cursor].ev)
      cursor++
      if (ev.type === 'incident' && t6) t6.frozen = true
      if (ev.type === 'dispatch_committed') {
        const v = ev.data?.vehicle_id as string
        const order = MOCK_SNAPSHOT.orders.find((o) => o.id === ev.data?.order_id)
        const m = movers[v]
        if (m && order) {
          const here = pointAt(m.path, m.dist)
          m.path = [here, loc[INCIDENT_LOCATION], loc[order.location]]
          m.dist = 0
        }
      }
      push(ev)
    }

    for (const m of Object.values(movers)) if (!m.frozen) m.dist += m.speed * dt

    const sec = Math.floor(t)
    if (sec !== lastHb && t < END_S + 30 && !inOutage(t)) {
      lastHb = sec
      push(stamp({ run_id: null, type: 'heartbeat', agent: 'worker', data: {} }))
    }
    if (t - lastPos >= 0.25) {
      lastPos = t
      for (const [id, m] of Object.entries(movers)) {
        const p = pointAt(m.path, m.dist)
        push(stamp({ run_id: null, type: 'vehicle_position', data: { vehicle_id: id, x: p.x, y: p.y } }))
      }
    }
  }
  const timer = window.setInterval(tick, 50)
  return () => window.clearInterval(timer)
}
