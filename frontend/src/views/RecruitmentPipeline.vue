<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { asDate, dateOf, dateTimeOf } from '../i18n/format'
import { t as T } from '../i18n/catalog'
import { ask, formErrors, run } from '../ui'
import { actionName, calendarLink, eventDate, eventInputs, reviewReason, ROUND_OUTCOMES, ROUND_STATES, ROUND_TYPES, roundName, roundState } from '../recruitment'
import FormError from '../components/FormError.vue'
import Icon from '../components/Icon.vue'
import Menu from '../components/Menu.vue'
import SectionHead from '../components/SectionHead.vue'
import SideDrawer from '../components/SideDrawer.vue'
import Status from '../components/Status.vue'
import TimeZonePicker from '../components/TimeZonePicker.vue'
import Trunc from '../components/Trunc.vue'

const props = defineProps({ application: { type: Object, required: true } })
const emit = defineEmits(['changed', 'open-mail', 'unlink-mail'])
const router = useRouter()
const route = useRoute()
const rounds = computed(() => props.application.recruitment?.rounds || [])
const roundsById = computed(() => new Map(rounds.value.map((row) => [row.id, row])))
const actions = computed(() => props.application.recruitment?.actions || [])
const activeIds = computed(() => new Set(props.application.recruitment?.active_round_ids || []))
const closedExecutions = ['completed', 'cancelled', 'missed']
const verifiedOutcome = (row) => ['passed', 'failed'].includes(row.outcome)
const historical = (row) => closedExecutions.includes(row.execution_status) || verifiedOutcome(row)
const historicalDates = computed(() => {
  const dates = new Map()
  for (const event of props.application.timeline || []) {
    if (event.kind !== 'recruitment' || !event.at || dates.has(event.round_id)) continue
    const state = event.after?.execution_status
    if (closedExecutions.includes(state) && state !== event.before?.execution_status) dates.set(event.round_id, event.at)
  }
  return dates
})
const historyDate = (row) => row.completed_at || row.outcome_recorded_at || historicalDates.value.get(row.id)
const history = computed(() => rounds.value.filter(historical).sort((a, b) =>
  (historyDate(a) ? asDate(historyDate(a)).getTime() : Infinity) - (historyDate(b) ? asDate(historyDate(b)).getTime() : Infinity) || a.id - b.id))
const active = computed(() => rounds.value.filter((row) => !historical(row) && (activeIds.value.has(row.id)
  || actions.value.some((action) => action.round_id === row.id))))
const inactiveRounds = computed(() => rounds.value.filter((row) => !historical(row) && !active.value.includes(row)))
const primaryId = computed(() => active.value.some((row) => row.id === props.application.recruitment?.primary_round_id)
  ? props.application.recruitment.primary_round_id : active.value[0]?.id)
const groups = computed(() => [
  { type: 'history', label: 'recruitment.process.history', rows: history.value, submission: !!props.application.submitted_at || props.application.sent },
  { type: 'active', label: 'recruitment.activeRounds', rows: active.value },
  { type: 'other', label: 'recruitment.process.other', rows: inactiveRounds.value },
].filter((group) => group.submission || group.rows.length))
const terminal = computed(() => ['accepted', 'closed', 'rejected', 'withdrawn'].includes(props.application.lifecycle))
const closedBooking = mail => terminal.value && mail.category === 'interview'
  && ['schedule_confirmation', 'reschedule'].includes(mail.signal.kind)
const showRound = mail => !closedBooking(mail) && (!mail.signal.scope || (mail.signal.scope === 'round' && mail.signal.outcome))
const sourceMail = signal => props.application.mails?.find(m => m.review?.id === signal.id)
const path = computed(() => '/applications/' + props.application.id)
const form = ref(null)
const closure = ref(null)
const links = ref(null)
const signals = ref([])
const reviewSummaries = computed(() => new Map((props.application.mails || [])
  .filter(m => m.review).map(m => [m.review.id, m.summary])))
const signalError = ref(false)
const decisions = ref({})
const opened = ref({})
const expanded = (row) => opened.value[row.id] ?? (row.id === primaryId.value || String(row.id) === route.query.round)
const toggleRound = (row) => { opened.value[row.id] = !expanded(row) }
const processMenu = computed(() => [
  ...(props.application.lifecycle === 'offer_received' ? [{ id: 'accepted', label: T('recruitment.acceptOffer') }] : []),
  ...(!terminal.value ? [{ id: 'closed', label: T('recruitment.closeProcess'), danger: true }] : []),
])

async function loadSignals() {
  const from = path.value
  signalError.value = false
  try {
    const rows = await api.get(from + '/recruitment-signals')
    if (from === path.value) signals.value = rows
  } catch { if (from === path.value) signalError.value = true }
}
watch(path, () => {
  signals.value = []
  decisions.value = {}
  opened.value = {}
  loadSignals()
}, { immediate: true })
watch(() => props.application.mails?.map(m => m.review?.id).filter(Boolean).join(','), loadSignals)
watch([() => route.query.review, signals], async ([target, rows]) => {
  if (!target || !rows.length) return
  const selected = rows.find(row => String(row.id) === target) || rows[0]
  await nextTick()
  const panel = document.getElementById('review-mail-' + selected.id)
  panel?.focus({ preventScroll: true })
  panel?.scrollIntoView({ block: 'center' })
})
watch(() => route.query.round, async (id) => {
  const row = roundsById.value.get(Number(id))
  if (!row) return
  opened.value[row.id] = true
  await nextTick()
  document.querySelector('#round-' + row.id + ' .recruitment-node-text')?.focus()
}, { immediate: true })

