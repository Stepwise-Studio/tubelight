import { selected, auth, portable } from '@/lib/supabase'

import { discover } from './server-discovery'

export const BASE = selected?.origin ?? process.env.EXPO_PUBLIC_AGENT_URL ?? 'http://localhost:8787'

// Verify before releasing a session on cold start. The server also checks
// the pinned ID on every request in case the address changes while running.
let verification: Promise<void> | undefined
async function verifyInstallation() {
  const server = selected
  if (!server) return
  verification ??= discover(server.origin).then(current => {
    if (current.id !== server.id || current.authUrl !== server.authUrl || current.oidc?.clientId !== server.oidc?.clientId) {
      throw new Error('The installation at this address changed. Reconnect from sign-in.')
    }
  }).catch(error => {
    verification = undefined
    throw new ApiError(error.message, 503)
  })
  await verification
}

/** For native players that fetch by URL themselves (voice replies). */
export async function authHeaders(): Promise<Record<string, string>> {
  await verifyInstallation()
  const { data } = await auth.getSession()
  const headers: Record<string, string> = {}
  if (selected) headers['X-Tubelight-Instance'] = selected.id
  if (data.session) headers.Authorization = `Bearer ${data.session.access_token}`
  return headers
}

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message) }
}

/** Calls agent-service as the signed-in user. Throws ApiError with a human-readable message. */
export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}, expectedOwner?: string): Promise<T> {
  await verifyInstallation()
  const { data } = await auth.getSession()
  if (expectedOwner !== undefined && (!expectedOwner || data.session?.user.id !== expectedOwner)) {
    throw new ApiError('The signed-in account changed.', 401)
  }
  const headers = new Headers(init.headers)
  if (selected) headers.set('X-Tubelight-Instance', selected.id)
  if (data.session) headers.set('Authorization', `Bearer ${data.session.access_token}`)
  if (init.json !== undefined) headers.set('Content-Type', 'application/json')

  let res: Response
  try {
    res = await fetch(BASE + path, { ...init, headers, body: init.json !== undefined ? JSON.stringify(init.json) : init.body })
  } catch (e) {
    const why = __DEV__ ? ` (${e instanceof Error ? e.message : String(e)})` : ''
    throw new ApiError(`Can’t reach the teammate service. Check it’s running and on the same network.${why}`, 0)
  }
  if (!res.ok) {
    if (portable && data.session && res.status === 401 &&
        res.headers.get('WWW-Authenticate') === 'Bearer error="invalid_token"') {
      await portable.invalidate(data.session)
    }
    const body = await res.json().catch(() => null)
    // FastAPI's validation errors are a list ({loc, msg}): say them, never "[object Object]".
    const detail = Array.isArray(body?.detail)
      ? body.detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join('.')}: ${d.msg}`).join('; ')
      : body?.detail
    throw new ApiError(typeof detail === 'string' && detail ? detail : `Request failed (${res.status})`, res.status)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}
