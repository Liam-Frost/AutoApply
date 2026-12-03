// Preparation for a hiring round (the pages under /preparation): what the pages decide, as plain functions, so that
// they can be tested without a browser (tests/prep.test.js). The words are the catalog's (prep.*); nothing here is
// written out by hand.
import { t } from './i18n/catalog'
import { clockOf, dateOf } from './i18n/format'

export const STAGES = ['oa', 'va', 'screen', 'manager', 'technical', 'behavioral', 'system_design', 'case', 'portfolio', 'final', 'other']
export const PREP_STATUSES = ['to_research', 'researching', 'in_progress', 'to_review', 'done', 'archived']
export const CLAIM_STATUSES = ['confirmed', 'reported', 'inferred', 'unknown']
export const ARTIFACT_KINDS = ['brief', 'review', 'questions', 'deep_dive', 'va_guide', 'ask_back', 'checklist']
export const GENERATION_FORMATS = ['knowledge_module', 'question_set', 'simulation', 'checklist', 'company_brief', 'interview_guide']
export function formatName(kind) {
  if (kind === 'simulation') return t('prep.create.simulation')
  if (GENERATION_FORMATS.includes(kind)) return t('prep.content.ctype.' + kind)
  return t('prep.kind.' + (ARTIFACT_KINDS.includes(kind) ? kind : 'brief'))
}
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
    && (!needle || `${r.company || ''} ${r.role || ''} ${r.round_name || ''} ${r.round_number || ''}`.toLowerCase().includes(needle)))
}

// --- what is known about the round ----------------------------------------------------------------------------------------
// A claim as it stands now: the applicant's correction over the original (which is kept and shown beside it).
export const nowSays = (c) => (c.correction ? { statement: c.correction.statement || c.statement, status: c.correction.status || c.status } : { statement: c.statement, status: c.status })