function editRound(row = null, event = null, mode = 'round') {
  delete formErrors['recruitment-round']
  form.value = {
    row, mode, type: row?.type || ROUND_TYPES[0], name: row?.name || '', note: row?.note || '',
    round_number: row?.round_number ?? '', sequence: row?.sequence ?? '', priority: row?.priority || 0,
    execution_status: row?.execution_status || 'invited', outcome: row?.outcome || 'unknown',
    availability: row?.assessment_availability || 'unknown', inactive: !!row?.application_inactive,
    event, allDay: !!event?.all_day, ...eventInputs(event),
  }
}

const nullable = (value) => value === '' ? null : Number(value)
async function saveRound() {
  const f = form.value
  if (!f) return
  let body
  if (f.mode === 'outcome') body = { outcome: f.outcome }
  else if (f.mode === 'event') {
    const preserve = f.event || !['unknown', 'invited', 'awaiting_scheduling'].includes(f.execution_status)
    body = preserve ? { execution_status: f.execution_status } : {}
    if (f.renewing) Object.assign(body, { assessment_availability: 'available', application_inactive: false })
  }
  else {
    body = { type: f.type, name: f.name, note: f.note, sequence: nullable(f.sequence), priority: Number(f.priority),
      round_number: nullable(f.round_number), execution_status: f.execution_status, outcome: f.outcome }
    if (isAssessment(f.type)) Object.assign(body, { assessment_availability: f.availability, application_inactive: f.availability === 'expired' && f.inactive })
  }
  if ((f.mode === 'event' || !f.row) && (f.start || f.due)) {
    body.event = { id: f.event?.id, start_at: f.start || null, end_at: (f.start && f.end) || null, due_at: f.due || null, timezone: f.timezone }
    if (!f.row && ['invited', 'unknown'].includes(body.execution_status)) delete body.execution_status
  }
  const response = await run(() => f.row
    ? api.patch(path.value + '/rounds/' + f.row.id, { ...body, revision: f.row.revision })
    : api.post(path.value + '/rounds', body), T('recruitment.saved'), null, { name: 'recruitment-round-' + (f.row?.id || 'new'), form: 'recruitment-round' })
  if (response) { form.value = null; emit('changed') }
}

async function patchRound(row, body, formName) {
  return run(() => api.patch(path.value + '/rounds/' + row.id, { ...body, revision: row.revision }),
    T('recruitment.saved'), () => emit('changed'), { name: 'recruitment-round-' + row.id, form: formName })
}

const eventEnded = (event) => ['cancelled', 'superseded', 'completed', 'dismissed'].includes(event.status)
const canSchedule = (row) => !terminal.value && !['cancelled', 'missed', 'completed'].includes(row.execution_status)
function eventMenu() {
  return [
    { id: 'edit', label: T('recruitment.editEvent') },
    { id: 'cancel', label: T('recruitment.cancelEvent'), danger: true },
  ]
}
const isAssessment = (type) => ['online_assessment', 'video_assessment'].includes(type)
const deadlineReview = (event) => ['deadline_conflict', 'deadline_candidate'].includes(event.status)
function renew(row) {
  const event = row.events.find((e) => e.status === 'expired')
  editRound(row, event || null, 'event')
  form.value.renewing = true
  form.value.start = ''
  form.value.due = ''
}
async function confirmDeadline(row, event, candidate) {
  if (!await ask(T('recruitment.deadline.use'), { ok: T('recruitment.save') })) return
  await patchRound(row, { event: { id: event.id, due_at: candidate.at.slice(0, candidate.date_only ? 10 : 16) } })
}

async function pickEvent(row, event, id) {
  if (id === 'edit') return editRound(row, event, 'event')
  if (id === 'cancel' && await ask(T('recruitment.cancelEventAsk', { when: eventDate(event) }), { ok: T('recruitment.cancelEvent'), danger: true })) {
    return patchRound(row, { event: { id: event.id, status: 'cancelled' } })
  }
}

const otherRounds = computed(() => rounds.value.filter((row) => row.id !== links.value?.row.id))
const otherEvents = computed(() => otherRounds.value.flatMap((row) => row.events.map((event) => ({ row, event }))))
const otherMails = computed(() => (props.application.mails || []).filter((mail) =>
  mail.can_reassign_to_round !== false && mail.round_id !== links.value?.row.id))
const otherPreparations = computed(() => links.value?.row.preparation ? [] : otherRounds.value.filter((row) => row.preparation))
const canMoveLinks = computed(() => otherMails.value.length || otherEvents.value.length || otherPreparations.value.length)
const hasLinkSelection = computed(() => !!(links.value?.mailIds.length || links.value?.eventIds.length || links.value?.prepId))

async function reassignLinks() {
  const current = links.value
  if (!hasLinkSelection.value) return
  const body = {}
  if (current.mailIds.length) body.mail_ids = current.mailIds
  if (current.eventIds.length) body.move_event_ids = current.eventIds
  if (current.prepId) body.preparation_id = Number(current.prepId)
  const response = await patchRound(current.row, body, 'recruitment-links')
  if (response) links.value = null
}

async function prep(row, review = false) {
  const destination = (id) => router.push('/preparation/sessions/' + id + (review ? '/review' : ''))
  if (row.preparation) return destination(row.preparation.id)
  const session = await run(() => api.post(path.value + '/rounds/' + row.id + '/preparation'), '', () => emit('changed'))
  if (session?.id) return destination(session.id)
}

