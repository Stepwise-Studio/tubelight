const { test } = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const ts = require('typescript')
const js = ts.transpileModule(fs.readFileSync(require.resolve('../src/lib/server-discovery.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const info = { api_versions: [1], instance_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
  auth: { mode: 'supabase', url: 'https://login.example', public_key: 'sb_publishable_fixture' } }
function client(response) {
  const exports = {}
  vm.runInNewContext(js, { exports, URL, AbortController, setTimeout, clearTimeout,
    fetch: async (url, options) => {
      assert.equal(options.credentials, 'omit')
      assert.equal(options.redirect, 'error')
      assert.equal(options.headers, undefined)
      return Response.json(response)
    } })
  return exports.discover
}
test('discover two independent installations without sending a session', async () => {
  const a = await client(info)('https://one.example/')
  const b = await client({ ...info, instance_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb' })('https://two.example')
  assert.notEqual(a.id, b.id)
  assert.equal(a.origin, 'https://one.example')
  assert.equal(b.authUrl, 'https://login.example')
})
test('reject unsafe addresses, incompatible versions and unsupported auth', async () => {
  for (const url of ['http://server.example', 'https://me@server.example', 'https://server.example/path']) {
    await assert.rejects(client(info)(url), /HTTPS/)
  }
  await assert.rejects(client({ ...info, api_versions: [2] })('https://one.example'), /update/)
  await assert.rejects(client({ ...info, instance_id: null })('https://one.example'), /installation ID/)
  await assert.rejects(client({ ...info, auth: { mode: 'introspection' } })('https://one.example'), /sign-in method/)
})
