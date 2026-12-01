// Citation tokens in typed content (docs/private/PREP_WORKSPACE_CONTRACT.md 1.4): `{{claim:<id>}}` in any text stands
// for "this is what claim <id> says". The page shows a numbered mark [n] with the claim behind it - never the id. A
// token naming a claim the page was not given (removed meanwhile, of another session) is dropped, not shown as text.
// Pure functions: tests/prep-content.test.js.

export const CITE = /\{\{\s*claim\s*:\s*(\d+)\s*\}\}/g

// The claims a piece cites, by id, each with its number: the server's `n` (GET /artifacts/{id}); where a claim has
// none, the next number after the highest given, in the order of the list - so two marks never share a number.
export function claimIndex(claims) {
  const out = new Map()
  const list = (claims || []).filter((c) => c && c.id != null)
  let next = list.reduce((m, c) => (Number.isInteger(c.n) && c.n > m ? c.n : m), 0)
  for (const c of list) out.set(Number(c.id), { ...c, n: Number.isInteger(c.n) && c.n > 0 ? c.n : ++next })
  return out
}

// A text as pieces: { text } and { cite: claim } in order; tokens of claims not in `index` are left out, and the text
// around them is joined again.
export function splitCites(text, index) {
  const s = String(text ?? '')
  const out = []
  const push = (t) => {
    if (!t) return
    const last = out[out.length - 1]
    if (last && 'text' in last) last.text += t
    else out.push({ text: t })
  }
  let at = 0
  for (const m of s.matchAll(CITE)) {
    push(s.slice(at, m.index))
    const c = index && index.get(Number(m[1]))
    if (c) out.push({ cite: c })
    at = m.index + m[0].length
  }
  push(s.slice(at))
  return out
}

// The text without its tokens (a title, a line of the contents, a name for a screen reader): no marks where none can
// be pressed. Spaces a token leaves twice are made one.
export const plainText = (text) => String(text ?? '').replace(CITE, '').replace(/[ \t]{2,}/g, ' ').replace(/ +([.,;:!?)])/g, '$1').trim()

// The text with only the tokens of known claims (the others removed): what an editor shows, so that saving does not
// write back a mark that leads nowhere.
export function keepKnown(text, index) {
  return String(text ?? '').replace(CITE, (all, id) => (index && index.has(Number(id)) ? all : '')).replace(/[ \t]{2,}/g, ' ')
}

// The ids of the claims cited in some texts, first mention first, each once.
export function citedIds(texts) {
  const seen = []
  for (const t of texts || []) for (const m of String(t ?? '').matchAll(CITE)) if (!seen.includes(Number(m[1]))) seen.push(Number(m[1]))
  return seen
}

// The marks of a list of claim ids (a checklist item's claim_ids, an interview guide's format row): those known, in
// the order of their numbers.
export const citesOf = (ids, index) => (ids || []).map((id) => index && index.get(Number(id))).filter(Boolean).sort((a, b) => a.n - b.n)
