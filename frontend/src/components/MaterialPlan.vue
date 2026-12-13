<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { channels, methods, planBody, versioned } from '../materialForms'
import { t } from '../i18n/catalog'
import { listed } from '../i18n/format'
import MaterialFacts from './MaterialFacts.vue'
import { visibleKind, visibleChannel } from '../ui'

const props = defineProps({ job: Object, applicationId: Number })
const emit = defineEmits(['selected'])
const documents = ref([])
const facts = ref(null)
const plan = ref(null)
const busy = ref(false)
const loading = ref(false)
const error = ref('')
const task = ref(null)
const details = ref(null)
const current = ref({})
let generation = 0
let readId = 0
const blank = () => ({ method: 'direct', version: '', pages: 1, capacity: 3, choices: {}, instructions: '', language: '', completeHistory: false, channel: '' })
const form = reactive({ ...blank(), entry: '' })
// An application summary can omit the channel. Only an explicit choice overrides the loaded posting.
const channel = computed({
  get() {
    const job = current.value.id ? current.value : props.job
    return form.channel || (job?.channel === 'email' ? 'mail' : job?.channel === 'PD Portal' || job?.ats === 'pdportal' ? 'portal' : 'web')
  },
  set(value) { form.channel = value },
})
const file = computed(() => eligible.value.find(d => String(d.version_id) === String(form.version)))
watch(() => form.version, () => { form.entry = file.value?.entry || '' })
function invalidate() {
  generation++
  busy.value = false
  error.value = ''
  task.value = null
  plan.value = null
  emit('selected', null)
}
watch(form, invalidate, { deep: true, flush: 'sync' })
watch(() => form.method, () => { form.version = '' })
watch(() => [props.job?.id, props.job?.material_revision, props.applicationId], ([id, rev, application], [prevId, prevRev, previous]) => {
  if (id === prevId && rev === prevRev && application === previous) return
  invalidate()
  readId++
  current.value = {}
  facts.value = null
  documents.value = []
  if (id !== prevId) Object.assign(form, blank())
  if (details.value?.open) load()
})
const eligible = computed(() => documents.value.filter(d => {
  if (!d.active || d.job_id || !d.version_id || d.missing || (!visibleKind(d.kind) && channel.value !== 'portal')) return false
  const resume = ['resume_docx', 'resume_site', 'resume_portal'].includes(d.kind)
  if (form.method === 'direct') return resume && (d.capabilities?.can_send || (d.role === 'reviewed' && d.reviewed && d.capabilities?.reasons?.includes('image_only')))
  if (form.method === 'adjust') return resume && d.ext === 'docx' && d.capabilities?.can_read && d.role !== 'template'
  return (resume || d.kind === 'source') && d.capabilities?.can_edit
}))
// Everything the applicant saved and did not exclude can be picked; nothing needs a grant first.
const projects = computed(() => (facts.value?.items || []).filter(p => !p.excluded && p.scope !== 'exclude' && !p.missing))
async function load() {
  if (!details.value?.open || !props.job?.id) return
  const id = ++readId
  loading.value = true
  error.value = ''
  try {
    const [job, files, profile] = await Promise.all([api.get('/jobs/' + props.job.id), api.get('/documents'), api.get('/profile')])
    if (id !== readId) return
    if (plan.value && (current.value.material_revision !== job.material_revision ||
      current.value.directions?.selected_id !== job.directions?.selected_id)) invalidate()
    current.value = job
    documents.value = files
    facts.value = profile.facts
  } catch (e) { if (id === readId) { invalidate(); current.value = {}; error.value = e.message } }
  finally { if (id === readId) loading.value = false }
}
function reviewed(fresh) { facts.value = fresh; invalidate() }
async function submit(generate = false) {
  if (busy.value || loading.value) return
  const id = ++generation
  busy.value = true
  error.value = ''
  try {
    const job = current.value
    const result = generate
      ? await api.post('/jobs/' + job.id + '/tailor', versioned(job.material_revision, { input_id: plan.value.input_id }))
      : await api.post('/jobs/' + job.id + '/material-plans', { ...planBody(job, { ...form, channel: channel.value }, props.applicationId), entry: form.entry })
    if (id !== generation) return
    if (generate) task.value = result.task_id
    else {
      plan.value = result
      emit('selected', result.can_act ? result.input_id : null)
    }
  } catch (e) {
    if (id !== generation) return
    invalidate()
    error.value = e.status === 409 ? t('materialPlan.stale') : e.message
  } finally { if (id === generation) busy.value = false }
}
</script>

