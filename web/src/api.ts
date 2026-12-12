// Ops server calls (PLAN.md §0 "Ops server API"). Relative URLs: the ops server
// serves this app, and the Vite dev server proxies these paths to it.

export const params = new URLSearchParams(window.location.search)
export const MOCK = params.get('mock') === '1'
export const PRESENT = params.get('present') === '1'
export const NASIKO = params.get('nasiko')

export interface ChaosState {
  armed: null | { at: string; [k: string]: unknown }
}

export class ApiError extends Error {}

async function call(method: 'GET' | 'POST', path: string, body?: unknown): Promise<unknown> {
  if (MOCK) return method === 'GET' && path === '/chaos' ? { armed: null } : { ok: true, mock: true }
  // relative to the page, so the app also works when served under a sub-path
  const res = await fetch(path.replace(/^\//, ''), {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await res.text()
  let json: unknown = null
  try {
    json = text ? JSON.parse(text) : null
  } catch {
    /* not JSON */
  }
  if (!res.ok) {
    const detail =
      json && typeof json === 'object' && 'detail' in json ? String((json as { detail: unknown }).detail)
      : json && typeof json === 'object' && 'error' in json ? String((json as { error: unknown }).error)
      : text
    throw new ApiError(`${res.status} ${detail || res.statusText}`.trim())
  }
  return json
}

export const api = {
  incident: () => call('POST', '/incident'),
  reset: () => call('POST', '/reset'),
  arm: (at: 'replan' | 'approval') => call('POST', '/chaos/arm', { at }),
  disarm: () => call('POST', '/chaos/disarm'),
  kill: () => call('POST', '/chaos/kill'),
  restart: () => call('POST', '/chaos/restart'),
  chaos: () => call('GET', '/chaos') as Promise<ChaosState>,
  approve: (order_id: string, approved: boolean) => call('POST', '/approve', { order_id, approved }),
}

export function nasikoLink(traceId: string): string | null {
  if (!NASIKO) return null
  if (NASIKO.includes('{trace_id}')) return NASIKO.replace('{trace_id}', encodeURIComponent(traceId))
  return `${NASIKO.replace(/\/$/, '')}/${encodeURIComponent(traceId)}`
}
