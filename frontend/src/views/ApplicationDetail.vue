<script setup>
import { versioned } from '../materialForms'
import { t as T } from '../i18n/catalog'
// One application, its only home (plan §8.4): where it stands and whose move it is, with what can be done now - and
// everything that can be done under "More"; then the record (every answer), the agent, the materials, the mail, the
// whole story and the posting. What was the draft page is the record here (RecordPanel).
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { reviewAction, reviewReason, reviewRequest } from '../materialReview'
import MaterialPlan from '../components/MaterialPlan.vue'
import AgentJournal from '../components/AgentJournal.vue'
import VerificationRecovery from '../components/VerificationRecovery.vue'
import Icon from '../components/Icon.vue'
import IconButton from '../components/IconButton.vue'
import Menu from '../components/Menu.vue'
import PageHead from '../components/PageHead.vue'
import SupplementPanel from '../components/SupplementPanel.vue'
import RecordPanel from '../components/RecordPanel.vue'
import SectionHead from '../components/SectionHead.vue'
import Status from '../components/Status.vue'
import DataState from '../components/DataState.vue'
import Tabs from '../components/Tabs.vue'
import TechDetails from '../components/TechDetails.vue'
import Trunc from '../components/Trunc.vue'
import { deadlineLabel, parseDeadline } from '../dates'
import { renderMarkdown } from '../md'
import { ask, fmtTime, run, toast } from '../ui'
import ActivityTimeline from '../components/ActivityTimeline.vue'
import RecruitmentPipeline from './RecruitmentPipeline.vue'
import { actionName, applicationNotices, calendarLink, eventDate, nextAction, pipelineLink, reviewLink, reviewReason as mailReviewReason } from '../recruitment'
import AppPrepBlock from './prep/AppPrepBlock.vue'
import { asDate, dateTimeOf, dayText, stampDay } from '../i18n/format'
import { dirLabel } from '../directions'

