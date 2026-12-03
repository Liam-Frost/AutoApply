<script setup>
import { t as T } from '../i18n/catalog'
// Preparation: the hiring rounds the applicant prepares for - every session, and every interview or assessment on the
// calendar that has none yet - as work to get through: which round, when (how soon), how far its plan is, and the one
// thing to do next, by the server's next step. Tabs: active, to review (the round is over, the debrief waits), archived
// (done or put away), and the debriefs the applicant confirmed ("My experiences"). The tab is in the path
// (/preparation/review ...), the filters in the query. The rows come sorted by urgency (the server's order: what is
// still to come, soonest first).
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import DataState from '../components/DataState.vue'
import DataTable from '../components/DataTable.vue'
import DateTimeCell from '../components/cells/DateTimeCell.vue'
import EmptyState from '../components/EmptyState.vue'
import EntityCell from '../components/cells/EntityCell.vue'
import Icon from '../components/Icon.vue'
import Menu from '../components/Menu.vue'
import PageHead from '../components/PageHead.vue'
import Status from '../components/Status.vue'
import Tabs from '../components/Tabs.vue'
import Trunc from '../components/Trunc.vue'
import ExperiencesPanel from './prep/ExperiencesPanel.vue'
import NewPrep from './prep/NewPrep.vue'
import { dataState, useRefresh } from '../data'
import { filterRows, hubTabOf, PREP_STATUSES, rowAction, rowPlan, stageFamily, STAGES, statusTone, TAB_STATUSES, whenOf } from '../prep'
import { deadlineStatus } from '../recruitment'
import { fromQuery, sameQuery, toQuery } from '../urlstate'
import { ask, run } from '../ui'

const route = useRoute()
const router = useRouter()
const TABS = ['active', 'review', 'archived', 'experiences']
const tab = computed(() => (TABS.includes(route.params.tab) ? route.params.tab : 'active'))
const pickTab = (k) => router.push({ path: k === 'active' ? '/preparation' : '/preparation/' + k })
const records = computed(() => tab.value !== 'experiences')

// --- the records --------------------------------------------------------------------------------------------------------
const hub = ref({ rows: [], experiences: 0 })
async function read() { hub.value = await api.get('/preparation/hub') }
const { st, load } = dataState(read)
useRefresh(load)
onMounted(load)

const LIST0 = { q: '', stage: '', status: '' }
const f = reactive({ ...LIST0 })
const readAddress = () => Object.assign(f, fromQuery(route.query, LIST0, { stage: ['', ...STAGES], status: ['', ...PREP_STATUSES] }))
readAddress()
watch(() => ({ ...f }), (now) => { if (!records.value) return; const q = toQuery(now, LIST0); if (!sameQuery(q, route.query)) router.replace({ query: q }) }, { deep: true })
watch(() => route.query, (q) => { if (records.value && !sameQuery(q, toQuery({ ...f }, LIST0))) readAddress() })
// (a status of another tab means nothing here)
watch(tab, (k) => { if (f.status && !(TAB_STATUSES[k] || []).includes(f.status)) f.status = '' })
const filtered = computed(() => !!(f.q || f.stage || f.status))
const clear = () => Object.assign(f, LIST0)

const rows = computed(() => hub.value.rows || [])
const counts = computed(() => {
  const n = { active: 0, review: 0, archived: 0 }
  for (const r of rows.value) n[hubTabOf(r)]++
  return n
})
const inTab = computed(() => rows.value.filter((r) => hubTabOf(r) === tab.value))
const shown = computed(() => filterRows(inTab.value, f))
const stagesThere = computed(() => STAGES.filter((s) => inTab.value.some((r) => r.stage === s) || f.stage === s))
const statusesThere = computed(() => TAB_STATUSES[tab.value] || [])
const keyOf = (r) => r.key

const columns = computed(() => [
  { id: 'job', header: T('prep.col.job'), min: 160, max: 400, flex: 4 },
  { id: 'stage', header: T('prep.col.stage'), min: 104, max: 200, flex: 1, priority: 2 },
  { id: 'when', header: T('prep.col.when'), min: 120, max: 176, flex: 1 },
  { id: 'status', header: T('prep.col.status'), min: 104, max: 160, flex: 1, priority: 3 },
  { id: 'plan', header: T('prep.hub.col.plan'), min: 92, max: 140, flex: 1, priority: 1 },
  { id: 'next', header: T('prep.col.next'), min: 148, max: 200, flex: 1 },
  { id: 'more', header: '', width: 44, align: 'end' },
])
const linkOf = (r) => (r.session_id ? '/preparation/sessions/' + r.session_id : null)
const roundOf = (r) => [T('prep.stage.' + r.stage), r.round_number ? T('recruitment.number', { n: r.round_number }) : '', r.round_name].filter(Boolean).join(' · ')