function rowMenu(row) {
  return [
    { id: 'edit', label: T('recruitment.edit') },
    ...(!terminal.value && row.assessment_availability === 'expired' && !row.events.some((event) => event.status === 'expired')
      ? [{ id: 'renew', label: T('recruitment.deadline.renew') }] : []),
    ...(canSchedule(row) ? [{ id: 'event', label: T(row.events.length ? 'recruitment.addEvent' : 'recruitment.schedule') },
      ...(row.execution_status !== 'in_progress' ? [{ id: 'start', label: T('recruitment.markStarted') }] : []),
      { id: 'complete', label: T('recruitment.markCompleted') }] : []),
    ...(row.execution_status === 'completed' ? [{ id: 'review', label: T('recruitment.action.record_retrospective') }] : []),
    ...(!['cancelled', 'missed'].includes(row.execution_status) ? [{ id: 'outcome', label: T('recruitment.recordOutcome') }] : []),
    { id: 'links', label: T('recruitment.reassignLinks') },
    ...(canSchedule(row) ? [{ id: 'cancel', label: T('recruitment.cancelRound'), danger: true }] : []),
  ]
}

async function pick(row, id) {
  if (id === 'edit') return editRound(row)
  if (id === 'renew') return renew(row)
  if (id === 'event' || id === 'outcome') return editRound(row, null, id)
  if (id === 'review') return prep(row, true)
  if (id === 'links') {
    delete formErrors['recruitment-links']
    links.value = { row, mailIds: [], eventIds: [], prepId: '' }
    return
  }
  if (id.startsWith('mail:')) return emit('open-mail', id.slice(5))
  if (id === 'cancel' && !await ask(T('recruitment.cancelRoundAsk', { round: roundName(row) }), { ok: T('recruitment.cancelRound'), danger: true })) return
  const state = { start: 'in_progress', complete: 'completed', cancel: 'cancelled' }[id]
  if (state) return patchRound(row, { execution_status: state, ...(id === 'cancel' ? { outcome: 'not_applicable' } : {}) })
}

function suggest(signal) {
  return decisions.value[signal.id] || { round_type: signal.signal.round_type || 'other', round_number: signal.signal.round_number || '', round_name: signal.signal.round_name || '', round_id: '' }
}

function changeDecision(signal, key, value) {
  decisions.value[signal.id] = { ...suggest(signal), [key]: value }
}

async function resolve(signal, decision) {
  const saved = suggest(signal)
  const body = { decision }
  if (signal.signal.revision) body.revision = signal.signal.revision
  if (decision === 'reject' && !await ask(T('recruitment.review.rejectAsk'), {
    ok: T('recruitment.review.reject'), danger: true,
  })) return
  if (decision === 'link') body.round_id = nullable(saved.round_id)
  if (decision === 'create') Object.assign(body, { round_number: nullable(saved.round_number), round_type: saved.round_type, round_name: saved.round_name })
  const response = await run(() => api.post(path.value + '/recruitment-signals/' + signal.id + '/resolve', body),
    result => T(result.signal.disposition === 'associated' ? 'recruitment.review.history' : 'recruitment.saved'),
    null, { name: 'recruitment-signal-' + signal.id, form: 'recruitment-signal' })
  if (response || signal.signal.revision) { await loadSignals(); emit('changed') }
}

async function endRecruitment() {
  const response = await run(() => api.post(path.value + '/recruitment-end', closure.value), T('recruitment.saved'), null, { form: 'recruitment-end' })
  if (response) { closure.value = null; emit('changed') }
}

const visibleEvent = (row) => row.events.find((event) => !eventEnded(event) && event.status !== 'expired')
const relatedMail = (row) => (props.application.mails || []).filter((mail) => row.mail_ids.includes(mail.message_id))
const prepProgress = (row) => row.preparation?.progress?.total ? T('prep.hub.planDone', row.preparation.progress) : ''
const prepActions = ['prepare', 'continue_preparation']
const actionEvent = (row, action) => action.due_at && row?.events.find((event) => !eventEnded(event) && (event.start_at || event.due_at) === action.due_at)
const actionDate = (action) => {
  if (!action.due_at) return ''
  const event = actionEvent(roundsById.value.get(action.round_id), action)
  return event ? eventDate(event) : eventDate({ due_at: action.due_at, all_day: action.due_at.length === 10 })
}
const roundAction = (row) => actions.value.find((action) => action.round_id === row.id && action.owner === 'user')
const actionIcon = (action) => ({
  prepare: 'book', continue_preparation: 'book', record_retrospective: 'edit', schedule: 'calendar', attend_interview: 'calendar',
  confirm_completion: 'check', update_recruitment_status: 'edit', review_extension: 'refresh', review_expired_assessment: 'alert',
  resolve_deadline: 'clock', complete_assessment: 'clipboard', provide_information: 'file', review_offer: 'briefcase',
  wait_for_feedback: 'clock', handle_pending_action: 'bell',
})[action.type] || 'forward'
function openRound(row) {
  opened.value[row.id] = true
  return nextTick(() => document.querySelector('#round-' + row.id + ' .recruitment-node-text')?.focus())
}
function openAction(action) {
  const row = roundsById.value.get(action.round_id)
  const todoId = action.target_ref?.startsWith('todo:') && action.target_ref.slice(5)
  if (row) {
    if (prepActions.includes(action.type)) return prep(row)
    if (action.type === 'record_retrospective') return prep(row, true)
    if (action.type === 'schedule') return editRound(row, null, 'event')
    if (['confirm_completion', 'update_recruitment_status'].includes(action.type)) return editRound(row)
    if (['attend_interview', 'complete_assessment'].includes(action.type)) {
      const event = actionEvent(row, action)
      return event ? router.push(calendarLink(event)) : openRound(row)
    }
    if (action.type === 'resolve_deadline') return openRound(row)
  }
  if (todoId) return router.push({ path: '/todos', query: { todo: todoId } })
  if (action.type === 'review_offer') {
    const offer = props.application.mails?.find((mail) => mail.category === 'offer')
    if (offer) return emit('open-mail', offer.message_id)
  }
  if (row) return openRound(row)
  return router.push({ path: path.value, hash: action.type === 'review_offer' ? '#mail' : '#record' })
}
const showsPrepAction = (row) => prepActions.includes(roundAction(row)?.type)
const canPrepare = (row) => row.preparation || (!historical(row) && row.assessment_availability !== 'expired'
  && canSchedule(row) && !['background_check', 'reference_check', 'offer_discussion'].includes(row.type))
