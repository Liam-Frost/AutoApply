<script setup>
import { t as T } from '../i18n/catalog'
// The employers to watch: the user's own list. Paste a careers-page address; the program works out how to read it.
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import CareersSites from './CareersSites.vue'
import { api } from '../api'
import { listed } from '../i18n/format'
import { ask, run, toast } from '../ui'
import CardHead from './CardHead.vue'
import DataTable from './DataTable.vue'
import Icon from './Icon.vue'
import IconButton from './IconButton.vue'
import InfoTip from './InfoTip.vue'
import Menu from './Menu.vue'
import ToggleSwitch from './ToggleSwitch.vue'
import Trunc from './Trunc.vue'
import EntityCell from './cells/EntityCell.vue'

const rows = ref([])
const form = ref({ name: '', url: '', priority: true })
const hint = ref(null)
const cat = ref({ field: '', employers: [] })
const catalogLabel = e => listed((e.matched_fields || []).map(f => cat.value.names?.[f] || f))
const moreCat = ref(false)
const shownCat = computed(() => (moreCat.value ? cat.value.employers : cat.value.employers.filter((e) => e.match || !cat.value.field).slice(0, 14)))
let t

const COLS = [
  { id: 'star', header: T('settings.employers.priority'), width: 64, align: 'center' },
  { id: 'name', header: T('settings.employers.company'), flex: 2, min: 200 },
  { id: 'kind', header: T('settings.employers.howToReadIt'), flex: 1, min: 140, max: 260, priority: 1 },
  { id: 'open', header: T('settings.employers.openJobs'), width: 112, align: 'end', priority: 2 },
  { id: 'on', header: T('settings.employers.enable'), width: 72, align: 'center' },
  { id: 'act', header: '', width: 48, align: 'end' },
]
const sorted = computed(() => [...rows.value].sort((a, b) => Number(b.priority) - Number(a.priority) || a.name.localeCompare(b.name)))
const selected = ref(null)
const current = computed(() => rows.value.find(e => e.id === selected.value))
// The list is read again while a site check or a preview is queued or running: every 2.5 s, every 15 s while the
// queue is paused (nothing starts until it is resumed), not at all when nothing is under way.
const POLL = 2500, POLL_PAUSED = 15000
const paused = ref(false)
const inProgress = (list) => list.some(e => [e.preview, e.rediscover].some(b => ['queued', 'running'].includes(b?.status)))
async function queuePaused() {
  try { const ov = await api.get('/overview'); return !!(ov.paused || ov.draining) } catch { return false }
}
let timer, generation = 0
async function load() {
  clearTimeout(timer)
  const seq = ++generation
  const data = await api.get('/employers')
  if (seq !== generation) return
  rows.value = data.employers
  if (!inProgress(rows.value)) { paused.value = false; return }
  const stopped = await queuePaused()
  if (seq !== generation) return
  paused.value = stopped
  timer = setTimeout(() => run(load, '', null, { el: null }), stopped ? POLL_PAUSED : POLL)
}
// the employers that can be added in one press: read when the panel opens and after one is added or removed
async function loadCatalog() { cat.value = await api.get('/employers/catalog') }
const reread = () => Promise.all([load(), loadCatalog()])
onUnmounted(() => { generation++; clearTimeout(timer); clearTimeout(t) })
// One action on an employer at a time: each changes its revision, and a second one sent with the old revision would
// be refused. Its controls are held until the list is read again (also after a refusal, which shows what is true now).
const busy = ref(new Set())
async function lock(e, fn, opts = {}) {
  if (busy.value.has(e.id)) return false
  busy.value = new Set(busy.value).add(e.id)
  try { return await run(fn, opts.ok ?? '', load, opts) } finally { const s = new Set(busy.value); s.delete(e.id); busy.value = s }
}
// a switch shows what was asked while it is sent, and what the server keeps after (a refused one goes back)
const want = ref({})
const shownOn = (e) => (e.id in want.value ? want.value[e.id] : !!e.enabled)
// "Manage sites" opens the panel under the table: it is brought into view and takes the focus
const sitesPanel = ref(null)
watch(selected, (id) => {
  if (!id) return
  nextTick(() => {
    const h = sitesPanel.value?.heading
    if (h && typeof h.scrollIntoView === 'function') { h.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); h.focus({ preventScroll: true }) }
  })
})
const added = (row) => {
  selected.value = row.id
  return T('careers.added', { name: row.name })
}
const quick = (e) => run(() => api.post('/employers', { name: e.name, url: e.url, priority: false }), added, reread)
watch(() => form.value.url, (u) => {
  clearTimeout(t); hint.value = null
  if (u.trim().length > 8) t = setTimeout(async () => {
    try {
      const result = await api.post('/employers/detect', { url: u })
      if (form.value.url === u) hint.value = result
    } catch { /* optional hint */ }
  }, 350)
})
const add = () => run(async () => { const r = await api.post('/employers', form.value); form.value = { name: '', url: '', priority: true }; hint.value = null; return r }, added, reread)
async function patch(e, body) {
  if ('enabled' in body) want.value = { ...want.value, [e.id]: body.enabled }
  try { return await lock(e, () => api.patch('/employers/' + e.id, { ...body, revision: e.revision })) } finally {
    const w = { ...want.value }; delete w[e.id]; want.value = w
  }
}
const remove = async (e) => (await ask(T('careers.remove', { name: e.name }), { ok: T('settings.employers.remove'), danger: true }))
  && lock(e, () => api.del('/employers/' + e.id + (e.revision ? '?revision=' + e.revision : '')).then(() => loadCatalog().catch(() => {})), { ok: T('settings.employers.removed', { p0: e.name }) })