const props = defineProps({ id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()
const a = ref(null)
const inputId = ref(null)
const mailedFile = (item) => `api/mail/out/${item.outgoing_id}/attachment/${encodeURIComponent(item.name)}?${new URLSearchParams(item.reference)}`
watch(() => props.id, () => { inputId.value = null })
const verification = ref(null)
let verificationTimer, polling, loading
async function checkWindow() {
  const id = props.id
  if (polling?.id === id) return
  const request = { id }
  polling = request
  try {
    const windows = await api.get('/remote')
    if (polling !== request || id !== props.id) return
    const shown = a.value
    const native = windows.find(w => w.mode === 'native' && String(w.application_id) === id)
    const wasOpen = verification.value
    verification.value = native
    if (!loading && shown && (shown.recovery || wasOpen || native || shown.running_task)) {
      const latest = await api.get('/applications/' + id)
      if (polling !== request || loading || shown !== a.value) return
      // Expiry and a rescheduled check can change the card without changing its generation.
      // Leave the current draft and any in-progress answers alone until the recovery changes.
      if (latest.recovery?.generation !== shown.recovery?.generation) await load()
      else shown.recovery = latest.recovery
    }
  } catch { if (polling === request) verification.value = null }
  finally { if (polling === request) polling = null }
}
onMounted(() => { checkWindow(); verificationTimer = setInterval(checkWindow, 3000) })
onBeforeUnmount(() => clearInterval(verificationTimer))
watch(() => props.id, () => { verification.value = null; checkWindow() })
const d = ref(null)              // the record (the draft that counts), when there is one
const failed = ref('')
const panel = ref('')            // the form open under the status: outcome | note | fix
const others = ref(null)         // mails the program could not put on any application
const showJd = ref(false)

async function load() {
  const id = props.id
  const request = { id }
  loading = request
  try {
    const got = await api.get('/applications/' + id)
    if (loading !== request || id !== props.id) return
    const draft = got.draft_id ? await api.get('/drafts/' + got.draft_id).catch(() => null) : null
    if (loading !== request || id !== props.id) return
    d.value = draft
    a.value = got
    failed.value = ''
  } catch (e) { if (loading === request && id === props.id) failed.value = e.message }
  finally { if (loading === request) loading = null }
}
// one action at a time: they all change where the application stands
const act = (fn, ok, opts = {}) => run(fn, ok, load, { name: 'app', ...opts })
const actOnRecord = (record, action, ok, fields = {}) => act(() => reviewAction(() => api.post(`/drafts/${record.id}/${action}`, reviewRequest(record, fields))), ok)
function recover(command) {
  const generation = a.value.recovery.generation
  return act(async () => {
    try { await api.post('/applications/' + props.id + '/recovery', { command, generation }) }
    catch (error) { if (error.status === 409) await load(); throw error }
  }, T('recovery.updated'))
}

// --- the tabs: the record, the agent, materials, mail, the story, the posting (the open one is in the address: #record)
const TABS = ['record', 'agent', 'pipeline', 'materials', 'mail', 'timeline', 'job']
const tab = ref('')
const firstTab = () => {
  const h = (route.hash || '').slice(1)
  if (TABS.includes(h)) return h
  if (hasRequests.value) return 'materials'
  if (d.value && ['pending', 'approved'].includes(d.value.review_status)) return 'record'
  if (a.value && (a.value.running_task || a.value.run_expected)) return 'agent'
  return 'record'
}
function openTab(k) { tab.value = k; router.replace({ hash: '#' + k, query: {} }) }
// (from the time line: the mail on its own tab, brought into view and marked)
const pickedMail = ref('')
function showMail(id) {
  pickedMail.value = id
  openTab('mail')
  nextTick(() => { const el = document.getElementById('mail-' + id); if (el) el.scrollIntoView({ block: 'center' }) })
}
watch(() => route.hash, () => { const h = (route.hash || '').slice(1); if (TABS.includes(h)) tab.value = h })
const tabCount = (k) => (!a.value ? 0 : k === 'mail' ? a.value.mails.length : k === 'materials' ? a.value.materials.length : k === 'timeline' ? a.value.timeline.length : 0)

// --- what can be done, and the few that matter now --------------------------------------------------------------------
const pending = computed(() => !!d.value && d.value.review_status === 'pending' && !a.value?.unknown)
const notOut = computed(() => !!a.value && !a.value.sent && !a.value.unknown && a.value.status !== 'withdrawn')
const WHO = { me: 'applications.who.me', agent: 'applications.who.agent', them: 'applications.who.them' }      // (the list's words: one name for whose move it is)
// a dated step of the hiring wears the calendar's colour of its kind, as in the list
const EV = { interview: 'ev-interview', assessment: 'ev-assessment', offer: 'ev-offer' }

async function withdraw() {
  if (!(await ask(T('application.withdrawAsk'), { ok: T('application.do.withdraw'), danger: true }))) return
  await act(() => api.post(`/applications/${props.id}/withdraw`), T('application.withdrawn'))
}
async function notSubmitted() {
  const id = props.id
  const seen = reviewRequest(a.value.seen, { not_submitted: true })
  if (!(await ask(T('application.notSubmittedAsk'), { ok: T('application.notSubmittedOk') }))) return
  await act(() => reviewAction(() => api.post(`/applications/${id}/not-submitted`, seen)), T('application.rerunStarted'))
}
async function discard() {
  const record = d.value
  if (!(await ask(T('application.discardAsk'), { ok: T('application.do.discard'), danger: true }))) return
  await actOnRecord(record, 'reject', T('application.discarded'), { withdraw: false })
}
function answer() { openTab('record') }

const hasRequests = computed(() => notOut.value && ['waiting', 'queued'].includes(a.value?.supplements))
const ACTIONS = {
  supply: { label: () => T(a.value.supplements === 'queued' ? 'supplement.track' : 'supplement.title'), when: () => hasRequests.value, run: () => openTab('materials') },
  approve: { label: () => (d.value && d.value.policy === 'hand_over' ? T('application.do.approveHandOver') : T('application.do.approve')), when: () => pending.value,
    disabled: () => (d.value.unresolved.length ? T('application.answerFirst') : d.value.can_act ? '' : reviewReason(d.value.reasons?.[0])), run: () => actOnRecord(d.value, 'approve', T('application.approved')) },
  rework: { label: () => T('application.do.rework'), when: () => pending.value, run: () => actOnRecord(d.value, 'reanswer', T('application.reworkStarted'), { input_id: inputId.value }) },
  answer: { label: () => T('application.do.answer'), when: () => a.value.act === 'answer', run: answer },
  execute: { label: () => T('application.do.execute'), when: () => !!d.value && d.value.review_status === 'approved' && ['failed', 'needs_human', 'approved', 'drifted'].includes(a.value.status) && !a.value.running_task,
    run: () => actOnRecord(d.value, 'execute', T('application.rerunStarted')) },
  rerun: { label: () => T('application.do.rerun'), when: () => notOut.value && !a.value.running_task && !pending.value && !(d.value && d.value.review_status === 'approved'),
    run: () => act(() => api.post(`/jobs/${a.value.job_id}/draft`, versioned(a.value.material_revision, { input_id: inputId.value })), T('application.rerunStarted')) },
  budget: { label: () => T('application.do.budget'), when: () => a.value.act === 'budget', run: () => act(() => api.post(`/applications/${props.id}/budget`), T('application.budgetGiven')) },
  check_mail: { label: () => T('application.do.checkMail'), when: () => a.value.unknown || a.value.status === 'submitted', run: () => act(() => api.post(`/applications/${props.id}/check-mail`), T('application.checkingMail')) },
  not_submitted: { label: () => T('application.do.notSubmitted'), when: () => a.value.unknown, run: notSubmitted },
  mark_submitted: { label: () => T('application.do.markSubmitted'), when: () => notOut.value || a.value.unknown, run: () => act(() => api.post(`/applications/${props.id}/mark-submitted`), T('application.markedSubmitted')) },
  handle: { label: () => T('application.do.handle'), when: () => a.value.act === 'handle' || notices.value.cards.length > 0, run: () => router.push('/todos') },
  stop: { label: () => T('application.do.stop'), when: () => !!a.value.running_task, run: () => act(() => api.post(`/tasks/${a.value.running_task}/stop`), T('journal.stopped')) },
  outcome: { label: () => T('application.do.outcome'), when: () => a.value.sent || a.value.unknown, run: () => openPanel('outcome') },
  withdraw: { label: () => T('application.do.withdraw'), when: () => notOut.value, run: withdraw },
  note: { label: () => (a.value.note ? T('application.do.editNote') : T('application.do.note')), when: () => true, run: () => openPanel('note') },
  fix: { label: () => T('application.do.fix'), when: () => true, run: () => openPanel('fix') },
  discard: { label: () => T('application.do.discard'), when: () => pending.value, run: discard },
  archive: { label: () => (a.value.archived ? T('application.do.unarchive') : T('application.do.archive')), when: () => true,
    run: () => act(() => api.post('/applications/bulk', { action: a.value.archived ? 'unarchive' : 'archive', ids: [a.value.id] }), a.value.archived ? T('application.unarchived') : T('application.archivedOk')) },
  open_job: { label: () => T('application.do.openJob'), when: () => true, run: () => router.push({ path: '/jobs', query: { open: a.value.job_id } }) },
  // (an employer met through this posting: its other postings are looked for from now on)
  // (already followed: said in its place, grey, so that a missing button is not taken for a missing feature)
  follow: { label: () => (a.value.employer_followed ? T('application.followedAlready', { p0: a.value.company }) : T('application.do.follow')),
    when: () => true, disabled: () => !!a.value.employer_followed, run: () => act(() => api.post(`/jobs/${a.value.job_id}/follow-employer`), T('application.followed', { p0: a.value.company })) },
}
// what matters now, by where it stands: at most three, the first one the main one
const mainKeys = computed(() => {
  const x = a.value
  if (!x) return []
  if (hasRequests.value) return ['supply']
  if (x.recovery) {
    if (x.unknown) return ['check_mail', 'mark_submitted', 'not_submitted']      // (the applicant's word settles an outcome that is not known, in a recovery too)
    if (pending.value && !d.value.locked && ['retry', 'needs_you'].includes(x.recovery.phase) && !['blocked', 'rejected', 'deadline'].includes(x.recovery.why)) {
      return d.value.unresolved.length ? ['answer'] : ['approve']
    }
    return []
  }
  let keys
  if (pending.value) keys = d.value.unresolved.length ? ['answer', 'rework'] : ['approve', 'rework']
  else if (x.act === 'budget') keys = ['budget', 'withdraw']
  else if (x.act === 'check_mail') keys = ['check_mail', 'mark_submitted', 'not_submitted']
  else if (x.act === 'rerun') keys = ['execute', 'rerun', 'mark_submitted']
  else if (x.act === 'answer') keys = ['answer', 'rerun']
  else if (x.act === 'handle') keys = ['handle', 'mark_submitted']
  else if (x.group === 'agent') keys = ['stop']
  else if (nextAction(x)?.owner === 'user') keys = []
  else if (x.group === 'sent') keys = ['check_mail']
  else if (x.archived) keys = ['archive']
  else keys = []
  return keys.filter((k) => ACTIONS[k].when()).slice(0, 3)
})
// Everything else that can be done, in one menu: not again what stands beside it as a button, and what takes the
// application or its record away last, apart.
const LAST = ['withdraw', 'discard']
const menuItems = computed(() => {
  if (!a.value) return []
  const keys = Object.keys(ACTIONS).filter((k) => (!hasRequests.value || !['approve', 'rework', 'execute', 'rerun', 'answer'].includes(k)) && (!a.value.recovery || ['stop','note','withdraw','open_job','follow','archive'].includes(k)) && ACTIONS[k].when() && !mainKeys.value.includes(k))
  const item = (k) => ({ id: k, label: ACTIONS[k].label(), disabled: !!(ACTIONS[k].disabled && ACTIONS[k].disabled()), danger: LAST.includes(k) })
  const calm = keys.filter((k) => !LAST.includes(k)), last = keys.filter((k) => LAST.includes(k))
  return [...calm.map(item), ...(calm.length && last.length ? [{ divider: true }] : []), ...last.map(item)]
})
// why a button that matters now cannot be pressed (a button that is off says nothing to a keyboard or a finger)
const blocked = computed(() => mainKeys.value.map((k) => (ACTIONS[k].disabled ? ACTIONS[k].disabled() : '')).find(Boolean) || '')
function doAction(k) { ACTIONS[k].run() }
const notices = computed(() => applicationNotices(a.value))
const latestCard = computed(() => notices.value.cards[0])
const otherCards = computed(() => notices.value.cards.slice(1).map((card) => ({ id: card.id, label: card.title })))
const cardLink = (id) => ({ path: '/todos', query: { todo: id } })

// --- the forms under the status: what came back, a note, a correction of the record -----------------------------------
// (a day in the applicant's own calendar: toISOString would give the UTC day, a day off in the evening west of Greenwich)
const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const today = () => ymd(new Date())
const outcome = ref({ status: 'interview', date: '', time: '', note: '' })
const note = ref('')
const fix = ref({ status: '', date: '', note: '' })
const BY_HAND = ['submitted', 'confirmed', 'assessment', 'interview', 'offer', 'rejected', 'withdrawn']
const OUTCOMES = ['confirmed', 'assessment', 'interview', 'offer', 'rejected']
function openPanel(k) {
  panel.value = k
  if (k === 'outcome') outcome.value = { status: 'interview', date: today(), time: '', note: '' }
  if (k === 'note') note.value = a.value.note || ''
  if (k === 'fix') fix.value = { status: a.value.sent || a.value.status === 'withdrawn' ? a.value.status : '', date: a.value.submitted_at ? ymd(asDate(a.value.submitted_at)) : '', note: '' }
}
async function saveOutcome() {
  if (await act(() => api.post(`/applications/${props.id}/outcome`, outcome.value), T('application.outcomeSaved'))) panel.value = ''
}
async function saveNote() {
  if (await act(() => api.put(`/applications/${props.id}/note`, { note: note.value }), T('application.noteSaved'))) panel.value = ''
}
async function saveFix() {
  const body = { note: fix.value.note }
  if (fix.value.status && fix.value.status !== a.value.status) body.status = fix.value.status
  if (fix.value.date && fix.value.date !== (a.value.submitted_at || '').slice(0, 10)) body.submitted_at = fix.value.date + 'T12:00:00'
  if (!body.status && !body.submitted_at && !body.note) { panel.value = ''; return }
  if (await act(() => api.post(`/applications/${props.id}/correct`, body), T('application.recorded'))) panel.value = ''
}

// --- mail -------------------------------------------------------------------------------------------------------------
async function mailAction(m, action) {
  if (action !== 'undo') return unlink(m)
  const change = m.rejection_correction
  const status = T('application.status.' + change.previous_status)
  if (!await ask(T('recruitment.review.undoAsk', { status }), { ok: T('recruitment.review.undo') })) return
  await act(() => api.post(`/applications/${props.id}/recruitment-signals/${change.id}/resolve`,
    { decision: 'undo_rejection', revision: change.revision }), T('application.recorded'))
}
async function unlink(m) {
  if (!(await ask(T('application.unlinkAsk', { subject: m.subject }), { ok: T('application.unlinkOk') }))) return
  const revision = m.review?.revision || m.rejection_correction?.revision
  await act(() => api.post(`/applications/${props.id}/mails/unlink`, { message_id: m.message_id, revision }), T('application.unlinked'))
}
async function showOthers() {
  try { others.value = await api.get(`/applications/${props.id}/mail-candidates`) } catch (e) { toast(e.message, 'bad') }
}
async function link(m) {
  await act(() => api.post(`/applications/${props.id}/mails/link`, { message_id: m.message_id }), T('application.linked'))
  others.value = null
}

const due = computed(() => (a.value && a.value.deadline ? deadlineLabel(a.value.deadline) : null))
const facts = computed(() => {
  const j = a.value && a.value.job
  if (!j) return []
  const end = parseDeadline(j.deadline)
  return [['application.job.term', j.term], ['application.job.months', j.months], ['application.job.salary', j.salary], ['application.job.location', j.location],
    ['application.job.deadline', end ? dateTimeOf(end) : j.deadline], ['application.job.direction', dirLabel(j.direction, { whole: true })], ['application.job.where', j.ats_label], ['application.job.posted', dayText(j.posted) || j.posted]].filter((x) => x[1])
})

watch(() => props.id, async () => { a.value = null; await load(); tab.value = firstTab() })
onMounted(async () => { await load(); tab.value = firstTab() })
</script>

<template>
  <!-- (the same "reading / could not read" as every other page) -->
  <DataState v-if="!a || failed" :s="{ phase: failed ? 'error' : 'loading', error: failed }" :what="$t('applications.what')" @retry="load" />
  <template v-else>
    <PageHead class="app-head" :title="a.company">
      <template #sub>
        <div class="app-sub">
          <router-link to="/applications" class="app-back"><Icon name="back" />{{ $t('application.backToList') }}</router-link>
          <Trunc v-if="a.title" class="app-job" :text="a.title" />
          <span v-if="a.ats_label" class="meta">{{ a.ats_label }}</span>
          <Trunc v-if="a.location" class="meta app-place" :text="a.location" />
          <span v-if="due && due.text" class="meta" :class="{ 'warn-text': due.tone === 'soon' }">{{ due.text }}</span>
        </div>
      </template>
      <a v-if="a.apply_url" :href="a.apply_url" target="_blank" rel="noopener" class="btn ghost"><Icon name="external" />{{ $t('application.posting') }}</a>
    </PageHead>
    <VerificationRecovery v-if="a.recovery" :state="a.recovery" :posting="a.apply_url" @command="recover" />
    <div v-if="verification" class="callout warn" role="status">
      <Icon name="shield" /><div>{{ verification.title }}</div>
      <router-link class="btn primary" :to="'/remote/' + verification.id">{{ $t('remote.takeControl') }}</router-link>
    </div>

    <!-- where it stands, whose move it is, and what can be done now -->
    <div class="card status-card">
      <div class="status-line">
        <span v-if="a.recruitment?.rounds.length || ['accepted', 'closed'].includes(a.lifecycle)" class="tag" :class="{ warn: a.lifecycle === 'inactive', bad: a.lifecycle === 'rejected', ok: a.lifecycle === 'accepted', info: a.lifecycle === 'in_process' }">{{ $t('recruitment.lifecycle.' + a.lifecycle) }}</span>
        <span v-else-if="EV[a.stage]" class="tag ev-tag" :class="EV[a.stage]">{{ a.stage_label }}</span>
        <span v-else class="tag" :class="a.tone">{{ a.stage_label }}</span>
        <span v-if="a.archived" class="meta">{{ $t('application.archived') }}</span>
        <span v-if="a.who" class="t-secondary">{{ $t('applications.owner', { who: $t(WHO[a.who]) }) }}</span>
        <span v-if="a.submitted_at" class="t-meta atomic">{{ $t('application.sentOn', { day: stampDay(a.submitted_at) }) }}</span>
        <span v-if="a.auto_approved" class="t-meta atomic">{{ $t('application.autoApproved') }}</span>
      </div>
      <template v-if="!a.recovery">
      <p v-if="nextAction(a) && nextAction(a).owner !== 'user'" class="status-next">{{ actionName(nextAction(a)) }}</p>
      <p v-else-if="!nextAction(a) && a.next && !mainKeys.some((k) => ACTIONS[k].label() === a.next)" class="status-next">{{ a.next }}</p>
      <p v-if="a.next_why" class="status-why">{{ a.next_why }}</p>
      <div v-if="a.pending_recruitment_count" class="status-cards application-notice">
        <RouterLink class="application-notice-link" :to="reviewLink(a)">
          <Status tone="warn" :label="$t('recruitment.review.count', { n: a.pending_recruitment_count })" />
          <Trunc :text="$t('recruitment.review.open')" /><Icon name="chevron_right" />
        </RouterLink>
      </div>
      <p v-if="a.explained.message" class="status-why">{{ a.explained.message }}</p>
      <TechDetails :text="a.explained.detail" />
      <div v-for="meeting in notices.meetings" :key="meeting.id" class="status-cards application-notice">
        <RouterLink class="application-notice-link" :to="calendarLink(meeting)">
          <Icon name="calendar" /><Trunc :text="[$t('calendar.kind.interview'), eventDate(meeting)].join(' · ')" />
        </RouterLink>
      </div>
      </template>
      <div v-if="latestCard" class="status-cards application-notice">
        <Status class="application-notice-state" tone="warn" :label="$t('application.waitingForYou')" />
        <RouterLink :to="cardLink(latestCard.id)" class="application-notice-link">
          <Trunc :text="latestCard.title" />
          <Icon name="chevron_right" />
        </RouterLink>
        <Menu v-if="otherCards.length" :label="$t('application.more')" :items="otherCards" @pick="(id) => router.push(cardLink(id))" />
      </div>
      <!-- at most three that matter now, the first the main one; everything else in the menu, what cannot be undone last -->
      <div class="actions status-acts">
        <RouterLink v-if="nextAction(a)?.owner === 'user' && !mainKeys.length" class="btn primary" :to="pipelineLink(a, nextAction(a))">{{ actionName(nextAction(a)) }}</RouterLink>
        <button v-for="(k, i) in mainKeys" :key="k" :class="{ primary: i === 0 }" :disabled="!!(ACTIONS[k].disabled && ACTIONS[k].disabled())" @click="doAction(k)">{{ ACTIONS[k].label() }}</button>
        <Menu v-if="menuItems.length" :label="$t('application.more')" :items="menuItems" align="start" @pick="doAction">
          <template #trigger="{ toggle, attrs }"><button v-bind="attrs" @click="toggle"><Icon name="more" />{{ $t('application.more') }}</button></template>
        </Menu>
      </div>
      <p v-if="blocked" class="t-meta status-blocked">{{ blocked }}</p>
    </div>

    <Tabs class="app-tabs" :model-value="tab" :label="$t('application.tabsLabel')" :items="TABS.map((k) => ({ id: k, label: $t(k === 'pipeline' ? 'recruitment.pipeline' : 'application.tab.' + k), count: tabCount(k) || null }))" @update:model-value="openTab" />

    <div v-if="panel === 'outcome'" class="card">
      <SectionHead :title="$t('application.outcomeTitle')" :help="$t('application.outcomeHow')" />
      <div class="kv">
        <label for="o-status">{{ $t('application.outcomeWhat') }}</label>
        <AaSelect id="o-status" v-model="outcome.status"><option v-for="k in OUTCOMES" :key="k" :value="k">{{ $t('application.status.' + k) }}</option></AaSelect>
        <label for="o-date">{{ $t('application.outcomeWhen') }}</label>
        <div class="form-line"><input id="o-date" v-model="outcome.date" type="date" /><input v-model="outcome.time" type="time" :aria-label="$t('application.outcomeTime')" />
          <span v-if="['assessment', 'interview'].includes(outcome.status)" class="hint">{{ $t('application.outcomeCalendar') }}</span></div>
        <label for="o-note">{{ $t('application.outcomeNote') }}</label>
        <input id="o-note" v-model="outcome.note" maxlength="240" :placeholder="$t('application.outcomeNotePlaceholder')" />
      </div>
      <div class="actions form-acts"><button class="primary" @click="saveOutcome">{{ $t('application.save') }}</button><button class="ghost" @click="panel = ''">{{ $t('application.cancel') }}</button></div>
    </div>

    <div v-if="panel === 'note'" class="card">
      <SectionHead :title="$t('application.noteTitle')" />
      <textarea v-model="note" class="note-text" rows="4" maxlength="4000" :aria-label="$t('application.noteTitle')" :placeholder="$t('application.notePlaceholder')"></textarea>
      <div class="actions form-acts"><button class="primary" @click="saveNote">{{ $t('application.save') }}</button><button class="ghost" @click="panel = ''">{{ $t('application.cancel') }}</button></div>
    </div>
    <div v-else-if="a.note && tab === 'record'" class="card note-card">
      <SectionHead :title="$t('application.noteTitle')"><IconButton icon="edit" :label="$t('application.do.editNote')" @click="openPanel('note')" /></SectionHead>
      <div class="note-body">{{ a.note }}</div>
    </div>

    <div v-if="panel === 'fix'" class="card">
      <SectionHead :title="$t('application.do.fix')" :help="$t('application.fixHow')" />
      <div class="kv">
        <label for="fix-status">{{ $t('application.fixStatus') }}</label>
        <AaSelect id="fix-status" v-model="fix.status"><option value="">{{ $t('application.fixNoChange') }}</option><option v-for="k in BY_HAND" :key="k" :value="k">{{ $t('application.status.' + k) }}</option></AaSelect>
        <label for="fix-date">{{ $t('application.fixDate') }}</label>
        <div class="form-line"><input id="fix-date" v-model="fix.date" type="date" /><span class="hint">{{ $t('application.fixDateHint') }}</span></div>
        <label for="fix-note">{{ $t('application.fixNote') }}</label>
        <input id="fix-note" v-model="fix.note" maxlength="300" :placeholder="$t('application.fixNotePlaceholder')" />
      </div>
      <div class="actions form-acts"><button class="primary" @click="saveFix">{{ $t('application.save') }}</button><button class="ghost" @click="panel = ''">{{ $t('application.cancel') }}</button></div>
    </div>

    <section v-if="tab === 'record'" id="record">
      <RecordPanel v-if="d" :d="d" :application-id="a.id" :supplements="hasRequests" :input-id="inputId" @update="d = $event; if (a.recovery) load()" @reload="load" />
      <AppPrepBlock :key="a.id" :application-id="a.id" :offer="!!a.sent && !a.recruitment?.rounds.length" :has-rounds="!!a.recruitment?.rounds.length" />
      <details v-if="a.timeline.length" class="card">
        <summary>{{ $t('application.tab.timeline') }}</summary>
        <ActivityTimeline :events="a.timeline.slice(0, 3)" @open-mail="showMail" />
        <button v-if="a.timeline.length > 3" type="button" class="sm ghost" @click="openTab('timeline')">{{ $t('application.openTimeline') }}</button>
      </details>
      <div v-if="!d && !a.sent" class="card muted">{{ $t('application.noRecord') }}</div>
    </section>

    <RecruitmentPipeline v-else-if="tab === 'pipeline'" :application="a" @changed="load" @open-mail="showMail" @unlink-mail="unlink" />
    <section v-else-if="tab === 'agent'">
      <RouterLink v-if="a.supplements" class="btn" :to="'/applications/' + a.id + '#materials'">{{ $t('supplement.track') }}</RouterLink>
      <AgentJournal :journal="a.journal || []" :spent="a.spent" :running-task="a.running_task || 0" :expected="!!a.run_expected" :application-id="a.id" :note="$t('application.journalNote')" @refresh="load" />
      <div v-if="!(a.journal || []).length && !a.running_task" class="card muted">{{ a.run_expected ? $t('application.agentQueued') : $t('application.agentNothing') }}</div>
    </section>

    <section v-else-if="tab === 'materials'" class="cols">
      <div>
        <SupplementPanel v-if="a.supplements || (notOut && d)" :key="a.id" :aid="a.id" :input-id="inputId" @changed="load" />
        <div class="card">
          <MaterialPlan v-if="notOut" :key="a.id" :job="a.job" :application-id="a.id" @selected="inputId = $event" />
          <SectionHead :title="$t('application.materials')"><router-link v-if="a.materials.length" to="/files" class="btn sm ghost">{{ $t('application.inFiles') }}</router-link></SectionHead>
          <p v-if="a.sent && a.materials_from_draft && a.materials.length" class="t-meta">{{ $t('application.materialsDraft') }}</p>
          <div v-if="a.materials.length" class="plain-list">
            <div v-for="(m, i) in a.materials" :key="i" class="file-line">
              <span v-if="m.slot" class="meta">{{ m.slot }}</span>
              <Trunc v-if="m.snapshot != null && m.exists" as="a" :href="`api/applications/${a.id}/materials/${m.snapshot}/file`" data-notr :text="m.name" />
              <Trunc v-else-if="m.outgoing_id && m.exists" as="a" :href="mailedFile(m)" data-notr :text="m.name" />
              <Trunc v-else-if="m.document_id && m.version_id && m.exists" as="a" :href="`api/documents/${m.document_id}/versions/${m.version_id}/file`" target="_blank" rel="noopener" data-notr :text="m.name" />
              <template v-else><Trunc data-notr :text="m.name" /><span v-if="!m.exists" class="t-meta atomic">{{ $t('application.fileGone') }}</span></template>
            </div>
          </div>
          <div v-else class="muted">{{ $t('application.noMaterials') }}</div>
        </div>
        <div class="card">
          <SectionHead :title="$t('application.contacts')" />
          <div v-if="a.contacts.length" class="plain-list">
            <div v-for="c in a.contacts" :key="c.id"><span class="t-primary">{{ c.name }}</span> <span class="t-secondary">{{ [c.role, c.relation].filter(Boolean).join(' · ') }}</span>
              <span v-if="c.follow_up" class="meta small"> · {{ $t('application.followUp', { day: dayText(c.follow_up) || c.follow_up }) }}</span>
              <div v-if="c.note" class="t-meta">{{ c.note }}</div>
            </div>
          </div>
          <div v-else class="muted">{{ $t('application.noContacts') }} <router-link to="/contacts">{{ $t('application.addContact') }}</router-link></div>
        </div>
      </div>
      <div>
        <div class="card">
          <SectionHead :title="$t('application.evidence')" />
          <template v-if="a.evidence.text || a.evidence.url || a.evidence.mail_ids.length || a.evidence.by_user">
            <div v-if="a.evidence.text || a.evidence.url">
              <div class="t-meta">{{ a.evidence.already_applied ? $t('application.evidenceAlready') : $t('application.evidencePage') }}<template v-if="a.evidence.read_by === 'model'">{{ $t('application.evidenceByAi') }}</template></div>
              <details class="tech" open><summary><Trunc :text="a.evidence.url || $t('application.evidencePageText')" /></summary><pre>{{ a.evidence.text }}</pre></details>
              <div v-if="a.evidence.has_screenshot" class="evidence-line"><a :href="`api/applications/${a.id}/confirmation.png`" target="_blank" rel="noopener">{{ $t('application.evidenceShot') }}</a></div>
            </div>
            <div v-if="a.evidence.mail_ids.length" class="evidence-line">{{ $t('application.evidenceMails', { n: a.evidence.mail_ids.length }, a.evidence.mail_ids.length) }}</div>
            <div v-if="a.evidence.by_user" class="evidence-line">{{ $t('application.evidenceByYou') }}</div>
          </template>
          <div v-else class="muted">{{ a.sent ? $t('application.evidenceNone') : $t('application.notSentYet') }}</div>
        </div>
      </div>
    </section>

    <section v-else-if="tab === 'mail'">
      <div class="card">
        <template v-if="a.mails.length">
          <div v-for="m in a.mails" :id="'mail-' + m.message_id" :key="m.message_id" class="mail-row" :class="{ picked: pickedMail === m.message_id }">
            <div class="mail-head">
              <Status :tone="m.is_evidence ? 'ok' : ''" :label="m.label" />
              <Trunc class="t-primary mail-subject" :text="m.subject" />
              <span class="t-meta num atomic">{{ fmtTime(m.received_at) }}</span>
              <Menu :label="$t('application.more')" :items="[
                ...(m.rejection_correction ? [{ id: 'undo', label: $t('recruitment.review.undo'), icon: 'edit' }] : []),
                { id: 'unlink', label: $t('application.unlinkOk'), icon: 'x' }
              ]" @pick="mailAction(m, $event)" />
            </div>
            <div class="t-meta"><Trunc :text="m.sender" /><template v-if="m.linked_by === 'user'"> · {{ $t('application.linkedByYou') }}</template><template v-else-if="m.linked_by === 'site'"> · {{ $t('application.linkedBySite') }}</template></div>
            <div v-if="m.review" class="mail-summary">
              <RouterLink :to="reviewLink(a, m.review)">{{ $t('recruitment.review.open') }}</RouterLink>
              · {{ mailReviewReason(m.review.reason) }} {{ $t('recruitment.review.unchanged') }}
            </div>
            <div class="mail-summary">{{ m.summary }}</div>
          </div>
        </template>
        <div v-else class="muted">{{ $t('application.noMail') }}</div>
        <div class="mail-others">
          <button v-if="others === null" class="sm" @click="showOthers">{{ $t('application.otherMail') }}</button>
          <template v-else>
            <div class="t-meta">{{ $t('application.otherMailList') }}</div>
            <div v-for="m in others" :key="m.message_id" class="mail-head">
              <Status :label="m.label" /><Trunc class="mail-subject" :text="m.subject" /><span class="t-meta num atomic">{{ fmtTime(m.received_at) }}</span>
              <button class="sm" @click="link(m)">{{ $t('application.isThisOne') }}</button>
            </div>
            <div v-if="!others.length" class="t-meta">{{ $t('application.noOtherMail') }}</div>
          </template>
        </div>
        <p class="t-meta mail-foot">{{ $t('application.mailWritten') }} <router-link to="/todos">{{ $t('application.openTodos') }}</router-link></p>
      </div>
    </section>

    <section v-else-if="tab === 'timeline'">
      <div class="card">
        <ActivityTimeline v-if="a.timeline.length" :events="a.timeline" @open-mail="showMail" />
        <div v-else class="muted">{{ $t('application.noTimeline') }}</div>
      </div>
    </section>

    <section v-else-if="tab === 'job'">
      <div class="card">
        <div class="job-state">
          <span class="score-num">{{ a.job.score == null ? $t('application.job.noScore') : $t('application.job.score', { n: a.job.score }) }}</span>
          <span class="grow"></span>
          <router-link :to="{ path: '/jobs', query: { open: a.job_id } }" class="btn sm">{{ $t('application.do.openJob') }}</router-link>
        </div>
        <div class="facts">
          <div v-for="[k, v] in facts" :key="k"><div class="k">{{ $t(k) }}</div><div class="v">{{ v }}</div></div>
        </div>
        <p v-if="a.job.score_reason" class="t-secondary job-why">{{ a.job.score_reason }}</p>
      </div>
      <div v-if="a.job.brief" class="card md" v-html="renderMarkdown(a.job.brief)"></div>
      <div v-if="a.job.jd_text" class="card">
        <SectionHead :title="$t('application.job.text')" />
        <pre class="job-jd" :class="{ folded: !showJd && a.job.jd_text.length >= 900 }">{{ a.job.jd_text }}</pre>
        <button v-if="a.job.jd_text.length >= 900" class="ghost sm" @click="showJd = !showJd">{{ showJd ? $t('application.job.less') : $t('application.job.more') }}</button>
      </div>
    </section>
  </template>
</template>

<style scoped>
.application-notice { display: flex; align-items: center; gap: var(--s1) var(--s3); flex-wrap: nowrap; min-width: 0; }
.application-notice-state { flex: none; }
.application-notice-link { min-width: 0; max-width: 42rem; display: inline-flex; align-items: center; gap: var(--s2); font-size: var(--fs-sm); }
.application-notice-link svg { flex: none; width: var(--s3); height: var(--s3); }
@media (max-width: 540px) {
  .application-notice { flex-wrap: wrap; }
  .application-notice-link { flex: 1 1 12rem; }
}
</style>
