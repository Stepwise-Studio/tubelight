// The phone side of a teammate's reply (modules/phone): actions it carries out as it lands, and the notifications
// the phone shares with teammates (opt-in) synced to the server when the app opens or a message goes out.
import AsyncStorage from '@react-native-async-storage/async-storage'
import { useEffect } from 'react'

import { Phone, type PhoneAction } from '../../modules/phone'
import { api } from './api'
import { onReturn } from './app-state'
import type { ChatMessage } from './use-thread'
import { toast } from '@/ui'

export type { PhoneAction }
export { Phone }

const pad = (n = 0) => String(n).padStart(2, '0')

/** What the action does, for its chip under the reply. */
export function phoneLabel(a: PhoneAction): string {
  const who = a.name || a.number
  switch (a.action) {
    case 'alarm': return `Alarm ${pad(a.hour)}:${pad(a.minute)}`
    case 'alarms': return 'Open your alarms'
    case 'alarm_off': return a.hour != null ? `Turn off the ${pad(a.hour)}:${pad(a.minute)} alarm` : a.title ? `Turn off “${a.title}”` : 'Turn off the alarm'
    case 'snooze': return 'Snooze the alarm'
    case 'timer': return `Timer ${a.seconds && a.seconds >= 60 ? `${Math.round(a.seconds / 60)} min` : `${a.seconds} s`}`
    case 'timers': return 'Open your timers'
    case 'timer_off': return 'Open your timers'
    case 'call': return `Call ${who}`
    case 'text': return `Text ${who}`
    case 'sms': return `Send SMS to ${who}`
    case 'reply': return 'Reply'
    case 'whatsapp': return `WhatsApp ${who}`
    case 'email': return `Email ${a.to}`
    case 'navigate': return `Directions to ${a.place}`
    case 'calendar': return `Add “${a.title}” to calendar`
    case 'open_app': return `Open ${a.app}`
    case 'open_url': return 'Open link'
    case 'search': return `Search “${a.text}”`
    case 'settings': return `Open ${a.text ?? ''} settings`.replace('  ', ' ')
    case 'panel': return `Open ${a.text ?? ''}`
    case 'flashlight': return `Flashlight ${a.text === 'off' ? 'off' : 'on'}`
    case 'volume': return `${a.text ? a.text[0].toUpperCase() + a.text.slice(1) : 'Media'} volume ${a.level ?? 0}%`
    case 'dnd': return `Do Not Disturb ${a.text === 'off' ? 'off' : 'on'}`
    case 'brightness': return `Brightness ${a.level ?? 0}%`
    case 'media': return a.text ? a.text[0].toUpperCase() + a.text.slice(1) : 'Play/pause'
    case 'play': return `Play ${a.text}`
    case 'photo': return 'Open the camera'
    case 'use_app': return `${a.app}: ${a.goal}`
  }
}

export function runPhoneAction(a: PhoneAction, threadId?: string) {
  if (!Phone) { toast({ title: 'Update Tubelight to do this on your phone', tone: 'error' }); return }
  if (a.action === 'use_app') { workInApp(a, threadId); return }
  try {
    toast({ title: Phone.act(a), tone: 'success' })
  } catch (e) {
    toast({ title: `Couldn’t: ${phoneLabel(a)}`, body: (e as Error).message, tone: 'error' })
  }
}

/**
 * An OK'd task in an app on this phone (Apps.kt): open it, then a fast model on the server picks one action at a time
 * from what's on screen (POST /phone/step, the same loop computer use runs on Linux) until it's done, stuck or needs
 * something; the outcome goes to the phone's chat as the teammate's message. It may only type the texts it was given.
 */
async function workInApp(a: PhoneAction, threadId?: string) {
  const steps: string[] = []
  const finish = (text: string) => api('/phone/result', { method: 'POST', json: { thread_id: threadId, text } }).catch(() => {})
  if (!Phone!.appsOn()) {
    toast({ title: 'Turn on app control first', body: 'Profile → Phone assistant → Use apps for you.', tone: 'error' })
    return finish(`Couldn't use ${a.app}: app control is off on the phone (Profile → Phone assistant).`)
  }
  toast({ title: `Working in ${a.app}…` })
  try {
    let screen = await Phone!.appOpen(a.app ?? '')
    if (__DEV__) console.log('[app task] screen\n' + screen.text)
    for (let i = 0; i < 20; i++) {
      const d = await api<{ action: string; element?: string; value?: string; keys?: string[]; why?: string }>('/phone/step', {
        method: 'POST', json: { goal: a.goal, inputs: a.inputs ?? [], done_when: a.done_when ?? '', steps, screen: screen.text },
      })
      if (['DONE', 'BLOCKED', 'NEEDS_INPUT'].includes(d.action)) {
        toast({ title: d.action === 'DONE' ? `Done in ${a.app}` : `Stopped in ${a.app}`, body: d.why, tone: d.action === 'DONE' ? 'success' : 'error' })
        return finish(`${d.action === 'DONE' ? 'Done' : d.action === 'BLOCKED' ? 'Couldn’t finish' : 'Needs something from you'} in ${screen.app}: ${d.why ?? ''}`
          + (d.action === 'DONE' ? '' : `\nSteps: ${steps.join('; ') || 'none'}`))
      }
      if (d.action === 'KEYS') screen = await Phone!.appKey(String(d.keys?.[0] ?? 'back'))
      else screen = await Phone!.appAct(screen.snapshot ?? '', d.element ?? '', d.action, d.value ?? '')
      // What the text fields show now, so the model sees what each tap did ("125×8"), not just that it tapped.
      const shows = (screen.text ?? '').split('\n').filter((l) => l.includes('] text field ')).map((l) => l.split(' = ')[1]?.replace(/\s*\([^)]*\)\s*$/, '').trim())
        .filter(Boolean).slice(0, 2)
      steps.push(`${d.action.toLowerCase()} ${d.element ?? d.keys?.join(' ') ?? ''}${d.value ? ` "${d.value}"` : ''}: ${screen.did ?? screen.status ?? ''}`
        + `${screen.status === 'stale' ? ` (${screen.why})` : ''}${shows.length ? ` → field shows ${shows.map((x) => `“${x}”`).join(', ')}` : ''}`)
      if (__DEV__) console.log('[app task]', steps[steps.length - 1])
    }
    return finish(`Stopped after 20 steps in ${a.app} without finishing. Steps: ${steps.join('; ')}`)
  } catch (e) {
    toast({ title: `Couldn’t finish in ${a.app}`, body: (e as Error).message, tone: 'error' })
    return finish(`Couldn't finish in ${a.app}: ${(e as Error).message}\nSteps: ${steps.join('; ') || 'none'}`)
  }
}

