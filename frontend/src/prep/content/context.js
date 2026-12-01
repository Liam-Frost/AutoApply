// A `context_ref` block (contract 1.4): a place in the content that shows something about the round as it stands now -
// its date, its format, one of its parts - read from the session when the page is drawn, never from the text the model
// wrote (a date written into content would say "tomorrow" for ever). Pure: tests/prep-content.test.js.
import { t } from '../../i18n/catalog'
import { whenOf } from '../../prep'

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)

// -> { what, label, value, tone, status, claim_ids, known }
//    label: what it is ("Date", "Format", the part's name); value: what is known now, or that it is not known yet.
export function contextOf(block, session, now = new Date()) {
  const what = block && block.what
  const s = session || {}
  const a = isObj(s.assessment) ? s.assessment : {}
  if (what === 'due') {
    const w = whenOf(s.due_at, s.date_only, now)
    if (!w) return { what, label: t('prep.content.ctx.due'), value: t('prep.content.ctx.noDate'), tone: '', status: '', claim_ids: [], known: false }
    return { what, label: t('prep.content.ctx.due'), value: t('prep.content.ctx.dueValue', { when: w.primary, rel: w.secondary }), tone: w.tone, status: '', claim_ids: [], known: true }
  }
  if (what === 'format') {
    const row = (Array.isArray(a.overview) ? a.overview : []).find((r) => isObj(r) && r.field === 'format' && String(r.value || '').trim())
    if (row) return { what, label: t('prep.content.ctx.format'), value: String(row.value), tone: '', status: String(row.status || ''), claim_ids: row.claim_ids || [], known: row.status !== 'unknown' }
    return { what, label: t('prep.content.ctx.format'), value: t('prep.content.ctx.notKnown'), tone: '', status: 'unknown', claim_ids: [], known: false }
  }
  if (what === 'component') {
    const c = (Array.isArray(a.components) ? a.components : []).find((x) => isObj(x) && x.key === block.component)
    if (!c) return { what, label: t('prep.content.ctx.component'), value: t('prep.content.ctx.notKnown'), tone: '', status: 'unknown', claim_ids: [], known: false }
    const parts = [c.format, Number.isFinite(c.minutes) && c.minutes > 0 ? t('prep.content.minutes', { n: c.minutes }, c.minutes) : ''].filter((x) => x && String(x).trim())
    return { what, label: String(c.name || t('prep.content.ctx.component')), value: parts.join(' · ') || String(c.summary || '') || t('prep.content.ctx.notKnown'), tone: '', status: String(c.status || ''), claim_ids: c.claim_ids || [], known: true }
  }
  return { what: '', label: '', value: '', tone: '', status: '', claim_ids: [], known: false }
}
