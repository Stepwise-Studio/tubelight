const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

function phone(storage, url = 'https://one.test', selected, discover, portable) {
  let listener, session, respond = () => Response.json({ message: { id: 'sent' } })
  const requests = []
  const auth = {
    onAuthStateChange(cb) { listener = cb },
    async getSession() { return { data: { session } } },
  }
  const modules = {
    supabase: { auth, selected, portable }, 'server-discovery': { discover },
    'react-native': { AppState: { addEventListener() {} } },
    'app-state': { onReturn() {} }, react: { useSyncExternalStore: (_, get) => get(), useEffect() {} },
    ui: {}, 'expo-crypto': { randomUUID: () => 'one' },
    'async-storage': { __esModule: true, default: {
      async getItem(key) { return storage.get(key) },
      async setItem(key, value) { storage.set(key, value) },
      async multiGet(keys) { return keys.map(k => [k, storage.get(k)]) },
      async multiSet(rows) { for (const [k, v] of rows) storage.set(k, v) },
    } },
  }
  for (const name of ['account-scope', 'api', 'outbox', 'offline-list', 'vault']) {
    const src = fs.readFileSync(require.resolve('../src/lib/' + name + '.ts'), 'utf8')
    const code = ts.transpileModule(src, { compilerOptions: {
      module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
    } }).outputText
    const exports = modules[name] = {}
    vm.runInNewContext(code, { exports, Headers, __DEV__: false, process: { env: { EXPO_PUBLIC_AGENT_URL: url } },
      require: path => modules[path.split('/').at(-1)], setTimeout() {}, clearTimeout() {},
      fetch: async (path, init) => { requests.push([path, init.headers.get('Authorization'), init.headers.get('X-Tubelight-Instance')]); return respond() } })
  }
  return { api: modules.api.api, ...modules.outbox, ...modules['account-scope'], ...modules['offline-list'], ...modules.vault, requests,
    respond(fn) { respond = fn },
    login(id) { session = id ? { user: { id }, access_token: id } : null; listener('session', session) },
  }
}
const tick = () => new Promise(resolve => setImmediate(resolve))
const msg = owner => ({ local: { id: 'one', thread_id: 'chat', owner_id: owner, meta: {} }, mentions: [] })

test('pending messages stay with their account and installation, including cold startup', async () => {
  const storage = new Map([['tl.outbox', JSON.stringify([msg('a')])]])
  const a = phone(storage)
  a.login('a')
  await tick()
  assert.equal(a.requests.length, 0)
  await a.enqueue(msg('a'))
  a.login(null)
  a.login('b')
  await tick()
  assert.equal((await a.queuedFor('chat', 'b')).length, 0)
  await assert.rejects(a.send(msg('a')), { status: 401 })
  assert.equal(a.requests.length, 0)
  const other = phone(storage, 'https://two.test')
  other.login('a')
  await tick()
  assert.equal(other.requests.length, 0)
  const restart = phone(storage)
  restart.login('a')
  await tick()
  assert.equal(restart.requests.length, 1)
  assert.equal(restart.requests[0][1], 'Bearer a')
  assert.equal(storage.get('tl.outbox'), JSON.stringify([msg('a')]))
})

test('late success cannot dequeue or notify the next account', async () => {
  const h = phone(new Map())
  const events = []
  h.onOutbox(e => events.push(e))
  h.login('a')
  await tick()
  await h.enqueue(msg('a'))
  const deferred = Promise.withResolvers()
  h.respond(() => deferred.promise)
  const pending = h.flush()
  await tick()
  h.login('b')
  await tick()
  await h.enqueue(msg('b'))
  deferred.resolve(Response.json({ message: { id: 'sent' } }))
  await pending
  assert.equal(events.length, 0)
  assert.equal((await h.queuedFor('chat', 'b')).length, 1)
})

test('offline lists and Vault metadata clear on logout and ignore stale requests', async () => {
  const h = phone(new Map())
  const list = h.offlineList({ path: '/tasks', key: 'tasks', field: 'tasks', sort: a => a })
  h.login('a')
  h.respond(() => Response.json({ tasks: [{ id: 'a' }], items: [{ id: 'file' }] }))
  await Promise.all([list.sync(), h.refreshVault()])
  assert.equal(list.get().rows[0].id, 'a')
  assert.equal(h.useVault().items[0].id, 'file')
  const deferred = Promise.withResolvers()
  h.respond(async () => (await deferred.promise).clone())
  const stale = Promise.all([list.sync(), h.refreshVault()])
  await tick()
  h.login(null)
  h.login('b')
  deferred.resolve(Response.json({ tasks: [{ id: 'old' }], items: [{ id: 'old' }] }))
  await stale
  assert.equal(list.get().rows, null)
  assert.equal(h.useVault().items, null)
})

