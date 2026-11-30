// Preparation for a hiring round (the pages under /preparation): what the pages decide, as plain functions, so that
// they can be tested without a browser (tests/prep.test.js). The words are the catalog's (prep.*); nothing here is
// written out by hand.
import { t } from './i18n/catalog'
import { clockOf, dateOf } from './i18n/format'

export const STAGES = ['oa', 'va', 'screen', 'manager', 'technical', 'behavioral', 'system_design', 'case', 'portfolio', 'final', 'other']
export const PREP_STATUSES = ['to_research', 'researching', 'in_progress', 'to_review', 'done', 'archived']
export const CLAIM_STATUSES = ['confirmed', 'reported', 'inferred', 'unknown']
export const ARTIFACT_KINDS = ['brief', 'review', 'questions', 'deep_dive', 'va_guide', 'ask_back', 'checklist']
export const MODES = ['text', 'timed', 'va']
export const PROVIDERS = ['auto', 'model', 'browser', 'brave', 'searxng']

// A round is an assessment (oa, va) or an interview (the rest): it wears the calendar's colour of that kind.
export const isAssessment = (stage) => stage === 'oa' || stage === 'va'
export const stageFamily = (stage) => (isAssessment(stage) ? 'ev-assessment' : 'ev-interview')

// The hub's status as a dot of a tone: what waits on the applicant (a debrief) is warn; done is ok; the rest is quiet.
const TONE = { to_research: '', researching: 'info', in_progress: 'info', to_review: 'warn', done: 'ok', archived: '' }
export const statusTone = (s) => TONE[s] ?? ''

// --- dates --------------------------------------------------------------------------------------------------------------
// A round's date is local wall-clock text ("2026-12-03T14:30"), as the calendar keeps it; a day without a time is only a
// day - no hour is made up for it.
export function localOf(text) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(String(text || ''))
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0)) : null
}
const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
// How many days from today to that day (0 today, 1 tomorrow, -1 yesterday).
export const daysTo = (d, now = new Date()) => Math.round((midnight(d) - midnight(now)) / 86400000)

// { primary, secondary, tip, tone, past } of a round's date for a table cell; null when it has none.
export function whenOf(dueAt, dateOnly, now = new Date()) {
  const d = localOf(dueAt)
  if (!d) return null
  const days = daysTo(d, now)
  const past = dateOnly ? days < 0 : d.getTime() < now.getTime()
  const primary = dateOnly ? dateOf(d) : t('time.dayAt', { day: dateOf(d), time: clockOf(d) })
  const secondary = days === 0 ? t('prep.when.today') : days === 1 ? t('prep.when.tomorrow') : days === -1 ? t('prep.when.yesterday')
    : days > 1 ? t('prep.when.inDays', { n: days }, days) : t('prep.when.daysAgo', { n: -days }, -days)
  return { primary, secondary, tip: dateOnly ? t('prep.when.dayOnly') : '', tone: past ? 'muted' : days <= 1 ? 'warn' : '', past }
}

// --- the one thing to press on a row of the hub --------------------------------------------------------------------------
// start: no session yet (one is made, then opened); research: nothing done yet; continue: under way; debrief: the round
// is over; open: done or archived.
export function nextAction(row) {
  if (!row.session_id) return 'start'
  if (row.prep_status === 'to_research') return 'research'
  if (row.prep_status === 'to_review') return 'debrief'
  if (row.prep_status === 'done' || row.prep_status === 'archived') return 'open'
  return 'continue'
}
// where that leads in the session (its tab)
export const actionTab = (a) => (a === 'debrief' ? 'review' : '')

// --- filters of the hub ----------------------------------------------------------------------------------------------------
export function filterRows(rows, { q = '', stage = '', status = '' } = {}) {
  const needle = q.trim().toLowerCase()
  return rows.filter((r) => (!stage || r.stage === stage) && (!status || r.prep_status === status)
    && (!needle || `${r.company || ''} ${r.role || ''}`.toLowerCase().includes(needle)))
}

// --- what is known about the round ----------------------------------------------------------------------------------------
// A claim as it stands now: the applicant's correction over the original (which is kept and shown beside it).
export const nowSays = (c) => (c.correction ? { statement: c.correction.statement || c.statement, status: c.correction.status || c.status } : { statement: c.statement, status: c.status })

