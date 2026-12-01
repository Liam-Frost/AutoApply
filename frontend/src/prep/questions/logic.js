// What a practice question decides, as plain functions (tests/prep-questions.test.js): when an answer can be sent,
// what an empty answer of a type looks like, the "most / least effective" grid's one rule, moving an item of a ranking,
// the mock's clock (from the server's deadline, never a count of the page's own ticks), the summary of a finished
// practice and what of a draft is saved. Nothing here talks to the server or knows a word of the interface.

// The kinds of question (backend prep/content.py QTYPES) and how each is judged: the four with a fixed answer are
// scored by the program itself; code and SQL get an AI review (the code is never run); the rest an AI evaluation.
export const QTYPES = ['single_choice', 'multiple_choice', 'sjt', 'ranking', 'coding', 'sql', 'tech_qa', 'behavioral', 'project_deep_dive', 'system_design', 'case', 'open', 'video']
export const DETERMINISTIC = ['single_choice', 'multiple_choice', 'sjt', 'ranking']
export const REVIEWED = ['coding', 'sql']
export const OPEN = ['tech_qa', 'behavioral', 'project_deep_dive', 'system_design', 'case', 'open', 'video']
export const isDeterministic = (qtype) => DETERMINISTIC.includes(qtype)
// (a question of a type this page does not know is answered in words, like an open one - never lost, never scored here)
export const knownType = (qtype) => QTYPES.includes(qtype)
// The two kinds where a STAR structure helps (Situation, Task, Action, Result).
export const STAR_TYPES = ['behavioral', 'project_deep_dive']

const ids = (payload) => ((payload && payload.options) || []).map((o) => String(o.id))
const str = (v) => (v === null || v === undefined ? '' : String(v))

// Which renderer draws a question: an SJT that asks for an order is a ranking.
export function viewOf(qtype, payload) {
  if (qtype === 'sjt') return payload && payload.ask === 'rank' ? 'ranking' : 'sjt'
  if (qtype === 'video') return 'video'
  if (['single_choice', 'multiple_choice', 'ranking', 'coding', 'sql'].includes(qtype)) return qtype
  return 'open'
}

// The answer of a type before anything is chosen or written. A ranking starts in the order the options are given
// (that order is an answer too); code starts from the starter code of the first language.
export function emptyResponse(qtype, payload = {}) {
  const v = viewOf(qtype, payload)
  if (v === 'single_choice') return { choice: '' }
  if (v === 'multiple_choice') return { choices: [] }
  if (v === 'sjt') return { most: '', least: '' }
  if (v === 'ranking') return { order: ids(payload) }
  if (v === 'coding') {
    const language = str(((payload && payload.languages) || [])[0])
    return { language, code: str(payload && payload.starter && payload.starter[language]) }
  }
  if (v === 'sql') return { query: '' }
  if (v === 'video') return { text: '', aloud: false, prep_used: 0, answer_used: 0 }
  return { text: '' }
}

// Can this answer be sent? (A ranking must hold every option once; code must be more than the starter.)
export function isComplete(qtype, response, payload = null) {
  const r = response || {}
  const v = viewOf(qtype, payload || {})
  if (v === 'single_choice') return !!str(r.choice)
  if (v === 'multiple_choice') {
    const n = Array.isArray(r.choices) ? r.choices.length : 0
    const min = Math.max(1, Number(payload && payload.min) || 1)
    const max = Number(payload && payload.max) || Infinity
    return n >= min && n <= max
  }
  if (v === 'sjt') return !!str(r.most) && !!str(r.least) && str(r.most) !== str(r.least)
  if (v === 'ranking') {
    const order = Array.isArray(r.order) ? r.order.map(String) : []
    const want = ids(payload)
    if (!want.length) return order.length > 0
    return order.length === want.length && want.every((id) => order.includes(id))
  }
  if (v === 'coding') {
    const code = str(r.code).trim()
    const starter = str(payload && payload.starter && payload.starter[r.language]).trim()
    return !!code && code !== starter
  }
  if (v === 'sql') return !!str(r.query).trim()
  if (v === 'video') return !!str(r.text).trim() || r.aloud === true
  return !!str(r.text).trim()
}