const formTitle = computed(() => {
  const f = form.value
  if (f.mode === 'outcome') return 'recruitment.recordOutcome'
  if (f.mode === 'event') return f.event ? 'recruitment.editEvent' : f.row.events.length ? 'recruitment.addEvent' : 'recruitment.schedule'
  return f.row ? 'recruitment.edit' : 'recruitment.add'
})

function setAllDay(value) {
  const f = form.value
  f.allDay = value
  f.start = value ? f.start.slice(0, 10) : ''
  f.end = ''
  f.due = value ? f.due.slice(0, 10) : ''
}

const lifecycleLabel = computed(() => !rounds.value.length && !terminal.value && props.application.lifecycle
  ? T('recruitment.lifecycle.' + props.application.lifecycle) : '')
function tone(round) {
  if (round.assessment_availability === 'expired' || (round.deadline && round.deadline.status !== 'confirmed')) return 'warn'
  if (round.outcome === 'passed') return 'ok'
  if (round.outcome === 'failed') return 'bad'
  if (['due_soon', 'overdue', 'past_scheduled_time'].includes(round.temporal_status)) return 'warn'
  return ['in_progress', 'scheduled'].includes(round.execution_status) ? 'info' : ''
}
function nodeIcon(row, type) {
  if (type === 'active') {
    if (row.type.includes('interview')) return 'users'
    if (row.type.includes('assessment')) return 'monitor'
    return 'briefcase'
  }
  if (row.execution_status === 'completed' || row.outcome === 'passed') return 'check'
  if (row.execution_status === 'cancelled' || row.outcome === 'failed') return 'x'
  return row.execution_status === 'missed' ? 'clock' : 'dot'
}
</script>

