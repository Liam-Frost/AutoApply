import { i18n, t as T } from './i18n/catalog'
// Shared UI state and helpers. Views call toast()/run() instead of keeping their own msg/err refs.
import { reactive } from 'vue'
import { asDate, when } from './i18n/format'

export const toasts = reactive([])
let seq = 0

// `more`: { to, link } - somewhere to go from the message ("it is queued" -> the work plan); or { act, link } - one thing
// to do about it ("removed" -> undo). `stay`: it stays until it is closed (or what it offers is done).
export function toast(text, tone = '', more = null) {
  if (!text) return
  const id = ++seq
  toasts.push({ id, text, tone, ...(more || {}) })
  if (!(more && more.stay)) setTimeout(() => dismissToast(id), tone === 'bad' || more ? 9000 : 4500)
}
export function dismissToast(id) {
  const i = toasts.findIndex((t) => t.id === id)
  if (i >= 0) toasts.splice(i, 1)
}

// --- carrying out an action ------------------------------------------------------------------------------------------
// Every button that does something goes through `run`. What it sees to:
// - once is enough: while the action is under way, the button that started it is marked (shown as busy, not to be
//   pressed) and a second press does nothing. An action can also be given a name (`opts.name`), for a state the
//   page shows itself (`busy(name)`) and for actions that more than one button starts.
// - what went wrong is told from what went right and could not be shown: when the action itself fails, that is the
//   message; when it succeeded and reading the page afresh failed, it says so ("done, but ...") - or, where the page
//   keeps its own state of what it reads (data.js), the page says it.
// - work that was queued says so, with the way to where it stands in the queue.
// - the error of a form stays on the form (`opts.form`, shown by <FormError>): a message that is gone in nine seconds
//   is not where "the port is already in use" belongs.
const going = reactive(new Set())
const marked = typeof WeakSet === 'function' ? new WeakSet() : null
export const busy = (name) => going.has(name)
export const formErrors = reactive({})
// What the server refused, in words. The server names a refusal by a code ("consent_changed"); the one table of
// sentences for those codes is `refusal.*` (every code the API raises has one: tests/test_refusal_sentences.py).
// A code without a sentence ("some_code") is never shown as it is: it is said as a general failure. Anything else - a
// sentence, a single word - is said as it came.
export function refusal(message) {
  if (!/^[a-z][a-z0-9_]{2,60}$/.test(message || '')) return message
  for (const key of ['refusal.' + message, 'materialPlan.reason.' + message]) if (i18n.global.te(key, 'en')) return T(key)
  return message.includes('_') ? T('common.failed') : message
}

// the button this call comes out of, when it comes out of a click (window.event is the event being handled)
function pressed() {
  const ev = typeof window !== 'undefined' ? window.event : null
  let el = ev && ev.type === 'click' && ev.target && ev.target.closest ? ev.target.closest('button, .btn, [role=button]') : null
  // an item of a menu: the menu goes with the click - the button that opened it is where the action shows (Menu.vue)
  const menu = el && el.closest ? el.closest('[role=menu][id]') : null
  if (menu && typeof document !== 'undefined') el = document.querySelector(`[aria-controls="${menu.id}"]`) || el
  return el && el.isConnected ? el : null
}
// The button a question was asked from (ask, choose). An action that asks first ("Send this e-mail?") is carried out
// once the answer is given - by then the click is over, window.event is gone, and the button that started it showed
// nothing for as long as the action took (a mail is sent in seconds; pressed again, it was the obvious thing to do).
// The answer hands the action back to that button.
let asked = null      // { el, at }: the button, and when the question was answered yes (0: not, or not yet)
function askedFrom() {
  if (!asked || !asked.at) return null      // (a question still open is not taken by another action)
  const a = asked
  asked = null
  return Date.now() - a.at < 3000 && a.el && a.el.isConnected ? a.el : null
}
function mark(el, on) {
  if (!el || !marked) return
  if (on) { marked.add(el); el.setAttribute('data-busy', ''); el.setAttribute('aria-busy', 'true') } else { marked.delete(el); el.removeAttribute('data-busy'); el.removeAttribute('aria-busy') }
}

