<script setup>
import { ref, watch } from 'vue'
import { api } from '../api'
import { asDate, dateTimeOf } from '../i18n/format'
import { run } from '../ui'

const props = defineProps({ employer: { type: Object, required: true } })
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
const change = (site, op) => run(() => api.patch(base() + '/sites/' + site.id,
  { revision: props.employer.revision, ...op }), '', refresh)
const requests = new Map()
function start(action, siteId) {
  const key = props.employer.revision + action + (siteId || '')
  if (!requests.has(key)) requests.set(key, Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'))
  return run(async () => {
    const result = await api.post(base() + '/' + action, { revision: props.employer.revision,
      request_id: requests.get(key), ...(siteId ? { site_id: siteId } : {}) })
    requests.delete(key)
    return result
  }, '', refresh, { name: key })
}
</script>

<template>
  <section class="card">
    <h3>{{ employer.name }}</h3>
    <div class="chips">
      <button class="sm" :disabled="!employer.enabled || !employer.sites[0]?.enabled" @click="start('rediscover')">{{ $t('careers.check') }}</button>
      <span v-if="employer.rediscover" class="t-meta">{{ $t('careers.' + employer.rediscover.status) }}</span>
      <button class="sm" :disabled="!employer.sites.some(s => s.active)" @click="start('previews')">{{ $t('careers.preview') }}</button>
    </div>
    <div v-for="site in employer.sites" :key="site.id" class="careers-site">
      <div>{{ site.target }}</div>
      <span class="t-meta">{{ $t('careers.' + (site.reason === 'confirm' ? 'waiting' : site.reason)) }}</span>
      <template v-if="site.reason === 'confirm'">
        <button class="sm" @click="change(site, { decision: 'confirm' })">{{ $t('careers.confirm') }}</button>
        <button class="sm ghost" @click="change(site, { decision: 'reject' })">{{ $t('careers.reject') }}</button>
      </template>
      <label v-else-if="site.reason !== 'rejected'" class="atomic">
        <input type="checkbox" :checked="site.enabled" @change="change(site, { enabled: !site.enabled })" />
        {{ $t('careers.enabled') }}
      </label>
      <button v-if="site.active && employer.sites.length > 1" class="sm ghost" @click="start('previews', site.id)">{{ $t('careers.previewSite') }}</button>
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
      <summary>#{{ item.batch_id }} · {{ dateTimeOf(asDate(item.created_at)) }} · {{ $t('careers.' + item.status) }}</summary>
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
.careers-scope { max-width: 100%; }
</style>