// How the claim's source was read, in a word: verified (the quote is in the page the program read), quote_missing (the page
// was read and the quote is not in it), search_only, unreadable (blocked or an error), none (no source, or nothing to check).
export function evidenceOf(c) {
  if (c.verified) return 'verified'
  const s = c.source
  if (!s) return 'none'
  if (s.read === 'search_only') return 'search_only'
  if (s.read === 'blocked' || s.read === 'error') return 'unreadable'
  return c.quote ? 'quote_missing' : 'none'
}

// The claims by topic, in the order the server gave them; each topic says whether its reports differ: two or more
// claims that are not the employer's own word and that say different things are shown side by side.
export function byTopic(claims) {
  const out = []
  const at = new Map()
  for (const c of claims || []) {
    const key = (c.topic || '').trim() || '—'
    if (!at.has(key)) { at.set(key, out.length); out.push({ topic: key, claims: [] }) }
    out[at.get(key)].claims.push(c)
  }
  for (const g of out) {
    const said = g.claims.filter((c) => nowSays(c).status === 'reported' || nowSays(c).status === 'inferred').map((c) => norm(nowSays(c).statement))
    g.differ = said.length >= 2 && new Set(said).size >= 2
  }
  return out
}
const norm = (s) => String(s || '').toLowerCase().replace(/\s+/g, ' ').trim()

// A topic's heading: the topics the program itself writes (the invitation's: deadline, date, what to do, platform,
// duration) and the ones the research asks the model for are worded; any other the model chose is shown as it wrote it.
const TOPICS = ['platform', 'duration', 'format', 'questions', 'topics', 'scoring', 'process', 'preparation', 'deadline', 'date', 'what_to_do']
export function topicName(topic) {
  const k = norm(topic).replace(/ /g, '_')
  return TOPICS.includes(k) ? t('prep.topic.' + k) : String(topic || '')
}

// --- the plan ----------------------------------------------------------------------------------------------------------
export function planTotals(plan, budget) {
  const tasks = (plan || []).filter((p) => p && typeof p === 'object')
  const planned = tasks.reduce((n, p) => n + (Number(p.minutes) || 0), 0)
  const done = tasks.filter((p) => p.done).length
  return { planned, done, total: tasks.length, over: Math.max(0, planned - (Number(budget) || 0)) }
}

// --- the research --------------------------------------------------------------------------------------------------------
export const researching = (r) => !!r && (r.state === 'queued' || r.state === 'running')

// Which way the web is searched, in words (search.state().provider / research.provider).
export const providerName = (p) => t('prep.provider.' + (['model', 'browser', 'brave', 'searxng'].includes(p) ? p : 'none'))
// Why the web cannot be searched (search.state().why), in words; a reason the page does not know is shown as it is.
export const WHYS = ['ai_not_claude_subscription', 'claude_cli_missing', 'no_browser', 'brave_key_missing', 'searxng_url_missing']
export const whyText = (why) => (WHYS.includes(why) ? t('prep.why.' + why) : String(why || ''))

// A step of the research's progress (research.steps[].text) is "<code>" or "<code>: <detail>" (prep/research.py): the
// code is worded here, numbers and names are taken from the detail; a reason (an engine's check, an error) is shown as
// it was written. A step of a code this page does not know is shown as it is.
export function stepParts(text) {
  const m = /^([a-z_]+)(?::\s*([\s\S]*))?$/.exec(String(text || '').trim())
  return m ? { code: m[1], detail: m[2] || '' } : { code: '', detail: String(text || '') }
}
const PLAIN_STEPS = ['asking_model', 'time_limit', 'cancel_asked', 'cancelled', 'done']
const COUNT_STEPS = ['invitation', 'queries', 'extracting', 'stored', 'checking', 'checked']
const REASON_STEPS = ['model_failed', 'search_failed', 'blocked']
export function stepText(text) {
  const { code, detail } = stepParts(text)
  const n = (detail.match(/\d+/g) || []).map(Number)
  if (PLAIN_STEPS.includes(code)) return t('prep.step.' + code)
  if (COUNT_STEPS.includes(code)) return t('prep.step.' + code, { n: n[0] || 0 }, n[0] || 0)
  if (REASON_STEPS.includes(code)) return t('prep.step.' + code, { detail: detail || '—' })
  if (code === 'started') {
    const [mode, provider] = detail.split(/\s+/)
    const m = t('prep.mode.' + (mode === 'standard' ? 'standard' : 'quick'))
    return provider === 'none' ? t('prep.step.startedNoSearch', { mode: m }) : t('prep.step.started', { mode: m, provider: providerName(provider) })
  }
  if (code === 'model_done') return t('prep.step.model_done', { searches: n[0] || 0, pages: n[1] || 0 })
  if (code === 'searching') return t('prep.step.searching', { i: n[0] || 0, n: n[1] || 0 })
  if (code === 'reading') return t('prep.step.reading', { i: n[0] || 0, n: n[1] || 0, host: detail.replace(/^\s*\d+\s*\/\s*\d+\s*/, '') || '—' })
  if (code === 'no_search') return t('prep.step.no_search', { why: whyText(detail) })
  if (code === 'fallback') return t('prep.step.fallback', { provider: providerName(detail) })
  return String(text || '')
}

