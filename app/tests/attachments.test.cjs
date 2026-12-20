const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

function setup(response, changeAccount = false) {
  const calls = [], storage = []
  let uid = 'alice'
  const supabase = {
    auth: { getSession: async () => ({ data: { session: { user: { id: uid }, access_token: 'test' } } }) },
    storage: { from: () => ({
      upload: async path => { storage.push(path); return {} },
      createSignedUrl: async path => { storage.push(path); return { data: { signedUrl: 'legacy' } } },
    }) },
  }
  const context = { Headers, __DEV__: false, process: { env: {} },
    require: name => name === './api' ? api : { supabase, auth: supabase.auth },
    fetch: async (path, init) => {
      if (path === 'file:///draft') {
        if (changeAccount) uid = 'bob'
        return new Response('abc')
      }
      calls.push({ path, init })
      return response.clone()
    } }
  function load(file) {
    const source = fs.readFileSync(require.resolve('../src/lib/' + file + '.ts'), 'utf8')
    const js = ts.transpileModule(source, { compilerOptions: {
      module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
    } }).outputText
    const exports = {}
    vm.runInNewContext(js, { ...context, exports })
    return exports
  }
  const api = load('api')
  return { ...load('attachments'), calls, storage }
}

const draft = { name: 'hello & bye.txt', uri: 'file:///draft', mime: 'text/plain', width: 52 }

test('upload binary bytes under the same account and keep display metadata', async () => {
  const app = setup(Response.json({ path: 'alice/key', name: 'safe.txt', size: 3 }))
  const file = await app.upload(draft)
  assert.equal(file.width, 52)
  assert.equal(file.name, draft.name)
  assert.equal(new URL(app.calls[0].path).searchParams.get('name'), draft.name)
  assert.equal(Buffer.from(app.calls[0].init.body).toString(), 'abc')
  assert.equal(app.storage.length, 0)
  const switched = setup(Response.json({}), true)
  await assert.rejects(switched.upload(draft), { status: 401 })
  assert.equal(switched.calls.length, 0)
})

test('only missing routes use legacy storage', async () => {
  const old = setup(Response.json({ detail: 'Not Found' }, { status: 404 }))
  await old.upload(draft)
  assert.equal(await old.attachmentUrl('alice/key'), 'legacy')
  assert.equal(old.storage.length, 2)
  for (const status of [401, 403, 404, 413, 502]) {
    const app = setup(Response.json({ detail: 'File unavailable' }, { status }))
    await assert.rejects(app.upload(draft), { status })
    await assert.rejects(app.attachmentUrl('alice/key'), { status })
    assert.equal(app.storage.length, 0)
  }
})

test('relative file tickets resolve against the service and carry no account token', async () => {
  const app = setup(Response.json({ url: '/v1/attachments/content/temp' }))
  assert.equal(await app.attachmentUrl('alice/key', 'note.txt'), 'http://localhost:8787/v1/attachments/content/temp')
  assert.deepEqual(JSON.parse(app.calls[0].init.body), { path: 'alice/key', download: 'note.txt' })
})