<template>
  <section class="recruitment-pipeline">
    <div class="recruitment-process">
      <header class="recruitment-process-head">
        <SectionHead :title="$t('recruitment.pipeline')">
          <Menu v-if="processMenu.length" :label="$t('application.more')" :items="processMenu" @pick="(status) => closure = { status, reason: '' }" />
          <button class="sm primary" @click="editRound()"><Icon name="plus" />{{ $t('recruitment.add') }}</button>
        </SectionHead>
        <div v-if="rounds.length" class="recruitment-summary">
          <span>{{ $t('recruitment.process.historyCount', { n: history.length }, history.length) }}</span>
          <span>{{ $t('recruitment.process.activeCount', { n: active.length }, active.length) }}</span>
          <span v-if="inactiveRounds.length">{{ $t('recruitment.process.otherCount', { n: inactiveRounds.length }, inactiveRounds.length) }}</span>
        </div>
        <Status v-else-if="lifecycleLabel" :label="lifecycleLabel" />
        <p v-if="application.lifecycle_reason" class="recruitment-reason t-secondary"><Trunc :text="application.lifecycle_reason" /></p>
      </header>
      <p v-if="!rounds.length" class="hint recruitment-empty">{{ $t('recruitment.empty') }}</p>
      <section v-for="group in groups" :key="group.type" class="recruitment-group" :class="'recruitment-group--' + group.type" :aria-labelledby="'recruitment-' + group.type">
        <h4 :id="'recruitment-' + group.type" class="recruitment-group-title">{{ $t(group.label) }}</h4>
        <ol class="recruitment-rounds" :class="{ 'recruitment-rail': group.type === 'history' }">
          <li v-if="group.submission" class="recruitment-milestone">
            <span class="recruitment-marker is-done"><Icon name="check" /></span>
            <div class="recruitment-milestone-copy">
              <strong>{{ $t('recruitment.process.submitted') }}</strong>
              <time v-if="application.submitted_at" class="t-meta" :datetime="application.submitted_at">{{ dateOf(asDate(application.submitted_at)) }}</time>
            </div>
          </li>
          <li v-for="row in group.rows" :id="'round-' + row.id" :key="row.id" class="recruitment-node recruitment-round"
            :class="{ 'is-primary': row.id === primaryId, 'is-warning': tone(row) === 'warn' }">
            <span class="recruitment-marker" :class="{ 'is-done': group.type === 'history' && nodeIcon(row, group.type) === 'check', 'is-active': group.type === 'active', 'is-warning': tone(row) === 'warn', 'is-failed': row.outcome === 'failed' }"><Icon :name="nodeIcon(row, group.type)" /></span>
            <div class="recruitment-node-content">
        <div class="recruitment-node-head">
          <div class="recruitment-node-title">
            <button type="button" class="recruitment-node-text" :aria-expanded="expanded(row)" :aria-controls="'round-details-' + row.id" @click="toggleRound(row)">
              <Trunc :text="roundName(row)" />
              <Icon name="chevron_right" />
            </button>
            <div class="recruitment-node-meta">
              <Status class="recruitment-node-status" :label="roundState(row)" :tone="tone(row)" />
              <time v-if="group.type === 'history' && historyDate(row)" class="t-meta" :datetime="historyDate(row)">{{ dateOf(asDate(historyDate(row))) }}</time>
              <time v-else-if="group.type === 'active' && !expanded(row) && visibleEvent(row)" class="t-meta" :datetime="visibleEvent(row).start_at || visibleEvent(row).due_at">{{ eventDate(visibleEvent(row)) }}</time>
            </div>
          </div>
          <Menu :label="$t('recruitment.manage')" :items="rowMenu(row)" @pick="(id) => pick(row, id)" />
        </div>
        <div v-show="expanded(row)" :id="'round-details-' + row.id" class="recruitment-node-detail">
        <p v-if="row.note" class="t-secondary"><Trunc :text="row.note" /></p>
        <div v-if="group.type === 'active' && !row.events.length" class="recruitment-node-links t-secondary">
          <span class="recruitment-schedule"><Icon name="calendar" />{{ $t('recruitment.process.scheduleUnknown') }}</span>
        </div>
        <div v-for="event in row.events" :key="event.id" class="recruitment-node-links">
          <span class="recruitment-schedule"><Icon name="calendar" /><span>{{ eventDate(event) }}</span></span>
          <span v-if="['cancelled', 'completed', 'expired', 'deadline_conflict', 'deadline_candidate'].includes(event.status)" class="t-secondary">{{ $t('recruitment.state.' + event.status) }}</span>
          <RouterLink v-if="!eventEnded(event) && event.status !== 'expired'" :to="calendarLink(event)">{{ $t('recruitment.calendar') }}</RouterLink>
          <Menu v-if="canSchedule(row) && !eventEnded(event) && event.status !== 'expired'" size="sm" :label="$t('recruitment.editEvent')" :items="eventMenu()" @pick="(id) => pickEvent(row, event, id)" />
          <button v-if="event.status === 'expired' && !terminal" type="button" class="sm ghost" @click="renew(row)">{{ $t('recruitment.deadline.renew') }}</button>
          <details v-if="event.deadline?.candidates.length" class="tech recruitment-deadline-sources">
            <summary>{{ $t('recruitment.deadline.sources') }}</summary>
            <ul class="recruitment-rounds">
              <li v-for="(candidate, index) in event.deadline.candidates" :key="index" class="recruitment-node-links">
                <Trunc :text="candidate.original || candidate.at" />
                <span v-if="candidate.timezone" class="t-secondary">{{ candidate.timezone }}</span>
                <button v-if="candidate.message_id && application.mails.some((m) => m.message_id === candidate.message_id)" type="button" class="sm ghost" @click="emit('open-mail', candidate.message_id)">{{ $t('application.tab.mail') }}</button>
                <button v-if="deadlineReview(event) && index >= event.deadline.current_from" type="button" class="sm ghost" @click="confirmDeadline(row, event, candidate)">{{ $t('recruitment.deadline.use') }}</button>
              </li>
            </ul>
          </details>
        </div>
        <div v-if="prepProgress(row)" class="recruitment-prep-progress">
          <Icon name="book" />
          <span class="t-secondary">{{ prepProgress(row) }}</span>
          <progress :aria-label="$t('prep.title')" :value="row.preparation.progress.done" :max="row.preparation.progress.total" />
        </div>
        <div class="recruitment-node-links">
          <button v-if="group.type === 'active' && roundAction(row)" type="button" class="sm" :class="row.id === primaryId ? 'primary' : 'ghost'" @click="openAction(roundAction(row))">
            <Icon :name="actionIcon(roundAction(row))" />{{ actionName(roundAction(row)) }}
          </button>
          <button v-if="!showsPrepAction(row) && canPrepare(row)" type="button" class="sm ghost" @click="prep(row)">
            {{ $t(row.preparation && (historical(row) || row.assessment_availability === 'expired') ? 'recruitment.viewPreparationHistory' : row.preparation ? 'recruitment.action.continue_preparation' : 'recruitment.action.prepare') }}
          </button>
          <button v-if="group.type === 'active' && showsPrepAction(row)" type="button" class="sm ghost" @click="editRound(row)">
            {{ $t('recruitment.action.update_recruitment_status') }}
          </button>
          <Menu v-if="relatedMail(row).length" size="sm" :label="$t('recruitment.mail')"
            :items="relatedMail(row).map((mail) => ({ id: 'mail:' + mail.message_id, label: mail.subject || $t('application.tab.mail') }))"
            @pick="(id) => pick(row, id)">
            <template #trigger="{ attrs, toggle }">
              <button type="button" class="sm ghost" v-bind="attrs" @click="toggle">{{ $t('recruitment.mail') }}</button>
            </template>
          </Menu>
        </div>
        </div>
            </div>
          </li>
        </ol>
      </section>
      <section v-if="actions.length" class="recruitment-actions" aria-labelledby="recruitment-actions-label">
        <h4 id="recruitment-actions-label" class="recruitment-group-title">{{ $t('recruitment.actions') }}</h4>
        <ul class="recruitment-rounds">
          <li v-for="(action, index) in actions" :key="action.type + ':' + action.round_id + ':' + action.target_ref" class="recruitment-node-links">
            <button type="button" class="recruitment-action" :aria-label="actionName(action)"
              :aria-describedby="(roundsById.has(action.round_id) ? 'recruitment-action-round-' + index + ' ' : '') + 'recruitment-action-meta-' + index" @click="openAction(action)">
              <span class="recruitment-action-icon"><Icon :name="actionIcon(action)" /></span>
              <span class="recruitment-action-copy">
                <Trunc class="recruitment-action-title" :text="actionName(action)" />
                <Trunc v-if="roundsById.has(action.round_id)" :id="'recruitment-action-round-' + index" class="t-meta" :text="roundName(roundsById.get(action.round_id))" />
              </span>
              <span :id="'recruitment-action-meta-' + index" class="recruitment-action-meta t-meta">
                <span v-if="actionDate(action)">{{ actionDate(action) }}</span>
                <span>{{ $t('recruitment.owner.' + action.owner) }}</span>
              </span>
              <Icon name="chevron_right" />
            </button>
          </li>
        </ul>
      </section>
    </div>

    <p v-if="signalError" class="hint">{{ $t('recruitment.signalUnavailable') }}</p>
    <section v-if="signals.length">
      <SectionHead :title="$t('recruitment.confirmSignals')" />
      <div v-for="signal in signals" :key="signal.id" :id="'review-mail-' + signal.id" class="recruitment-node" tabindex="-1">
        <p>{{ reviewReason(closedBooking(signal) ? 'closed_round' : signal.signal.reason) }} {{ $t('recruitment.review.unchanged') }}</p>
        <Trunc :text="signal.subject" />
        <p v-if="reviewSummaries.get(signal.id)" class="mail-summary">{{ reviewSummaries.get(signal.id) }}</p>
        <span v-if="signal.received_at" class="t-secondary atomic"> · {{ dateTimeOf(asDate(signal.received_at)) }}</span>
        <p v-if="signal.signal.scope && signal.signal.evidence" class="mail-summary">{{ $t('recruitment.review.excerpt') }} · {{ signal.signal.evidence }}</p>
        <Trunc v-else-if="signal.signal.evidence" as="p" class="t-secondary" :text="signal.signal.evidence" :lines="2" />
        <p v-if="signal.signal.scope === 'round' && showRound(signal)" class="hint">{{ $t('recruitment.review.roundOnly') }}</p>
        <div v-if="showRound(signal)" class="fields">
          <label class="f">{{ $t('recruitment.linkRound') }}
            <AaSelect :model-value="suggest(signal).round_id" @update:model-value="changeDecision(signal, 'round_id', $event)">
              <option value="">{{ $t('recruitment.chooseRound') }}</option>
              <option v-for="row in rounds" :key="row.id" :value="String(row.id)">{{ roundName(row) }}</option>
            </AaSelect>
          </label>
          <label class="f">{{ $t('recruitment.roundType') }}
            <AaSelect :model-value="suggest(signal).round_type" @update:model-value="changeDecision(signal, 'round_type', $event)">
              <option v-for="type in ROUND_TYPES" :key="type" :value="type">{{ $t('recruitment.type.' + type) }}</option>
            </AaSelect>
          </label>
          <label class="f">{{ $t('recruitment.roundNumber') }}<input type="number" min="1" :value="suggest(signal).round_number" @input="changeDecision(signal, 'round_number', $event.target.value)" /></label>
          <label class="f">{{ $t('recruitment.roundName') }}<input maxlength="180" :value="suggest(signal).round_name" @input="changeDecision(signal, 'round_name', $event.target.value)" /></label>
        </div>
        <div class="recruitment-node-links">
          <button v-if="signal.signal.can_reject" class="sm" @click="resolve(signal, 'reject')">{{ $t('recruitment.review.reject') }}</button>
          <button v-if="showRound(signal)" class="sm ghost" :disabled="!suggest(signal).round_id" @click="resolve(signal, 'link')">{{ $t('recruitment.linkRound') }}</button>
          <button v-if="showRound(signal)" class="sm ghost" @click="resolve(signal, 'create')">{{ $t('recruitment.add') }}</button>
          <button v-if="signal.signal.scope && sourceMail(signal)" class="sm ghost" @click="emit('unlink-mail', sourceMail(signal))">{{ $t('application.unlinkOk') }}</button>
          <button class="sm ghost" @click="resolve(signal, 'ignore')">{{ $t('recruitment.ignore') }}</button>
        </div>
      </div>
      <FormError name="recruitment-signal" />
    </section>

    <SideDrawer v-if="form" :title="$t(formTitle)" :wide="false" @close="form = null">
      <form id="recruitment-round-form" @submit.prevent="saveRound">
        <div class="fields">
          <template v-if="form.mode === 'round'">
            <label class="f all">{{ $t('recruitment.roundType') }}
              <AaSelect v-model="form.type"><option v-for="type in ROUND_TYPES" :key="type" :value="type">{{ $t('recruitment.type.' + type) }}</option></AaSelect>
            </label>
            <label class="f all">{{ $t('recruitment.roundName') }}<input v-model="form.name" maxlength="180" /></label>
            <label class="f">{{ $t('recruitment.roundNumber') }}<input v-model="form.round_number" type="number" min="1" max="10000" /></label>
            <label class="f">{{ $t('recruitment.sequence') }}<input v-model="form.sequence" type="number" min="0" max="10000" /></label>
            <label class="f">{{ $t('recruitment.priority') }}<input v-model="form.priority" type="number" min="0" max="10000" /></label>
            <label class="f">{{ $t('recruitment.execution') }}
              <AaSelect v-model="form.execution_status"><option v-for="state in ROUND_STATES" :key="state" :value="state">{{ $t('recruitment.state.' + state) }}</option></AaSelect>
            </label>
            <label v-if="isAssessment(form.type)" class="f">{{ $t('recruitment.availability.label') }}
              <AaSelect v-model="form.availability"><option v-for="value in ['unknown', 'available', 'expired']" :key="value" :value="value">{{ $t('recruitment.availability.' + value) }}</option></AaSelect>
            </label>
            <label v-if="isAssessment(form.type) && form.availability === 'expired'" class="check recruitment-inline-field"><input v-model="form.inactive" type="checkbox" />{{ $t('recruitment.lifecycle.inactive') }}</label>
            <label class="f all">{{ $t('recruitment.note') }}<textarea v-model="form.note" maxlength="4000" /></label>
          </template>
          <label v-if="form.mode !== 'event'" class="f">{{ $t('recruitment.result') }}
            <AaSelect v-model="form.outcome"><option v-for="outcome in ROUND_OUTCOMES" :key="outcome" :value="outcome">{{ $t('recruitment.outcome.' + outcome) }}</option></AaSelect>
          </label>
          <template v-if="form.mode === 'event' || !form.row">
            <label class="check recruitment-inline-field"><input type="checkbox" :checked="form.allDay" @change="setAllDay($event.target.checked)" />{{ $t('calendar.allDay') }}</label>
            <div class="fields recruitment-event-fields">
              <label v-if="!form.renewing" class="f">{{ $t('recruitment.eventStart') }}<input v-model="form.start" :type="form.allDay ? 'date' : 'datetime-local'" :disabled="!!form.due" /></label>
              <label v-if="!form.allDay && !form.renewing" class="f">{{ $t('recruitment.eventEnd') }}<input v-model="form.end" type="datetime-local" :min="form.start || undefined" :disabled="!form.start" /></label>
              <label class="f">{{ $t('recruitment.eventDeadline') }}<input v-model="form.due" :type="form.allDay ? 'date' : 'datetime-local'" :disabled="!!form.start" /></label>
            </div>
            <label v-if="!form.allDay" class="f all">{{ $t('recruitment.timezone') }}
              <TimeZonePicker v-model="form.timezone" :label="$t('recruitment.timezone')" :empty-label="$t('recruitment.calendarTimezone')" />
            </label>
          </template>
        </div>
        <FormError name="recruitment-round" />
      </form>
      <template #footer>
        <button type="button" class="ghost" @click="form = null">{{ $t('common.cancel') }}</button>
        <span class="grow"></span>
        <button type="submit" form="recruitment-round-form" class="primary" :disabled="form.mode === 'event' && !form.start && !form.due">{{ $t('recruitment.save') }}</button>
      </template>
    </SideDrawer>
    <SideDrawer v-if="links" :title="$t('recruitment.reassignLinks')" :sub="roundName(links.row)" :wide="false" @close="links = null">
      <form id="recruitment-links-form" @submit.prevent="reassignLinks">
        <p v-if="!canMoveLinks" class="hint">{{ $t('recruitment.noLinkChanges') }}</p>
        <section v-if="otherEvents.length" class="recruitment-link-options">
          <SectionHead :title="$t('calendar.nav')" />
          <label v-for="{ row, event } in otherEvents" :key="event.id" class="recruitment-link-option">
            <input v-model="links.eventIds" type="checkbox" :value="event.id" /><Trunc :text="[roundName(row), eventDate(event)].filter(Boolean).join(' · ')" />
          </label>
        </section>
        <section v-if="otherMails.length" class="recruitment-link-options">
          <SectionHead :title="$t('application.tab.mail')" />
          <label v-for="mail in otherMails" :key="mail.message_id" class="recruitment-link-option">
            <input v-model="links.mailIds" type="checkbox" :value="mail.message_id" /><Trunc :text="mail.subject || $t('application.tab.mail')" />
          </label>
        </section>
        <div v-if="otherPreparations.length" class="fields">
          <label class="f all">{{ $t('prep.title') }}
            <AaSelect v-model="links.prepId">
              <option value="">{{ $t('recruitment.any') }}</option>
              <option v-for="row in otherPreparations" :key="row.id" :value="String(row.preparation.id)">{{ roundName(row) }}</option>
            </AaSelect>
          </label>
        </div>
        <FormError name="recruitment-links" />
      </form>
      <template #footer>
        <button type="button" class="ghost" @click="links = null">{{ $t('common.cancel') }}</button>
        <span class="grow"></span>
        <button type="submit" form="recruitment-links-form" class="primary" :disabled="!hasLinkSelection">{{ $t('recruitment.save') }}</button>
      </template>
    </SideDrawer>
    <SideDrawer v-if="closure" :title="$t(closure.status === 'accepted' ? 'recruitment.acceptOffer' : 'recruitment.closeProcess')" :wide="false" @close="closure = null">
      <div class="fields"><label class="f all">{{ $t('recruitment.closeReason') }}<textarea v-model="closure.reason" maxlength="4000" /></label></div>
      <FormError name="recruitment-end" />
      <template #footer>
        <button type="button" class="ghost" @click="closure = null">{{ $t('common.cancel') }}</button>
        <span class="grow"></span>
        <button type="button" class="primary" :disabled="closure.status === 'closed' && !closure.reason.trim()" @click="endRecruitment">{{ $t('recruitment.save') }}</button>
      </template>
    </SideDrawer>
  </section>