onMounted(() => { run(loadCatalog, '', null, { el: null }); return load() })
</script>

<template>
  <div class="card">
    <CardHead :title="$t('settings.employers.employersYouFollow')" :note="rows.length || ''">
      <template #help>
        <p>{{ $t('settings.employers.companiesYouWantTo') }}</p>
        <p>{{ $t('settings.employers.addingRemovingAndThe') }}<router-link to="/settings/automation/prepare">{{ $t('settings.employers.settingsPrepareDraftsAutomatically') }}</router-link>{{ $t('settings.employers.whatIsSearchedFor') }}<router-link to="/settings/goals/search">{{ $t('settings.employers.settingsWhatToSearch') }}</router-link>{{ $t('settings.page.text') }}</p>
      </template>
    </CardHead>

    <div class="emp-add">
      <input v-model="form.url" class="grow" :placeholder="$t('settings.employers.careersPageUrlE')" @keyup.enter="form.url && add()" />
      <input v-model="form.name" class="w-short" :placeholder="$t('settings.employers.companyNameOptional')" @keyup.enter="form.url && add()" />
      <span class="set-check"><label class="atomic"><input v-model="form.priority" type="checkbox" /> {{ $t('settings.employers.priority') }}</label><InfoTip :text="$t('settings.employers.postingsFromPriorityEmployers')" /></span>
      <button class="primary" :disabled="!form.url.trim()" @click="add"><Icon name="plus" />{{ $t('settings.employers.add') }}</button>
    </div>
    <p v-if="hint" class="set-note">{{ $t('settings.employers.detectedAs') }} <span class="t-primary">{{ hint.kind_label }}</span> {{ $t('careers.pending') }}</p>

    <div v-if="cat.employers.length" class="emp-cat">
      <div class="t-meta">{{ $t('settings.employers.readyToAddAddress', { p0: cat.field ? $t('settings.employers.showingOnesRelatedTo') : '' }) }}</div>
      <div class="chips">
        <button v-for="e in shownCat" :key="e.url" v-tip="[e.kind_label, catalogLabel(e), e.url].filter(Boolean).join(' · ')" class="sm chip" @click="quick(e)"><Icon name="plus" />{{ e.name }}</button>
        <button v-if="cat.employers.length > shownCat.length || moreCat" class="sm ghost" @click="moreCat = !moreCat">{{ moreCat ? $t('settings.employers.collapse') : $t('settings.employers.all', { p0: cat.employers.length }) }}</button>
      </div>
    </div>

    <DataTable v-if="rows.length" class="bare emp-table" :columns="COLS" :rows="sorted" row-key="id" density="standard" :row-class="(e) => (e.enabled ? '' : 'emp-off')" :label="$t('settings.employers.employersYouFollow')">
      <template #cell-star="{ row }"><IconButton icon="star" :pressed="!!row.priority" :disabled="busy.has(row.id)" :label="row.priority ? $t('settings.employers.removePriority') : $t('settings.employers.markAsPriority')" @click="patch(row, { priority: !row.priority })" /></template>
      <template #cell-name="{ row }">
        <EntityCell :primary="row.name" :secondary="(row.url || '').replace(/^https?:\/\//, '')">
          <template #after>
            <a v-if="row.url" v-tip="$t('settings.employers.openPage')" class="icon-btn sm" :href="row.url" target="_blank" rel="noopener noreferrer" :aria-label="$t('settings.employers.openPage')"><Icon name="external" /></a>
            <IconButton v-if="row.revision && row.sites" icon="settings" :pressed="selected === row.id"
              :label="selected === row.id ? $t('careers.close') : $t('careers.manage')" @click="selected = selected === row.id ? null : row.id" />
          </template>
        </EntityCell>
      </template>
      <template #cell-kind="{ row }">
        <Trunc class="meta" :text="row.kind_label" />
      </template>
      <template #cell-open="{ row }"><span v-if="row.open_jobs" class="num">{{ row.open_jobs }}</span><span v-else class="none">—</span></template>
      <template #cell-on="{ row }"><ToggleSwitch :model-value="shownOn(row)" :disabled="busy.has(row.id)" :aria-label="$t('settings.employers.enableName', { name: row.name })" @update:model-value="(on) => patch(row, { enabled: on })" /></template>
      <template #cell-act="{ row }"><Menu :label="$t('common.more')" :items="[{ id: 'remove', label: $t('settings.employers.remove'), icon: 'trash', danger: true }]" @pick="remove(row)" /></template>
    </DataTable>
    <p v-else class="set-note">{{ $t('settings.employers.noEmployersAddedYet') }}</p>
    <CareersSites v-if="current?.revision && current.sites" ref="sitesPanel" :key="current.id" :employer="current" :paused="paused"
      :busy="busy.has(current.id)" :act="(fn, opts) => lock(current, fn, opts)" @refresh="load" />
  </div>
</template>
