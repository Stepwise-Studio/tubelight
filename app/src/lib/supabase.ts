import 'react-native-url-polyfill/auto'
import AsyncStorage from '@react-native-async-storage/async-storage'
import { createClient } from '@supabase/supabase-js'
import { AppState, Platform } from 'react-native'

import { selected } from './server'
export { selected }
export const supabase = createClient(
  selected?.authUrl ?? process.env.EXPO_PUBLIC_SUPABASE_URL!,
  selected?.publicKey ?? process.env.EXPO_PUBLIC_SUPABASE_ANON_KEY!,
  {
    auth: {
      storage: AsyncStorage,
      ...(selected ? { storageKey: 'tl.session.' + encodeURIComponent(selected.origin + '/' + selected.id + '/' + selected.authUrl) } : {}),
      autoRefreshToken: true,
      persistSession: true,
      detectSessionInUrl: false,
      flowType: 'pkce', // Google sign-in returns a code to the app
    },
  },
)

// Refresh tokens only while the app is foregrounded (Supabase's recommended RN setup).
if (Platform.OS !== 'web') {
  AppState.addEventListener('change', (state) => {
    if (state === 'active') supabase.auth.startAutoRefresh()
    else supabase.auth.stopAutoRefresh()
  })
}
