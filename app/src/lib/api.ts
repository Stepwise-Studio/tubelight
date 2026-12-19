import { selected, supabase } from '@/lib/supabase'

export const BASE = selected?.origin ?? process.env.EXPO_PUBLIC_AGENT_URL ?? 'http://localhost:8787'

/** For native players that fetch by URL themselves (voice replies). */
export async function authHeaders(): Promise<Record<string, string>> {
  const { data } = await supabase.auth.getSession()
  return data.session ? { Authorization: `Bearer ${data.session.access_token}` } : {}
}

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message) }
}

/** Calls agent-service as the signed-in user. Throws ApiError with a human-readable message. */
export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}, expectedOwner?: string): Promise<T> {
  const { data } = await supabase.auth.getSession()
  if (expectedOwner !== undefined && (!expectedOwner || data.session?.user.id !== expectedOwner)) {
    throw new ApiError('The signed-in account changed.', 401)
  }
  const headers = new Headers(init.headers)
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
    const body = await res.json().catch(() => null)
    // FastAPI's validation errors are a list ({loc, msg}): say them, never "[object Object]".
    const detail = Array.isArray(body?.detail)
      ? body.detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join('.')}: ${d.msg}`).join('; ')
      : body?.detail
    throw new ApiError(typeof detail === 'string' && detail ? detail : `Request failed (${res.status})`, res.status)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}
