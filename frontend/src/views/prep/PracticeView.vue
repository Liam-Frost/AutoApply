<script setup>
import { t as T } from '../../i18n/catalog'
// A practice of a question set, on a page of its own: the questions one at a time, each drawn with the interaction its
// type needs (prep/questions/registry.js), a navigator of every question and its state, and - in a mock - the clock.
//
// Nothing typed is lost: what is written is saved as a draft a moment later (PATCH, with the question shown and the
// flags), so leaving or reloading the page comes back to exactly here; an answer that is sent is saved before any
// model looks at it. Learning: the program's score, the reference and the AI's evaluation come at once (the page asks
// again until the evaluation is there; when it failed the answer is kept and it can be asked for again). Mock: nothing
// is said about an answer (nor any help shown) before the end; the clock counts from the server's deadline, warns at five
// minutes and at one, saves the drafts once more ten seconds before the end and at nought finishes (the server takes
// the drafts saved in time as the answers: one sent after the deadline would be refused). At the end: the result - the questions with a fixed answer scored by
// the program, the AI's evaluations listed apart - and what to do next.
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { api, ROOT } from '../../api'
import DataState from '../../components/DataState.vue'
import EmptyState from '../../components/EmptyState.vue'
import Icon from '../../components/Icon.vue'
import IconButton from '../../components/IconButton.vue'
import Menu from '../../components/Menu.vue'
import PageHead from '../../components/PageHead.vue'
import { dataState, useRefresh } from '../../data'
import { lang } from '../../i18n/catalog'
import { duration } from '../../i18n/format'
import { clockText } from '../../prep'
import RichText from '../../prep/content/RichText.vue'
import AnswerFeedback from '../../prep/questions/AnswerFeedback.vue'
import { atMoment, clockTone, crossed, draftsToSave, sendsBeforeFinish, sessionOf, showsAssist, evalState, forSubmit, isComplete, isDeterministic, same, secondsLeft, skewFromLeft, skewOf, startingResponse, stateOf, summarise } from '../../prep/questions/logic'
import { isWide, ownsPrompt, rendererFor } from '../../prep/questions/registry'
import { ask, fmtTime, run, toast } from '../../ui'
import '../../styles/prep-practice.css'

const props = defineProps({ id: { type: String, required: true }, practiceId: { type: String, required: true } })
const router = useRouter()

// --- what is read -----------------------------------------------------------------------------------------------------------
const data = ref(null)
let skew = 0
async function read() {
  const at = Date.now()
  const d = await api.get('/preparation/practice/' + props.practiceId)
  const pr = d.practice || {}
  skew = d.now ? skewOf(d.now, at) : skewFromLeft(pr.deadline_at, pr.seconds_left, at)
  data.value = d
  seed(d)
  settleWaits(d)
}
const { st, load } = dataState(read)
const practice = computed(() => (data.value ? data.value.practice : null))
const set = computed(() => (data.value && data.value.set) || {})
const questions = computed(() => (data.value && data.value.questions) || [])
const attempts = computed(() => (data.value && data.value.attempts) || {})
const solutions = computed(() => (data.value && data.value.solutions) || {})
const mode = computed(() => (practice.value && practice.value.mode) || 'learning')
const mock = computed(() => mode.value === 'mock')
const active = computed(() => !!practice.value && practice.value.state === 'active')
const finished = computed(() => !!practice.value && practice.value.state === 'finished')
const allowBack = computed(() => {
  const c = (practice.value && practice.value.config) || set.value.config || {}
  return !mock.value || c.allow_back !== false
})
// (the practice's own session: a shared set of another session is practised for this one)
const sessionId = computed(() => sessionOf(practice.value, set.value, props.id))
const attemptOf = (q) => (q ? attempts.value[q.id] ?? attempts.value[String(q.id)] ?? null : null)
// (the assist actions exist when the server says what they gave: GET /practice returns `assist`)
const hasAssist = computed(() => !!data.value && 'assist' in data.value)

