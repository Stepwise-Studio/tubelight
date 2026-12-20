import type { AuthChangeEvent, Session } from '@supabase/supabase-js'
import { AuthRequest, exchangeCodeAsync, refreshAsync, revokeAsync, TokenTypeHint, type TokenResponse } from 'expo-auth-session'
import * as SecureStore from 'expo-secure-store'

import { discover, type Server } from './server-discovery'

const redirectUri = 'tubelight://oidc'

async function metadata(server: Server) {
  const current = await discover(server.origin)
  if (!server.oidc || current.authUrl !== server.authUrl || current.id !== server.id ||
      current.oidc?.clientId !== server.oidc.clientId) throw new Error('Server changed. Reconnect to sign in.')
  const issuer = server.authUrl
  const response = await fetch(issuer + '/.well-known/openid-configuration', { credentials: 'omit', redirect: 'error' })
  if (!response.ok || response.redirected) throw new Error('Couldn’t reach the sign-in service.')
  const data = await response.json()
  if (data.issuer !== issuer) throw new Error('The sign-in address changed.')
  function endpoint(value: string) {
    const url = new URL(value)
    if (url.origin !== new URL(issuer).origin || url.username || url.password || url.hash) {
      throw new Error('Unexpected sign-in endpoint.')
    }
    return url.href
  }
  return { authorizationEndpoint: endpoint(data.authorization_endpoint), tokenEndpoint: endpoint(data.token_endpoint),
    revocationEndpoint: data.revocation_endpoint ? endpoint(data.revocation_endpoint) : undefined }
}

export function portableSession(server: Server) {
  const { clientId, scope } = server.oidc!
  const key = 'tl.oidc.' + server.id
  const binding = JSON.stringify([server.origin, server.authUrl, clientId])
  let session: Session | null = null
  let loading: Promise<void> | undefined
  let generation = 0
  const listeners = new Set<(event: AuthChangeEvent, value: Session | null) => void>()
  function publish(event: AuthChangeEvent, value: Session | null) {
    session = value
    listeners.forEach(listener => listener(event, value))
  }
  async function accept(tokens: TokenResponse, version: number, oldRefresh?: string) {
    const response = await fetch(server.origin + '/v1/session', { credentials: 'omit', redirect: 'error',
      headers: { Authorization: 'Bearer ' + tokens.accessToken, 'X-Tubelight-Instance': server.id } })
    if (!response.ok || response.redirected) throw new Error('This account cannot access this server.')
    const { id } = await response.json()
    if (typeof id !== 'string' || !id) throw new Error('The server didn’t return an account.')
    if (version !== generation) return
    const refresh = tokens.refreshToken ?? oldRefresh
    if (refresh) SecureStore.setItem(key, JSON.stringify({ binding, refresh, id }))
    else await SecureStore.deleteItemAsync(key)
    if (version !== generation) return
    const ttl = tokens.expiresIn ?? 300
    publish('SIGNED_IN', { access_token: tokens.accessToken, token_type: 'bearer', expires_in: ttl,
      expires_at: tokens.issuedAt + ttl, refresh_token: '',
      user: { id, app_metadata: {}, user_metadata: {}, aud: server.oidc!.clientId, created_at: '' } })
  }
  function saved() {
    const raw = SecureStore.getItem(key)
    const item = raw && JSON.parse(raw)
    return item?.binding === binding ? item.refresh as string : undefined
  }
  async function restore(version: number) {
    try {
      const refreshToken = saved()
      if (!refreshToken) return
      const info = await metadata(server)
      if (version !== generation) return
      await accept(await refreshAsync({ clientId, refreshToken }, info), version, refreshToken)
    } catch {
      if (version === generation && session) publish('SIGNED_OUT', null)
    }
  }
  async function getSession() {
    if (!session || (session.expires_at ?? 0) <= Date.now() / 1000 + 30) {
      loading ??= restore(generation).finally(() => { loading = undefined })
      await loading
    }
    return { data: { session }, error: null }
  }
  return {
    async login() {
      const version = ++generation
      const info = await metadata(server)
      const request = new AuthRequest({ clientId, redirectUri, scopes: scope.split(' '), usePKCE: true })
      const result = await request.promptAsync(info)
      if (result.type === 'cancel' || result.type === 'dismiss') return
      if (result.type !== 'success' || !result.url.startsWith(redirectUri + '?') ||
          result.params.state !== request.state || !result.params.code || !request.codeVerifier) {
        throw new Error('Sign-in couldn’t be verified. Try again.')
      }
      await accept(await exchangeCodeAsync({ clientId, redirectUri, code: result.params.code,
        extraParams: { code_verifier: request.codeVerifier } }, info), version)
    },
    getSession,
    async getUser() { return { data: { user: (await getSession()).data.session?.user ?? null }, error: null } },
    onAuthStateChange(listener: (event: AuthChangeEvent, value: Session | null) => void) {
      listeners.add(listener)
      void getSession().then(() => { if (listeners.has(listener)) listener('INITIAL_SESSION', session) })
      return { data: { subscription: { unsubscribe: () => listeners.delete(listener) } } }
    },
    async signOut() {
      ++generation
      const token = saved()
      await SecureStore.deleteItemAsync(key)
      publish('SIGNED_OUT', null)
      if (token) void metadata(server).then(async info => {
        if (info.revocationEndpoint) await revokeAsync({ clientId, token, tokenTypeHint: TokenTypeHint.RefreshToken }, info)
      }).catch(() => {})
      return { error: null }
    },
    async updateUser() { return { data: { user: null }, error: new Error('Manage this account with your sign-in provider.') } },
  }
}