// What the program itself wrote into the research's "unknown" list (prep/research.py writes these sentences in English,
// for the model that plans from them): worded here; everything else in the list is the model's and is shown as it is.
// { text, own } - own: the program's note (in the page's language), not something looked for.
const NOTES = [
  ['Web search was not available for this research', 'no_search'],
  ['The research reached its time limit before the model answered', 'time_limit'],
  ["The model's answer could not be read", 'unreadable'],
  ['The searches found nothing about this round', 'nothing_found'],
  ['Pages were found, but the AI service could not be reached', 'not_read'],
]
export function unknownText(u) {
  const s = String(u || '')
  const hit = NOTES.find(([start]) => s.startsWith(start))
  if (!hit) return { text: s, own: false }
  if (hit[1] === 'no_search') {
    const m = /\(([a-z_]+)\)/.exec(s)
    return { text: t('prep.note.no_search', { why: whyText(m ? m[1] : '') || t('prep.why.none') }), own: true }
  }
  return { text: t('prep.note.' + hit[1]), own: true }
}

// The queued work of a session that failed (sessions.get's failures), in words: what it was, for the line above the tabs.
export function failureText(f, artifacts = []) {
  if (f.what === 'plan') return t('prep.fail.plan')
  if (f.what === 'artifact' || f.what === 'piece') return t('prep.fail.material', { kind: t('prep.kind.' + (ARTIFACT_KINDS.includes(f.kind) ? f.kind : 'brief')) })
  if (f.what === 'regenerate') {
    const a = artifacts.find((x) => x.id === f.artifact_id || x.replaces_id === f.artifact_id)
    return t('prep.fail.regenerate', { title: a ? a.title : '—' })
  }
  if (f.what === 'evaluate') return t('prep.fail.evaluate')
  return t('prep.fail.other')
}

// --- the main action of a session's page, for where it stands ---------------------------------------------------------------
// research: nothing done yet and the web can be searched; plan: no plan yet; practise: a plan with tasks left; debrief:
// the round is over; '' when nothing is the obvious next thing (research under way, done, archived).
export function mainAction(session, search) {
  if (!session) return ''
  const st = session.prep_status
  if (st === 'archived' || st === 'done' || st === 'researching') return ''
  if (st === 'to_review') return 'debrief'
  if (st === 'to_research' && search && search.ready) return 'research'
  const p = planTotals(session.plan, session.budget_minutes)
  if (!p.total) return 'plan'
  return p.done < p.total ? 'practise' : ''
}

// --- experiences from earlier rounds: why one is shown here -----------------------------------------------------------------
// The server says what matched (experience.relevant: why = ["company" | "stage" | "role_family", ...]); the words for it.
const WHY_KEY = { company: 'prep.earlier.whyCompany', stage: 'prep.earlier.whyStage', role_family: 'prep.earlier.whyFamily' }
export const whyMatched = (exp) => (exp.why || []).filter((w) => WHY_KEY[w]).map((w) => t(WHY_KEY[w]))

// --- practice: the clock ---------------------------------------------------------------------------------------------------
// "2:05" of a number of seconds (never below 0).
export function clockText(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
// The moments a countdown is said aloud (polite): its start, a minute left (when it was longer than two), ten seconds
// left, and its end - never every second.
export function sayAt(left, total) {
  if (left === total) return 'start'
  if (left === 60 && total > 120) return 'minute'
  if (left === 10 && total > 30) return 'ten'
  if (left === 0) return 'end'
  return ''
}

// The debrief written in this session (an experience of this session), the newest first; null when there is none.
export function ownDebrief(experiences, sessionId) {
  const mine = (experiences || []).filter((e) => e.session_id === sessionId)
  return mine.sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))[0] || null
}
