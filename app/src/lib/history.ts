import { ApiError, api } from '@/lib/api'
import { supabase } from '@/lib/supabase'
import type { Message } from '@/lib/types'

export const PAGE = 50
type Page = { messages: Message[]; next_cursor: string | null }

export async function messagePage(threadId: string, cursor?: string): Promise<Page> {
  const suffix = cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''
  try {
    return await api<Page>(`/v1/threads/${encodeURIComponent(threadId)}/messages?limit=${PAGE}${suffix}`)
  } catch (e) {
    // Only FastAPI's missing-route response indicates an old server. Never
    // reinterpret an ownership error, invalid cursor or outage as a legacy API.
    if (!(e instanceof ApiError && e.status === 404 && e.message === 'Not Found')) throw e
  }
  let query = supabase.from('messages').select('*').eq('thread_id', threadId)
    .order('created_at', { ascending: false }).order('id', { ascending: false }).limit(PAGE + 1)
  if (cursor) {
    const [at, id] = cursor.split('|')
    query = query.or(`created_at.lt.${at},and(created_at.eq.${at},id.lt.${id})`)
  }
  const { data, error } = await query
  if (error) throw error
  const messages = (data as Message[]).slice(0, PAGE)
  const last = messages.at(-1)
  return { messages, next_cursor: last && data.length > PAGE ? `${last.created_at}|${last.id}` : null }
}

export async function markThreadRead(threadId: string, through: string): Promise<void> {
  try {
    await api(`/v1/threads/${encodeURIComponent(threadId)}/read`, { method: 'PUT', json: { through } })
    return
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 404 && e.message === 'Not Found')) throw e
  }
  const { error } = await supabase.from('threads').update({ last_read_at: through })
    .eq('id', threadId).lt('last_read_at', through)
  if (error) throw error
}
