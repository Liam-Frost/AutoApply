<script setup>
import { t as T } from '../i18n/catalog'
// Preparation: the hiring rounds the applicant prepares for - every session, and every interview or assessment on the
// calendar that has none yet - with one thing to press per row; and, on the second tab, the debriefs they confirmed
// ("My experiences"). The tab is in the path (/preparation, /preparation/experiences), the filters in the query.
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
import { actionTab, filterRows, nextAction, PREP_STATUSES, stageFamily, STAGES, statusTone, whenOf } from '../prep'
import { fromQuery, sameQuery, toQuery } from '../urlstate'
import { ask, run } from '../ui'

const route = useRoute()
const router = useRouter()
const tab = computed(() => (route.params.tab === 'experiences' ? 'experiences' : 'records'))
const pickTab = (k) => router.push({ path: k === 'experiences' ? '/preparation/experiences' : '/preparation' })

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
watch(() => ({ ...f }), (now) => { if (tab.value !== 'records') return; const q = toQuery(now, LIST0); if (!sameQuery(q, route.query)) router.replace({ query: q }) }, { deep: true })
watch(() => route.query, (q) => { if (tab.value === 'records' && !sameQuery(q, toQuery({ ...f }, LIST0))) readAddress() })
const filtered = computed(() => !!(f.q || f.stage || f.status))
const clear = () => Object.assign(f, LIST0)

// (sorted as the server sends them: what is still to come first, soonest first)
const shown = computed(() => filterRows(hub.value.rows || [], f))
const stagesThere = computed(() => STAGES.filter((s) => (hub.value.rows || []).some((r) => r.stage === s) || f.stage === s))
const keyOf = (r) => r.key

const columns = computed(() => [
  { id: 'job', header: T('prep.col.job'), min: 160, max: 380, flex: 4 },
  { id: 'stage', header: T('prep.col.stage'), min: 104, max: 200, flex: 1 },
  { id: 'when', header: T('prep.col.when'), min: 112, max: 168, flex: 1 },
  { id: 'status', header: T('prep.col.status'), min: 140, max: 220, flex: 1, priority: 1 },
  { id: 'next', header: T('prep.col.next'), min: 136, max: 184, flex: 1 },
  { id: 'more', header: '', width: 44, align: 'end' },
])
const linkOf = (r) => (r.session_id ? '/preparation/sessions/' + r.session_id : null)
const statusLabel = (r) => (r.progress && r.progress.total && !['done', 'archived'].includes(r.prep_status)
  ? T('prep.statusWithProgress', { status: T('prep.status.' + r.prep_status), done: r.progress.done, total: r.progress.total })
  : T('prep.status.' + r.prep_status))

// --- what a row does -------------------------------------------------------------------------------------------------------
async function go(r) {
  const a = nextAction(r)
  if (a === 'start') {
    const s = await run(() => api.post('/preparation/sessions', { todo_id: r.todo_id }), '', null, { name: 'start-' + r.key })
    if (s && s.id) router.push('/preparation/sessions/' + s.id)
    return
  }
  const sub = actionTab(a)
  router.push('/preparation/sessions/' + r.session_id + (sub ? '/' + sub : ''))
}
function menuOf(r) {
  if (!r.session_id) return [{ id: 'calendar', label: T('prep.row.openCalendar'), icon: 'calendar' }]
  return [
    ...(r.application_id ? [{ id: 'application', label: T('prep.row.openApplication'), icon: 'briefcase' }] : []),
    r.prep_status === 'archived' ? { id: 'unarchive', label: T('prep.row.unarchive'), icon: 'inbox' } : { id: 'archive', label: T('prep.row.archive'), icon: 'inbox' },
    { divider: true },
    { id: 'delete', label: T('prep.row.delete'), icon: 'trash', danger: true },
  ]
}
async function onMenu(r, id) {
  if (id === 'calendar') return router.push('/calendar')
  if (id === 'application') return router.push('/applications/' + r.application_id)
  if (id === 'archive' || id === 'unarchive') return run(() => api.patch('/preparation/sessions/' + r.session_id, { status: id === 'archive' ? 'archived' : 'active' }), id === 'archive' ? T('prep.archived') : T('prep.unarchived'), load)
  if (id === 'delete') {
    const name = T('prep.roundName', { company: r.company || r.role || '—', stage: T('prep.stage.' + r.stage) })
    if (!(await ask(T('prep.deleteAsk', { name }), { danger: true }))) return
    return run(() => api.del('/preparation/sessions/' + r.session_id), T('prep.deleted'), load)
  }
}
const ACTION_LABEL = { start: 'prep.act.start', research: 'prep.act.research', continue: 'prep.act.continue', debrief: 'prep.act.debrief', open: 'prep.act.open' }

