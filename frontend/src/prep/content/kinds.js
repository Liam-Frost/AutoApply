// Which way a piece of preparation content is drawn (docs/private/PREP_WORKSPACE_CONTRACT.md 1.2, 1.4), decided without
// the components so that it can be tested (tests/prep-content.test.js); registry.js maps these keys to components.

export const CTYPES = ['knowledge_module', 'question_set', 'interview_guide', 'checklist', 'company_brief', 'external_resource', 'legacy_document']
export const BLOCK_TYPES = ['markdown', 'definition', 'takeaway', 'code', 'example', 'table', 'steps', 'pitfalls', 'question_ref', 'set_ref', 'resource', 'checklist', 'context_ref']
// The newest schema of typed content this page knows how to draw. A piece written by a newer program (a higher
// schema_version) is drawn by the fallback: what can be read safely, and a word that this version shows it partly.
export const SCHEMA_VERSION = 1
// Types whose content is a list of sections, each a page of the study view with its own "done".
export const SECTIONED = ['knowledge_module', 'interview_guide', 'company_brief']

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)

// The content type of an artifact row: '' (and an old row without the field) is the legacy Markdown document.
export const ctypeOf = (a) => String((a && a.ctype) || '') || 'legacy_document'

// The renderer key for an artifact (+ its content, which the list rows do not carry): its type when this page can
// draw it, else 'fallback' - an unknown type, a newer schema, or a typed piece whose content is missing or malformed.
export function rendererKey(artifact, content = artifact && artifact.content) {
  const ctype = ctypeOf(artifact)
  if (ctype === 'legacy_document') return 'legacy_document'
  if (!CTYPES.includes(ctype)) return 'fallback'
  if ((Number(artifact.schema_version) || 0) > SCHEMA_VERSION) return 'fallback'
  if (!isObj(content)) return 'fallback'
  if (SECTIONED.includes(ctype) && !Array.isArray(content.sections)) return 'fallback'
  if (ctype === 'checklist' && !Array.isArray(content.items)) return 'fallback'
  if (ctype === 'question_set' && !Array.isArray(content.question_keys)) return 'fallback'
  if (ctype === 'external_resource' && typeof content.url !== 'string') return 'fallback'
  return ctype
}

// What each block needs to be drawn; a block without it (or of a type this page does not know) is 'unknown'.
const NEEDS = {
  markdown: (b) => typeof b.text === 'string',
  definition: (b) => typeof b.term === 'string' || typeof b.text === 'string',
  takeaway: (b) => typeof b.text === 'string',
  code: (b) => typeof b.code === 'string',
  example: (b) => typeof b.problem === 'string' || typeof b.title === 'string' || Array.isArray(b.steps),
  table: (b) => Array.isArray(b.rows),
  steps: (b) => Array.isArray(b.items),
  pitfalls: (b) => Array.isArray(b.items),
  question_ref: (b) => typeof b.key === 'string' && !!b.key,
  set_ref: (b) => b.set_id != null,
  resource: (b) => typeof b.url === 'string',
  checklist: (b) => Array.isArray(b.items),
  context_ref: (b) => ['due', 'format', 'component'].includes(b.what),
}
export const blockKey = (b) => (isObj(b) && NEEDS[b.type] && NEEDS[b.type](b) ? b.type : 'unknown')

// Text that an unknown block may still hold, to show it rather than nothing (the fallback reads these fields only).
export function looseText(b) {
  if (!isObj(b)) return ''
  const parts = []
  for (const k of ['title', 'term', 'text', 'problem', 'result', 'note', 'caption']) if (typeof b[k] === 'string' && b[k].trim()) parts.push(b[k].trim())
  if (Array.isArray(b.items)) for (const it of b.items) parts.push(typeof it === 'string' ? '- ' + it : isObj(it) ? '- ' + [it.title, it.text].filter((x) => typeof x === 'string' && x).join(': ') : '')
  return parts.filter(Boolean).join('\n\n')
}

// The sections of a piece (the pages of the study view): [{ id, title }]; a piece without sections is one page.
export function sectionsOf(artifact, content = artifact && artifact.content) {
  if (!SECTIONED.includes(ctypeOf(artifact)) || !isObj(content) || !Array.isArray(content.sections)) return []
  return content.sections.filter(isObj).map((s, i) => ({ id: String(s.id ?? 's' + (i + 1)), title: String(s.title ?? '') }))
}

// The external link of a resource only when it is a web address (no javascript:, data:, file:).
export const safeUrl = (u) => (/^https?:\/\/[^\s]+$/i.test(String(u || '').trim()) ? String(u).trim() : '')
export function hostOf(u) {
  try { return new URL(safeUrl(u)).hostname.replace(/^www\./, '') } catch (e) { return '' }
}
