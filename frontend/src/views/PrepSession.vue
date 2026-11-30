<script setup>
import { t as T } from '../i18n/catalog'
// One round being prepared for: who and what (company · role, the kind of round, its date as precise as it is known),
// the time the applicant has, how far the plan is, the one thing to do now - and three tabs: Prepare (what is known
// about the round, the research, the plan), Materials & practice, Review (notes before, the debrief after). The tab is
// in the path; an artifact or an attempt can be opened by the address (?artifact=, ?attempt=).
//
// Work that takes the model or the web is queued: while it is under way the page reads the session again every few
// seconds until what was asked for is there (a plan, a new piece, an evaluation) - or says that it is taking long.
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
import PreparePanel from './prep/PreparePanel.vue'
import MaterialsPanel from './prep/MaterialsPanel.vue'
import ReviewPanel from './prep/ReviewPanel.vue'
import { dataState, useRefresh } from '../data'
import { listed } from '../i18n/format'
import { failureText, mainAction, planTotals, researching, stageFamily, STAGES, statusTone, whenOf } from '../prep'
import { ask, run, toast } from '../ui'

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
const hidden = ref(new Set())
const failures = computed(() => (data.value ? (data.value.failures || []).filter((f) => !hidden.value.has(f.task_id + ':' + (f.kind || '') + ':' + (f.objective || ''))) : []))
const hide = (f) => { hidden.value = new Set([...hidden.value, f.task_id + ':' + (f.kind || '') + ':' + (f.objective || '')]) }
async function retry(f) {
  if (f.what === 'plan') return makePlan()
  if (f.what === 'artifact' || f.what === 'piece') {
    const before = new Set(data.value.artifacts.map((a) => a.id))
    const r = await run(() => api.post(`/preparation/sessions/${props.id}/artifacts`, { kind: f.kind, objective: f.objective || '' }), T('prep.mat.queued'), load)
    if (r) { hide(f); expect('art-' + f.kind, T('prep.wait.material', { kind: T('prep.kind.' + f.kind) }), (x) => x.artifacts.some((a) => !before.has(a.id)), r.task_id) }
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
}
useRefresh(load, { every: 3000, when: () => !!data.value && (researching(data.value.session.research) || waits.value.length > 0) })
watch(() => props.id, () => { data.value = null; waits.value = []; load() }, { immediate: true })

// --- the tabs (in the path) --------------------------------------------------------------------------------------------------
const TABS = ['prepare', 'materials', 'review']
const tab = computed(() => (TABS.includes(route.params.tab) ? route.params.tab : 'prepare'))
const base = computed(() => '/preparation/sessions/' + props.id)
function openTab(k, query) { router.push({ path: base.value + (k === 'prepare' ? '' : '/' + k), query: query || {} }) }
const tabItems = computed(() => [
  { id: 'prepare', label: T('prep.tab.prepare') },
  { id: 'materials', label: T('prep.tab.materials'), count: data.value && data.value.artifacts.length ? data.value.artifacts.length : null },
  { id: 'review', label: T('prep.tab.review') },
])

provide('prep', reactive({ data, load, expect, openTab, waits, id: computed(() => Number(props.id)) }))

// --- the head --------------------------------------------------------------------------------------------------------------
const when = computed(() => (s.value ? whenOf(s.value.due_at, s.value.date_only) : null))
const totals = computed(() => (s.value ? planTotals(s.value.plan, s.value.budget_minutes) : null))
// (not when it only leads to the tab that is open: there the tab's own form is the thing to do)
const main = computed(() => {
  const k = data.value ? mainAction(s.value, data.value.search) : ''
  return (k === 'practise' && tab.value === 'materials') || (k === 'debrief' && tab.value === 'review') ? '' : k
})
const MAIN = { research: 'prep.main.research', plan: 'prep.main.plan', practise: 'prep.main.practise', debrief: 'prep.main.debrief' }
const planBefore = () => JSON.stringify((s.value && s.value.plan) || [])
async function doMain() {
  const k = main.value
  if (k === 'research') return research('quick')
  if (k === 'plan') return makePlan()
  if (k === 'practise') return openTab('materials')
  if (k === 'debrief') return openTab('review')
}
async function research(mode) {
  const r = await run(() => api.post(`/preparation/sessions/${props.id}/research`, { mode }), T('prep.research.queued'), load)
  return r
}
async function makePlan() {
  const was = planBefore()
  const r = await run(() => api.post(`/preparation/sessions/${props.id}/plan`), T('prep.plan.queued'), load)
  if (r) expect('plan', T('prep.wait.plan'), (d) => JSON.stringify(d.session.plan || []) !== was, r.task_id)
  return r
}
provide('prepActions', { research, makePlan })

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
  if (!s.value.todo_id) body.due_at = roundEdit.value.day ? roundEdit.value.day + (roundEdit.value.time ? 'T' + roundEdit.value.time : '') : null
  if ((await run(() => api.patch('/preparation/sessions/' + props.id, body), T('prep.round.saved'), load, { form: 'prep-round' })) !== false) roundEdit.value = null
}