// --- what a row does -------------------------------------------------------------------------------------------------------
async function go(r) {
  const a = rowAction(r)
  if (a.key === 'confirm_completion') return router.push('/applications/' + r.application_id + '#pipeline')
  if (a.key === 'start') {
    const s = await run(() => api.post('/preparation/sessions', r.round_id ? { round_id: r.round_id } : { todo_id: r.todo_id }), '', null, { name: 'start-' + r.key })
    if (s && s.id) router.push('/preparation/sessions/' + s.id)
    return
  }
  const base = '/preparation/sessions/' + r.session_id
  if ((a.kind === 'study' || a.kind === 'checklist') && a.artifactId) return router.push(base + '/learn/' + a.artifactId)
  if ((a.kind === 'practice' || a.kind === 'mock') && a.artifactId) {
    const p = await run(() => api.post(`/preparation/sets/${a.artifactId}/practice`, { mode: a.kind === 'mock' ? 'mock' : 'learning', session_id: r.session_id }), '', null)
    if (p && (p.id || (p.practice && p.practice.id))) return router.push(base + '/practice/' + (p.id || p.practice.id))
    return
  }
  router.push(base + (a.tab ? '/' + a.tab : ''))
}
function menuOf(r) {
  if (!r.session_id) return [
    ...(r.application_id ? [{ id: 'application', label: T(r.round_id ? 'recruitment.pipeline' : 'prep.row.openApplication'), icon: 'briefcase' }] : []),
    ...(r.todo_id ? [{ id: 'calendar', label: T('prep.row.openCalendar'), icon: 'calendar' }] : []),
  ]
  return [
    { id: 'open', label: T('prep.act.open'), icon: 'book' },
    ...(r.application_id ? [{ id: 'application', label: T('prep.row.openApplication'), icon: 'briefcase' }] : []),
    r.prep_status === 'archived' ? { id: 'unarchive', label: T('prep.row.unarchive'), icon: 'inbox' } : { id: 'archive', label: T('prep.row.archive'), icon: 'inbox' },
    { divider: true },
    { id: 'delete', label: T('prep.row.delete'), icon: 'trash', danger: true },
  ]
}
async function onMenu(r, id) {
  if (id === 'calendar') return router.push('/calendar')
  if (id === 'open') return router.push('/preparation/sessions/' + r.session_id)
  if (id === 'application') return router.push('/applications/' + r.application_id + (r.round_id ? '#pipeline' : ''))
  if (id === 'archive' || id === 'unarchive') return run(() => api.patch('/preparation/sessions/' + r.session_id, { status: id === 'archive' ? 'archived' : 'active' }), id === 'archive' ? T('prep.archived') : T('prep.unarchived'), load)
  if (id === 'delete') {
    const name = T('prep.roundName', { company: r.company || r.role || '—', stage: T('prep.stage.' + r.stage) })
    if (!(await ask(T('prep.deleteAsk', { name }), { danger: true }))) return
    return run(() => api.del('/preparation/sessions/' + r.session_id), T('prep.deleted'), load)
  }
}
const planOf = (r) => rowPlan(r)

// --- a new one -------------------------------------------------------------------------------------------------------------
const adding = ref(false)
function made(s) { adding.value = false; if (s && s.id) router.push('/preparation/sessions/' + s.id) }
</script>

