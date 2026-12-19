const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

test('rejoin drops interrupted streams and replays live edits over a delayed snapshot', async () => {
  const requests = [], events = {}, states = []
  let join
  const channel = { on(kind, opts, cb) { events[opts.table ?? opts.event] = cb; return channel } }
  const modules = {
    react: {
      useState(value) {
        const i = states.push(value) - 1
        return [value, update => { states[i] = typeof update === 'function' ? update(states[i]) : update }]
      },
      useCallback: f => f, useRef: current => ({ current }), useEffect: f => f(),
    },
    history: { messagePage() { const p = Promise.withResolvers(); requests.push(p); return p.promise } },
    api: { api: async () => ({ approvals: [{ id: 'a', status: 'pending' }] }) },
    supabase: { supabase: { auth: { getSession: async () => ({ data: {} }) }, channel: () => channel } },
    realtime: { liveChannel(make, cb) { make(); join = cb; return {} } },
    outbox: { flush() {} },
  }
  const source = fs.readFileSync(require.resolve('../src/lib/use-thread.ts'), 'utf8')
  const exports = {}
  vm.runInNewContext(ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
  } }).outputText, { exports, require: name => modules[name.split('/').at(-1)] })
  exports.useThread('chat')
  await new Promise(resolve => setImmediate(resolve))
  events.status({ payload: { run_id: 'old', state: 'writing' } })
  events.delta({ payload: { stream_id: 'old', text: 'partial' } })
  join()
  events.delta({ payload: { stream_id: 'new', text: 'fresh' } })
  events.messages({ eventType: 'INSERT', new: { id: '2', text: 'live' } })
  events.messages({ eventType: 'DELETE', old: { id: '1' } })
  events.approvals({ eventType: 'UPDATE', new: { id: 'a', status: 'approved' } })
  requests[1].resolve({ messages: [{ id: '1' }, { id: '2', text: 'stale' }, { id: '0' }] })
  await new Promise(resolve => setImmediate(resolve))
  requests[0].resolve({ messages: [] })
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(Array.from(states[0], x => x.id), ['2', '0'])
  assert.equal(states[0][0].text, 'live')
  assert.equal(states[5].a.status, 'approved')
  assert.deepEqual(Object.keys(states[6]), [])
  assert.deepEqual(Object.keys(states[7]), ['new'])
})
