<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { asDate, dateTimeOf } from '../i18n/format'
import { run } from '../ui'
import ToggleSwitch from './ToggleSwitch.vue'

// `act`: the employers panel's own way of running an action on this employer - one at a time, the list read again
// after it (EmployersPanel.lock); `busy`: one of them is under way. Without them this panel keeps the same rule itself.
// `paused`: the queue does not start anything now, so what is queued waits.
const props = defineProps({
  employer: { type: Object, required: true },
  act: { type: Function, default: null },
  busy: Boolean,
  paused: Boolean,
})
const emit = defineEmits(['refresh'])
const items = ref([])
const cursor = ref(null)
const scope = ref('')
const provider = { ashby: 'Ashby', greenhouse: 'Greenhouse', lever: 'Lever', workday: 'Workday',
  smartrecruiters: 'SmartRecruiters', eightfold: 'Eightfold', oracle: 'Oracle Cloud HCM' }
const base = () => '/employers/' + props.employer.id
let version = 0
async function history(next = false) {
  const seq = ++version
  const params = new URLSearchParams()
  if (scope.value) params.set('site_id', scope.value)
  if (next) params.set('cursor', cursor.value)
  const data = await api.get(base() + '/previews' + (params.size ? '?' + params : ''))
  if (seq !== version) return
  items.value = next ? items.value.concat(data.items) : data.items
  cursor.value = data.next_cursor
}
watch(() => [props.employer.id, scope.value, props.employer.preview?.batch_id, props.employer.preview?.status].join('/'),
  () => run(() => history(), '', null, { el: null }), { immediate: true })
const refresh = () => emit('refresh')