// --- the answers being written ------------------------------------------------------------------------------------------------
// Each question's answer starts from its draft, else its last answer (logic.startingResponse) - once: a read afterwards
// (the page asking for an evaluation) never puts the server's copy over what is being typed.
const responses = reactive({})
const flags = ref(new Set())
const idx = ref(0)
const furthest = ref(0)      // a mock that does not allow going back: the question reached, nothing before it
let seeded = false
function seed(d) {
  for (const q of d.questions || []) {
    if (q.id in responses) continue
    responses[q.id] = startingResponse(q, (d.practice && d.practice.drafts) || {}, d.attempts && (d.attempts[q.id] ?? d.attempts[String(q.id)]))
  }
  if (seeded) return
  seeded = true
  flags.value = new Set(((d.practice && d.practice.flags) || []).map(Number))
  const n = (d.questions || []).length
  idx.value = Math.max(0, Math.min(n - 1, Number(d.practice && d.practice.position) || 0))
  furthest.value = idx.value
}
const q = computed(() => questions.value[idx.value] || null)
const again = reactive(new Set())      // learning: "answer again" - the question is open again, its reference hidden
const reviewing = ref(false)           // a finished practice: going through the answers instead of the result

const reveal = (qq) => !!qq && (finished.value || (!mock.value && !!attemptOf(qq) && !again.has(qq.id)))
const solutionOf = (qq) => (reveal(qq) ? solutions.value[qq.id] ?? solutions.value[String(qq.id)] ?? null : null)
// (learning: an answer sent is shown with its feedback until "answer again"; a mock without going back takes no change)
const locked = (qq) => !active.value || (!!attemptOf(qq) && (mock.value ? !allowBack.value : !again.has(qq.id)))
const held = (qq) => mock.value && active.value && !!attemptOf(qq)
const sent = (qq) => { const a = attemptOf(qq); return !!a && same(forSubmit(qq.qtype, responses[qq.id], qq.payload), a.response) }
const complete = (qq) => !!qq && isComplete(qq.qtype, responses[qq.id], qq.payload)
const canSend = computed(() => !!q.value && !locked(q.value) && complete(q.value) && !(mock.value && sent(q.value)))
const stateAt = (qq) => stateOf(qq, { response: responses[qq.id], attempt: attemptOf(qq), reveal: reveal(qq) })
const answeredCount = computed(() => questions.value.filter((qq) => attemptOf(qq)).length)

// --- moving between questions ---------------------------------------------------------------------------------------------------
const canGo = (i) => i >= 0 && i < questions.value.length && (allowBack.value || !active.value || i >= furthest.value)
function go(i) {
  if (!canGo(i) || i === idx.value) return
  tally()
  idx.value = i
  furthest.value = Math.max(furthest.value, i)
  const el = document.querySelector('.pq-main')
  if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' })
}
// A mock that does not allow going back: "next" sends the answer first (it cannot be come back to).
async function next() {
  if (mock.value && !allowBack.value && active.value && q.value && complete(q.value) && !sent(q.value)) { if (!(await send())) return }
  go(idx.value + 1)
}
function toggleFlag() {
  const s = new Set(flags.value)
  s.has(q.value.id) ? s.delete(q.value.id) : s.add(q.value.id)
  flags.value = s
}

// --- time spent on each question (sent with its answer) -----------------------------------------------------------------------
const spent = {}
let shownAt = Date.now()
function tally() { if (q.value) spent[q.value.id] = (spent[q.value.id] || 0) + (Date.now() - shownAt) / 1000; shownAt = Date.now() }

// --- saving drafts --------------------------------------------------------------------------------------------------------------
const saving = ref('')      // '' | saving | saved | failed
let saveTimer = null
function patchBody() { return { position: idx.value, drafts: draftsToSave(responses, questions.value), flags: [...flags.value] } }
async function save() {
  clearTimeout(saveTimer); saveTimer = null
  if (!active.value) return
  saving.value = 'saving'
  try { await api.patch('/preparation/practice/' + props.practiceId, patchBody()); saving.value = 'saved' } catch (e) { saving.value = 'failed'; saveTimer = setTimeout(save, 8000) }
}
function saveSoon() { if (!active.value || !seeded) return; clearTimeout(saveTimer); saveTimer = setTimeout(save, 800) }
watch(() => [JSON.stringify(responses), idx.value, flags.value], saveSoon)
// leaving the page, closing the tab: what is waiting to be saved goes now (keepalive outlives the page)
function flushOnExit() {
  if (!saveTimer || !active.value) return
  clearTimeout(saveTimer); saveTimer = null
  try { fetch(ROOT + '/api/preparation/practice/' + props.practiceId, { method: 'PATCH', keepalive: true, headers: { 'Content-Type': 'application/json', 'X-Lang': lang.value }, body: JSON.stringify(patchBody()) }) } catch (e) { /* nothing more to do */ }
}
onBeforeRouteLeave(async () => { if (saveTimer) await save() })
onMounted(() => window.addEventListener('pagehide', flushOnExit))
onBeforeUnmount(() => { window.removeEventListener('pagehide', flushOnExit); flushOnExit() })