test('pending offline task edits are replayed only by their original account', async () => {
  const h = phone(new Map())
  const list = h.offlineList({ path: '/tasks', key: 'tasks', field: 'tasks', sort: a => a })
  h.login('a')
  h.respond(() => { throw new Error('offline') })
  list.add({ text: 'private' })
  await list.sync()
  assert.equal(list.get().unsynced, 1)
  h.login('b')
  h.respond(() => Response.json({ tasks: [] }))
  await list.sync()
  assert.equal(list.get().unsynced, 0)
  assert.equal(list.get().rows.length, 0)
  assert.equal(h.requests.length, 2)
  h.login('a')
  await list.sync()
  assert.equal(h.requests.length, 4)
  assert.equal(h.requests[2][1], 'Bearer a')
  assert.equal(list.get().unsynced, 0)
})

test('a replacement at the same URL cannot receive queued messages or the old token', async () => {
  const storage = new Map()
  const server = { origin: 'https://one.test', id: 'original', authUrl: 'https://auth.test' }
  const replacement = { ...server, id: 'replacement' }
  let current = replacement
  const h = phone(storage, server.origin, server, async () => current)
  h.login('a')
  await h.enqueue(msg('a'))
  await h.flush()
  assert.equal(h.requests.length, 0)
  assert.equal((await h.queuedFor('chat', 'a')).length, 1)
  const other = phone(storage, server.origin, replacement, async () => replacement)
  other.login('a')
  await tick()
  assert.equal(other.requests.length, 0)
  current = server
  h.respond(() => Response.json({ detail: 'changed' }, { status: 503 }))
  await h.flush()
  assert.equal(h.requests[0][2], server.id)
  assert.equal((await h.queuedFor('chat', 'a')).length, 1)
  h.respond(() => Response.json({ message: { id: 'sent' } }))
  await h.flush()
  assert.equal((await h.queuedFor('chat', 'a')).length, 0)
})

test('only a bearer invalid_token challenge invalidates the requesting session', async () => {
  const rejected = []
  const p = phone(new Map(), undefined, undefined, undefined, { invalidate: s => rejected.push(s) })
  p.login('owner')
  await tick()
  for (const [status, challenge] of [[503, ''], [403, ''], [401, 'Basic'], [401, 'Bearer error="invalid_token"']]) {
    p.respond(() => Response.json({}, { status, headers: { 'WWW-Authenticate': challenge } }))
    await assert.rejects(p.api('/v1/session'), { status })
    assert.equal(rejected.length, challenge.startsWith('Bearer') ? 1 : 0)
  }
  assert.equal(rejected[0].user.id, 'owner')
})

test('hosted to portable switch and rollback preserve independent queues for the same owner', async () => {
  const storage = new Map()
  const origin = 'https://one.test'
  const server = { origin, id: 'portable', authUrl: 'https://issuer.test', oidc: { clientId: 'mobile' } }
  const hosted = phone(storage, origin)
  hosted.respond(() => { throw new Error('offline') })
  hosted.login('owner')
  await hosted.enqueue(msg('owner'))
  await hosted.flush()
  hosted.login(null)

  const portable = phone(storage, origin, server, async () => server, {})
  portable.login('owner')
  await tick()
  assert.equal((await portable.queuedFor('chat', 'owner')).length, 0)
  assert.equal(portable.requests.length, 0)
  await portable.api('/v1/session', {}, 'owner')
  assert.deepEqual(portable.requests, [[origin + '/v1/session', 'Bearer owner', server.id]])
  portable.respond(() => { throw new Error('offline') })
  await portable.enqueue(msg('owner'))
  await portable.flush()
  portable.login(null)

  const rollback = phone(storage, origin)
  rollback.login('owner')
  await tick()
  await rollback.flush()
  assert.equal(rollback.requests.length, 1)
  assert.equal(rollback.requests[0][2], null)
  assert.equal((await rollback.queuedFor('chat', 'owner')).length, 0)
  rollback.login(null)
  portable.login('owner')
  await tick()
  assert.equal((await portable.queuedFor('chat', 'owner')).length, 1)
})