// How the claim's source was read, in a word: verified (the quote is in the page the program read), quote_missing (the page
// was read and the quote is not in it), search_only, unreadable (blocked or an error), none (no source, or nothing to check).
export function evidenceOf(c) {
  if (c.evidence_kind === 'search_snippet') return 'search_only'
  if (c.evidence_kind === 'user_provided') return 'user_provided'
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
  if ((f.what === 'artifact' || f.what === 'piece') && f.ctype && f.objective) return t('prep.fail.piece', { title: f.objective })      // (a typed piece: named by its title)
  if (f.what === 'artifact' || f.what === 'piece') return t('prep.fail.material', { kind: formatName(f.kind) })
  if (f.what === 'regenerate') {
    const a = artifacts.find((x) => x.id === f.artifact_id || x.replaces_id === f.artifact_id)
    return t('prep.fail.regenerate', { title: a ? a.title : '—' })
  }
  if (f.what === 'evaluate') return t('prep.fail.evaluate')
  if (f.what === 'synthesize') return t('prep.intel.synthFailed')
  if (f.what === 'convert') {
    const a = artifacts.find((x) => x.id === f.artifact_id || x.replaces_id === f.artifact_id)
    return t('prep.ws.convertFailed', { title: a ? a.title : '—' })
  }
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

// ==========================================================================================================================
// The workspace (2.2): the hub's tabs and its one action per row, the workspace's next step, the intelligence summary,
// the learning path and the content of a round. Everything is read from what the server returns (sessions.next_action,
// session.assessment, session.progress, practices); while a field is not there yet, the older rules above stand in.
// ==========================================================================================================================
const arr = (x) => (Array.isArray(x) ? x : [])

// --- the hub's tabs ---------------------------------------------------------------------------------------------------------
export const HUB_TABS = ['active', 'review', 'archived', 'experiences']
// active: still to prepare for; review: the round is over and the debrief waits; archived: done or put away.
export function hubTabOf(row) {
  if (row.prep_status === 'to_review') return 'review'
  if (row.prep_status === 'done' || row.prep_status === 'archived') return 'archived'
  return 'active'
}
// The statuses a tab can hold (its status filter offers only those).
export const TAB_STATUSES = { active: ['to_research', 'researching', 'in_progress'], review: ['to_review'], archived: ['done', 'archived'] }

// The kinds of the next step the server names (sessions.next_action.kind).
export const NEXT_KINDS = ['research', 'synthesize', 'plan', 'study', 'practice', 'mock', 'checklist', 'review', 'confirm_completion', 'done']

// The one button of a hub row: { key (its words: prep.hub.act.<key>), tab (where it leads in the workspace), kind,
// artifactId }. A round without a session is started; otherwise the server's next step leads, and without it the
// older rule (nextAction) does.
export function rowAction(row) {
  if (row.next_action?.kind === 'confirm_completion') return { key: 'confirm_completion', tab: '', kind: 'confirm_completion' }
  if (!row.session_id) return { key: 'start', tab: '', kind: '' }
  const n = row.next_action
  if (n && NEXT_KINDS.includes(n.kind)) {
    const k = n.kind
    if (k === 'research') return row.prep_status === 'researching' ? { key: 'researching', tab: 'intel', kind: k } : { key: 'research', tab: 'intel', kind: k }
    if (k === 'synthesize') return { key: 'synthesize', tab: 'intel', kind: k }
    if (k === 'plan') return { key: 'plan', tab: 'plan', kind: k }
    if (k === 'study') return { key: 'study', tab: 'plan', kind: k, artifactId: n.artifact_id || null }
    if (k === 'practice' || k === 'mock') return { key: k, tab: 'plan', kind: k, artifactId: n.artifact_id || null }
    if (k === 'checklist') return { key: 'checklist', tab: 'plan', kind: k, artifactId: n.artifact_id || null }
    if (k === 'review') return { key: 'review', tab: 'review', kind: k }
    return { key: 'open', tab: '', kind: k }
  }
  const a = nextAction(row)
  if (a === 'research') return { key: 'research', tab: 'intel', kind: 'research' }
  if (a === 'debrief') return { key: 'review', tab: 'review', kind: 'review' }
  if (a === 'continue') return row.prep_status === 'researching' ? { key: 'researching', tab: 'intel', kind: 'research' } : { key: 'continue', tab: '', kind: '' }
  return { key: 'open', tab: '', kind: '' }
}

// A row's plan as figures: { done, total, minutesLeft } - the server's (row.plan) or, before it gives one, the older
// progress (no minutes). null when there is no plan.
export function rowPlan(row) {
  const p = row.plan && typeof row.plan === 'object' && !Array.isArray(row.plan) ? row.plan : null
  if (p && Number(p.total)) return { done: Number(p.done) || 0, total: Number(p.total), minutesLeft: p.minutes_left ?? null }
  const g = row.progress
  return g && Number(g.total) ? { done: Number(g.done) || 0, total: Number(g.total), minutesLeft: null } : null
}

// --- the learning path ---------------------------------------------------------------------------------------------------
export const ACTIVITIES = ['intel', 'study', 'motivation', 'story', 'practice', 'timed', 'mock', 'checklist', 'experience', 'external', 'custom']
// What a plan item asks to do: { type, root, component, url }. An older item has no activity: one with a piece of
// material is studying it; one without is a task the applicant ticks.
export function activityOf(p) {
  const a = p && p.activity
  if (a && ACTIVITIES.includes(a.type)) return { type: a.type, root: a.artifact_id ?? null, component: a.component || '', url: a.url || '' }
  if (p && p.artifact_id) return { type: 'study', root: p.artifact_id, component: '', url: '' }
  return { type: 'custom', root: null, component: '', url: '' }
}
export function activityAction(item) {
  const activity = activityOf(item)
  if (activity.type === 'custom') return ''
  if (activity.type === 'external') return activity.url ? 'external' : ''
  if (item.activity?.content_type && !activity.root) return item.activity.legacy_artifact_id ? 'upgrade' : 'generate'
  if (['study', 'motivation', 'practice', 'timed', 'mock', 'checklist'].includes(activity.type) && !activity.root) return ''
  return activity.type
}
// The items of a plan that are objects (a plan is the server's JSON: nothing else is shown).
export const planItems = (plan) => arr(plan).filter((p) => p && typeof p === 'object')
// Minutes of the plan: { done, left } (done: the minutes of the ticked items).
export function planMinutes(plan) {
  let done = 0, left = 0
  for (const p of planItems(plan)) { const m = Number(p.minutes) || 0; if (p.done) done += m; else left += m }
  return { done, left }
}
// The current piece of an artifact family: the one whose root (or id) is that root; an older list without roots is
// followed through replaces_id. null when it is not there (deleted).
export function artifactFor(root, artifacts) {
  if (root === null || root === undefined) return null
  const list = arr(artifacts)
  const id = Number(root)
  return list.find((a) => Number(a.root) === id) || list.find((a) => a.id === id) || list.find((a) => a.replaces_id === id) || null
}
export const rootOf = (a) => (a ? (a.root ?? a.id) : null)

// The workspace's one next step: { kind, item (the plan item), artifactId, minutes } or null when nothing is the next
// thing. The server says it (session.next_action); without it, the older rule: research, plan, the first open task
// of the plan, the debrief.
export function nextStep(session, search) {
  if (!session) return null
  const plan = planItems(session.plan)
  const n = session.next_action
  if (n && NEXT_KINDS.includes(n.kind)) {
    if (n.kind === 'done') return null
    const item = n.plan_item_id ? plan.find((p) => p.id === n.plan_item_id) || null : null
    const kind = n.kind === 'research' && researching(session.research) ? 'researching' : n.kind
    return { kind, item, artifactId: n.artifact_id ?? (item ? activityOf(item).root : null), minutes: n.minutes ?? (item ? item.minutes : null) ?? null }
  }
  if (researching(session.research)) return { kind: 'researching', item: null, artifactId: null, minutes: null }
  const m = mainAction(session, search)
  if (m === 'research' || m === 'plan') return { kind: m, item: null, artifactId: null, minutes: null }
  if (m === 'debrief') return { kind: 'review', item: null, artifactId: null, minutes: null }
  if (m === 'practise') {
    const item = plan.find((p) => !p.done)
    const a = activityOf(item)
    const kind = a.type === 'custom' || a.type === 'external' || a.type === 'experience' ? 'task' : a.type
    return { kind, item, artifactId: a.root, minutes: item.minutes ?? null }
  }
  return null
}

// --- practice results ------------------------------------------------------------------------------------------------------
// The practices of a set (by its root), the newest first.
export function practicesOf(practices, root) {
  return arr(practices).filter((p) => Number(p.set_id) === Number(root))
    .sort((a, b) => String(b.finished_at || b.started_at || '').localeCompare(String(a.finished_at || a.started_at || '')) || b.id - a.id)
}
// What a practice came to, in figures: { answered, total, points, max } (points/max only where answers were scored
// deterministically); null while there is no result.
export function practiceFigures(p) {
  const r = p && p.result
  if (!r || typeof r !== 'object') return null
  const scored = Number(r.scored) > 0 && Number(r.max_points) > 0
  return { answered: Number(r.answered) || 0, total: Number(r.total) || 0, points: scored ? Number(r.points) || 0 : null, max: scored ? Number(r.max_points) : null }
}

// --- the content of a round --------------------------------------------------------------------------------------------
export const CONTENT_GROUPS = ['modules', 'sets', 'simulations', 'guides', 'checklists', 'legacy']
const GROUP_OF = { knowledge_module: 'modules', question_set: 'sets', interview_guide: 'guides', company_brief: 'guides', external_resource: 'guides', checklist: 'checklists' }
export const groupOf = (a) => a?.ctype === 'question_set' && (a.prefer_mock ?? (Number(a.timed_minutes) > 0))
  ? 'simulations' : GROUP_OF[a?.ctype] || 'legacy'
export const isLegacy = (a) => groupOf(a) === 'legacy'
// The pieces by group, in the order of CONTENT_GROUPS, the empty groups left out.
export function contentGroups(artifacts) {
  const by = Object.fromEntries(CONTENT_GROUPS.map((g) => [g, []]))
  for (const a of arr(artifacts)) by[groupOf(a)].push(a)
  return CONTENT_GROUPS.filter((g) => by[g].length).map((g) => ({ group: g, items: by[g] }))
}
// How far a piece was studied or checked (session.progress): { sections, done } of a module, { checked, done } of a
// checklist; null when nothing was recorded.
export function studyProgress(progress, root) {
  const p = progress && typeof progress === 'object' ? progress : {}
  const s = p.study && p.study[String(root)]
  if (s) return { kind: 'study', n: arr(s.sections).length, done: !!s.done }
  const c = p.checklists && p.checklists[String(root)]
  if (c) return { kind: 'checklist', n: arr(c.checked).length, done: !!c.done }
  return null
}

// --- the intelligence summary (session.assessment) ------------------------------------------------------------------------
export const INTEL_STATUSES = ['confirmed', 'reported', 'inferred', 'unknown', 'conflict']
export const intelStatus = (s) => (INTEL_STATUSES.includes(s) ? s : 'unknown')
// The summary as the page reads it: every part there, whatever the server sent.
export function assessmentOf(session) {
  const a = session && session.assessment && typeof session.assessment === 'object' ? session.assessment : {}
  return { madeAt: a.made_at || '', fromClaims: arr(a.from_claims), overview: arr(a.overview).filter((x) => x && typeof x === 'object'),
    components: arr(a.components).filter((x) => x && typeof x === 'object'), unknown: arr(a.unknown).filter(Boolean) }
}
const timeOf = (s) => { const n = Date.parse(String(s || '').replace(' ', 'T')); return Number.isNaN(n) ? 0 : n }
// Whether the summary is older than what the research found: none made while there are claims, or a claim (or its
// correction) newer than it.
export function summaryStale(assessment, claims) {
  const list = arr(claims)
  if (!list.length) return false
  if (!assessment.madeAt) return true
  const made = timeOf(assessment.madeAt)
  return list.some((c) => timeOf(c.created_at) > made || (c.correction && timeOf(c.correction.at) > made))
}
// The parts of the round: the summary's components, or - before there is one - the kinds of question the round was
// guessed to test (session.components), worded.
export function roundParts(session) {
  const a = assessmentOf(session)
  if (a.components.length) return a.components.map((c) => ({ key: c.key || c.name, name: c.name || c.key || '', summary: c.summary || '', format: c.format || '', minutes: c.minutes ?? null, status: intelStatus(c.status), areas: arr(c.areas), claimIds: arr(c.claim_ids), generic: false }))
  return arr(session && session.components).map((c) => ({ key: c, name: t('prep.component.' + c), summary: '', format: '', minutes: null, status: '', areas: [], claimIds: [], generic: true }))
}

// --- the retrospective ------------------------------------------------------------------------------------------------------
// "What we knew before" beside "what happened": rows { key, before: [lines], after: [lines] } from the summary and the
// plan (before) and the confirmed debrief (after) - side by side, nothing rewritten. A row with nothing on either side
// is left out.
export function compareRows(assessment, plan, debrief) {
  const d = debrief || {}
  const lines = (s) => String(s || '').split(/\n+/).map((x) => x.trim()).filter(Boolean)
  const rows = [
    { key: 'format', before: assessment.overview.map((o) => `${o.label || o.field}: ${o.value || '—'}`), after: lines(d.facts) },
    { key: 'areas', before: assessment.components.map((c) => (arr(c.areas).length ? `${c.name}: ${arr(c.areas).join(', ')}` : c.name)).filter(Boolean), after: arr(d.topics).map(String) },
    { key: 'unknown', before: assessment.unknown.map(String), after: lines(d.employer_said) },
    { key: 'prep', before: planItems(plan).map((p) => p.title || ''), after: lines(d.advice) },
  ]
  return rows.filter((r) => r.before.length || r.after.length)
}