// --- sending an answer -----------------------------------------------------------------------------------------------------------
const evalSince = reactive({})       // attempt id -> when the page began to wait for its evaluation
const WAIT_MS = 4 * 60 * 1000
async function send(qq = q.value, quiet = false) {
  if (!qq) return false
  if (qq === q.value) tally()
  const body = { question_id: qq.id, response: forSubmit(qq.qtype, responses[qq.id], qq.payload), seconds_used: Math.min(24 * 3600, Math.round(spent[qq.id] || 0)) }
  const r = await run(() => api.post(`/preparation/practice/${props.practiceId}/answer`, body), quiet ? '' : mock.value ? T('prep.practice.savedAnswer') : '', null, { name: 'pq-answer', el: quiet ? null : undefined })
  if (!r || !r.attempt) return false
  data.value = { ...data.value, attempts: { ...attempts.value, [qq.id]: r.attempt }, solutions: r.solution ? { ...solutions.value, [qq.id]: r.solution } : solutions.value }
  again.delete(qq.id)
  if (evalState(r.attempt) === 'waiting') { evalSince[r.attempt.id] = Date.now(); seenTask.add(r.attempt.id) }
  return true
}
function answerAgain() { again.add(q.value.id) }
async function reevaluate(qq) {
  const a = attemptOf(qq)
  if (!a) return
  const r = await run(() => api.post(`/preparation/attempts/${a.id}/evaluate`), T('prep.att.evaluating'), null)
  if (r) { failedEval.delete(a.id); evalSince[a.id] = Date.now(); load() }
}
const evalFailed = (qq) => { const a = attemptOf(qq); return !!a && failedEval.has(a.id) }
const expecting = (qq) => { const a = attemptOf(qq); return !!a && !!evalSince[a.id] && !timedOut(qq) }
const timedOut = (qq) => { const a = attemptOf(qq); return !!a && !!evalSince[a.id] && Date.now() - evalSince[a.id] > WAIT_MS }
// An evaluation whose task was seen and is gone without an evaluation failed (the task's own error is in the work
// plan); the answer stays, and it can be asked for again.
const seenTask = new Set()
const failedEval = reactive(new Set())
function settleWaits(d) {
  for (const a of Object.values(d.attempts || {})) {
    if (!a) continue
    if (a.evaluating_task) { seenTask.add(a.id); failedEval.delete(a.id) }
    const st = evalState(a)
    if (st === 'done') { delete evalSince[a.id]; failedEval.delete(a.id); continue }
    if (seenTask.has(a.id) && !a.evaluating_task) { failedEval.add(a.id); seenTask.delete(a.id); delete evalSince[a.id] }
  }
  for (const [qid, w] of Object.entries(assistWait)) {
    const got = assistOf(qid, d).length
    const a = d.attempts && d.attempts[qid]
    if (got > w.n || (w.action === 'analyse' && a && a.evaluation && a.evaluation.assist) || Date.now() - w.at > WAIT_MS) delete assistWait[qid]
  }
}
const waitingAny = computed(() => {
  if (Object.keys(assistWait).length) return true
  if (mock.value && !finished.value) return false
  return questions.value.some((qq) => { const a = attemptOf(qq); return !!a && !isDeterministic(qq.qtype) && evalState(a) === 'waiting' && !timedOut(qq) })
    || Object.values(evalSince).some((at) => Date.now() - at <= WAIT_MS)
})
useRefresh(load, { every: 4000, when: () => !!data.value && waitingAny.value })

