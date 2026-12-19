'use strict'
const $ = selector => document.querySelector(selector)
const token = location.hash.slice(1) || sessionStorage.getItem('session')
history.replaceState(null, '', '/')
if (token) sessionStorage.setItem('session', token)
let people = [], threads = [], selected, model
const drafts = new Map()
const pending = new Set()
const field = $('#compose textarea')
function el(tag, text) {
  const item = document.createElement(tag)
  if (text !== undefined) item.textContent = text
  return item
}
function face(id) {
  const image = el('img')
  image.alt = ''
  const faces = ['glasses', 'hoodie', 'bob', 'cap', 'curly', 'braid', 'cat']
  image.src = '/faces/' + faces[Math.max(0, people.findIndex(p => p.id === id)) % faces.length] + '.png'
  return image
}
async function api(path, data) {
  const res = await fetch('/local/v1/' + path, {
    method: data ? 'POST' : 'GET',
    headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
    body: data ? JSON.stringify(data) : undefined
  })
  if (res.status === 401) throw Error('Session ended. Reopen Tubelight from the launcher.')
  if (!res.ok) throw Error('Could not save or load this chat. Check your entries and try again.')
  return res.json()
}
function error(e) {
  const target = $('dialog[open]') || (document.body.classList.contains('open') ? $('main') : $('aside'))
  const notice = el('p', e.message === 'Failed to fetch' ? 'Connection lost. Restart Tubelight.' : e.message)
  notice.setAttribute('role', 'alert')
  document.querySelectorAll('[role=alert]').forEach(n => n.remove())
  target.prepend(notice)
}
function action(text, fn, id) {
  const b = el('button')
  b.type = 'button'
  if (id) b.append(face(id))
  b.append(el('span', text))
  b.onclick = () => Promise.resolve(fn()).catch(error)
  return b
}
function sidebar() {
  $('#crew').replaceChildren(...people.map(p => action(p.name, () => {
    const dm = threads.find(t => t.kind === 'dm' && t.teammate_ids[0] === p.id)
    return dm ? openChat(dm) : createChat([p.id], p.name)
  }, p.id)))
  $('#chats').replaceChildren(...threads.map(t => {
    const b = action(t.title, () => openChat(t), t.teammate_ids[0])
    if (selected === t.id) b.classList.add('active')
    return b
  }))
}
function empty(title, copy, button) {
  const box = el('div')
  box.className = 'empty'
  box.append(face(threads.find(t => t.id === selected)?.teammate_ids[0]), el('h1', title), el('p', copy))
  if (button) {button.className = 'primary'; box.append(button)}
  $('#feed').replaceChildren(box)
}
function notice() {
  document.body.classList.toggle('working', pending.has(selected))
  $('#compose button').disabled = pending.has(selected)
  $('#notice').textContent = pending.has(selected) ? 'Waiting for a reply…' :
    model ? 'On this computer · ' + model : 'Messages save locally. Connect a local model to get replies.'
}
async function openChat(t) {
  if (selected) drafts.set(selected, field.value)
  selected = t.id
  field.value = drafts.get(t.id) || ''
  document.body.classList.add('open')
  $('#title').textContent = t.title
  $('#compose').hidden = false
  sidebar()
  notice()
  const feed = $('#feed')
  feed.replaceChildren()
  const rows = await api('threads/' + t.id + '/messages')
  if (selected !== t.id) return
  const names = new Map(people.map(p => [p.id, p.name]))
  for (const m of rows) {
    const item = el('article')
    if (m.sender_type === 'user') item.className = 'mine'
    else item.append(el('small', names.get(m.teammate_id)))
    item.append(document.createTextNode(m.text))
    feed.append(item)
  }
  if (!rows.length) empty(t.title, t.teammate_ids.map(id => names.get(id)).join(' · '))
  feed.scrollTop = feed.scrollHeight
}
async function createChat(ids, title) {
  const t = await api('threads', {title: title.slice(0, 200), teammate_ids: ids})
  threads.unshift(t)
  $('#conversation').close()
  await openChat(t)
  field.focus()
}
function showPerson() { $('#person form').reset(); $('#person').showModal() }
$('#add').onclick = showPerson
$('#back').onclick = () => document.body.classList.remove('open')
$('#new').onclick = () => {
  if (!people.length) return showPerson()
  $('#conversation form').reset()
  $('#choices').replaceChildren(...people.map(p => {
    const label = el('label'), input = el('input')
    input.type = 'checkbox'
    input.value = p.id
    label.append(input, face(p.id), document.createTextNode(p.name))
    return label
  }))
  $('#conversation').showModal()
}
for (const b of document.querySelectorAll('.cancel')) b.onclick = () => b.closest('dialog').close()
function submit(selector, fn) {
  $(selector).onsubmit = async event => {
    event.preventDefault()
    const btn = event.target.querySelector('.primary')
    if (btn.disabled) return
    btn.disabled = true
    try { await fn(new FormData(event.target)) }
    catch (err) { error(err) }
    finally { btn.disabled = selector === '#compose' && pending.has(selected) }
  }
}
submit('#person form', async data => {
  const person = await api('teammates', Object.fromEntries(data))
  people.push(person)
  $('#person').close()
  sidebar()
  await createChat([person.id], person.name)
})
submit('#conversation form', async data => {
  const ids = [...document.querySelectorAll('#choices input:checked')].map(n => n.value)
  if (!ids.length || ids.length > 16) throw Error('Choose between 1 and 16 teammates.')
  await createChat(ids, data.get('title').trim() || people.filter(p => ids.includes(p.id)).map(p => p.name).join(', '))
})
const retries = new Map()
submit('#compose', async () => {
  const id = selected, text = field.value.trim()
  if (!text || pending.has(id)) return
  const saved = retries.get(id)
  const body = saved?.text === text ? saved : {text, client_id: crypto.randomUUID()}
  retries.set(id, body)
  pending.add(id)
  notice()
  try {
    const result = await api('threads/' + id + '/messages', body)
    retries.delete(id)
    const t = threads.find(x => x.id === id)
    threads = [t, ...threads.filter(x => x.id !== id)]
    sidebar()
    if (selected !== id) {
      if (drafts.get(id)?.trim() === text) drafts.delete(id)
      return
    }
    if (field.value.trim() === text) field.value = ''
    await openChat(t)
    if (result.provider_status === 'error') throw Error('Saved locally. The model could not reply.')
  } finally { pending.delete(id); notice() }
})
field.onkeydown = event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    $('#compose').requestSubmit()
  }
}
function renderModel() {
  $('#model').textContent = model || 'Choose local model'
}
$('#model').onclick = async () => {
  const select = $('#models select')
  select.replaceChildren(new Option('Save messages only', ''))
  if (model) select.add(new Option(model, model, true, true))
  $('#models').showModal()
  $('#modelHint').textContent = 'Looking for installed models…'
  try {
    const choices = await api('models')
    for (const name of choices) if (name !== model) select.add(new Option(name, name))
    $('#modelHint').textContent = choices.length ? '' : 'Install a model in Ollama first.'
  } catch {
    $('#modelHint').textContent = 'No local endpoint found. Start Ollama and reopen this menu.'
  }
}
submit('#models form', async data => {
  const result = await api('model', {model: data.get('model')})
  model = result.model
  renderModel()
  $('#models').close()
  if (selected) notice()
})
async function boot() {
  const [crew, chats, status] = await Promise.all(['teammates', 'threads', 'status'].map(path => api(path)))
  people = crew
  threads = chats
  model = status.model
  renderModel()
  sidebar()
  if (threads.length) await openChat(threads[0])
  else empty('Your first teammate', 'Give them a name and a role. Your chats stay on this computer.', action('Create teammate', showPerson))
}
boot().catch(error)

