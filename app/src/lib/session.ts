import type { Session } from '@supabase/supabase-js'
import { useEffect, useState } from 'react'

import { auth, portable, supabase } from '@/lib/supabase'

/** Current server session. `ready` is false until the stored session has been read. */
export function useSession() {
  const [session, setSession] = useState<Session | null>(null)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    auth.getSession().then(({ data }) => { setSession(data.session); setReady(true) })
    const { data } = auth.onAuthStateChange((_e, s) => {
      setSession(s)
      if (!portable && s) supabase.realtime.setAuth(s.access_token)
    })
    return () => data.subscription.unsubscribe()
  }, [])
  return { session, ready }
}