// --- the mock's clock ---------------------------------------------------------------------------------------------------------------
const now = ref(Date.now())
let ticker = null
onMounted(() => { ticker = setInterval(() => { now.value = Date.now() }, 1000) })
onBeforeUnmount(() => clearInterval(ticker))
const left = computed(() => (practice.value && active.value ? secondsLeft(practice.value.deadline_at, now.value, skew) : null))
const said = ref('')
let finishing = false
watch(left, (v, before) => {
  const at = crossed(before ?? null, v)
  if (at === null) return
  const what = atMoment(at)
  if (what === 'warn') { said.value = T('prep.practice.timer.left', { t: clockText(at) }); toast(said.value, 'warn') }
  if (what === 'save') save()
  if (what === 'finish') { said.value = T('prep.practice.timer.up'); finish(true) }
})

// --- finishing ------------------------------------------------------------------------------------------------------------------------
// What is answered and not yet sent (a draft that can be sent, or an answer changed since it was sent) is sent first -
// when the applicant finishes. When the time is up an answer is no longer taken: the drafts saved before it count
// (the server's finish takes them as the answers).
async function finish(auto = false) {
  if (finishing || !active.value) return
  if (!auto) {
    const open = questions.value.filter((qq) => !attemptOf(qq) && !complete(qq)).length
    if (!(await ask(open ? T('prep.practice.finishAskOpen', { n: open }, open) : T('prep.practice.finishAsk'), { ok: T('prep.practice.finish') }))) return
  }
  finishing = true
  try {
    tally()
    if (sendsBeforeFinish(auto)) for (const qq of questions.value) if (complete(qq) && !sent(qq) && !locked(qq)) await send(qq, true)
    await save()
    const r = await run(() => api.post(`/preparation/practice/${props.practiceId}/finish`), auto ? T('prep.practice.timer.finished') : '', load, { name: 'pq-finish', el: auto ? null : undefined })
    if (r) reviewing.value = false
  } finally { finishing = false }
}
async function abandon() {
  if (!(await ask(T('prep.practice.abandonAsk'), { ok: T('prep.practice.abandon'), danger: true }))) return
  clearTimeout(saveTimer); saveTimer = null
  if (await run(() => api.post(`/preparation/practice/${props.practiceId}/abandon`), T('prep.practice.abandoned'), null)) router.push(backTo.value)
}
const menu = computed(() => [{ id: 'abandon', label: T('prep.practice.abandon'), icon: 'x', danger: true }])
function pickMenu(id) { if (id === 'abandon') abandon() }

// --- the result ------------------------------------------------------------------------------------------------------------------------
const sum = computed(() => (finished.value ? summarise(practice.value, questions.value, attempts.value) : null))
const byId = (id) => questions.value.find((qq) => Number(qq.id) === Number(id)) || null
const wrongQs = computed(() => (sum.value ? sum.value.wrong.map(byId).filter(Boolean) : []))
function review(qq) { reviewing.value = true; go(questions.value.indexOf(qq)); if (questions.value.indexOf(qq) === idx.value) shownAt = Date.now() }
async function startAnother(body) {
  const root = set.value.root || practice.value.set_id
  const r = await run(() => api.post(`/preparation/sets/${root}/practice`, { ...body, session_id: Number(sessionId.value) }), '', null, { name: 'pq-new' })
  if (r) router.push(`/preparation/sessions/${sessionId.value}/practice/${(r.practice || r).id}`)
}
const redoWrong = () => startAnother({ mode: 'learning', question_ids: sum.value.wrong, fresh: true })
const practiseAgain = () => startAnother({ mode: mode.value, fresh: true })
const backTo = computed(() => `/preparation/sessions/${sessionId.value}/study`)
const planTo = computed(() => `/preparation/sessions/${sessionId.value}/plan`)
const history = computed(() => ((data.value && data.value.history) || []).filter((h) => h.id !== (practice.value && practice.value.id)).slice(0, 5))
load()
watch(() => props.practiceId, () => { seeded = false; for (const k of Object.keys(responses)) delete responses[k]; again.clear(); reviewing.value = false; load() })