// --- the "most / least effective" grid -----------------------------------------------------------------------------------
// One option cannot be both: choosing it in one column takes it out of the other.
export function sjtPick(response, optionId, column) {
  const r = { most: str(response && response.most), least: str(response && response.least) }
  const id = str(optionId)
  const other = column === 'most' ? 'least' : 'most'
  r[column] = id
  if (r[other] === id) r[other] = ''
  return r
}

// --- a ranking -------------------------------------------------------------------------------------------------------------
// The order with the item at `from` moved to `to` (both clamped to the list); a new array, the old one untouched.
export function moveItem(order, from, to) {
  const out = [...(order || [])]
  if (from < 0 || from >= out.length) return out
  const at = Math.max(0, Math.min(out.length - 1, to))
  const [it] = out.splice(from, 1)
  out.splice(at, 0, it)
  return out
}
// How many items stand where the reference puts them.
export function positionsRight(order, reference) {
  const a = (order || []).map(String), b = (reference || []).map(String)
  return a.reduce((n, id, i) => n + (b[i] === id ? 1 : 0), 0)
}

// --- an option after the solution is known -------------------------------------------------------------------------------
// right: picked and correct; wrong: picked and not correct; missed: correct and not picked; '' nothing to say.
export function optionVerdict(qtype, optionId, solution, response) {
  if (!solution) return ''
  const id = str(optionId)
  const correct = qtype === 'multiple_choice' ? (solution.correct || []).map(String).includes(id) : str(solution.correct) === id
  const picked = qtype === 'multiple_choice' ? ((response && response.choices) || []).map(String).includes(id) : str(response && response.choice) === id
  if (picked) return correct ? 'right' : 'wrong'
  return correct ? 'missed' : ''
}

// --- code ---------------------------------------------------------------------------------------------------------------
// The editor's language for a language as a question names it ("Python 3", "C++", "JS"); '' when it has none.
export function langKey(name) {
  const s = str(name).toLowerCase().replace(/\s+/g, '')
  if (/^py|python/.test(s)) return 'python'
  if (/^(java)$|^java\d*$|^openjdk/.test(s)) return 'java'
  if (/^(js|javascript|node|nodejs|ecmascript)/.test(s)) return 'javascript'
  if (/^(ts|typescript)/.test(s)) return 'typescript'
  if (/^(c\+\+|cpp|cxx|c|cc|c\+\+\d+)$/.test(s)) return 'cpp'
  if (/sql/.test(s) || ['postgres', 'postgresql', 'sqlite', 'mysql', 'mariadb', 'tsql', 'mssql'].includes(s)) return 'sql'
  return ''
}
// Switching language keeps what was written in each: the code of the language left is kept, the code of the language
// chosen comes back (or its starter code). `codes` stays in the draft only; it is not part of the answer sent.
export function switchLanguage(response, language, payload = {}) {
  const r = response || {}
  const codes = { ...(r.codes || {}) }
  if (r.language) codes[r.language] = str(r.code)
  const code = language in codes ? codes[language] : str(payload.starter && payload.starter[language])
  return { language, code, codes }
}

// --- STAR --------------------------------------------------------------------------------------------------------------------
// The four parts composed into one answer, each under its name (labels in the interface language), empty parts left out.
export function starText(star, labels) {
  return ['s', 't', 'a', 'r'].filter((k) => str(star && star[k]).trim()).map((k) => `${labels[k]}: ${str(star[k]).trim()}`).join('\n\n')
}

// How long an answer is: words, where each Chinese, Japanese or Korean character counts as one (those are written
// without spaces between words).
export function wordCount(text) {
  const s = str(text)
  const CJK = /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]/g
  const cjk = (s.match(CJK) || []).length
  const rest = (s.replace(CJK, ' ').match(/[^\s\p{P}]+/gu) || []).length
  return cjk + rest
}

