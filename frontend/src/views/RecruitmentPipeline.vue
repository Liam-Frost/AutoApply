<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { at, dayKey } from '../calendar'
import { asDate, clockOf, dateOf, dateTimeOf } from '../i18n/format'
import { t as T } from '../i18n/catalog'
import { ask, formErrors, run } from '../ui'
import { actionName, eventInputs, ROUND_OUTCOMES, ROUND_STATES, ROUND_TYPES, roundName, roundState } from '../recruitment'
import FormError from '../components/FormError.vue'
import Menu from '../components/Menu.vue'
import SectionHead from '../components/SectionHead.vue'
import SideDrawer from '../components/SideDrawer.vue'
import Status from '../components/Status.vue'
import TimeZonePicker from '../components/TimeZonePicker.vue'
import Trunc from '../components/Trunc.vue'

const props = defineProps({ application: { type: Object, required: true } })
const emit = defineEmits(['changed', 'open-mail'])
const router = useRouter()
const rounds = computed(() => props.application.recruitment?.rounds || [])
const roundsById = computed(() => new Map(rounds.value.map((row) => [row.id, row])))
const actions = computed(() => props.application.recruitment?.actions || [])
const terminal = computed(() => ['accepted', 'closed', 'rejected', 'withdrawn'].includes(props.application.lifecycle))
const path = computed(() => '/applications/' + props.application.id)
const form = ref(null)
const closure = ref(null)
const links = ref(null)
const signals = ref([])
const signalError = ref(false)
const decisions = ref({})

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
  loadSignals()
}, { immediate: true })

function editRound(row = null, event = null, mode = 'round') {
  delete formErrors['recruitment-round']
  form.value = {
    row, mode, type: row?.type || ROUND_TYPES[0], name: row?.name || '', note: row?.note || '',
    round_number: row?.round_number ?? '', sequence: row?.sequence ?? '', priority: row?.priority || 0,
    execution_status: row?.execution_status || 'invited', outcome: row?.outcome || 'unknown',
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
  }
  else {
    body = { type: f.type, name: f.name, note: f.note, sequence: nullable(f.sequence), priority: Number(f.priority),
      round_number: nullable(f.round_number), execution_status: f.execution_status, outcome: f.outcome }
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

async function pickEvent(row, event, id) {
  if (id === 'edit') return editRound(row, event, 'event')
  if (id === 'cancel' && await ask(T('recruitment.cancelEventAsk', { when: eventDate(event) }), { ok: T('recruitment.cancelEvent'), danger: true })) {
    return patchRound(row, { event: { id: event.id, status: 'cancelled' } })
  }
}

const otherRounds = computed(() => rounds.value.filter((row) => row.id !== links.value?.row.id))
const otherEvents = computed(() => otherRounds.value.flatMap((row) => row.events.map((event) => ({ row, event }))))
const otherMails = computed(() => (props.application.mails || []).filter((mail) => mail.round_id !== links.value?.row.id))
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
  if (decision === 'link') body.round_id = nullable(saved.round_id)
  if (decision === 'create') Object.assign(body, { round_number: nullable(saved.round_number), round_type: saved.round_type, round_name: saved.round_name })
  const response = await run(() => api.post(path.value + '/recruitment-signals/' + signal.id + '/resolve', body),
    T('recruitment.saved'), null, { name: 'recruitment-signal-' + signal.id, form: 'recruitment-signal' })
  if (response) { await loadSignals(); emit('changed') }
}

async function endRecruitment() {
  const response = await run(() => api.post(path.value + '/recruitment-end', closure.value), T('recruitment.saved'), null, { form: 'recruitment-end' })
  if (response) { closure.value = null; emit('changed') }
}

function eventDate(event) {
  const start = at({ start: event.start_at || event.due_at })
  if (!Number.isFinite(start.getTime())) return ''
  if (event.all_day) return T('calendar.allDayOn', { day: dateOf(start) })
  const end = at({ start: event.end_at })
  return end > start && end.toDateString() === start.toDateString()
    ? T('time.dayAt', { day: dateOf(start), time: T('calendar.clockRange', { from: clockOf(start), to: clockOf(end) }) })
    : dateTimeOf(start)
}
const calendarLink = (event) => ({ path: '/calendar', query: { date: dayKey({ start: event.start_at || event.due_at }), item: 'todo:' + event.id } })
const relatedMail = (row) => (props.application.mails || []).filter((mail) => row.mail_ids.includes(mail.message_id))
const prepProgress = (row) => row.preparation?.progress?.total ? T('prep.hub.planDone', row.preparation.progress) : ''
const prepActions = ['prepare', 'continue_preparation']
const directRoundActions = [...prepActions, 'record_retrospective', 'schedule', 'confirm_completion']
const actionEvent = (row, action) => action.due_at && row?.events.find((event) => !eventEnded(event) && (event.start_at || event.due_at) === action.due_at)
function canOpenAction(action) {
  if (action.owner !== 'user') return false
  if (['handle_pending_action', 'provide_information'].includes(action.type)) return action.target_ref?.startsWith('todo:')
  const row = roundsById.value.get(action.round_id)
  return !!row && (directRoundActions.includes(action.type) || action.type === 'complete_assessment' && !!actionEvent(row, action))
}
function openAction(action) {
  const row = roundsById.value.get(action.round_id)
  if (prepActions.includes(action.type)) return prep(row)
  if (action.type === 'record_retrospective') return prep(row, true)
  if (action.type === 'schedule') return editRound(row, null, 'event')
  if (action.type === 'confirm_completion') return editRound(row)
  if (action.type === 'complete_assessment') return router.push(calendarLink(actionEvent(row, action)))
  return router.push('/todos')
}
const showsPrepAction = (row) => actions.value.some((action) => action.round_id === row.id && prepActions.includes(action.type))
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
  if (round.outcome === 'passed') return 'ok'
  if (round.outcome === 'failed') return 'bad'
  if (['due_soon', 'overdue', 'past_scheduled_time'].includes(round.temporal_status)) return 'warn'
  return ['in_progress', 'scheduled'].includes(round.execution_status) ? 'info' : ''
}
</script>

