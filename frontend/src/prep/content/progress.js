// Where the applicant stands in a piece (contract 1.1 `progress`): the sections of a study piece marked done, the
// items of a checklist ticked and the applicant's own items. The server keeps it by the family's first version, so it
// survives a new version. Pure: tests/prep-content.test.js.

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const ids = (v) => (Array.isArray(v) ? v.map(String) : [])

// GET /artifacts/{id} gives `progress` for this piece; accepted in the shapes it can take - the piece's own entry
// ({sections, done} / {checked, extra, done, history}), or that entry under `study` / `checklist`, or the session's
// whole map ({study: {<root>: …}, checklists: {<root>: …}}) with the piece's root.
function pick(progress, kind, root) {
  if (!isObj(progress)) return {}
  const own = kind === 'study' ? progress.study : progress.checklist
  if (isObj(own) && (kind === 'study' ? 'sections' in own || 'done' in own : 'checked' in own || 'extra' in own)) return own
  const map = kind === 'study' ? progress.study : progress.checklists
  if (isObj(map) && root != null && isObj(map[String(root)])) return map[String(root)]
  return progress
}

export function studyState(progress, root) {
  const p = pick(progress, 'study', root)
  return { sections: ids(p.sections), done: !!p.done, at: p.at || null }
}

export function checklistState(progress, root) {
  const p = pick(progress, 'checklist', root)
  const extra = (Array.isArray(p.extra) ? p.extra : []).filter((x) => isObj(x) && x.id != null).map((x) => ({ id: String(x.id), text: String(x.text ?? '') }))
  const history = (Array.isArray(p.history) ? p.history : []).filter(isObj).map((h) => ({ at: h.at || null, done: !!h.done }))
  return { checked: ids(p.checked), extra, done: !!p.done, history }
}

// The items of a checklist as shown: the piece's (required or not, in their groups, with the claims they rest on) and
// then the applicant's own (never required), each with whether it is ticked.
export function checklistItems(content, state) {
  const st = state || { checked: [], extra: [] }
  const on = new Set(st.checked || [])
  const items = (isObj(content) && Array.isArray(content.items) ? content.items : []).filter(isObj).map((it, i) => {
    const id = String(it.id ?? 'i' + (i + 1))
    return { id, text: String(it.text ?? ''), required: !!it.required, claim_ids: Array.isArray(it.claim_ids) ? it.claim_ids : [], group: String(it.group || ''), own: false, checked: on.has(id) }
  })
  const own = (st.extra || []).map((x) => ({ id: x.id, text: x.text, required: false, claim_ids: [], group: '', own: true, checked: on.has(x.id) }))
  return [...items, ...own]
}

// The items by group, in the order the groups first appear (items without a group first, the applicant's own last).
export function groupsOf(items) {
  const out = []
  const at = new Map()
  for (const it of items) {
    const key = it.own ? '\u0000own' : it.group
    if (!at.has(key)) { at.set(key, out.length); out.push({ group: it.own ? '' : it.group, own: !!it.own, items: [] }) }
    out[at.get(key)].items.push(it)
  }
  return out.sort((a, b) => (a.own === b.own ? (a.group === '' ? -1 : b.group === '' ? 1 : 0) : a.own ? 1 : -1))
}

// How far it is: the required items (all items when none is required) ticked = complete.
export function checklistCounts(items) {
  const req = items.filter((i) => i.required)
  const basis = req.length ? req : items
  const done = items.filter((i) => i.checked).length
  return { total: items.length, done, required: req.length, requiredDone: req.filter((i) => i.checked).length, complete: basis.length > 0 && basis.every((i) => i.checked) }
}

// The state after one tick (shown at once; the server's answer replaces it).
export function withTick(state, id, on) {
  const checked = new Set(state.checked || [])
  if (on) checked.add(String(id)); else checked.delete(String(id))
  return { ...state, checked: [...checked] }
}

// The previous / next section of the one shown ({prev, next}: a section or null).
export function neighbours(sections, id) {
  const i = sections.findIndex((s) => s.id === id)
  return { prev: i > 0 ? sections[i - 1] : null, next: i >= 0 && i < sections.length - 1 ? sections[i + 1] : null }
}

// The section after the one open (by the address, else the first not done): read before a "done" is applied - once the
// open section is done, an address without a section opens the next one not done, and its next would be one too far.
export function sectionAfter(sections, asked, done) {
  const n = neighbours(sections, startSection(sections, asked, done)).next
  return n ? n.id : null
}

// The section to open: the one asked for (in the address) if it is there; else the first not done; else the first.
export function startSection(sections, asked, done) {
  if (asked && sections.some((s) => s.id === asked)) return asked
  const d = new Set(done || [])
  const open = sections.find((s) => !d.has(s.id))
  return (open || sections[0] || { id: '' }).id
}