async function libraryRequest(path, options) {
  const res = await fetch('/local/v1/' + path, {...options, headers: {
    Authorization: 'Bearer ' + token, ...options.headers
  }})
  if (!res.ok) throw Error(res.status === 413 ? 'Choose a file up to 16 MiB.' : 'Could not update your library.')
  return res
}
async function library(kind) {
  const isTask = kind === 'tasks'
  const dialog = $('#library')
  $('#heading').textContent = isTask ? 'To-dos' : 'Vault'
  $('#fileform').hidden = isTask
  $('#taskform').hidden = !isTask
  $('#items').replaceChildren()
  if (!dialog.open) dialog.showModal()
  const rows = await api(kind)
  if (!dialog.open || $('#taskform').hidden === isTask) return
  const items = $('#items')
  if (!rows.length) items.append(el('p', isTask ? 'No to-dos yet.' : 'Your files stay on this computer.'))
  for (const row of rows) {
    if (isTask) {
      const label = el('label'), input = el('input')
      input.type = 'checkbox'
      input.checked = !!row.done
      input.onchange = async () => {
        input.disabled = true
        try {
          await libraryRequest('tasks/' + row.id, {method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify({done:input.checked})})
          await library(kind)
        } catch (e) { input.checked = !input.checked; input.disabled = false; error(e) }
      }
      label.append(input, document.createTextNode(row.text))
      items.append(label)
    } else {
      const line = el('div')
      line.append(action(row.name, async () => {
        const res = await libraryRequest('files/' + row.id, {})
        const link = el('a')
        link.href = URL.createObjectURL(await res.blob())
        link.download = row.name
        link.click()
        setTimeout(() => URL.revokeObjectURL(link.href), 30000)
      }), el('small', Math.ceil(row.size / 1024) + ' KB'), action('Remove', async () => {
        if (!confirm('Remove ' + row.name + ' from the local Vault?')) return
        await libraryRequest('files/' + row.id, {method:'DELETE'})
        await library(kind)
      }))
      items.append(line)
    }
  }
}
for (const kind of ['tasks','files']) $('#' + kind).onclick = () => library(kind).catch(error)
submit('#taskform', async data => {
  await api('tasks', {text:data.get('text')})
  $('#taskform').reset()
  await library('tasks')
})
submit('#fileform', async () => {
  const file = $('#fileform input').files[0]
  if (file.size > 16 * 1024 * 1024) throw Error('Choose a file up to 16 MiB.')
  await libraryRequest('files?name=' + encodeURIComponent(file.name), {method:'POST',body:file})
  $('#fileform').reset()
  await library('files')
})