// --- what is saved -------------------------------------------------------------------------------------------------------------
// The answer as the server takes it (contract 1.3): what only the page uses (the code of other languages, the "I
// answered aloud" switch of a video answer is kept: it says what the answer is) goes.
export function forSubmit(qtype, response, payload = null) {
  const r = { ...(response || {}) }
  const v = viewOf(qtype, payload || {})
  if (v === 'coding') return { language: str(r.language), code: str(r.code) }
  if (v === 'sql') return { query: str(r.query) }
  if (v === 'single_choice') return { choice: str(r.choice) }
  if (v === 'multiple_choice') return { choices: (r.choices || []).map(String) }
  if (v === 'sjt') return { most: str(r.most), least: str(r.least) }
  if (v === 'ranking') return { order: (r.order || []).map(String) }
  if (v === 'video') return { text: str(r.text), aloud: !!r.aloud, prep_used: Math.round(Number(r.prep_used) || 0), answer_used: Math.round(Number(r.answer_used) || 0) }
  const out = { text: str(r.text) }
  if (r.star && ['s', 't', 'a', 'r'].some((k) => str(r.star[k]).trim())) out.star = { s: str(r.star.s), t: str(r.star.t), a: str(r.star.a), r: str(r.star.r) }
  return out
}

// Two answers the same? (key order does not matter)
export function same(a, b) { return canon(a) === canon(b) }
function canon(v) {
  if (Array.isArray(v)) return '[' + v.map(canon).join(',') + ']'
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().filter((k) => v[k] !== undefined).map((k) => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}'
  return JSON.stringify(v === undefined ? null : v)
}

// The drafts to save (PATCH /practice/{id} drafts, merged by the server into those it keeps): every question's answer by
// its id as text - a copy; an answer that is back to nothing is null, which takes its draft away there.
export function draftsToSave(responses, questions) {
  const out = {}
  for (const q of questions || []) {
    const r = responses[q.id] ?? responses[String(q.id)]
    out[String(q.id)] = !r || same(r, emptyResponse(q.qtype, q.payload)) ? null : JSON.parse(JSON.stringify(r))
  }
  return out
}
// The answer a question starts from when the page opens: its draft, else its last answer, else nothing.
export function startingResponse(q, drafts, attempt) {
  const d = drafts && (drafts[String(q.id)] ?? drafts[q.id])
  if (d && typeof d === 'object') return { ...emptyResponse(q.qtype, q.payload), ...d }
  if (attempt && attempt.response && typeof attempt.response === 'object') return { ...emptyResponse(q.qtype, q.payload), ...attempt.response }
  return emptyResponse(q.qtype, q.payload)
}