<template>
  <details v-if="job?.id" ref="details" class="card job-materials" @toggle="load">
    <summary class="card-title">{{ $t('materialPlan.title') }} · {{ $t('discovery.choose') }}</summary>
    <p class="hint">{{ $t('discovery.plan') }}</p>
    <p class="hint"><router-link :to="{ path: '/files', query: { open: file?.id } }">{{ $t('profile.openTheLibrary') }}</router-link>
      · <router-link to="/profile">{{ $t('profile.myInfo') }}</router-link></p>
    <p class="hint">{{ $t('materialPlan.onlyHere') }}</p>
    <div class="fields">
      <label class="f">{{ $t('materialPlan.method') }}
        <AaSelect v-model="form.method" :aria-label="$t('materialPlan.method')">
          <option v-for="method in methods" :key="method" :value="method">{{ $t('materialPlan.mode.' + method) }}</option>
        </AaSelect>
      </label>
      <label class="f">{{ $t('materialPlan.file') }}
        <AaSelect v-model="form.version" :aria-label="$t('materialPlan.file')">
          <option value="">{{ form.method === 'compose' ? $t('materialPlan.builtin') : $t('materialPlan.recommend') }}</option>
          <option v-for="d in eligible" :key="d.version_id" :value="d.version_id">{{ d.name }} · {{ d.version_id }}</option>
        </AaSelect>
      </label>
      <label v-if="form.method === 'compose' && file?.entries" class="f">{{ $t('texFile.entry') }}
        <AaSelect v-model="form.entry" :aria-label="$t('texFile.entry')">
          <option v-for="name in Object.keys(file.entries)" :key="name" :value="name">{{ name }}</option>
        </AaSelect>
      </label>
      <label class="f">{{ $t('materialPlan.channel') }}
        <AaSelect v-model="channel" :aria-label="$t('materialPlan.channel')">
          <option v-for="c in channels.filter(c => visibleChannel(c) || c === channel)" :key="c" :value="c">{{ $t('materialPlan.channels.' + c) }}</option>
        </AaSelect>
      </label>
      <label class="f">{{ $t('materialPlan.language') }}<input v-model.trim="form.language" /></label>
      <label v-if="form.method !== 'direct'" class="f">{{ $t('materialPlan.pages') }}<input type="number" min="1" max="20" v-model.number="form.pages" /></label>
      <label v-if="form.method === 'compose'" class="f">{{ $t('materialPlan.capacity') }}<input type="number" min="1" max="40" v-model.number="form.capacity" /></label>
      <label v-if="form.method === 'adjust'" class="f">{{ $t('materialPlan.instructions') }}<textarea v-model="form.instructions" rows="2"></textarea></label>
    </div>
    <p v-if="form.method === 'compose' && file?.capabilities?.project && !file.fields?.body" class="callout warn">
      {{ $t('discovery.unmapped') }} <router-link :to="{ path: '/files', query: { open: file.id } }">{{ file.name }}</router-link>
    </p>
    <label><input v-model="form.completeHistory" type="checkbox" /> {{ $t('materialPlan.fullHistory') }}</label>
    <p v-if="form.completeHistory" class="hint">{{ $t('materialPlan.fullHistoryHelp') }}</p>
    <MaterialFacts v-if="form.method === 'compose' || form.completeHistory" :snapshot="facts" :application-id="applicationId" @saved="reviewed" />
    <template v-if="form.method === 'compose'">
      <div v-for="p in projects" :key="p.key" class="fields">
        <label class="f">{{ p.title || p.bullets[0] }}
          <AaSelect small v-model="form.choices[p.key]" :disabled="p.scope === 'lock'" :aria-label="p.title || p.bullets[0]"
                    :placeholder="p.scope === 'lock' ? $t('materialPlan.scope.lock') : $t('materialPlan.recommend')">
            <option value="">{{ $t('materialPlan.recommend') }}</option>
            <option value="locked">{{ $t('materialPlan.scope.lock') }}</option>
            <option value="excluded">{{ $t('materialPlan.scope.exclude') }}</option>
          </AaSelect>
        </label>
      </div>
    </template>
    <p v-if="error" class="callout warn" role="alert">{{ error }}</p>
    <div class="actions form-acts">
      <button v-if="error" class="sm ghost" type="button" @click="load">{{ $t('materialPlan.reload') }}</button>
      <button class="sm" type="button" :disabled="busy || loading || !current.material_revision" @click="submit()">{{ $t('materialPlan.preview') }}</button>
    </div>
    <div v-if="plan" aria-live="polite">
      <p v-if="plan.can_act">{{ $t('materialPlan.chosen') }}</p>
      <div v-if="plan.complete_history">
        <h4>{{ $t('materialPlan.historyPreview') }}</h4>
        <p v-if="!plan.history.length" class="callout warn">{{ $t('materialPlan.emptyHistory') }}</p>
        <ul v-else><li v-for="(line, i) in plan.history" :key="i">{{ line }}</li></ul>
      </div>
      <p v-for="r in plan.reasons" :key="r" class="callout warn">{{ $t('materialPlan.reason.' + r) }}</p>
      <div v-for="c in plan.selection.alternatives" :key="c.version_id" :class="c.version_id === plan.selection.selected ? 't-primary' : 't-secondary'">
        {{ c.name }} · {{ c.version_id }} · {{ $t('materialPlan.reason.' + c.reason) }} {{ listed(c.hits || []) }}
      </div>
      <details v-for="p in plan.projects" :key="p.key">
        <summary>{{ p.title || p.bullets[0] }} · {{ $t('materialPlan.source.' + p.source_kind) }} · {{ p.source_ref }}</summary>
        <p v-if="p.reason" class="hint">{{ p.reason === 'locked' ? $t('materialPlan.scope.lock') : $t('materialPlan.reason.' + p.reason) }} · {{ listed(p.hits) }}</p>
        <ul><li v-for="(bullet, i) in p.bullets" :key="i">{{ bullet }} <span class="hint">· {{ p.ranges[i] }}</span></li></ul>
      </details>
      <div v-for="p in plan.alternatives" :key="p.key" class="t-meta">{{ p.title }} · {{ $t('materialPlan.reason.' + p.reason) }}</div>
      <p v-if="task" class="hint">{{ $t('materialPlan.queued', { n: task }) }}</p>
      <button v-else-if="plan.can_act && plan.method !== 'direct'" class="sm" type="button" :disabled="busy || loading" @click="submit(true)">{{ $t('materialPlan.generate') }}</button>
    </div>
  </details>
</template>

<style scoped>
.job-materials { min-width: 0; overflow-wrap: anywhere; }
.job-materials .fields { grid-template-columns: repeat(auto-fit, minmax(min(12rem, 100%), 1fr)); margin-block: .6rem; }
</style>
