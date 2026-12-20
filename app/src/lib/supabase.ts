import 'react-native-url-polyfill/auto'
import AsyncStorage from '@react-native-async-storage/async-storage'
import { createClient } from '@supabase/supabase-js'
import { AppState, Platform } from 'react-native'

import { portableSession } from './oidc'
import { selected } from './server'
export { selected }
export const portable = selected?.oidc ? portableSession(selected) : null

// Legacy table calls must fail locally on portable servers. Never attach a
// hosted session or send the portable access token to a Supabase endpoint.
export const supabase = createClient(
  portable ? 'https://disabled.invalid' : selected?.authUrl ?? process.env.EXPO_PUBLIC_SUPABASE_URL!,
  portable ? 'disabled' : selected?.publicKey ?? process.env.EXPO_PUBLIC_SUPABASE_ANON_KEY!,
  {
    ...(portable ? { global: { fetch: async () => new Response(JSON.stringify({ message: 'Hosted storage unavailable' }), { status: 501 }) } } : {}),
    auth: {
      storage: AsyncStorage,
      ...(selected ? { storageKey: 'tl.session.' + encodeURIComponent(selected.origin + '/' + selected.id + '/' + selected.authUrl) } : {}),
      autoRefreshToken: !portable,
      persistSession: !portable,
      detectSessionInUrl: false,
      flowType: 'pkce', // Google sign-in returns a code to the app
    },
  },
)

export const auth = portable ?? supabase.auth

if (!portable && Platform.OS !== 'web') {
  AppState.addEventListener('change', (state) => {
    if (state === 'active') supabase.auth.startAutoRefresh()
    else supabase.auth.stopAutoRefresh()
  })
}
