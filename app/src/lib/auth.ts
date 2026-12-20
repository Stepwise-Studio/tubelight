// Google sign-in through Supabase (PKCE): Google's account chooser in a secure browser tab, back to tubelight://auth.
// `link` adds Google to the account you're signed in to, so your chats, teammates, memory, to-dos and vault come
// along whichever phone you sign in from.
import * as WebBrowser from 'expo-web-browser'

import { portable, supabase } from '@/lib/supabase'

const redirectTo = 'tubelight://auth'

export async function google(link = false): Promise<boolean> {
  if (portable) throw new Error('Use your server to sign in.')
  const { data, error } = link
    ? await supabase.auth.linkIdentity({ provider: 'google', options: { redirectTo, skipBrowserRedirect: true } })
    : await supabase.auth.signInWithOAuth({ provider: 'google', options: { redirectTo, skipBrowserRedirect: true, queryParams: { prompt: 'select_account' } } })
  if (error) throw new Error(friendly(error.message))
  if (!data?.url) throw new Error('Google sign-in isn’t set up yet.')
  const res = await WebBrowser.openAuthSessionAsync(data.url, redirectTo)
  if (res.type !== 'success') return false
  const url = new URL(res.url)
  const frag = new URLSearchParams(url.hash.slice(1))
  const failed = url.searchParams.get('error_description') ?? frag.get('error_description')
  if (failed) throw new Error(friendly(failed))
  const code = url.searchParams.get('code')
  if (code) {
    const { error: e } = await supabase.auth.exchangeCodeForSession(code)
    if (e) throw new Error(friendly(e.message))
    return true
  }
  return false
}

/** How you can sign in to this account (Google), with the name and picture it carries. */
export async function identities() {
  if (portable) return []
  const { data } = await supabase.auth.getUserIdentities()
  return (data?.identities ?? []).map((i) => {
    const d = i.identity_data ?? {}
    return { provider: i.provider, email: (d.email as string | undefined) ?? null, name: (d.full_name ?? d.name ?? null) as string | null,
      picture: (d.avatar_url ?? d.picture ?? null) as string | null }
  })
}

function friendly(m: string) {
  const s = m.toLowerCase()
  if (s.includes('provider is not enabled') || s.includes('unsupported provider')) return 'Google sign-in isn’t switched on for Tubelight yet.'
  if (s.includes('manual linking')) return 'Linking another sign-in isn’t switched on for Tubelight yet.'
  if (s.includes('already linked') || s.includes('identity is already')) return 'That Google account already belongs to another Tubelight account.'
  return m
}