// --- the mock's clock ----------------------------------------------------------------------------------------------------------
// A server time is UTC without a zone (as everywhere in the program).
export const serverMs = (iso) => (iso ? new Date(/Z$|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z').getTime() : NaN)
// How far this browser's clock is from the server's (ms to add to Date.now()), from a server time read at `receivedAt`;
// 0 when the server said no time.
export function skewOf(serverNowIso, receivedAt) {
  const s = serverMs(serverNowIso)
  return Number.isFinite(s) ? s - receivedAt : 0
}
// The same from what the server said is left (practice.seconds_left, read at `receivedAt`): the server's now is the
// deadline less that. (It is whole seconds, so this is right to within one.)
export function skewFromLeft(deadlineIso, left, receivedAt) {
  const d = serverMs(deadlineIso)
  return Number.isFinite(d) && Number.isFinite(Number(left)) && left !== null ? d - Number(left) * 1000 - receivedAt : 0
}
// Seconds left before the deadline (never below 0); null without a deadline.
export function secondsLeft(deadlineIso, nowMs, skew = 0) {
  const d = serverMs(deadlineIso)
  if (!Number.isFinite(d)) return null
  return Math.max(0, Math.ceil((d - (nowMs + skew)) / 1000))
}
// The clock's tone: warn under five minutes, bad under one.
export const clockTone = (left) => (left === null ? '' : left <= 60 ? 'bad' : left <= 300 ? 'warn' : '')
// The moment just passed between two readings, to be acted on once: 300 (five minutes left), 60 (one), SAVE_AT (the
// drafts go now), 0 (time is up).
export const SAVE_AT = 10
export function crossed(before, now) {
  if (before === null || now === null) return null
  for (const at of [0, SAVE_AT, 60, 300]) if (before > at && now <= at) return at
  return null
}
// What a mock's page does at a moment of its clock. An answer sent after the deadline is refused, so at nought nothing
// is sent: the drafts autosaved before it are the answers (the server's finish takes them) - which is why they are
// saved once more a few seconds before the end, and the end only finishes.
export function atMoment(at) {
  if (at === 300 || at === 60) return 'warn'
  if (at === SAVE_AT) return 'save'
  if (at === 0) return 'finish'
  return ''
}
// Whether the answers not sent yet are sent before a finish: when the applicant finishes, yes; when the time is up, no.
export const sendsBeforeFinish = (auto) => !auto
// Help on a question (a hint, an explanation) shows like a solution: never in a mock that is not finished.
export const showsAssist = (practice) => !practice || practice.mode !== 'mock' || practice.state === 'finished'
// The session a practice belongs to: its own (a shared set is practised for the session whose plan links it), else
// the set's, else the page's.
export const sessionOf = (practice, set, fallback) => String((practice && practice.session_id) || (set && set.session_id) || fallback || '')

// --- a question's state, for the navigator ---------------------------------------------------------------------------------------
// correct / wrong only where it is known and may be shown (learning, or a finished practice); answered; draft;
// unanswered. A flag is said beside it, not instead of it.
export function stateOf(q, { response, attempt, reveal }) {
  if (attempt) {
    const c = attempt.score && attempt.score.correct
    if (reveal && c === true) return 'correct'
    if (reveal && c === false) return 'wrong'
    return 'answered'
  }
  if (response && !same(response, emptyResponse(q.qtype, q.payload))) return 'draft'
  return 'unanswered'
}

// --- the result of a practice -------------------------------------------------------------------------------------------------
// The figures of a finished practice: the server's result where it gives them, what the page holds where it does not.
// `scored`: only the questions with a fixed answer count in points; the others are listed with their evaluation's state.
export function summarise(practice, questions, attempts) {
  const res = (practice && practice.result) || {}
  const qs = questions || []
  const at = (q) => (attempts && (attempts[q.id] ?? attempts[String(q.id)])) || null
  const det = qs.filter((q) => isDeterministic(q.qtype))
  const detAnswered = det.filter((q) => at(q) && at(q).score)
  const points = detAnswered.reduce((n, q) => n + (Number(at(q).score.points) || 0), 0)
  const maxPoints = det.reduce((n, q) => n + (Number(at(q) && at(q).score && at(q).score.max) || maxOf(q)), 0)
  const wrong = res.wrong ? res.wrong.map(Number) : detAnswered.filter((q) => at(q).score.correct === false).map((q) => q.id)
  const reviewed = qs.filter((q) => !isDeterministic(q.qtype) && at(q)).map((q) => ({ q, attempt: at(q), state: evalState(at(q)) }))
  const started = serverMs(practice && practice.started_at), ended = serverMs(practice && practice.finished_at)
  return {
    answered: res.answered ?? qs.filter((q) => at(q)).length,
    total: res.total ?? qs.length,
    points: res.points ?? points,
    maxPoints: res.max_points ?? maxPoints,
    scored: res.scored ?? det.length,
    seconds: res.seconds ?? (Number.isFinite(started) && Number.isFinite(ended) ? Math.max(0, Math.round((ended - started) / 1000)) : null),
    wrong,
    weak: res.weak || [],
    reviewed,
  }
}
// The points a question with a fixed answer is worth (backend content.score): an SJT two (most, least, also when it asks
// for an order), a ranking one per position, a choice one.
const maxOf = (q) => (q.qtype === 'sjt' ? 2 : q.qtype === 'ranking' ? Math.max(1, ids(q.payload).length) : 1)

// Where the AI's word on an answer stands: done, under way, failed (it can be asked for again), or none.
export function evalState(attempt) {
  if (!attempt) return 'none'
  if (attempt.evaluation && attempt.evaluation.by !== 'self') return 'done'
  if (attempt.evaluation_error || attempt.evaluation_failed || attempt.eval_state === 'failed') return 'failed'
  if (attempt.evaluating_task || attempt.eval_state === 'queued' || attempt.eval_state === 'running') return 'waiting'
  return 'none'
}