const menuItems = computed(() => {
  if (!s.value) return []
  const st_ = s.value.status
  return [
    { id: 'round', label: T('prep.menu.round'), icon: 'edit' },
    ...(s.value.application_id ? [{ id: 'application', label: T('prep.row.openApplication'), icon: 'briefcase' }] : []),
    ...(st_ !== 'done' && st_ !== 'archived' ? [{ id: 'done', label: T('prep.menu.done'), icon: 'check' }] : []),
    st_ === 'archived' || st_ === 'done' ? { id: 'active', label: T('prep.menu.reopen'), icon: 'refresh' } : { id: 'archive', label: T('prep.row.archive'), icon: 'inbox' },
    { divider: true },
    { id: 'delete', label: T('prep.row.delete'), icon: 'trash', danger: true },
  ]
})
async function onMenu(k) {
  if (k === 'round') return editRound()
  if (k === 'application') return router.push('/applications/' + s.value.application_id)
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
const components = computed(() => (s.value && s.value.components.length ? listed(s.value.components.map((c) => T('prep.component.' + c))) : ''))
</script>

<template>
  <DataState :s="st" :what="$t('prep.session.what')" @retry="load" />
  <template v-if="st.at && s">
    <PageHead class="app-head" :title="s.company || s.role || $t('prep.title')">
      <template #sub>
        <div class="app-sub">
          <router-link to="/preparation" class="app-back"><Icon name="back" />{{ $t('prep.back') }}</router-link>
          <Trunc v-if="s.company && s.role" class="app-job" :text="s.role" />
          <span class="tag ev-tag" :class="stageFamily(s.stage)">{{ $t('prep.stage.' + s.stage) }}</span>
          <span v-if="when" class="meta" :class="{ 'warn-text': when.tone === 'warn' }">{{ when.primary }}<template v-if="s.date_only"> · {{ $t('prep.when.dayOnlyShort') }}</template> · {{ when.secondary }}</span>
          <span v-else class="meta">{{ $t('prep.when.none') }}</span>
          <a v-if="s.link" :href="s.link" target="_blank" rel="noopener" class="meta prep-link"><Icon name="external" />{{ $t('prep.session.itemLink') }}</a>
        </div>
      </template>
      <Menu :label="$t('prep.session.menu')" :items="menuItems" @pick="onMenu" />
      <button v-if="main" class="primary" @click="doMain">{{ $t(MAIN[main]) }}</button>
    </PageHead>

    <div class="prep-bar">
      <Status :tone="statusTone(s.prep_status)" :label="$t('prep.status.' + s.prep_status)" />
      <span v-if="totals.total" class="t-secondary atomic">{{ $t('prep.progress', { done: totals.done, total: totals.total }) }}</span>
      <span v-if="components" class="t-secondary prep-comps"><Trunc :text="$t('prep.session.tests', { what: components })" /></span>
      <span class="grow"></span>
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
    <FormError name="prep-budget" />

    <div v-if="roundEdit" class="card">
      <div class="fields">
        <label class="f">{{ $t('prep.new.stage') }}<AaSelect v-model="roundEdit.stage"><option v-for="x in STAGES" :key="x" :value="x">{{ $t('prep.stage.' + x) }}</option></AaSelect></label>
        <template v-if="!s.todo_id">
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
      <li v-for="f in failures" :key="f.task_id + ':' + (f.kind || '') + ':' + (f.objective || '')" class="callout warn" role="alert">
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
      <PreparePanel v-if="tab === 'prepare'" />
      <MaterialsPanel v-else-if="tab === 'materials'" />
      <ReviewPanel v-else />
    </section>
  </template>
</template>
