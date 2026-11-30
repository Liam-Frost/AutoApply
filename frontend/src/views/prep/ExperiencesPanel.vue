<script setup>
import { t as T } from '../../i18n/catalog'
// "My experiences": the debriefs the applicant confirmed - what happened at a round, how it felt, what the employer
// said, advice for next time - and whether each is given to later rounds. Filters (company, kind of round, words) and
// the one opened (?open=) are in the address.
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api'
import DataState from '../../components/DataState.vue'
import DataTable from '../../components/DataTable.vue'
import EmptyState from '../../components/EmptyState.vue'
import EntityCell from '../../components/cells/EntityCell.vue'
import Status from '../../components/Status.vue'
import Trunc from '../../components/Trunc.vue'
import ExperienceDrawer from './ExperienceDrawer.vue'
import { dataState } from '../../data'
import { listed, stampDay } from '../../i18n/format'
import { STAGES } from '../../prep'
import { fromQuery, sameQuery, toQuery } from '../../urlstate'

const route = useRoute()
const router = useRouter()
const all = ref([])
async function read() { all.value = ((await api.get('/preparation/experiences')).experiences || []).filter((x) => x.confirmed) }
const { st, load } = dataState(read)
onMounted(load)

const F0 = { q: '', company: '', stage: '', open: '' }
const f = reactive({ ...F0 })
Object.assign(f, fromQuery(route.query, F0))
watch(() => ({ ...f }), (now) => { const q = toQuery(now, F0); if (!sameQuery(q, route.query)) router.replace({ query: q }) }, { deep: true })
watch(() => route.query, (q) => { if (!sameQuery(q, toQuery({ ...f }, F0))) Object.assign(f, fromQuery(q, F0)) })

const companies = computed(() => [...new Set(all.value.map((x) => x.company).filter(Boolean))].sort((a, b) => a.localeCompare(b)))
const stages = computed(() => STAGES.filter((s) => all.value.some((x) => x.stage === s)))
const shown = computed(() => {
  const needle = f.q.trim().toLowerCase()
  return all.value.filter((x) => (!f.company || x.company === f.company) && (!f.stage || x.stage === f.stage)
    && (!needle || [x.company, x.facts, x.feelings, x.employer_said, x.advice, ...(x.topics || [])].join(' ').toLowerCase().includes(needle)))
})
const filtered = computed(() => !!(f.q || f.company || f.stage))
const opened = computed(() => all.value.find((x) => String(x.id) === String(f.open)) || null)

const columns = computed(() => [
  { id: 'round', header: T('prep.exp.col.round'), min: 180, max: 480, flex: 3 },
  { id: 'topics', header: T('prep.exp.col.topics'), min: 160, max: 520, flex: 3, priority: 2 },
  { id: 'reuse', header: T('prep.exp.col.reuse'), min: 132, max: 240, flex: 1 },
  { id: 'on', header: T('prep.exp.col.confirmed'), min: 104, max: 144, flex: 1, priority: 1 },
])
const roundOf = (x) => [T('prep.stage.' + (x.stage || 'other')), x.role_family ? T('prep.family.' + x.role_family) : ''].filter(Boolean).join(' · ')
function changed(x) { const i = all.value.findIndex((y) => y.id === x.id); if (i >= 0) all.value[i] = x }
function gone(id) { all.value = all.value.filter((x) => x.id !== id); f.open = '' }
</script>

<template>
  <DataState :s="st" :what="$t('prep.exp.what')" @retry="load" />
  <template v-if="st.at">
    <div class="filters" role="group" :aria-label="$t('prep.filters')">
      <input v-model="f.q" class="search" type="search" :placeholder="$t('prep.exp.search')" :aria-label="$t('prep.exp.search')" />
      <AaSelect v-if="companies.length > 1 || f.company" v-model="f.company" :aria-label="$t('prep.exp.companyFilter')"><option value="">{{ $t('prep.exp.allCompanies') }}</option><option v-for="c in companies" :key="c" :value="c">{{ c }}</option></AaSelect>
      <AaSelect v-if="stages.length > 1 || f.stage" v-model="f.stage" :aria-label="$t('prep.stageFilter')"><option value="">{{ $t('prep.allStages') }}</option><option v-for="s in stages" :key="s" :value="s">{{ $t('prep.stage.' + s) }}</option></AaSelect>
      <span class="grow"></span>
      <span class="count">{{ $t('prep.exp.count', { n: shown.length }, shown.length) }}</span>
    </div>
    <DataTable :columns="columns" :rows="shown" row-key="id" density="comfortable" clickable :label="$t('prep.tab.experiences')" @row="(x) => (f.open = String(x.id))">
      <template #cell-round="{ row }">
        <EntityCell :primary="row.company || '—'" :secondary="roundOf(row)" :to="{ query: { ...route.query, open: String(row.id) } }" />
      </template>
      <template #cell-topics="{ row }"><Trunc v-if="(row.topics || []).length" class="t-secondary" :text="listed(row.topics)" /><span v-else class="none">—</span></template>
      <template #cell-reuse="{ row }"><Status :tone="row.reusable ? 'info' : ''" :label="row.reusable ? $t('prep.exp.reused') : $t('prep.exp.notReused')" /></template>
      <template #cell-on="{ row }"><span class="t-secondary num atomic">{{ row.confirmed_at ? stampDay(row.confirmed_at) : '—' }}</span></template>
      <template #empty>
        <EmptyState v-if="!filtered" icon="clipboard" :title="$t('prep.exp.emptyTitle')" :text="$t('prep.exp.emptyText')" />
        <EmptyState v-else icon="filter" :title="$t('prep.exp.noMatch')"><button @click="Object.assign(f, { q: '', company: '', stage: '' })">{{ $t('prep.clearFilters') }}</button></EmptyState>
      </template>
    </DataTable>
  </template>
  <ExperienceDrawer v-if="opened" :key="opened.id" :exp="opened" @close="f.open = ''" @changed="changed" @deleted="gone" />
</template>