<template>
  <PageHead :title="$t('prep.title')" :help="$t('prep.help')">
    <button class="primary" aria-haspopup="dialog" @click="adding = true"><Icon name="plus" />{{ $t('prep.newOne') }}</button>
  </PageHead>
  <Tabs class="list-tabs" :model-value="tab" :label="$t('prep.tabsLabel')"
        :items="[
          { id: 'active', label: $t('prep.hub.tab.active'), count: st.at ? counts.active : null },
          { id: 'review', label: $t('prep.hub.tab.review'), count: st.at ? counts.review : null },
          { id: 'archived', label: $t('prep.hub.tab.archived'), count: st.at ? counts.archived : null },
          { id: 'experiences', label: $t('prep.tab.experiences'), count: st.at ? hub.experiences : null },
        ]"
        @update:model-value="pickTab" />

  <template v-if="records">
    <DataState :s="st" :what="$t('prep.what')" @retry="load" />
    <template v-if="st.at">
      <div class="filters" role="group" :aria-label="$t('prep.filters')">
        <input v-model="f.q" class="search" type="search" :placeholder="$t('prep.search')" :aria-label="$t('prep.search')" />
        <AaSelect v-model="f.stage" :aria-label="$t('prep.stageFilter')"><option value="">{{ $t('prep.allStages') }}</option><option v-for="s in stagesThere" :key="s" :value="s">{{ $t('prep.stage.' + s) }}</option></AaSelect>
        <AaSelect v-if="statusesThere.length > 1" v-model="f.status" :aria-label="$t('prep.statusFilter')"><option value="">{{ $t('prep.allStatuses') }}</option><option v-for="s in statusesThere" :key="s" :value="s">{{ $t('prep.status.' + s) }}</option></AaSelect>
        <span class="grow"></span>
        <span class="count">{{ $t('prep.count', { n: shown.length }, shown.length) }}</span>
      </div>
      <DataTable :columns="columns" :rows="shown" :row-key="keyOf" density="comfortable" clickable :label="$t('prep.hub.tab.' + tab)" @row="go">
        <template #cell-job="{ row }"><EntityCell :primary="row.company || row.role || '—'" :secondary="row.company ? row.role : ''" :to="linkOf(row)" /></template>
        <template #cell-stage="{ row }"><Trunc class="tag ev-tag" :class="stageFamily(row.stage)" :text="roundOf(row)" /></template>
        <template #cell-when="{ row }">
          <Status v-if="row.round_availability === 'expired'" tone="warn" :label="$t('recruitment.state.expired')" />
          <Status v-else-if="deadlineStatus(row.deadline)" tone="warn" :label="deadlineStatus(row.deadline)" />
          <DateTimeCell v-else-if="whenOf(row.due_at, row.date_only)" v-bind="whenOf(row.due_at, row.date_only)" />
          <span v-else class="none">—</span>
        </template>
        <template #cell-status="{ row }"><Status :tone="statusTone(row.prep_status)" :label="$t('prep.status.' + row.prep_status)" /></template>
        <template #cell-plan="{ row }">
          <div v-if="planOf(row)" class="dtc">
            <span class="dtc-1 num">{{ $t('prep.hub.planDone', { done: planOf(row).done, total: planOf(row).total }) }}</span>
            <span v-if="planOf(row).minutesLeft" class="dtc-2">{{ $t('prep.hub.minLeft', { n: planOf(row).minutesLeft }, planOf(row).minutesLeft) }}</span>
          </div>
          <span v-else class="none">—</span>
        </template>
        <template #cell-next="{ row }">
          <div class="next-step"><button class="sm ghost" @click.stop="go(row)">{{ $t(rowAction(row).key === 'confirm_completion' ? 'recruitment.action.confirm_completion' : 'prep.hub.act.' + rowAction(row).key) }}</button></div>
        </template>
        <template #cell-more="{ row }"><Menu :label="$t('prep.row.menu')" :items="menuOf(row)" @pick="(id) => onMenu(row, id)" /></template>
        <template #empty>
          <EmptyState v-if="filtered" icon="filter" :title="$t('prep.noMatch')"><button @click="clear">{{ $t('prep.clearFilters') }}</button></EmptyState>
          <EmptyState v-else-if="tab === 'active'" icon="clipboard" :title="$t('prep.emptyTitle')" :text="$t('prep.emptyText')">
            <button class="primary" aria-haspopup="dialog" @click="adding = true"><Icon name="plus" />{{ $t('prep.newOne') }}</button>
          </EmptyState>
          <EmptyState v-else :icon="tab === 'review' ? 'edit' : 'inbox'" :title="$t('prep.hub.empty.' + tab)" />
        </template>
      </DataTable>
    </template>
  </template>

  <ExperiencesPanel v-else />

  <NewPrep v-if="adding" @close="adding = false" @made="made" />
</template>
