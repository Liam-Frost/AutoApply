// Editing a piece by its structure (ContentEditor.vue): what can be changed of each kind of block, a working copy, and
// what is sent (PATCH /artifacts/{id}: only what changed; the server keeps the version before and makes a new one).
// Pure: tests/prep-content.test.js.
import { ctypeOf } from './kinds'

const clone = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)))
const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)

// How a block is edited:
//   text - one Markdown text (markdown, takeaway); fields - named one-line / Markdown fields; list - a list of lines
//   (pitfalls, a checklist block); steps - a list of {title, text}; example - fields and a list of steps;
//   fixed - a link the program made (a question, a set, the round's date): moved or removed, not written;
//   json - the rest (a table, a type this page does not know): its data as JSON, under "advanced".
export const EDITOR = {
  markdown: 'text', takeaway: 'text',
  definition: 'fields', code: 'fields', resource: 'fields',
  pitfalls: 'list', checklist: 'list',
  steps: 'steps', example: 'example',
  question_ref: 'fixed', set_ref: 'fixed', context_ref: 'fixed',
}
export const editorOf = (b) => (isObj(b) && EDITOR[b.type]) || 'json'
// The fields of a 'fields' block: [name, multi-line?]
export const FIELDS = {
  definition: [['term', false], ['text', true]],
  code: [['language', false], ['code', true], ['caption', false]],
  resource: [['title', false], ['url', false], ['note', true]],
  example: [['title', false], ['problem', true], ['result', true]],
}

// A block's JSON as text for the advanced editor, and back (null: not valid JSON of an object; its type and id are
// kept whatever is typed - they are not the applicant's to change).
export const blockJson = (b) => JSON.stringify(Object.fromEntries(Object.entries(b || {}).filter(([k]) => k !== 'id' && k !== 'type')), null, 2)
export function fromJson(text, b) {
  try {
    const v = JSON.parse(text)
    return isObj(v) ? { ...v, id: b.id, type: b.type } : null
  } catch (e) { return null }
}

// The working copy of a piece: title, summary, objectives (as lines), the content (sections / items / fields), and for
// a legacy document its Markdown and answers.
export function editModel(a, answers = null) {
  const m = { title: String(a.title || ''), summary: String(a.summary || ''), objectives: (Array.isArray(a.objectives) ? a.objectives : []).map(String), content: clone(a.content) || null }
  if (ctypeOf(a) === 'legacy_document') { m.body = String(a.body || ''); m.answers = answers === null ? null : String(answers || ''); m.answersBefore = m.answers }
  return m
}

// A new block of a type (an id not used in the piece).
export function newBlock(type, used) {
  let n = 1
  while (used.has('b' + n)) n++
  const id = 'b' + n
  used.add(id)
  const empty = { markdown: { text: '' }, takeaway: { text: '' }, definition: { term: '', text: '' }, code: { language: '', code: '', caption: '' }, pitfalls: { items: [''] }, steps: { items: [{ title: '', text: '' }] }, checklist: { items: [''] }, example: { title: '', problem: '', steps: [''], result: '' }, resource: { title: '', url: '', note: '' } }
  return { id, type, ...clone(empty[type] || { text: '' }) }
}
export function usedIds(content) {
  const out = new Set()
  for (const s of (isObj(content) && content.sections) || []) for (const b of (s && s.blocks) || []) if (b && b.id) out.add(String(b.id))
  return out
}
// A new checklist item / section id.
export function newId(prefix, list) {
  const have = new Set((list || []).map((x) => String(x && x.id)))
  let n = (list || []).length + 1
  while (have.has(prefix + n)) n++
  return prefix + n
}

// What is saved of the working copy: lines that are empty are not kept (a list item, an objective, a step); the rest
// as it was typed.
const lines = (l) => (l || []).map((x) => String(x ?? '').trim()).filter(Boolean)
function tidyBlock(b) {
  if (!isObj(b)) return b
  const out = { ...b }
  if (b.type === 'pitfalls' || b.type === 'checklist') out.items = lines(b.items)
  if (b.type === 'steps') out.items = (b.items || []).filter((s) => isObj(s) && (String(s.title || '').trim() || String(s.text || '').trim()))
  if (b.type === 'example') out.steps = lines(b.steps)
  return out
}
export function tidyContent(ctype, content) {
  if (!isObj(content)) return content
  const c = clone(content)
  if (Array.isArray(c.sections)) c.sections = c.sections.map((s) => (isObj(s) ? { ...s, blocks: (s.blocks || []).map(tidyBlock) } : s))
  if (ctype === 'checklist' && Array.isArray(c.items)) c.items = c.items.filter((it) => isObj(it) && String(it.text || '').trim())
  if (ctype === 'interview_guide' && Array.isArray(c.format)) c.format = c.format.filter((r) => isObj(r) && (String(r.label || '').trim() || String(r.value || '').trim()))
  return c
}

// The body of PATCH /artifacts/{id}: only what differs from the piece as it was opened; {} when nothing does.
export function editBody(a, m) {
  const body = {}
  if (m.title.trim() !== String(a.title || '').trim()) body.title = m.title.trim()
  if (ctypeOf(a) === 'legacy_document') {
    if (m.body !== String(a.body || '')) body.body = m.body
    if (m.answers !== null && m.answers !== undefined && m.answers !== m.answersBefore) body.answers = m.answers
    return body
  }
  if (m.summary.trim() !== String(a.summary || '').trim()) body.summary = m.summary.trim()
  const obj = lines(m.objectives)
  if (JSON.stringify(obj) !== JSON.stringify(lines(a.objectives))) body.objectives = obj
  const c = tidyContent(ctypeOf(a), m.content)
  if (c && JSON.stringify(c) !== JSON.stringify(a.content)) body.content = c
  return body
}

// Is the working copy changed (for "leave without saving?")
export const isDirty = (a, m) => !!m && Object.keys(editBody(a, m)).length > 0

// Where a piece is read: by default any id of its family gives the current version (a link from the hub or the plan
// names the root); `exact` gives that very version (the versions drawer, an earlier version opened from it).
export function artifactUrl(id, { sessionId = '', exact = false } = {}) {
  const q = [sessionId ? 'session_id=' + encodeURIComponent(sessionId) : '', exact ? 'exact=1' : ''].filter(Boolean)
  return '/preparation/artifacts/' + id + (q.length ? '?' + q.join('&') : '')
}
// The study page of one version: an earlier one opens as it was (read-only), the current one as usual.
export const versionPath = (learnPath, v) => learnPath(v.id) + (v.current ? '' : '?exact=1')

// The versions of a piece, newest first, by walking `replaces_id` back from the one shown (each read with `get(id)`,
// which resolves to the artifact or throws when it is gone). At most `max` - the list is for opening an earlier one.
export async function versionChain(a, get, max = 30) {
  const out = [a]
  let cur = a
  const seen = new Set([a.id])
  while (cur && cur.replaces_id && !seen.has(cur.replaces_id) && out.length < max) {
    seen.add(cur.replaces_id)
    try { cur = await get(cur.replaces_id) } catch (e) { break }
    if (!cur) break
    out.push(cur)
  }
  return out
}
