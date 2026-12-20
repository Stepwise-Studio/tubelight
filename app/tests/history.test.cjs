// Exercise the actual Android history adapter against both supported response shapes.
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

function history(response, rows = []) {
  const paths = [], calls = [], requests = []
  const query = {}
  for (const name of ['from', 'select', 'eq', 'order', 'limit', 'or', 'update', 'lt']) {
    query[name] = (...args) => { calls.push([name, ...args]); return query }
  }
  query.data = rows
  const context = { exports: {}, Headers, __DEV__: false, process: { env: {} },
    fetch: async (path, init) => { requests.push(init); paths.push(path); return response },
    require: name => name === '@/lib/api' ? api : name === './tubelight-v1' ? client : { supabase: query, auth: query.auth } }
  query.auth = { getSession: async () => ({ data: { session: null } }) }
  function load(file) {
    const source = fs.readFileSync(require.resolve('../src/lib/' + file + '.ts'), 'utf8')
    const js = ts.transpileModule(source, { compilerOptions: {
      module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
    } }).outputText
    const exports = {}
    vm.runInNewContext(js, { ...context, exports })
    return exports
  }
  const client = load('tubelight-v1')
  const api = load('api')
  return { ...load('history'), calls, paths, requests }
}

test('v1 history preserves a timestamp offset and opaque cursor across the wire', async () => {
  const cursor = '2026-09-01T10:00:00+05:30|row-50'
  const page = { messages: [{ id: 'older' }], next_cursor: null }
  const h = history(Response.json(page))
  assert.deepEqual(await h.messagePage('a/b', cursor), page)
  const url = new URL(h.paths[0])
  assert.equal(url.pathname, '/v1/threads/a%2Fb/messages')
  assert.equal(url.searchParams.get('cursor'), cursor)
  assert.equal(url.searchParams.get('limit'), String(h.PAGE))
  assert.equal(h.calls.length, 0)
})

test('only a missing route falls back to the legacy read with a stable page boundary', async () => {
  const rows = Array.from({ length: 51 }, (_, i) => ({ created_at: '2026-09-01T10:00:00Z', id: String(99-i) }))
  const h = history(Response.json({ detail: 'Not Found' }, { status: 404 }), rows)
  const page = await h.messagePage('chat', '2026-09-01T10:00:00Z|100')
  assert.equal(page.messages.length, 50)
  assert.equal(page.next_cursor, '2026-09-01T10:00:00Z|50')
  assert.deepEqual(h.calls.filter(c => c[0] === 'order').map(c => c[1]), ['created_at', 'id'])
  assert.ok(h.calls.some(c => c[0] === 'or' && c[1].includes('id.lt.100')))
})

test('ownership, cursor and service errors never trigger the legacy query', async () => {
  for (const status of [400, 401, 403, 404, 500]) {
    const h = history(Response.json({ detail: 'Thread unavailable' }, { status }))
    await assert.rejects(h.messagePage('chat'), { status })
    assert.equal(h.calls.length, 0)
  }
})

test('read receipts use the displayed timestamp and only fall back on a missing route', async () => {
  const through = '2026-12-18T03:00:00+05:30'
  const h = history(Response.json({ ok: true }))
  await h.markThreadRead('dm:one', through)
  assert.equal(new URL(h.paths[0]).pathname, '/v1/threads/dm%3Aone/read')
  assert.equal(h.requests[0].method, 'PUT')
  assert.deepEqual(JSON.parse(h.requests[0].body), { through })
  assert.equal(h.calls.length, 0)
  const old = history(Response.json({ detail: 'Not Found' }, { status: 404 }))
  await old.markThreadRead('dm:one', through)
  assert.deepEqual(old.calls.at(-1), ['lt', 'last_read_at', through])
  for (const status of [401, 403, 404, 500]) {
    const denied = history(Response.json({ detail: 'Conversation unavailable' }, { status }))
    await assert.rejects(denied.markThreadRead('dm:one', through), { status })
    assert.equal(denied.calls.length, 0)
  }
})