<template>
  <section class="recruitment-pipeline">
    <SectionHead :title="$t('recruitment.pipeline')">
      <button v-if="application.lifecycle === 'offer_received'" class="sm ghost" @click="closure = { status: 'accepted', reason: '' }">{{ $t('recruitment.acceptOffer') }}</button>
      <button v-if="!terminal" class="sm ghost" @click="closure = { status: 'closed', reason: '' }">{{ $t('recruitment.closeProcess') }}</button>
      <button class="sm primary" @click="editRound()">{{ $t('recruitment.add') }}</button>
    </SectionHead>
    <Status v-if="lifecycleLabel" :label="lifecycleLabel" />
    <p v-if="application.lifecycle_reason"><Trunc :text="application.lifecycle_reason" /></p>
    <p v-if="!rounds.length" class="hint">{{ $t('recruitment.empty') }}</p>
    <ul v-else class="recruitment-rounds">
      <li v-for="row in rounds" :key="row.id" class="recruitment-node">
        <div class="recruitment-node-head">
          <div class="recruitment-node-text">
            <Trunc :text="roundName(row)" />
            <Status :label="roundState(row)" :tone="tone(row)" />
          </div>
          <Menu :label="$t('recruitment.manage')" :items="rowMenu(row)" @pick="(id) => pick(row, id)" />
        </div>
        <p v-if="row.note" class="t-secondary"><Trunc :text="row.note" /></p>
        <div v-for="event in row.events" :key="event.id" class="recruitment-node-links">
          <span class="atomic">{{ eventDate(event) }}</span>
          <span v-if="event.status === 'cancelled' || event.status === 'completed'" class="t-secondary">{{ $t('recruitment.state.' + event.status) }}</span>
          <RouterLink v-if="event.status !== 'dismissed' && event.status !== 'superseded'" :to="calendarLink(event)">{{ $t('recruitment.calendar') }}</RouterLink>
          <Menu v-if="canSchedule(row) && !eventEnded(event)" size="sm" :label="$t('recruitment.editEvent')" :items="eventMenu()" @pick="(id) => pickEvent(row, event, id)" />
        </div>
        <div class="recruitment-node-links">
          <button v-if="!showsPrepAction(row) && (row.preparation || (canSchedule(row) && !['background_check', 'reference_check', 'offer_discussion'].includes(row.type)))" class="sm ghost" @click="prep(row)">
            {{ $t(row.preparation ? 'recruitment.action.continue_preparation' : 'recruitment.action.prepare') }}
          </button>
          <span v-if="prepProgress(row)" class="t-secondary atomic">{{ prepProgress(row) }}</span>
          <Menu v-if="relatedMail(row).length" size="sm" :label="$t('recruitment.mail')"
            :items="relatedMail(row).map((mail) => ({ id: 'mail:' + mail.message_id, label: mail.subject || $t('application.tab.mail') }))"
            @pick="(id) => pick(row, id)">
            <template #trigger="{ attrs, toggle }">
              <button type="button" class="sm ghost" v-bind="attrs" @click="toggle">{{ $t('recruitment.mail') }}</button>
            </template>
          </Menu>
        </div>
      </li>
    </ul>
    <section v-if="actions.length">
      <SectionHead :title="$t('recruitment.actions')" />
      <ul class="recruitment-rounds">
        <li v-for="action in actions" :key="action.type + ':' + action.round_id + ':' + action.target_ref" class="recruitment-node-links">
          <button v-if="canOpenAction(action)" type="button" class="sm ghost" @click="openAction(action)">{{ actionName(action) }}</button>
          <span v-else>{{ actionName(action) }}</span>
          <span class="t-secondary atomic">{{ $t('recruitment.owner.' + action.owner) }}</span>
          <Trunc v-if="roundsById.has(action.round_id)" class="t-secondary" :text="roundName(roundsById.get(action.round_id))" />
        </li>
      </ul>
    </section>

    <p v-if="signalError" class="hint">{{ $t('recruitment.signalUnavailable') }}</p>
    <section v-if="signals.length">
      <SectionHead :title="$t('recruitment.confirmSignals')" />
      <div v-for="signal in signals" :key="signal.id" class="recruitment-node">
        <Trunc :text="signal.subject" />
        <span v-if="signal.received_at" class="t-secondary atomic"> · {{ dateTimeOf(asDate(signal.received_at)) }}</span>
        <Trunc v-if="signal.signal.evidence" as="p" class="t-secondary" :text="signal.signal.evidence" :lines="2" />
        <div class="fields">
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
          <button class="sm ghost" :disabled="!suggest(signal).round_id" @click="resolve(signal, 'link')">{{ $t('recruitment.linkRound') }}</button>
          <button class="sm ghost" @click="resolve(signal, 'create')">{{ $t('recruitment.add') }}</button>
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
            <label class="f all">{{ $t('recruitment.note') }}<textarea v-model="form.note" maxlength="4000" /></label>
          </template>
          <label v-if="form.mode !== 'event'" class="f">{{ $t('recruitment.result') }}
            <AaSelect v-model="form.outcome"><option v-for="outcome in ROUND_OUTCOMES" :key="outcome" :value="outcome">{{ $t('recruitment.outcome.' + outcome) }}</option></AaSelect>
          </label>
          <template v-if="form.mode === 'event' || !form.row">
            <label class="check recruitment-inline-field"><input type="checkbox" :checked="form.allDay" @change="setAllDay($event.target.checked)" />{{ $t('calendar.allDay') }}</label>
            <div class="fields recruitment-event-fields">
              <label class="f">{{ $t('recruitment.eventStart') }}<input v-model="form.start" :type="form.allDay ? 'date' : 'datetime-local'" :disabled="!!form.due" /></label>
              <label v-if="!form.allDay" class="f">{{ $t('recruitment.eventEnd') }}<input v-model="form.end" type="datetime-local" :min="form.start || undefined" :disabled="!form.start" /></label>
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
.recruitment-rounds { list-style: none; padding: 0; margin: 0; }
.recruitment-node { padding-block: var(--s3); border-bottom: 1px solid var(--line); }
.recruitment-node-head, .recruitment-node-links { display: flex; align-items: center; gap: var(--s2); }
.recruitment-node-head { justify-content: space-between; }
.recruitment-node-text { min-width: 0; display: grid; gap: var(--s1); }
.recruitment-node-links { flex-wrap: wrap; }
.recruitment-link-options { display: grid; gap: var(--s2); margin-bottom: var(--s4); }
.recruitment-link-option { min-width: 0; display: flex; align-items: center; gap: var(--s2); }
.recruitment-inline-field { grid-column: 1 / -1; }
.recruitment-event-fields { grid-column: 1 / -1; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); }
.recruitment-event-fields input { min-width: 0; }
</style>
