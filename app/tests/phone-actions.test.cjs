// node --test tests/phone-actions.test.cjs. No native module or device required.
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')

const source = ts.transpileModule(fs.readFileSync(require.resolve('../src/lib/phone.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText

function harness() {
  const store = new Map()
  const alerts = []
  const actions = []
  let now = Date.parse('2026-01-01T12:00:00Z')
  const storage = {
    multiGet: async (keys) => keys.map((k) => [k, store.get(k) ?? null]),
    setItem: async (k, v) => store.set(k, v),
  }
  function boot() {
    const exports = {}
    const modules = {
      '@react-native-async-storage/async-storage': storage,
      react: { useEffect: (fn) => fn() },
      '../../modules/phone': { Phone: { act: (a) => { actions.push(a); return 'OK' } } },
      '@/ui': { toast: (t) => alerts.push(t) },
    }
    vm.runInNewContext(source, { exports, require: (key) => modules[key], Date: { now: () => now, parse: Date.parse } })
    return exports.usePhoneActions
  }
  const message = (id, seconds) => ({
    id, owner_id: 'u', thread_id: 't', sender_type: 'teammate',
    created_at: new Date(now - seconds * 1000).toISOString(), meta: { phone_actions: [{ action: 'photo' }] },
  })
  return { boot, message, storage, actions, alerts, advance: (seconds) => { now += seconds * 1000 } }
}
const tick = () => new Promise((resolve) => setImmediate(resolve))

test('initial history and old pages stay silent, late deliveries expire once across roots and restarts', async () => {
  const { boot, message, actions, alerts } = harness()
  const hook = boot()
  hook([message('baseline', 600)])
  await tick()
  assert.equal(alerts.length, 0)
  const rows = [message('boundary', 180), message('late', 240), message('history', 900)]
  hook(rows)
  hook(rows)
  await tick()
  boot()(rows)
  await tick()
  assert.equal(actions.length, 0)
  assert.deepEqual(alerts.map((a) => a.title), ['2 phone actions expired'])
})

test('fresh actions execute once and never generate an expiry warning later', async () => {
  const { boot, message, actions, alerts, advance } = harness()
  const rows = [message('new', 1)]
  const hook = boot()
  hook(rows)
  hook(rows)
  await tick()
  boot()(rows)
  await tick()
  advance(200)
  boot()(rows)
  await tick()
  assert.equal(actions.length, 1)
  assert.equal(alerts.length, 1)
  assert.equal(alerts[0].tone, 'success')
})

test('recheck freshness after persistence and never execute if receipts cannot be written', async () => {
  const { boot, message, storage, actions, alerts, advance } = harness()
  storage.setItem = async () => advance(2)
  boot()([message('near', 179)])
  await tick()
  assert.equal(alerts[0].title, 'A phone action expired')
  storage.setItem = async () => { throw new Error('full') }
  boot()([message('unrecorded', 1)])
  await tick()
  assert.equal(actions.length, 0)
  assert.equal(alerts[1].tone, 'warning')
})
