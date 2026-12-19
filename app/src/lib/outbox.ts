import AsyncStorage from '@react-native-async-storage/async-storage'
import { AppState } from 'react-native'

import { account, accountKey, onAccountChange } from './account-scope'
import { ApiError, api } from './api'
import type { Message } from './types'

/**
 * Messages written while the server can't be reached (no data, or the home server down): kept on the phone and sent
 * in order once it answers again, like WhatsApp's clock tick. Survives restarts. A message the server refuses (a 4xx)
 * leaves the queue and shows as "Not sent". The local ID survives retries and restarts, so a lost
 * response cannot create a second message or run.
 */
export interface Queued { local: Message; mentions: string[] }
type Listener = (e: { localId: string; sent?: Message; failed?: boolean }) => void

// Legacy tl.outbox has no installation identity. Leave it intact and never
// automatically send it to whichever installation happens to be configured.
const listeners = new Set<Listener>()
let queue: Queued[] = []
let ready = Promise.resolve()
let flushing = false
let timer: ReturnType<typeof setTimeout> | undefined

onAccountChange((scope) => {
  clearTimeout(timer)
  queue = []
  flushing = false
  if (!scope) return
  ready = AsyncStorage.getItem(accountKey(scope.owner, 'outbox')).then((v) => {
    if (scope !== account() || !v) return
    queue = (JSON.parse(v) as Queued[]).filter((q) => q.local.owner_id === scope.owner)
  }).catch(() => {})
  void ready.then(() => { if (scope === account()) void flush() })
})

const save = () => {
  const scope = account()
  if (scope) return AsyncStorage.setItem(accountKey(scope.owner, 'outbox'), JSON.stringify(queue)).catch(() => {})
}

/** The service is unreachable (no connection, or the tunnel answering for a server that's down). */
export const unreachable = (e: unknown) => !(e instanceof ApiError) || e.status === 0 || e.status >= 502

export async function enqueue(q: Queued) {
  const scope = account()
  await ready
  if (!scope || scope !== account() || q.local.owner_id !== scope.owner) return false
  if (!queue.some((x) => x.local.id === q.local.id)) queue.push(q)
  await save()
  schedule()
  return true
}

export async function queuedFor(threadId: string, owner?: string) {
  await ready
  if (!owner || owner !== account()?.owner) return []
  return queue.filter((q) => q.local.thread_id === threadId)
}

export function remove(localId: string) {
  queue = queue.filter((q) => q.local.id !== localId)
  save()
}

export function onOutbox(l: Listener) {
  listeners.add(l)
  return () => { listeners.delete(l) }
}

export const send = (q: Queued) => api<{ message: Message; run_id: string }>(`/threads/${encodeURIComponent(q.local.thread_id)}/messages`, {
  method: 'POST',
  json: {
    client_id: q.local.id, text: q.local.text, mentions: q.mentions, reply_to: q.local.reply_to ?? null, attachments: q.local.meta.attachments ?? [],
    apps: q.local.meta.apps ?? [], voice_task: !!q.local.meta.voice_task,
  },
}, q.local.owner_id)

/** Send what's waiting, oldest first; stops at the first sign the server is still away. */
export async function flush() {
  const scope = account()
  await ready
  if (!scope || scope !== account() || flushing || !queue.length) return
  flushing = true
  try {
    while (queue.length) {
      const q = queue[0]
      try {
        const res = await send(q)
        if (scope !== account()) return
        remove(q.local.id)
        listeners.forEach((l) => l({ localId: q.local.id, sent: res.message }))
      } catch (e) {
        if (scope !== account() || unreachable(e) || (e instanceof ApiError && e.status === 401)) break
        remove(q.local.id)
        listeners.forEach((l) => l({ localId: q.local.id, failed: true }))
      }
    }
  } finally {
    if (scope === account()) { flushing = false; schedule() }
  }
}

// While anything waits: try every 20 s, and right away when the app comes back.
function schedule() {
  clearTimeout(timer)
  if (queue.length) timer = setTimeout(flush, 20_000)
}
AppState.addEventListener('change', (s) => { if (s === 'active') flush() })