// --- a new one -------------------------------------------------------------------------------------------------------------
const adding = ref(false)
function made(s) { adding.value = false; if (s && s.id) router.push('/preparation/sessions/' + s.id) }
</script>

<template>
  <PageHead :title="$t('prep.title')" :help="$t('prep.help')">
    <button class="primary" aria-haspopup="dialog" @click="adding = true"><Icon name="plus" />{{ $t('prep.newOne') }}</button>
  </PageHead>
  <Tabs class="list-tabs" :model-value="tab" :label="$t('prep.tabsLabel')"
        :items="[{ id: 'records', label: $t('prep.tab.records'), count: st.at ? (hub.rows || []).length : null }, { id: 'experiences', label: $t('prep.tab.experiences'), count: st.at ? hub.experiences : null }]"
        @update:model-value="pickTab" />

  <template v-if="tab === 'records'">
    <DataState :s="st" :what="$t('prep.what')" @retry="load" />
    <template v-if="st.at">
      <div class="filters" role="group" :aria-label="$t('prep.filters')">
        <input v-model="f.q" class="search" type="search" :placeholder="$t('prep.search')" :aria-label="$t('prep.search')" />
        <AaSelect v-model="f.stage" :aria-label="$t('prep.stageFilter')"><option value="">{{ $t('prep.allStages') }}</option><option v-for="s in stagesThere" :key="s" :value="s">{{ $t('prep.stage.' + s) }}</option></AaSelect>
        <AaSelect v-model="f.status" :aria-label="$t('prep.statusFilter')"><option value="">{{ $t('prep.allStatuses') }}</option><option v-for="s in PREP_STATUSES" :key="s" :value="s">{{ $t('prep.status.' + s) }}</option></AaSelect>
        <span class="grow"></span>
        <span class="count">{{ $t('prep.count', { n: shown.length }, shown.length) }}</span>
      </div>
      <DataTable :columns="columns" :rows="shown" :row-key="keyOf" density="comfortable" clickable :label="$t('prep.tab.records')" @row="go">
        <template #cell-job="{ row }"><EntityCell :primary="row.company || row.role || '—'" :secondary="row.company ? row.role : ''" :to="linkOf(row)" /></template>
        <template #cell-stage="{ row }"><Trunc class="tag ev-tag" :class="stageFamily(row.stage)" :text="$t('prep.stage.' + row.stage)" /></template>
        <template #cell-when="{ row }">
          <DateTimeCell v-if="whenOf(row.due_at, row.date_only)" v-bind="whenOf(row.due_at, row.date_only)" />
          <span v-else class="none">—</span>
        </template>
        <template #cell-status="{ row }"><Status :tone="statusTone(row.prep_status)" :label="statusLabel(row)" /></template>
        <template #cell-next="{ row }">
          <button class="sm ghost" @click.stop="go(row)">{{ $t(ACTION_LABEL[nextAction(row)]) }}</button>
        </template>
        <template #cell-more="{ row }"><Menu :label="$t('prep.row.menu')" :items="menuOf(row)" @pick="(id) => onMenu(row, id)" /></template>
        <template #empty>
          <EmptyState v-if="!filtered" icon="clipboard" :title="$t('prep.emptyTitle')" :text="$t('prep.emptyText')">
            <button class="primary" aria-haspopup="dialog" @click="adding = true"><Icon name="plus" />{{ $t('prep.newOne') }}</button>
          </EmptyState>
          <EmptyState v-else icon="filter" :title="$t('prep.noMatch')"><button @click="clear">{{ $t('prep.clearFilters') }}</button></EmptyState>
        </template>
      </DataTable>
    </template>
  </template>

  <ExperiencesPanel v-else />

  <NewPrep v-if="adding" @close="adding = false" @made="made" />
</template>