// Every change gives the employer a new revision: a second action sent before the list is read again would carry the
// old one and be refused. So one action at a time, the controls held until the list is read again.
const own = ref(false)
const locked = computed(() => props.busy || own.value)
async function exec(fn, opts = {}) {
  if (props.act) return props.act(fn, opts)
  if (own.value) return false
  own.value = true
  try { return await run(fn, '', refresh, opts) } finally { own.value = false }
}
// a switch shows what was asked while it is sent; what the server keeps is shown after (a refused one goes back)
const want = reactive({})
const shown = (site) => (site.id in want ? want[site.id] : site.enabled)
async function change(site, op) {
  if ('enabled' in op) want[site.id] = op.enabled
  try {
    return await exec(() => api.patch(base() + '/sites/' + site.id, { revision: props.employer.revision, ...op }))
  } finally { delete want[site.id] }
}
const requests = new Map()
function start(action, siteId) {
  const key = props.employer.revision + action + (siteId || '')
  if (!requests.has(key)) requests.set(key, Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'))
  return exec(async () => {
    const result = await api.post(base() + '/' + action, { revision: props.employer.revision,
      request_id: requests.get(key), ...(siteId ? { site_id: siteId } : {}) })
    requests.delete(key)
    return result
  }, { name: key })
}
// what a batch is doing; a queued one says that the queue is paused when it is
const stateOf = (b) => (b.status === 'queued' && props.paused ? 'careers.queuePaused' : 'careers.' + b.status)
// (a site the program waits on - rate limited, read again by itself - is not switched by hand)
const switchable = (site) => !['confirm', 'rejected', 'deferred'].includes(site.reason)
const siteState = (site) => 'careers.' + (site.reason === 'confirm' ? 'waiting' : site.reason)
const named = (action, site) => ({ 'aria-label': `${action} · ${site.target}` })
const heading = ref(null)
defineExpose({ heading })
</script>

<template>
  <section class="card careers-panel" :aria-busy="locked ? 'true' : 'false'">
    <h3 ref="heading" tabindex="-1">{{ employer.name }}</h3>
    <div class="chips">
      <button class="sm" :disabled="locked || !employer.enabled || !employer.sites[0]?.enabled" @click="start('rediscover')">{{ $t('careers.check') }}</button>
      <span v-if="employer.rediscover" class="t-meta">{{ $t(stateOf(employer.rediscover)) }}</span>
      <button class="sm" :disabled="locked || !employer.sites.some(s => s.active)" @click="start('previews')">{{ $t('careers.preview') }}</button>
      <span v-if="employer.preview && ['queued', 'running'].includes(employer.preview.status)" class="t-meta">{{ $t(stateOf(employer.preview)) }}</span>
    </div>
    <div v-for="(site, index) in employer.sites" :key="site.id" class="careers-site">
      <div :id="'site-' + site.id">{{ site.target }}</div>
      <span class="t-meta">{{ $t(siteState(site)) }}</span>
      <template v-if="site.reason === 'confirm'">
        <button class="sm" :disabled="locked" v-bind="named($t('careers.confirm'), site)" @click="change(site, { decision: 'confirm' })">{{ $t('careers.confirm') }}</button>
        <button class="sm ghost" :disabled="locked" v-bind="named($t('careers.reject'), site)" @click="change(site, { decision: 'reject' })">{{ $t('careers.reject') }}</button>
      </template>
      <template v-else-if="switchable(site)">
        <ToggleSwitch :model-value="shown(site)" :disabled="locked" :label="$t('careers.enabled')" v-bind="named($t('careers.enabled'), site)"
          :aria-describedby="index === 0 ? 'site-gates-' + site.id : null" @update:model-value="(on) => change(site, { enabled: on })" />
        <!-- the first site is the address the employer was added with: "Identify sites again" starts from it -->
        <span v-if="index === 0" :id="'site-gates-' + site.id" class="t-meta">{{ $t('careers.configuredGates') }}</span>
      </template>
      <button v-if="site.active && employer.sites.length > 1" class="sm ghost" :disabled="locked" v-bind="named($t('careers.previewSite'), site)" @click="start('previews', site.id)">{{ $t('careers.previewSite') }}</button>
      <template v-if="site.preview">
        <span>{{ $t('careers.' + site.preview.outcome) }}</span>
        <span v-if="site.preview.count != null">{{ $t('careers.counts', { n: site.preview.count, m: site.preview.matched }) }}</span>
        <span v-if="site.preview.decline" class="tag">{{ $t('careers.decline') }}</span>
        <span v-if="site.preview.method" class="t-meta">{{ $t('careers.method', { method: provider[site.preview.method] || $t('careers.' + site.preview.method) }) }}</span>
        <span v-if="site.preview.last_success" class="t-meta">{{ $t('careers.lastSuccess', { when: dateTimeOf(asDate(site.preview.last_success)) }) }}</span>
      </template>
    </div>
    <h4>{{ $t('careers.history') }}</h4>
    <AaSelect v-if="employer.sites.length > 1" v-model="scope" :aria-label="$t('careers.history')" class="careers-scope">
      <option value="">{{ $t('careers.allSites') }}</option>
      <option v-for="site in employer.sites" :key="site.id" :value="site.id">{{ site.target }}</option>
    </AaSelect>
    <details v-for="item in items" :key="item.batch_id">
      <summary>#{{ item.batch_id }} · {{ dateTimeOf(asDate(item.created_at)) }} · {{ $t(stateOf(item)) }}</summary>
      <div v-for="r in item.results" :key="r.site_id" class="careers-site">
        <span>{{ employer.sites.find(s => s.id === r.site_id)?.target }}</span>
        <span>{{ $t('careers.' + r.outcome) }}</span>
        <span v-if="r.count != null">{{ $t('careers.counts', { n: r.count, m: r.matched }) }}</span>
        <span v-if="r.samples?.length">{{ $t('careers.samples', { n: r.samples.length }) }}</span>
        <ul v-if="r.samples?.length">
          <li v-for="(sample, index) in r.samples" :key="index">
            <a v-if="sample.url" :href="sample.url" target="_blank" rel="noopener noreferrer">{{ sample.title }}</a>
            <span v-else>{{ sample.title }}</span> {{ sample.location }}
            <span v-if="sample.number" class="t-meta"> · {{ sample.number }}</span>
          </li>
        </ul>
      </div>
    </details>
    <button v-if="cursor" class="sm" @click="run(() => history(true))">{{ $t('careers.more') }}</button>
  </section>
</template>

<style scoped>
.careers-site { display: flex; flex-wrap: wrap; align-items: center; gap: 0.6rem; overflow-wrap: anywhere; margin-block: 0.8rem; }
.careers-site ul { flex-basis: 100%; }
.careers-scope { max-width: 100%; }</style>
