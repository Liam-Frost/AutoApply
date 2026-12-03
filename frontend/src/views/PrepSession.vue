<script setup>
import { t as T } from '../i18n/catalog'
// One round being prepared for - the workspace. The head says who and what (company, role, the kind of round, its
// date as precise as it is known), where the preparation stands, the time the applicant has, and ONE thing to do now
// (the server's next step, sessions.next_action). Five tabs, the tab in the path: Overview (the next step, the plan's
// progress, the round's parts, the key facts, earlier rounds, notes), Intelligence (the summary, the parts, the
// research; every claim in a drawer), Plan (the learning path), Study & practice (the content and the practices),
// Review (the debrief and what was known before beside what happened).
//
// Work that takes the model or the web is queued: while it is under way the page reads the session again every few
// seconds until what was asked for is there (a plan, a new piece, a summary) - or says that it is taking long.
import { computed, nextTick, provide, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import DataState from '../components/DataState.vue'
import FormError from '../components/FormError.vue'
import Icon from '../components/Icon.vue'
import IconButton from '../components/IconButton.vue'
import Menu from '../components/Menu.vue'
import PageHead from '../components/PageHead.vue'
import Status from '../components/Status.vue'
import Tabs from '../components/Tabs.vue'
import Trunc from '../components/Trunc.vue'
import OverviewPanel from './prep/OverviewPanel.vue'
import IntelPanel from './prep/IntelPanel.vue'
import PlanPanel from './prep/PlanPanel.vue'
import StudyPanel from './prep/StudyPanel.vue'
import ReviewPanel from './prep/ReviewPanel.vue'
import { dataState, useRefresh } from '../data'
import { activityAction, activityOf, artifactFor, assessmentOf, failureText, formatName, intelStatus, isAssessment, nextStep, planItems, researching, rootOf, stageFamily, STAGES, statusTone, whenOf } from '../prep'
import { ask, run, toast } from '../ui'
import StoryBank from './prep/StoryBank.vue'
import { deadlineStatus } from '../recruitment'

const props = defineProps({ id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()
const data = ref(null)
async function read() {
  const d = await api.get('/preparation/sessions/' + props.id)
  data.value = d
  settle(d)
}
const { st, load } = dataState(read)
const s = computed(() => (data.value ? data.value.session : null))
const roundLabel = computed(() => s.value ? [
  T('prep.stage.' + s.value.stage), s.value.round_number ? T('recruitment.number', { n: s.value.round_number }) : '', s.value.round_name,
].filter(Boolean).join(' · ') : '')
const roundFormat = computed(() => assessmentOf(s.value).overview.find((item) => item.field === 'format' && item.value && item.status !== 'unknown'))

// --- waiting for queued work ---------------------------------------------------------------------------------------------
// { id, text, check(data) -> true once it is there, taskId, until }: shown as a line each while they wait; the page reads
// again on a beat. Work that failed is in the session's failures (sessions.get): its wait ends there and the failure is
// said, with its reason and "try again", at once - not after the long wait.
const LONG = 4 * 60 * 1000
const waits = ref([])
function expect(id, text, check, taskId = null) {
  waits.value = [...waits.value.filter((w) => w.id !== id), { id, text, check, taskId, until: Date.now() + LONG }]
}
function settle(d) {
  const now = Date.now()
  const failed = new Set((d.failures || []).map((f) => f.task_id))
  const left = []
  for (const w of waits.value) {
    if (w.check(d) || (w.taskId && failed.has(w.taskId))) continue
    if (now > w.until) { toast(T('prep.wait.long', { what: w.text }), 'warn', { to: { path: '/runs', query: { tab: 'plan' } }, link: T('common.seeQueue') }); continue }
    left.push(w)
  }
  waits.value = left
}

// --- work that failed ----------------------------------------------------------------------------------------------------------
// (hidden here by the applicant: for this page only - asking for it again takes it off the list anyway)
const fkey = (f) => f.task_id + ':' + (f.kind || '') + ':' + (f.objective || '')
const hidden = ref(new Set())
const failures = computed(() => (data.value ? (data.value.failures || []).filter((f) => !hidden.value.has(fkey(f))) : []))
const hide = (f) => { hidden.value = new Set([...hidden.value, fkey(f)]) }
async function retry(f) {
  if (f.what === 'plan') return makePlan()
  if (f.what === 'artifact' || f.what === 'piece') {
    const before = new Set(data.value.artifacts.map((a) => a.id))
    const r = await run(() => api.post(`/preparation/sessions/${props.id}/artifacts`, { kind: f.kind, objective: f.objective || '', plan_item_id: f.plan_item_id || undefined }), T('prep.mat.queued'), load)
    if (r) { hide(f); expect('art-' + f.kind, T('prep.wait.material', { kind: formatName(f.kind) }), (x) => x.artifacts.some((a) => !before.has(a.id)), r.task_id) }
    return r
  }
  if (f.what === 'regenerate') {
    const r = await run(() => api.post(`/preparation/artifacts/${f.artifact_id}/regenerate`), T('prep.mat.regenerating'), load)
    if (r) expect('regen-' + f.artifact_id, failureText(f, data.value.artifacts), (x) => x.artifacts.some((y) => y.replaces_id === f.artifact_id), r.task_id)
    return r
  }
  if (f.what === 'evaluate') {
    const a = (data.value.attempts || []).find((y) => y.id === f.attempt_id)
    const n = a ? (a.evaluations || []).length : 0
    const r = await run(() => api.post(`/preparation/attempts/${f.attempt_id}/evaluate`), T('prep.att.evaluating'), load)
    if (r) expect('eval-' + f.attempt_id, T('prep.wait.evaluation'), (x) => (x.attempts || []).some((y) => y.id === f.attempt_id && (y.evaluations || []).length > n), r.task_id)
    return r
  }
  if (f.what === 'synthesize') { hide(f); return synthesize() }
  if (f.what === 'convert' && f.artifact_id) {
    const r = await run(() => api.post(`/preparation/artifacts/${f.artifact_id}/convert`), T('prep.ws.converting'), load)
    if (r) { hide(f); expect('convert-' + f.artifact_id, failureText(f, data.value.artifacts), (x) => x.artifacts.some((y) => y.replaces_id === f.artifact_id && y.ctype), r.task_id) }
    return r
  }
}
useRefresh(load, { every: 3000, when: () => !!data.value && (researching(data.value.session.research) || waits.value.length > 0) })
watch(() => props.id, () => { data.value = null; waits.value = []; load() }, { immediate: true })

// --- the tabs (in the path) --------------------------------------------------------------------------------------------------
const TABS = ['overview', 'intel', 'plan', 'study', 'review']
const tab = computed(() => (TABS.includes(route.params.tab) ? route.params.tab : 'overview'))
const base = computed(() => '/preparation/sessions/' + props.id)
function openTab(k, query) { router.push({ path: base.value + (k === 'overview' ? '' : '/' + k), query: query || {} }) }
const tabItems = computed(() => {
  const d = data.value
  const plan = d ? planItems(d.session.plan) : []
  return [
    { id: 'overview', label: T('prep.ws.tab.overview') },
    { id: 'intel', label: T('prep.ws.tab.intel'), count: d && d.claims.length ? d.claims.length : null },
    { id: 'plan', label: T('prep.ws.tab.plan'), count: plan.length ? `${plan.filter((p) => p.done).length}/${plan.length}` : null },
    { id: 'study', label: T('prep.ws.tab.study'), count: d && d.artifacts.length ? d.artifacts.length : null },
    { id: 'review', label: T('prep.ws.tab.review') },
  ]
})

// --- what the tabs ask for ---------------------------------------------------------------------------------------------------
async function research(mode, focus = null) {
  return run(() => api.post(`/preparation/sessions/${props.id}/research`, focus ? { mode, focus } : { mode }), T('prep.research.queued'), load)
}
async function makePlan() {
  const was = JSON.stringify((s.value && s.value.plan) || [])
  const r = await run(() => api.post(`/preparation/sessions/${props.id}/plan`), T('prep.plan.queued'), load)
  if (r) expect('plan', T('prep.wait.plan'), (d) => JSON.stringify(d.session.plan || []) !== was, r.task_id)
  return r
}
async function synthesize() {
  const was = (s.value && s.value.assessment && s.value.assessment.made_at) || ''
  const r = await run(() => api.post(`/preparation/sessions/${props.id}/synthesize`), T('prep.intel.synthQueued'), load)
  if (r) expect('synth', T('prep.intel.synthWait'), (d) => !!(d.session.assessment && d.session.assessment.made_at && d.session.assessment.made_at !== was), r && r.task_id)
  return r
}
// a piece opens in the study workspace (the current version of its family)
function openLearn(root) {
  const a = artifactFor(root, data.value && data.value.artifacts)
  router.push(base.value + '/learn/' + (a ? a.id : root))
}
// practice of a set: the server resumes an open one of that set and mode, or starts one
async function startPractice(root, mode = 'learning') {
  const a = artifactFor(root, data.value && data.value.artifacts)
  const p = await run(() => api.post(`/preparation/sets/${rootOf(a) ?? root}/practice`, { mode, session_id: Number(props.id) }), '', null)
  if (p && (p.id || (p.practice && p.practice.id))) router.push(base.value + '/practice/' + (p.id || p.practice.id))
}
const stories = ref(null)
function openStories(item = null) { stories.value = { item } }
async function doActivity(item) {
  const a = activityOf(item)
  const action = activityAction(item)
  if (action === 'upgrade' || action === 'generate') {
    const path = action === 'upgrade'
      ? `/preparation/artifacts/${item.activity.legacy_artifact_id}/convert`
      : `${base.value}/artifacts`
    const body = action === 'upgrade' ? {} : { kind: item.activity.content_type, objective: item.title, plan_item_id: item.id }
    const r = await run(() => api.post(path, body), T(action === 'upgrade' ? 'prep.ws.converting' : 'prep.mat.queued'), load)
    if (r) expect('activity-' + item.id, T('prep.planx.preparingActivity', { title: item.title }),
      (d) => !!activityOf(planItems(d.session.plan).find((p) => p.id === item.id)).root, r.task_id)
    return r
  }
  if (['study', 'motivation', 'checklist'].includes(action)) return openLearn(a.root)
  if (['practice', 'timed', 'mock'].includes(action)) return startPractice(a.root, action === 'practice' ? 'learning' : 'mock')
  if (action === 'story') return openStories(item)
  if (a.type === 'intel') return openTab('intel')
  if (a.type === 'experience') return openTab('overview')
  if (a.type === 'external' && a.url) return window.open(a.url, '_blank', 'noopener')
  return openTab('plan')
}
async function tick(item, done) {
  await run(() => api.patch(`${base.value}/plan/${encodeURIComponent(item.id)}`, { done }), '', load)
}

provide('prep', reactive({ data, load, expect, openTab, waits, id: computed(() => Number(props.id)) }))
provide('prepActions', { research, makePlan, synthesize, openLearn, startPractice, doActivity, openStories, tick, doNext: () => doNext() })

// --- the head --------------------------------------------------------------------------------------------------------------
const when = computed(() => (s.value ? whenOf(s.value.due_at, s.value.date_only) : null))
const planning = computed(() => s.value?.deadline?.status !== 'confirmed' && whenOf(s.value?.deadline?.planning_at, s.value?.deadline?.date_only))
const next = computed(() => (data.value ? nextStep(s.value, data.value.search) : null))
// (not on the Overview, whose first card is that step with its button; nor when it only leads to the tab that is open:
// there the tab's own controls are the thing to do)
const main = computed(() => {
  const n = next.value
  if (!n || tab.value === 'overview') return ''
  if ((n.kind === 'researching' || n.kind === 'synthesize') && tab.value === 'intel') return ''
  if (n.kind === 'plan' && tab.value === 'plan') return ''
  if (n.kind === 'review' && tab.value === 'review') return ''
  if (n.kind === 'task' && tab.value === 'plan') return ''
  return n.kind
})
async function doNext() {
  const n = next.value
  if (!n) return
  if (n.kind === 'research') return data.value.search && data.value.search.ready ? research('quick') : openTab('intel')
  if (n.kind === 'researching' || n.kind === 'synthesize') return n.kind === 'synthesize' ? synthesize() : openTab('intel')
  if (n.item) return doActivity(n.item)
  if (n.kind === 'plan') return makePlan()
  if (n.kind === 'review') return openTab('review')
  if (n.kind === 'confirm_completion') return router.push('/applications/' + s.value.application_id + '#pipeline')
  if (n.kind === 'study' || n.kind === 'checklist') return n.artifactId ? openLearn(n.artifactId) : openTab('study')
  if (n.kind === 'practice' || n.kind === 'mock') return n.artifactId ? startPractice(n.artifactId, n.kind === 'mock' ? 'mock' : 'learning') : openTab('study')
  return openTab('plan')
}

// budget: the minutes the applicant has, changed in place
const budgetEdit = ref(null)
const budgetBox = ref(null)
async function editBudget() { budgetEdit.value = s.value.budget_minutes; await nextTick(); if (budgetBox.value) budgetBox.value.focus() }
async function saveBudget() {
  const n = Math.round(Number(budgetEdit.value))
  if (!n || n === s.value.budget_minutes) { budgetEdit.value = null; return }
  if ((await run(() => api.patch('/preparation/sessions/' + props.id, { budget_minutes: n }), T('prep.budget.saved'), load, { form: 'prep-budget' })) !== false) budgetEdit.value = null
}

// the round itself: its kind, and - for one typed in by hand - its date
const roundEdit = ref(null)
function editRound() {
  const d = s.value.due_at || ''
  roundEdit.value = { stage: s.value.stage, day: d.slice(0, 10), time: s.value.date_only ? '' : d.slice(11, 16) }
}
async function saveRound() {
  const body = { stage: roundEdit.value.stage }
  if (!s.value.todo_id && !s.value.round_id) body.due_at = roundEdit.value.day ? roundEdit.value.day + (roundEdit.value.time ? 'T' + roundEdit.value.time : '') : null
  if ((await run(() => api.patch('/preparation/sessions/' + props.id, body), T('prep.round.saved'), load, { form: 'prep-round' })) !== false) roundEdit.value = null
}

const menuItems = computed(() => {
  if (!s.value) return []
  const st_ = s.value.status
  return [
    { id: 'round', label: T('prep.menu.round'), icon: 'edit' },
    ...(s.value.application_id ? [{ id: 'application', label: T(s.value.round_id ? 'recruitment.pipeline' : 'prep.row.openApplication'), icon: 'briefcase' }] : []),
    ...(s.value.link ? [{ id: 'link', label: T('prep.session.itemLink'), icon: 'external' }] : []),
    ...(st_ !== 'done' && st_ !== 'archived' ? [{ id: 'done', label: T('prep.menu.done'), icon: 'check' }] : []),
    st_ === 'archived' || st_ === 'done' ? { id: 'active', label: T('prep.menu.reopen'), icon: 'refresh' } : { id: 'archive', label: T('prep.row.archive'), icon: 'inbox' },
    { divider: true },
    { id: 'delete', label: T('prep.row.delete'), icon: 'trash', danger: true },
  ]
})
async function onMenu(k) {
  if (k === 'round') return editRound()
  if (k === 'application') return router.push('/applications/' + s.value.application_id + (s.value.round_id ? '#pipeline' : ''))
  if (k === 'link') return window.open(s.value.link, '_blank', 'noopener')
  if (k === 'done' || k === 'archive' || k === 'active') {
    const status = k === 'archive' ? 'archived' : k
    return run(() => api.patch('/preparation/sessions/' + props.id, { status }), T('prep.statusSaved.' + k), load)
  }
  if (k === 'delete') {
    const name = T('prep.roundName', { company: s.value.company || s.value.role || '—', stage: T('prep.stage.' + s.value.stage) })
    if (!(await ask(T('prep.deleteAsk', { name }), { danger: true }))) return
    if ((await run(() => api.del('/preparation/sessions/' + props.id), T('prep.deleted'))) !== false) router.push('/preparation')
  }
}
</script>

<template>
  <DataState :s="st" :what="$t('prep.session.what')" @retry="load" />
  <template v-if="st.at && s">
    <PageHead class="app-head" :title="s.company || s.role || $t('prep.title')">
      <template #sub>
        <div class="app-sub">
          <router-link to="/preparation" class="app-back"><Icon name="back" />{{ $t('prep.back') }}</router-link>
          <Trunc v-if="s.company && s.role" class="app-job" :text="s.role" />
          <Trunc class="tag ev-tag" :class="stageFamily(s.stage)" :text="roundLabel" />
          <Status v-if="s.round_availability === 'expired'" tone="warn" :label="$t('recruitment.state.expired')" />
          <template v-else-if="planning">
            <Status tone="warn" :label="deadlineStatus(s.deadline)" />
            <span class="meta">{{ $t('recruitment.deadline.planning') }} · {{ planning.primary }}</span>
          </template>
          <span v-else-if="when" class="meta atomic" :class="{ 'warn-text': when.tone === 'warn' }">{{ isAssessment(s.stage) ? $t('prep.ws.due', { when: when.primary }) : when.primary }}<template v-if="s.date_only"> · {{ $t('prep.when.dayOnlyShort') }}</template><template v-if="tab !== 'overview' || when.past"> · {{ when.secondary }}</template></span>
          <span v-else class="meta">{{ $t('prep.when.none') }}</span>
          <Status :tone="statusTone(s.prep_status)" :label="$t('prep.status.' + s.prep_status)" />
          <span v-if="budgetEdit === null" class="prep-budget">
            <span class="t-secondary atomic">{{ $t('prep.budget.line', { n: s.budget_minutes }, s.budget_minutes) }}</span>
            <IconButton icon="edit" size="sm" :label="$t('prep.budget.edit')" @click="editBudget" />
          </span>
          <form v-else class="prep-budget" @submit.prevent="saveBudget" @keydown.esc.stop="budgetEdit = null">
            <input ref="budgetBox" v-model.number="budgetEdit" class="sm w-num" type="number" min="5" max="1440" step="5" :aria-label="$t('prep.budget.label')" />
            <span class="t-secondary">{{ $t('prep.budget.unit') }}</span>
            <button type="submit" class="sm">{{ $t('common.save') }}</button>
            <button type="button" class="sm ghost" @click="budgetEdit = null">{{ $t('common.cancel') }}</button>
          </form>
        </div>
        <div v-if="roundFormat && tab !== 'overview'" class="app-sub prep-format-line">
          <button type="button" class="link-btn app-job" @click="openTab('intel')"><Trunc :text="roundFormat.value" data-notr /></button>
          <Status :tone="roundFormat.status === 'conflict' ? 'warn' : ''" :label="$t('prep.intel.status.' + intelStatus(roundFormat.status))" />
        </div>
      </template>
      <Menu :label="$t('prep.session.menu')" :items="menuItems" @pick="onMenu" />
      <button v-if="main" class="primary" @click="doNext">{{ $t(main === 'confirm_completion' ? 'recruitment.action.confirm_completion' : 'prep.ws.next.' + main) }}</button>
    </PageHead>
    <FormError name="prep-budget" />

    <div v-if="roundEdit" class="card">
      <div class="fields">
        <label class="f">{{ $t('prep.new.stage') }}<AaSelect v-model="roundEdit.stage"><option v-for="x in STAGES" :key="x" :value="x">{{ $t('prep.stage.' + x) }}</option></AaSelect></label>
        <template v-if="!s.todo_id && !s.round_id">
          <label class="f">{{ $t('prep.new.day') }}<input v-model="roundEdit.day" type="date" /></label>
          <label class="f">{{ $t('prep.new.time') }}<input v-model="roundEdit.time" type="time" :disabled="!roundEdit.day" /></label>
        </template>
        <p v-else class="hint f span2">{{ $t('prep.round.dateOnCalendar') }}</p>
      </div>
      <FormError name="prep-round" />
      <div class="actions form-acts"><button class="ghost" @click="roundEdit = null">{{ $t('common.cancel') }}</button><span class="grow"></span><button class="primary" @click="saveRound">{{ $t('common.save') }}</button></div>
    </div>

    <div v-if="waits.length" class="prep-waits" role="status" aria-live="polite">
      <div v-for="w in waits" :key="w.id" class="prep-wait"><span class="spin" aria-hidden="true"></span>{{ w.text }}</div>
    </div>
    <ul v-if="failures.length" class="prep-fails" :aria-label="$t('prep.fail.label')">
      <li v-for="f in failures" :key="fkey(f)" class="callout warn" role="alert">
        <Icon name="alert" />
        <div class="grow">
          <b>{{ failureText(f, data.artifacts) }}</b>
          <div v-if="f.objective" class="small"><Trunc :text="f.objective" data-notr /></div>
          <div v-if="f.error" class="small t-secondary" data-notr>{{ f.error }}</div>
        </div>
        <button class="sm" @click="retry(f)">{{ $t('prep.fail.retry') }}</button>
        <button class="sm ghost" @click="hide(f)">{{ $t('prep.fail.hide') }}</button>
      </li>
    </ul>

    <Tabs id="prep-tabs" class="app-tabs" :model-value="tab" :label="$t('prep.session.tabsLabel')" :items="tabItems" controls="prep-panel" @update:model-value="openTab" />
    <section id="prep-panel" role="tabpanel" :aria-labelledby="'prep-tabs-' + tab">
      <OverviewPanel v-if="tab === 'overview'" :next="next" />
      <IntelPanel v-else-if="tab === 'intel'" />
      <PlanPanel v-else-if="tab === 'plan'" />
      <StudyPanel v-else-if="tab === 'study'" />
      <ReviewPanel v-else />
    </section>
    <StoryBank v-if="stories" :session-id="Number(id)" :plan-item-id="stories.item?.id || ''" @close="stories = null" @changed="load" />
  </template>
</template>