// --- assist (learning) ------------------------------------------------------------------------------------------------------------------
const assistWait = reactive({})      // question id -> { action, n: results before, at }
const assistOf = (qid, d = data.value) => ((d && showsAssist(d.practice) && d.assist && (d.assist[qid] ?? d.assist[String(qid)])) || [])
const assistItems = computed(() => {
  const qq = q.value
  if (!qq || mock.value || !hasAssist.value) return []
  const a = attemptOf(qq)
  const answered = !!a && reveal(qq)
  const out = []
  if (!answered && active.value) out.push({ id: 'hint', label: T('prep.practice.assist.hint'), icon: 'help' })
  if (answered) out.push({ id: 'explain', label: T('prep.practice.assist.explain'), icon: 'book' })
  out.push({ id: 'similar', label: T('prep.practice.assist.similar'), icon: 'plus' })
  if (answered && (a.score || (a.evaluation && a.evaluation.by !== 'self'))) out.push({ id: 'analyse', label: T('prep.practice.assist.analyse'), icon: 'search' })
  return out
})
async function assist(action) {
  const qq = q.value
  const a = attemptOf(qq)
  const body = action === 'analyse' ? { action, attempt_id: a.id } : { action, question_id: qq.id }
  const r = await run(() => api.post('/preparation/assist', body), action === 'similar' ? T('prep.practice.assist.similarQueued') : T('prep.practice.assist.queued'), null, { name: 'pq-assist' })
  if (r) assistWait[qq.id] = { action, n: assistOf(qq.id).length, at: Date.now() }
}
const ASSIST_TITLE = { hint: 'prep.practice.assist.hintTitle', explain: 'prep.practice.assist.explainTitle', similar: 'prep.practice.assist.similarTitle', deepen: 'prep.practice.assist.moreTitle', more_practice: 'prep.practice.assist.moreTitle' }
const assistTitle = (a) => T(ASSIST_TITLE[a] || 'prep.practice.assist.otherTitle')

// --- words -----------------------------------------------------------------------------------------------------------------------------
const KNOWN_TYPES = ['single_choice', 'multiple_choice', 'sjt', 'ranking', 'coding', 'sql', 'tech_qa', 'behavioral', 'project_deep_dive', 'system_design', 'case', 'open', 'video']
const typeName = (qq) => T('prep.q.type.' + (KNOWN_TYPES.includes(qq.qtype) ? qq.qtype : 'open'))
const PROV = ['original', 'original_reported_topic', 'original_posting', 'public_resource', 'candidate_reported', 'own_experience']
const provName = (qq) => T('prep.q.prov.' + (PROV.includes(qq.provenance) ? qq.provenance : 'original'))
const STATES = { unanswered: '', draft: 'draft', answered: 'answered', correct: 'correct', wrong: 'wrong' }
const navLabel = (qq, i) => [T('prep.practice.nav.n', { n: i + 1 }), T('prep.practice.state.' + stateAt(qq)), flags.value.has(qq.id) ? T('prep.practice.state.flagged') : ''].filter(Boolean).join(', ')
const timeUsed = computed(() => {
  const n = sum.value ? sum.value.seconds : null
  if (n === null || n === undefined) return '—'
  const h = Math.floor(n / 3600), m = Math.floor((n % 3600) / 60), sec = n % 60
  return duration(h ? { hours: h, minutes: m } : m ? { minutes: m, seconds: sec } : { seconds: sec })
})
</script>

