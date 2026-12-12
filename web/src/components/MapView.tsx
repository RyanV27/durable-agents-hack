import { useEffect, useMemo, useRef, useState } from 'react'
import type { FleetState } from '../state'
import type { Snapshot } from '../types'

type Pt = { x: number; y: number }
const TWEEN_MS = 250

/** Smoothly move each id from where it is drawn now to its latest target. */
function useTween(targets: Record<string, Pt>): Record<string, Pt> {
  const [shown, setShown] = useState<Record<string, Pt>>(targets)
  const anim = useRef<Record<string, { from: Pt; to: Pt; start: number }>>({})
  const current = useRef<Record<string, Pt>>(targets)
  const raf = useRef<number | null>(null)

  useEffect(() => {
    const now = performance.now()
    let changed = false
    for (const [id, to] of Object.entries(targets)) {
      const a = anim.current[id]
      const cur = current.current[id]
      if (!cur) {
        current.current[id] = to
        anim.current[id] = { from: to, to, start: now - TWEEN_MS }
        changed = true
        continue
      }
      if (!a || a.to.x !== to.x || a.to.y !== to.y) {
        anim.current[id] = { from: { ...cur }, to, start: now }
        changed = true
      }
    }
    if (!changed || raf.current != null) return
    const step = () => {
      const t = performance.now()
      let active = false
      const next: Record<string, Pt> = {}
      for (const [id, a] of Object.entries(anim.current)) {
        const f = Math.min(1, (t - a.start) / TWEEN_MS)
        if (f < 1) active = true
        next[id] = { x: a.from.x + (a.to.x - a.from.x) * f, y: a.from.y + (a.to.y - a.from.y) * f }
      }
      current.current = next
      setShown(next)
      raf.current = active ? requestAnimationFrame(step) : null
    }
    raf.current = requestAnimationFrame(step)
  }, [targets])

  useEffect(() => () => {
    if (raf.current != null) cancelAnimationFrame(raf.current)
  }, [])
  return shown
}

interface Props {
  snapshot: Snapshot | null
  state: FleetState
  error: string | null
}

