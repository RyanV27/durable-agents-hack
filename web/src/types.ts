// Shapes from PLAN.md §0 (snapshot) and §12.2 (event schema).

export interface Location { id: string; x: number; y: number }
export interface Road { from: string; to: string; km: number }
export interface Vehicle {
  id: string
  color: string
  capacity_kg: number
  driver: { id: string; shift_end_min: number; certified_for: string[] }
  route: string[]
  stops: string[]
}
export interface Order {
  id: string
  location: string
  vehicle: string
  priority: number
  weight_kg: number
  cargo: string
  window_end_min: number
}
export interface Snapshot {
  sim_start_min: number
  locations: Location[]
  roads: Road[]
  vehicles: Vehicle[]
  orders: Order[]
}

export type EventType =
  | 'incident'
  | 'workflow_started'
  | 'step_started'
  | 'step_completed'
  | 'tool_call'
  | 'llm_call'
  | 'approval_requested'
  | 'approval_sent'
  | 'approved'
  | 'rejected'
  | 'dispatch_committed'
  | 'proposal_stale'
  | 'order_held'
  | 'order_transferred'
  | 'vehicle_position'
  | 'order_delivered'
  | 'vehicle_status'
  | 'heartbeat'
  | 'stream_reset'

export interface FleetEvent {
  run_id?: string | null
  seq?: number | null
  ts?: string | null
  type: EventType | string
  agent?: string | null
  step?: string | null
  attempt?: number | null
  tokens_in?: number | null
  tokens_out?: number | null
  tool?: string | null
  trace_id?: string | null
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data?: Record<string, any> | null
  /** SSE id (the Redis stream ID); set by the client, not part of the schema. */
  _id?: string
}
