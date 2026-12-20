const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

const source = fs.readFileSync(require.resolve('../src/lib/oidc.ts'), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
} }).outputText

function fixture() {
  const issuer = 'https://login.example/realm'
  const server = { id: 'instance', origin: 'https://app.example', authUrl: issuer,
    oidc: { clientId: 'mobile', scope: 'openid tubelight' } }
  const store = new Map()
  const tokens = { accessToken: 'access', refreshToken: 'refresh', issuedAt: Date.now() / 1000 }
  const f = { owner: 'alice', server, store, state: 'nonce', refreshes: 0, endpoint: issuer + '/token' }
  const modules = {
    './server-discovery': { discover: async () => f.server },
    'expo-secure-store': { getItem: k => store.get(k), setItem: (k,v) => store.set(k,v), deleteItemAsync: async k => store.delete(k) },
    'expo-auth-session': {
      AuthRequest: class {
        constructor(options) {
          assert.equal(options.usePKCE, true)
          assert.equal(options.redirectUri, 'tubelight://oidc')
          this.state = 'nonce'
          this.codeVerifier = 'verifier'
        }
        async promptAsync() {
          return { type: 'success', url: 'tubelight://oidc?code=x', params: { state: f.state, code: 'x' } }
        }
      },
      exchangeCodeAsync: async params => {
        assert.equal(params.extraParams.code_verifier, 'verifier')
        return tokens
      },
      refreshAsync: async params => {
        f.refreshes++
        assert.equal(params.refreshToken, 'refresh')
        await f.wait
        return { ...tokens, refreshToken: 'rotated' }
      },
      revokeAsync: async params => { f.revoked = params.token },
      TokenTypeHint: { RefreshToken: 'refresh_token' },
    },
  }
  const exports = {}
  vm.runInNewContext(js, { exports, URL, require: name => modules[name], fetch: async (url, init) => {
    assert.equal(init.redirect, 'error')
    if (url === issuer + '/.well-known/openid-configuration') {
      return { ok: true, json: async () => ({ issuer, authorization_endpoint: issuer + '/login',
        token_endpoint: f.endpoint, revocation_endpoint: issuer + '/revoke' }) }
    }
    assert.equal(url, server.origin + '/v1/session')
    assert.equal(init.headers.Authorization, 'Bearer access')
    assert.equal(init.headers['X-Tubelight-Instance'], server.id)
    return { ok: true, json: async () => ({ id: f.owner }) }
  } })
  f.open = () => exports.portableSession(server)
  return f
}

test('portable login restores once, rotates the refresh token and revokes it on logout', async () => {
  const f = fixture()
  await f.open().login()
  assert.equal([...f.store.values()][0].includes('access'), false)
  const auth = f.open()
  const sessions = await Promise.all([auth.getSession(), auth.getSession()])
  assert.equal(f.refreshes, 1)
  for (const s of sessions) assert.equal(s.data.session.user.id, 'alice')
  await auth.signOut()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(f.revoked, 'rotated')
  assert.equal(f.store.size, 0)
  assert.equal((await auth.getSession()).data.session, null)
})

test('changed installation, untrusted token endpoint and wrong OAuth state fail closed', async () => {
  const f = fixture()
  f.state = 'other'
  await assert.rejects(f.open().login(), /verified/)
  f.endpoint = 'https://elsewhere.example/token'
  await assert.rejects(f.open().login(), /endpoint/)
  f.server = { ...f.server, id: 'other' }
  await assert.rejects(f.open().login(), /Server changed/)
  assert.equal(f.store.size, 0)
})

test('restored credentials cannot silently switch owners', async () => {
  const f = fixture()
  await f.open().login()
  f.owner = 'bob'
  assert.equal((await f.open().getSession()).data.session, null)
})

test('logout wins over a late refresh', async () => {
  const f = fixture()
  await f.open().login()
  const auth = f.open()
  const gate = Promise.withResolvers()
  f.wait = gate.promise
  const pending = auth.getSession()
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(f.refreshes, 1)
  await auth.signOut()
  gate.resolve()
  assert.equal((await pending).data.session, null)
  assert.equal(f.store.size, 0)
})

test('portable startup isolates legacy reads and never registers hosted token refresh', async () => {
  const selected = fixture().server
  const portable = {}
  const modules = {
    './server': { selected },
    './oidc': { portableSession: () => portable },
    '@supabase/supabase-js': require('@supabase/supabase-js'),
    'react-native': { Platform: { OS: 'android' }, AppState: { addEventListener: () => assert.fail('hosted refresh') } },
  }
  const source = fs.readFileSync(require.resolve('../src/lib/supabase.ts'), 'utf8')
  const exports = {}
  vm.runInNewContext(ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
  } }).outputText, { exports, Response, require: name => modules[name] ?? {} })
  assert.equal(exports.auth, portable)
  const { error } = await exports.supabase.from('profiles').select('id')
  assert.match(error.message, /Hosted storage unavailable/)
})

test('a rejected session is forgotten, but stale responses cannot clear a newer login', async () => {
  const f = fixture()
  const auth = f.open()
  await auth.login()
  const old = (await auth.getSession()).data.session
  await auth.login()
  const current = (await auth.getSession()).data.session
  await auth.invalidate(old)
  assert.equal((await auth.getSession()).data.session, current)
  await auth.invalidate(current)
  assert.equal((await auth.getSession()).data.session, null)
  assert.equal((await f.open().getSession()).data.session, null)
})