<template>
  <DataState :s="st" :what="$t('prep.practice.what')" @retry="load" />
  <template v-if="st.at && practice">
    <PageHead class="pq-head" :title="set.title || $t('prep.practice.untitled')">
      <template #sub>
        <div class="pq-sub">
          <span class="tag" :class="mock ? 'warn' : 'info'">{{ mock ? $t('prep.practice.modeName.mock') : $t('prep.practice.modeName.learning') }}</span>
          <span v-if="questions.length && !(finished && !reviewing)" class="meta num">{{ $t('prep.practice.nOfN', { n: idx + 1, total: questions.length }) }}</span>
          <span v-if="finished" class="meta">{{ $t('prep.practice.finishedAt', { time: fmtTime(practice.finished_at) }) }}</span>
          <span v-else-if="practice.state === 'abandoned'" class="meta">{{ $t('prep.practice.wasAbandoned') }}</span>
          <span v-if="active" class="meta pq-saved" :class="saving" role="status">{{ saving === 'saving' ? $t('prep.practice.saving') : saving === 'failed' ? $t('prep.practice.saveFailed') : saving === 'saved' ? $t('prep.practice.draftSaved') : '' }}</span>
        </div>
      </template>
      <RouterLink class="btn ghost" :to="backTo"><Icon name="back" />{{ $t('prep.practice.back') }}</RouterLink>
      <span v-if="left !== null" class="pq-timer num" :class="clockTone(left)" role="timer" :aria-label="$t('prep.practice.timer.label', { t: clockText(left) })"><Icon name="clock" />{{ clockText(left) }}</span>
      <Menu v-if="active" :items="menu" :label="$t('prep.practice.more')" @pick="pickMenu" />
      <button v-if="active" type="button" :class="answeredCount === questions.length ? 'primary' : ''" @click="finish(false)"><Icon name="check" />{{ $t('prep.practice.finish') }}</button>
      <button v-if="finished && reviewing" type="button" class="primary" @click="reviewing = false"><Icon name="chart" />{{ $t('prep.practice.toResult') }}</button>
    </PageHead>
    <span class="sr-only" role="status" aria-live="assertive">{{ said }}</span>

    <EmptyState v-if="!questions.length" icon="clipboard" :title="$t('prep.practice.noQuestions')" :text="$t('prep.practice.noQuestionsText')">
      <RouterLink class="btn" :to="backTo">{{ $t('prep.practice.back') }}</RouterLink>
    </EmptyState>

    <!-- the result of a finished practice -->
    <section v-else-if="finished && !reviewing && sum" class="pq-result" :aria-label="$t('prep.practice.result.title')">
      <div class="card">
        <div class="card-title">{{ $t('prep.practice.result.title') }}</div>
        <div class="pq-figures">
          <div class="pq-fig"><span class="pq-fig-n num">{{ sum.answered }} / {{ sum.total }}</span><span class="t-meta">{{ $t('prep.practice.result.answered') }}</span></div>
          <div class="pq-fig"><span class="pq-fig-n num">{{ timeUsed }}</span><span class="t-meta">{{ $t('prep.practice.result.time') }}</span></div>
          <div v-if="sum.scored" class="pq-fig"><span class="pq-fig-n num">{{ sum.points }} / {{ sum.maxPoints }}</span><span class="t-meta">{{ $t('prep.practice.result.points', { n: sum.scored }, sum.scored) }}</span></div>
          <div v-if="sum.reviewed.length" class="pq-fig"><span class="pq-fig-n num">{{ sum.reviewed.filter((x) => x.state === 'done').length }} / {{ sum.reviewed.length }}</span><span class="t-meta">{{ $t('prep.practice.result.evaluated') }}</span></div>
        </div>
        <p v-if="sum.scored" class="t-meta">{{ $t('prep.practice.result.pointsNote') }}</p>
        <div class="actions pq-result-acts">
          <button v-if="sum.wrong.length" type="button" class="primary" @click="redoWrong"><Icon name="refresh" />{{ $t('prep.practice.result.redoWrong', { n: sum.wrong.length }, sum.wrong.length) }}</button>
          <button type="button" @click="practiseAgain"><Icon name="play" />{{ $t('prep.practice.result.again') }}</button>
          <button type="button" class="ghost" @click="review(questions[0])"><Icon name="eye" />{{ $t('prep.practice.result.review') }}</button>
          <span class="grow"></span>
          <RouterLink class="btn ghost" :to="planTo"><Icon name="back" />{{ $t('prep.practice.result.toPlan') }}</RouterLink>
        </div>
      </div>

      <div class="pq-result-cols">
        <div v-if="wrongQs.length" class="card">
          <div class="card-title">{{ $t('prep.practice.result.wrong') }}</div>
          <ul class="pq-list">
            <li v-for="qq in wrongQs" :key="qq.id"><button type="button" class="link-btn" @click="review(qq)">{{ $t('prep.practice.nav.n', { n: questions.indexOf(qq) + 1 }) }} · <span data-notr>{{ qq.title || typeName(qq) }}</span></button>
              <span v-if="attemptOf(qq) && attemptOf(qq).score" class="t-meta">{{ $t('prep.q.score.points', { n: attemptOf(qq).score.points, max: attemptOf(qq).score.max }) }}</span></li>
          </ul>
        </div>
        <div v-if="sum.reviewed.length" class="card">
          <div class="card-title">{{ $t('prep.practice.result.ai') }}</div>
          <ul class="pq-list">
            <li v-for="x in sum.reviewed" :key="x.q.id">
              <button type="button" class="link-btn" @click="review(x.q)">{{ $t('prep.practice.nav.n', { n: questions.indexOf(x.q) + 1 }) }} · <span data-notr>{{ x.q.title || typeName(x.q) }}</span></button>
              <span class="pq-eval-state" :class="x.state"><span v-if="x.state === 'waiting'" class="spin" aria-hidden="true"></span>{{ $t('prep.practice.evalState.' + x.state) }}</span>
              <button v-if="x.state === 'failed' || x.state === 'none'" type="button" class="sm ghost" @click="reevaluate(x.q)"><Icon name="refresh" />{{ $t('prep.q.eval.retry') }}</button>
            </li>
          </ul>
          <p class="t-meta">{{ $t('prep.practice.result.aiNote') }}</p>
        </div>
        <div v-if="sum.weak.length" class="card">
          <div class="card-title">{{ $t('prep.practice.result.weak') }}</div>
          <div class="pq-chips"><span v-for="w in sum.weak" :key="w" class="tag" data-notr>{{ w }}</span></div>
        </div>
        <div v-if="history.length" class="card">
          <div class="card-title">{{ $t('prep.practice.result.history') }}</div>
          <ul class="pq-list">
            <li v-for="h in history" :key="h.id"><span class="t-secondary">{{ fmtTime(h.finished_at || h.started_at) }}</span>
              <span class="meta">{{ h.mode === 'mock' ? $t('prep.practice.modeName.mock') : $t('prep.practice.modeName.learning') }}</span>
              <span v-if="h.result && h.result.max_points" class="meta num">{{ h.result.points }} / {{ h.result.max_points }}</span>
              <span v-else-if="h.state !== 'finished'" class="meta">{{ $t('prep.practice.hstate.' + (h.state === 'active' ? 'active' : 'abandoned')) }}</span></li>
          </ul>
        </div>
      </div>
    </section>

    <!-- the runner -->
    <div v-else-if="q" class="pq-body" :class="{ wide: isWide(q.qtype) }">
      <nav class="pq-nav" :aria-label="$t('prep.practice.nav.label')">
        <ol class="pq-nav-list">
          <li v-for="(qq, i) in questions" :key="qq.id">
            <button type="button" class="pq-nav-btn num" :class="[STATES[stateAt(qq)], { cur: i === idx, flagged: flags.has(qq.id) }]" :aria-current="i === idx ? 'step' : null"
              :aria-label="navLabel(qq, i)" :disabled="!canGo(i) && i !== idx" @click="go(i)">{{ i + 1 }}<span v-if="flags.has(qq.id)" class="pq-flag-dot" aria-hidden="true"></span></button>
          </li>
        </ol>
        <div class="pq-legend t-meta" aria-hidden="true">
          <span><i class="pq-key answered"></i>{{ $t('prep.practice.state.answered') }}</span>
          <span><i class="pq-key draft"></i>{{ $t('prep.practice.state.draft') }}</span>
          <span v-if="!mock || finished"><i class="pq-key correct"></i>{{ $t('prep.practice.state.correct') }}</span>
          <span v-if="!mock || finished"><i class="pq-key wrong"></i>{{ $t('prep.practice.state.wrong') }}</span>
          <span><i class="pq-key flagged"></i>{{ $t('prep.practice.state.flagged') }}</span>
        </div>
        <p v-if="mock && !allowBack && active" class="t-meta pq-noback"><Icon name="info" />{{ $t('prep.practice.noBack') }}</p>
      </nav>

      <article :key="q.id" class="card pq-main" :aria-label="$t('prep.practice.nav.n', { n: idx + 1 })">
        <header class="pq-q-head">
          <div class="pq-q-meta">
            <span class="pq-q-n">{{ $t('prep.practice.nav.n', { n: idx + 1 }) }}</span>
            <span class="meta">{{ typeName(q) }}</span>
            <span v-if="q.difficulty" class="meta">{{ $t('prep.q.difficulty.' + (['easy', 'medium', 'hard'].includes(q.difficulty) ? q.difficulty : 'medium')) }}</span>
            <span v-if="q.minutes" class="meta">{{ $t('prep.q.minutes', { n: q.minutes }, q.minutes) }}</span>
            <span v-for="c in (q.competencies || []).slice(0, 3)" :key="c" class="tag pq-comp" data-notr>{{ c }}</span>
          </div>
          <span class="grow"></span>
          <Menu v-if="assistItems.length" :items="assistItems" :label="$t('prep.practice.assist.label')" icon="help" @pick="assist" />
          <IconButton v-if="active" icon="star" :label="flags.has(q.id) ? $t('prep.practice.unflag') : $t('prep.practice.flag')" :pressed="flags.has(q.id)" :class="{ 'pq-flag-on': flags.has(q.id) }" @click="toggleFlag" />
        </header>
        <h3 v-if="q.title" class="pq-q-title" data-notr>{{ q.title }}</h3>
        <RichText v-if="!ownsPrompt(q.qtype) && q.prompt" class="pq-prompt" :text="q.prompt" />
        <p class="t-meta pq-prov"><Icon name="info" />{{ provName(q) }}<template v-if="q.provenance_note"> · <span data-notr>{{ q.provenance_note }}</span></template></p>

        <component :is="rendererFor(q.qtype, q.payload)" v-model="responses[q.id]" :question="q" :disabled="locked(q)" :solution="solutionOf(q)" :score="reveal(q) && attemptOf(q) ? attemptOf(q).score : null">
          <template #feedback>
            <AnswerFeedback v-if="attemptOf(q) && !again.has(q.id)" :question="q" :attempt="attemptOf(q)" :reveal="reveal(q)" :held="held(q)" :timed-out="timedOut(q)" :failed="evalFailed(q)" :expecting="expecting(q)" @retry="reevaluate(q)" />
          </template>
        </component>

        <section v-if="assistOf(q.id).length || assistWait[q.id]" class="pq-assist" :aria-label="$t('prep.practice.assist.label')">
          <div v-for="(x, i) in assistOf(q.id)" :key="i" class="pq-assist-item">
            <div class="q-given-head"><Icon name="bot" />{{ assistTitle(x.action) }}<span class="t-meta">{{ fmtTime(x.at) }}</span></div>
            <RichText :text="x.text || ''" />
          </div>
          <p v-if="assistWait[q.id]" class="t-secondary pq-assist-wait" role="status"><span class="spin" aria-hidden="true"></span>{{ $t('prep.practice.assist.waiting') }}</p>
        </section>

        <footer class="pq-foot">
          <button type="button" class="ghost" :disabled="!canGo(idx - 1)" @click="go(idx - 1)"><Icon name="back" />{{ $t('prep.practice.prev') }}</button>
          <span class="grow pq-foot-note t-meta">
            <template v-if="active && mock && attemptOf(q) && !sent(q)">{{ $t('prep.practice.changed') }}</template>
            <template v-else-if="active && !locked(q) && !complete(q)">{{ $t('prep.practice.notComplete') }}</template>
          </span>
          <button v-if="active && !mock && attemptOf(q) && !again.has(q.id) && !isDeterministic(q.qtype)" type="button" @click="answerAgain"><Icon name="edit" />{{ $t('prep.practice.answerAgain') }}</button>
          <button v-if="active && !locked(q)" type="button" :class="{ primary: canSend }" :disabled="!canSend" @click="send()">
            <Icon name="send" />{{ mock ? (attemptOf(q) ? $t('prep.practice.saveChange') : $t('prep.practice.saveAnswer')) : $t('prep.practice.check') }}</button>
          <button v-if="idx < questions.length - 1" type="button" :class="{ primary: !canSend && (!active || !!attemptOf(q) || mock) }" @click="next">{{ mock && !allowBack && active && complete(q) && !sent(q) ? $t('prep.practice.sendNext') : $t('prep.practice.next') }}<Icon name="forward" /></button>
          <button v-else-if="active" type="button" :class="{ primary: !canSend }" @click="finish(false)"><Icon name="check" />{{ $t('prep.practice.finish') }}</button>
        </footer>
      </article>
    </div>
  </template>
</template>