</template>

<style scoped>
.recruitment-pipeline { display: grid; gap: var(--s3); }
.recruitment-process { min-width: 0; max-inline-size: 59rem; background: var(--surface); border: 1px solid var(--border); border-radius: var(--r-md); }
.recruitment-process-head { padding: var(--s4) var(--s5); }
.recruitment-process-head :deep(.section-head) { margin: 0; }
.recruitment-summary { display: flex; flex-wrap: wrap; gap: var(--s1) var(--s3); margin-top: var(--s1); color: var(--text-2); font-size: var(--fs-sm); }
.recruitment-summary > span + span { border-inline-start: 1px solid var(--border); padding-inline-start: var(--s3); }
.recruitment-reason { margin: var(--s2) 0 0; }
.recruitment-empty { margin: 0; padding: 0 var(--s5) var(--s4); }
.recruitment-rounds { list-style: none; padding: 0; margin: 0; }
.recruitment-group, .recruitment-actions { min-width: 0; padding: var(--s4) var(--s5); border-top: 1px solid var(--border); }
.recruitment-group-title { margin: 0 0 var(--s2); font-size: var(--fs-sm); font-weight: var(--fw-semibold); color: var(--text-2); }
.recruitment-group--active .recruitment-rounds, .recruitment-group--other .recruitment-rounds { display: grid; gap: var(--s2); }
.recruitment-rail { --marker: calc(var(--s4) + var(--s1)); }
.recruitment-rail > li { position: relative; }
.recruitment-rail > li:not(:last-child)::before { content: ''; position: absolute; inset-block: calc(var(--marker) + var(--s2)) calc(var(--s1) * -1); inset-inline-start: calc(var(--marker) / 2); border-inline-start: 1px solid var(--border-strong); }
.recruitment-marker { --marker: calc(var(--s4) + var(--s1)); display: grid; place-items: center; flex: none; width: var(--marker); height: var(--marker); border-radius: var(--r-pill); color: var(--text-3); background: var(--surface-2); }
.recruitment-marker svg { width: var(--s3); height: var(--s3); }
.recruitment-marker.is-done { background: var(--ok); color: var(--on-ok, var(--surface)); }
.recruitment-marker.is-active { color: var(--primary); background: var(--primary-soft); box-shadow: inset 0 0 0 1px currentColor; }
.recruitment-marker.is-warning { color: var(--warn); background: var(--warn-soft); }
.recruitment-marker.is-failed { color: var(--bad); background: var(--bad-soft); }
.recruitment-milestone { display: flex; align-items: flex-start; gap: var(--s3); padding: var(--s1) 0 var(--s3); }
.recruitment-milestone-copy, .recruitment-node-title { display: grid; min-width: 0; gap: var(--s1); }
.recruitment-milestone-copy strong { font-weight: var(--fw-semibold); }
.recruitment-node { padding-block: var(--s3); border-bottom: 1px solid var(--line); }
.recruitment-round { display: flex; align-items: flex-start; gap: var(--s3); min-width: 0; padding: var(--s1) 0 var(--s3); border: 0; }
.recruitment-group--history .recruitment-round:last-child { padding-bottom: 0; }
.recruitment-group:not(.recruitment-group--history) .recruitment-round { padding: var(--s3); border: 1px solid var(--border); border-radius: var(--r-md); }
.recruitment-group--active .recruitment-round.is-primary { border-color: var(--primary); }
.recruitment-group--active .recruitment-round.is-primary.is-warning { border-color: var(--warn); }
.recruitment-node-content { flex: 1; min-width: 0; }
.recruitment-node-head, .recruitment-node-links { display: flex; align-items: center; gap: var(--s2); }
.recruitment-node-head { align-items: flex-start; justify-content: space-between; }
.recruitment-node-title { flex: 1; }
.recruitment-node-text { width: 100%; min-width: 0; height: auto; border: 0; padding: 0; background: transparent; justify-content: flex-start; text-align: start; font-weight: var(--fw-semibold); }
.recruitment-node-text svg { flex: none; width: var(--s3); height: var(--s3); color: var(--text-3); }
.recruitment-node-text[aria-expanded="true"] svg { transform: rotate(90deg); }
.recruitment-node-meta { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s1) var(--s2); min-width: 0; }
.recruitment-node-status { max-width: 100%; }
.recruitment-node-detail { margin-top: var(--s2); padding-top: var(--s2); border-top: 1px solid var(--border); display: grid; gap: var(--s2); }
.recruitment-node-detail > p { margin: 0; }
.recruitment-schedule, .recruitment-prep-progress { display: flex; gap: var(--s2); align-items: center; flex-wrap: wrap; min-width: 0; }
.recruitment-schedule svg, .recruitment-prep-progress svg { flex: none; width: var(--s4); height: var(--s4); color: var(--text-2); }
.recruitment-prep-progress progress { width: min(100%, 9rem); height: var(--s2); accent-color: var(--primary); }
.recruitment-deadline-sources { flex-basis: 100%; }
.recruitment-node-links { flex-wrap: wrap; }
.recruitment-actions li + li { border-top: 1px solid var(--border); }
.recruitment-action { display: grid; grid-template-columns: auto minmax(0, 1fr) minmax(0, auto) auto; width: 100%; min-height: var(--row-standard); height: auto; gap: var(--s3); justify-content: stretch; text-align: start; padding: var(--s2); background: transparent; border: 0; white-space: normal; }
.recruitment-action-icon { width: var(--h-sm); height: var(--h-sm); display: grid; place-items: center; border-radius: var(--r-sm); background: var(--surface-2); color: var(--text-2); }
.recruitment-action-copy { display: grid; gap: var(--s1); min-width: 0; }
.recruitment-action-title { font-weight: var(--fw-medium); }
.recruitment-action-meta { display: grid; text-align: end; justify-items: end; gap: var(--s1); }
.recruitment-action > svg { color: var(--text-3); }
@media (max-width: 680px) {
  .recruitment-process-head, .recruitment-group, .recruitment-actions { padding-inline: var(--s3); }
  .recruitment-action { gap: var(--s2); }
}
.recruitment-link-options { display: grid; gap: var(--s2); margin-bottom: var(--s4); }
.recruitment-link-option { min-width: 0; display: flex; align-items: center; gap: var(--s2); }
.recruitment-inline-field { grid-column: 1 / -1; }
.recruitment-event-fields { grid-column: 1 / -1; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); }
.recruitment-event-fields input { min-width: 0; }
</style>