// Run an action, show the outcome, then refresh. `ok` may be a string or (result) => string; `after` reads the page
// afresh. `opts`: { name, form }. Resolves to what the action returned, or to false when it did not succeed (what went
// wrong has been shown) or was already under way.
export async function run(fn, ok, after, opts = {}) {
  // (`opts.el`: the element to show it on - null for none, when the page shows the state itself)
  const el = opts.el !== undefined ? opts.el : (askedFrom() || pressed())
  const name = opts.name || ''
  if ((el && marked && marked.has(el)) || (name && going.has(name))) return false
  mark(el, true)
  if (name) going.add(name)
  if (opts.form) delete formErrors[opts.form]
  try {
    let r
    try { r = await fn() } catch (e) {
      const said = refusal(e.message) || T('common.failed')
      if (opts.form) formErrors[opts.form] = said; else toast(said, 'bad')
      // what the page shows may be what is out of date (a card for something that is settled meanwhile): show it afresh
      if (after) await Promise.resolve().then(after).catch(() => {})
      return false
    }
    const text = typeof ok === 'function' ? ok(r) : ok
    if (r && typeof r === 'object' && r.task_id && text) toast(text, '', { to: { path: '/runs', query: { tab: 'plan' } }, link: T('common.seeQueue') })
    else toast(text)
    if (after) {
      try { await after() } catch (e) { toast(T('common.doneButNotRead', { error: e.message || '' }), 'warn') }
    }
    return r === undefined ? true : r
  } finally {
    mark(el, false)
    if (name) going.delete(name)
  }
}

// Confirmation dialog in the product's own style (instead of the browser's confirm()). Resolves to true / false.
// (`choices`: a question with more than yes and no - see choose; `cancel`: what closing it without choosing answers.)
export const dialog = reactive({ open: false, text: '', ok: '', danger: false, resolve: null, choices: null, cancel: false })
export function ask(text, opts = {}) {
  if (dialog.open && dialog.resolve) dialog.resolve(dialog.cancel)
  asked = { el: pressed(), at: 0 }
  const danger = !!opts.danger
  return new Promise((resolve) => Object.assign(dialog, { open: true, text, ok: opts.ok || (danger ? T('common.delete') : T('common.ok')), danger, resolve, choices: null, cancel: false }))
}
// A question with its own answers: choices = [{ key, label, cls?, focus? }]. Resolves to the key that was chosen;
// to `cancel` when the dialog is closed without choosing (Esc, a click beside it).
export function choose(text, choices, cancel) {
  if (dialog.open && dialog.resolve) dialog.resolve(dialog.cancel)
  asked = { el: pressed(), at: 0 }
  return new Promise((resolve) => Object.assign(dialog, { open: true, text, danger: false, resolve, choices, cancel }))
}
export function answer(v) {
  const r = dialog.resolve
  dialog.open = false; dialog.resolve = null
  if (asked) asked.at = v && v !== dialog.cancel ? Date.now() : 0
  if (r) r(v)
}

// Who is using the program and what the pages should show for them (server: persona.features).
export const persona = reactive({ loaded: false, done: true, features: { known: false, term: true, portal: '', doc_kinds: null, job_columns: ['source'], summary: '' }, data: {} })
export const schoolEnabled = () => persona.features.portal === 'ubc'
export const visibleKind = (kind) => schoolEnabled() || !['resume_portal', 'summary_sheet'].includes(kind)
export const visibleChannel = (channel) => channel !== 'portal' || schoolEnabled()
export const visibleTenant = (key) => schoolEnabled() || !/^pdportal(?::|$)/i.test(key || '')
export const visibleTask = task => schoolEnabled() ||
  (task.ref !== 'config:pdportal-blocked' && task.ref !== 'account:pdportal:ubc' && visibleTenant(task.payload?.tenant_key))
export function applyPersona(r) {
  Object.assign(persona, { loaded: true, done: r.onboarding_done, features: r.features, data: r.persona })
}
export async function loadPersona() {
  try {
    const r = await (await fetch(new URL('api/persona', document.baseURI))).json()
    applyPersona(r)
  } catch (e) { persona.loaded = true }
  return persona
}

// a server timestamp in a list of what happened: "Today 15:05", "Nov 20 15:05" (i18n/format.js)
export const fmtTime = (iso) => (iso ? when(asDate(iso)) : '')

// Theme: 'system' (follow the OS), 'light' or 'dark'. Stored per browser; applied as data-theme on <html>.
export const theme = reactive({ value: localStorage.getItem('theme') || 'system' })
export function setTheme(v) {
  theme.value = v
  if (v === 'system') { localStorage.removeItem('theme'); document.documentElement.removeAttribute('data-theme') } else { localStorage.setItem('theme', v); document.documentElement.setAttribute('data-theme', v) }
}
if (theme.value !== 'system') document.documentElement.setAttribute('data-theme', theme.value)

// The login to this program. `in`: this browser is signed in (or the server asks for no login). Filled by App.vue.
export const session = reactive({ ready: false, in: false, setup: false, canSetup: false, user: '', locked: 0 })
