import { selected, supabase } from './supabase'

// The hosted client currently identifies an installation by the configured API
// and auth origin. Include both so even a shared login service cannot mix queues.
export function accountKey(owner: string, kind: string) {
  return 'tl.v2.' + JSON.stringify([selected?.origin ?? process.env.EXPO_PUBLIC_AGENT_URL ?? 'http://localhost:8787',
    selected?.authUrl ?? process.env.EXPO_PUBLIC_SUPABASE_URL, owner, kind, ...(selected ? [selected.id] : [])])
}

export type Account = { owner: string }
let current: Account | null = null
const listeners = new Set<(account: Account | null) => void>()
export const account = () => current

// Store modules subscribe for the lifetime of the JS runtime. Object identity
// distinguishes A → signed out → A even when a previous request is still running.
export function onAccountChange(listener: (account: Account | null) => void) {
  listeners.add(listener)
  if (current) listener(current)
}

supabase.auth.onAuthStateChange((_, session) => {
  const owner = session?.user.id
  if (owner === current?.owner) return
  current = owner ? { owner } : null
  for (const listener of listeners) listener(current)
})