const DONE = 'tubelight.phone.done'
const FRESH_MS = 3 * 60_000
// The app and assistant panel can both see a delivery. Serialize their storage
// updates so one cannot overwrite the other's receipt or run an action twice.
let deliveries = Promise.resolve()

async function deliver(messages: ChatMessage[]) {
  const head = messages[0]
  const seenKey = `${DONE}.seen.${head.owner_id}.${head.thread_id}`
  const [[, rawDone], [, rawSeen]] = await AsyncStorage.multiGet([DONE, seenKey])
  const legacy = new Set<string>(JSON.parse(rawDone ?? '[]'))
  const { seen = 0, receipts = [] }: { seen?: number; receipts?: [string, number][] } = JSON.parse(rawSeen ?? '{}')
  // Keep every unexpired ID even during bursts. Once a receipt expires the
  // timestamp watermark alone prevents replay on reload or pagination.
  const done = new Map(receipts.filter(([, at]) => Date.now() - at < FRESH_MS))
  let newest = seen
  const pending: ChatMessage[] = []
  for (const m of messages) {
    const at = Date.parse(m.created_at)
    if (!Number.isFinite(at)) continue
    newest = Math.max(newest, at)
    if (m.sender_type !== 'teammate' || !Array.isArray(m.meta?.phone_actions) || !m.meta.phone_actions.length || legacy.has(m.id) || done.has(m.id)) continue
    // Existing history on first install and pages loaded by scrolling are
    // neither new commands nor missed deliveries.
    if (Date.now() - at >= FRESH_MS && (!rawSeen || at <= seen)) continue
    if (Date.now() - at < FRESH_MS) done.set(m.id, at)
    pending.push(m)
  }
  if (!pending.length && newest === seen) return
  // Save before invoking native actions. If persistence fails, fail closed.
  await AsyncStorage.setItem(seenKey, JSON.stringify({ seen: newest, receipts: [...done] }))
  let expired = 0
  for (const m of pending) {
    const actions = m.meta.phone_actions as PhoneAction[]
    if (Date.now() - Date.parse(m.created_at) >= FRESH_MS) expired += actions.length
    else for (const a of actions) runPhoneAction(a, m.thread_id)
  }
  if (expired) toast({
    title: expired === 1 ? 'A phone action expired' : `${expired} phone actions expired`,
    body: 'Actions older than 3 minutes were skipped. Ask again if you still need them.',
    tone: 'warning',
  })
}

export function usePhoneActions(messages: ChatMessage[]) {
  useEffect(() => {
    const saved = messages.filter((m) => !m.local)
    if (!saved.length) return
    deliveries = deliveries.then(() => deliver(saved)).catch(() => {
      toast({ title: 'Couldn’t verify phone actions', body: 'Check your phone storage and try again.', tone: 'warning' })
    })
  }, [messages])
}

/** Made once per phone (agent phone.ensure): the phone's own teammate and chat. */
export async function registerPhone() {
  if (!Phone) return null
  return api<{ teammate_id: string; name: string }>('/phone/register', { method: 'POST', json: { name: Phone.deviceName() } })
}

const SYNCED = 'tubelight.phone.notesSynced'

/** What the phone's teammate can know about it, passed to the server: its status (storage, battery…) and, with
 *  notification access, the notifications since the last sync. */
export async function syncNotifications() {
  if (!Phone) return
  await api('/phone/status', { method: 'POST', json: { status: await Phone.status() } }).catch(() => {})
  if (!Phone.notificationAccess()) return
  const last = Number((await AsyncStorage.getItem(SYNCED).catch(() => null)) ?? 0)
  const items = Phone.recentNotifications(last)
  if (!items.length) return
  await api('/phone/notifications', { method: 'POST', json: { items } })
  await AsyncStorage.setItem(SYNCED, String(Math.max(...items.map((i) => i.at)))).catch(() => {})
}

export function useNotificationSync(signedIn: boolean) {
  useEffect(() => {
    if (!signedIn) return
    syncNotifications().catch(() => {})
    return onReturn(() => { syncNotifications().catch(() => {}) })
  }, [signedIn])
}