export function MapView({ snapshot, state, error }: Props) {
  const loc = useMemo(() => {
    const m: Record<string, Pt> = {}
    for (const l of snapshot?.locations ?? []) m[l.id] = { x: l.x, y: l.y }
    return m
  }, [snapshot])

  const color = useMemo(() => {
    const m: Record<string, string> = {}
    for (const v of snapshot?.vehicles ?? []) m[v.id] = v.color
    return m
  }, [snapshot])

  // vehicle targets: latest vehicle_position, else first stop of the route
  const posKey = JSON.stringify(state.positions)
  const targets = useMemo(() => {
    const out: Record<string, Pt> = {}
    for (const v of snapshot?.vehicles ?? []) {
      const p = state.positions[v.id]
      if (p && typeof p.x === 'number' && typeof p.y === 'number') out[v.id] = { x: p.x, y: p.y }
      else if (p?.loc && loc[p.loc]) out[v.id] = loc[p.loc]
      else if (loc[v.route[0]]) out[v.id] = loc[v.route[0]]
    }
    return out
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [snapshot, posKey, loc])
  const vpos = useTween(targets)

  // fan orders out around their location so stacked orders stay visible
  const orderSpot = useMemo(() => {
    const byLoc: Record<string, string[]> = {}
    for (const o of snapshot?.orders ?? []) (byLoc[o.location] ??= []).push(o.id)
    const out: Record<string, Pt> = {}
    for (const [lid, ids] of Object.entries(byLoc)) {
      const c = loc[lid]
      if (!c) continue
      ids.forEach((id, i) => {
        const ang = (i / ids.length) * Math.PI * 2 - Math.PI / 2
        const r = ids.length > 1 ? 2.1 : 0
        out[id] = { x: c.x + Math.cos(ang) * r, y: c.y + Math.sin(ang) * r }
      })
    }
    return out
  }, [snapshot, loc])

  if (!snapshot) {
    return (
      <div className="map map-empty">
        <span>{error ? `Waiting for snapshot (${error})` : 'Loading snapshot…'}</span>
      </div>
    )
  }

  const xs = snapshot.locations.map((l) => l.x)
  const ys = snapshot.locations.map((l) => l.y)
  const pad = 7
  const minX = Math.min(...xs) - pad
  const minY = Math.min(...ys) - pad
  const w = Math.max(...xs) - Math.min(...xs) + pad * 2
  const h = Math.max(...ys) - Math.min(...ys) + pad * 2

  const stranded = new Set(state.stranded)
  const brokenId = Object.entries(state.vehicleStatus).find(([, s]) => s === 'broken')?.[0]
  const incidentLoc = state.incident?.locationId ? loc[state.incident.locationId] : null

  // orders riding on each vehicle, stacked beside its marker
  const ridingBy: Record<string, string[]> = {}
  for (const [o, v] of Object.entries(state.riding)) (ridingBy[v] ??= []).push(o)

  return (
    <div className="map">
      <svg viewBox={`${minX} ${minY} ${w} ${h}`} preserveAspectRatio="xMidYMid meet">
        <defs>
          <filter id="glow" x="-50%" y="-50%" width="200%" height="200%">
            <feGaussianBlur stdDeviation="0.8" result="b" />
            <feMerge>
              <feMergeNode in="b" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        {snapshot.roads.map((r) => {
          const a = loc[r.from]
          const b = loc[r.to]
          if (!a || !b) return null
          return <line key={`${r.from}-${r.to}`} className="road" x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
        })}

        {Object.entries(state.routes).map(([vid, route]) => {
          const pts = route.map((id) => loc[id]).filter(Boolean)
          const here = vpos[vid]
          if (here) pts.unshift(here)
          if (pts.length < 2) return null
          return (
            <polyline
              key={`route-${vid}`}
              className="rescue-route"
              points={pts.map((p) => `${p.x},${p.y}`).join(' ')}
              stroke={color[vid] ?? '#fff'}
            />
          )
        })}

        {snapshot.locations.map((l) => (
          <g key={l.id}>
            <circle className="loc" cx={l.x} cy={l.y} r={0.7} />
            <text className="loc-label" x={l.x + 1.1} y={l.y - 1.1}>{l.id}</text>
          </g>
        ))}

        {incidentLoc && (
          <g className="incident-mark">
            <circle cx={incidentLoc.x} cy={incidentLoc.y} r={5.5} />
          </g>
        )}

        {snapshot.orders.map((o) => {
          if (state.riding[o.id]) return null
          const p = orderSpot[o.id]
          if (!p) return null
          const v = state.orderVehicle[o.id] ?? o.vehicle
          const isStranded = stranded.has(o.id)
          const committed = state.orders[o.id]?.committedVehicle
          const held = state.orders[o.id]?.held
          const delivered = !!state.delivered[o.id]
          return (
            <g key={o.id} className={`order ${delivered ? 'delivered' : ''}`}>
              {isStranded && !delivered && (
                <circle
                  className={`strand-ring ${committed ? 'committed' : held ? 'held' : ''}`}
                  cx={p.x} cy={p.y} r={1.75}
                  stroke={committed ? color[v] : undefined}
                />
              )}
              <circle cx={p.x} cy={p.y} r={0.95} fill={color[v] ?? '#888'} className="order-dot">
                <title>{`${o.id} · ${v} · ${o.weight_kg} kg ${o.cargo} · P${o.priority}`}</title>
              </circle>
            </g>
          )
        })}

        {snapshot.vehicles.map((v) => {
          const p = vpos[v.id]
          if (!p) return null
          const broken = v.id === brokenId
          const riders = ridingBy[v.id] ?? []
          return (
            <g key={v.id} className={`vehicle ${broken ? 'broken' : ''}`} transform={`translate(${p.x} ${p.y})`}>
              {broken && <circle className="broken-pulse" r={4} />}
              <rect
                x={-2.6} y={-1.8} width={5.2} height={3.6} rx={0.9}
                fill={broken ? '#ff3b3b' : v.color}
                filter="url(#glow)"
              />
              <text className="veh-label" y={0.9}>{v.id}</text>
              {broken && <text className="broken-label" y={-2.8}>BROKEN</text>}
              {riders.map((o, i) => (
                <circle
                  key={o} cx={3.6 + i * 1.6} cy={0} r={0.75}
                  fill={v.color} className="rider"
                ><title>{`${o} on ${v.id}`}</title></circle>
              ))}
            </g>
          )
        })}
      </svg>
      <div className="map-legend">
        {snapshot.vehicles.map((v) => (
          <span key={v.id} className={v.id === brokenId ? 'broken' : ''}>
            <i style={{ background: v.id === brokenId ? '#ff3b3b' : v.color }} />
            {v.id}
          </span>
        ))}
      </div>
    </div>
  )
}
