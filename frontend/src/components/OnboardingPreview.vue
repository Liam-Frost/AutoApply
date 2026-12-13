<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, ROOT } from '../api'
import { latestRequest, requestId } from '../onboarding'
import { temporary } from '../onboardingApi'
import { t } from '../i18n/catalog'
import { listed } from '../i18n/format'
import { visibleKind } from '../ui'
import Trunc from './Trunc.vue'
import PdfView from './PdfView.vue'

const emit = defineEmits(['close'])
const session = requestId()
const path = '/onboarding/previews'
const task = latestRequest()
const renderTask = latestRequest(240000)
const title = ref(null)
const posting = ref('')
const sources = ref([])
const templates = ref([])
const template = ref('')
const choices = ref({})
const pdf = ref('')
const stale = ref(false)
const layoutId = ref('')
const projectChoices = ['auto', 'lock', 'exclude']
const choice = ref('')
const material = computed(() => sources.value.find(s => s.key === choice.value))
const local = ref(null)
const answer = ref('')
const selected = ref([])
// What the AI analysis sends, and to whom, is said once - not asked before every analysis.
const NOTICE = 'aa.preview.aiNotice'
const seen = () => { try { return localStorage.getItem(NOTICE) === '1' } catch { return false } }
const noticed = ref(seen())
function notice() { noticed.value = true; try { localStorage.setItem(NOTICE, '1') } catch { /* private window */ } }
const busy = ref('')
const error = ref('')
const loaded = ref(false)
const ids = new Set()
let expiry

async function load() {
  error.value = ''
  try {
    const [p, docs] = await Promise.all([api.get('/persona'), api.get('/documents')])
    const profile = p.has_profile ? [{ key: 'profile', label: t('welcome.profile'), ref: { kind: 'profile', revision: p.profile_revision } }] : []
    const files = docs.filter(d => visibleKind(d.kind) && d.active && !d.job_id && d.version_id && !d.missing && !d.channels?.length && !d.directions?.length)
    templates.value = files.filter(d => ['resume_docx', 'source', 'resume_site'].includes(d.kind) &&
      (d.role === 'template' && d.ext === 'docx' && d.capabilities?.can_edit ||
       ['source', 'template'].includes(d.role) && ['tex', 'zip'].includes(d.ext) && d.entry && d.fields?.body))
    sources.value = [...profile, ...files.filter(d =>
      ['resume_site', 'resume_docx', 'source', 'resume_portal'].includes(d.kind) && ['source', 'finished', 'reviewed'].includes(d.role) &&
      d.capabilities?.can_read).map(d => ({ key: String(d.version_id), label: t('onboarding.file', { name: d.name, id: d.version_id }),
      pdf: d.ext === 'pdf' ? ROOT + '/api/documents/' + d.id + '/versions/' + d.version_id + '/file' : '',
      ref: { kind: 'document', id: d.id, version_id: d.version_id } }))]
    loaded.value = true
  } catch { error.value = t('onboarding.refresh') }
}
function remove(id) {
  if (!id) return
  ids.delete(id)
  temporary(path + '/' + id, { session, remove: true }).catch(() => {})
}
function resetLayout() {
  renderTask.cancel()
  remove(layoutId.value)
  layoutId.value = ''
  if (pdf.value) URL.revokeObjectURL(pdf.value)
  pdf.value = ''
  if (busy.value === 'layout') busy.value = ''
}
function clear() {
  clearTimeout(expiry)
  task.cancel()
  resetLayout()
  for (const id of ids) remove(id)
  local.value = null
  rendered.value = null
  choices.value = {}
  template.value = ''
  stale.value = false
  answer.value = ''
  selected.value = []
  busy.value = ''
  error.value = ''
}
const rendered = ref(null)
const selection = computed(() => rendered.value?.selection || local.value?.selection)
function changed() {
  if (!local.value) return
  resetLayout()
  rendered.value = null
  stale.value = true
  error.value = ''
}
function previewLayout() {
  if (busy.value || !local.value?.selection) return
  resetLayout()
  rendered.value = null
  const selectedTemplate = templates.value.find(d => String(d.version_id) === template.value)
  if (template.value && !selectedTemplate) {
    error.value = t('materialPlan.stale')
    return
  }
  busy.value = 'layout'
  error.value = ''
  const id = requestId()
  layoutId.value = id
  ids.add(id)
  const keys = mode => Object.keys(choices.value).filter(key => choices.value[key] === mode)
  const layout = { expected_revision: local.value.selection.revision, locked: keys('lock'), excluded: keys('exclude') }
  if (selectedTemplate) layout.template = { version_id: selectedTemplate.version_id, permission_revision: selectedTemplate.permission_revision }
  const body = { posting: posting.value, request_id: id, material: material.value.ref, layout }
  renderTask.run(signal => temporary(path, { body, signal, session }), result => {
    if (result.id !== id || !result.selection) throw new Error()
    if (result.layout?.pdf) {
      const bytes = Uint8Array.from(atob(result.layout.pdf), c => c.charCodeAt(0))
      pdf.value = URL.createObjectURL(new Blob([bytes], { type: 'application/pdf' }))
    }
    rendered.value = { selection: result.selection, problems: result.layout?.problems || [] }
    stale.value = false
    busy.value = ''
  }, e => {
    resetLayout()
    error.value = t(e.status === 409 ? 'materialPlan.stale' : e.status === 429 ? 'previewLayout.busy' : 'previewLayout.failed')
  })
}
function problem(key) {
  if (key.startsWith('latex_')) return t('texFile.' + key)
  return t((['evidence', 'identity', 'locked', 'mapping', 'placeholder'].includes(key) ? 'materialPlan.reason.' : 'previewLayout.') + key)
}
function exit() { clear(); posting.value = ''; choice.value = '' }
function run(ai = false) {
  if (busy.value) return
  if (!ai) clear()
  else notice()
  busy.value = ai ? 'ai' : 'local'
  error.value = ''
  answer.value = ''
  const id = requestId()
  ids.add(id)
  const body = ai
    ? { request_id: id, ai: { confirmed: true, service: local.value.service, preview_id: local.value.id, rows: [...selected.value] } }
    : { request_id: id, posting: posting.value, material: material.value.ref }
  task.run(signal => temporary(path, { body, signal, session }), result => {
    if (result.id !== id || (ai ? !result.analysis : !result.pairs?.length)) throw new Error()
    if (ai) answer.value = result.analysis
    else {
      local.value = result
      if (result.service) selected.value = result.pairs.map((_, i) => i)
      expiry = setTimeout(() => { clear(); error.value = t('onboarding.expired') }, Math.max(0, Date.parse(result.expires_at) - Date.now()))
    }
    busy.value = ''
  }, e => {
    busy.value = ''
    error.value = t(e.message === 'preview_body' ? 'onboarding.bodyNeeded' : ai ? 'onboarding.aiFailed' : 'onboarding.previewFailed')
  })
}
watch([posting, choice], clear, { flush: 'sync' })
watch([template, choices], changed, { deep: true, flush: 'sync' })
onMounted(() => { title.value?.focus(); load(); window.addEventListener('pagehide', exit) })
onUnmounted(() => { window.removeEventListener('pagehide', exit); exit() })
</script>

<template>
  <div class="card preview">
    <h2 ref="title" tabindex="-1">{{ $t('onboarding.preview') }}</h2>
    <p class="callout">{{ $t('onboarding.local') }}</p>
    <p>{{ $t('onboarding.separate') }}</p>
    <label class="f">
      <span>{{ $t('onboarding.posting') }}</span>
      <textarea v-model="posting" maxlength="32000" rows="6" autocomplete="off" class="plain" :placeholder="$t('onboarding.bodyNeeded')"></textarea>
    </label>
    <div class="field">
      <b>{{ $t('onboarding.material') }}</b>
      <label v-for="s in sources" :key="s.key" class="set-check">
        <input v-model="choice" type="radio" name="preview-material" :value="s.key" /> <Trunc :text="s.label" />
      </label>
      <p v-if="loaded && !sources.length" class="hint">{{ $t('onboarding.noMaterial') }} <router-link to="/files">{{ $t('onboarding.addFiles') }}</router-link></p>
    </div>
    <div class="row mt-3">
      <button :class="{ primary: !busy }" :disabled="!busy && (!posting.trim() || !material)" @click="busy ? clear() : run()">
        {{ $t(busy ? 'onboarding.cancel' : 'onboarding.compare') }}
      </button>
      <button @click="exit(); emit('close')">{{ $t('onboarding.exit') }}</button>
    </div>
    <p v-if="error" class="callout warn" role="alert">{{ error }} <button v-if="!loaded" class="sm" @click="load">{{ $t('welcome.tryAgain') }}</button></p>
    <template v-if="local">
      <p class="hint">{{ $t('previewLayout.matchHelp') }}</p>
      <div v-for="(pair, i) in local.pairs" :key="i" class="field">
        <b>{{ pair.requirement }}</b>
        <p v-if="pair.excerpt" class="quote">{{ pair.excerpt }}</p>
        <p class="t-secondary">{{ pair.terms.length ? $t('onboarding.shared', { terms: listed(pair.terms) }) : $t('onboarding.gap') }}</p>
        <label v-if="local.service"><input v-model="selected" type="checkbox" :value="i" :disabled="!!busy" /> {{ $t('onboarding.include') }}</label>
      </div>
      <details class="tech">
        <summary>{{ $t('onboarding.original') }}</summary>
        <PdfView v-if="material.pdf" :src="material.pdf" />
        <p v-else class="quote">{{ local.sample }}</p>
      </details>
      <section v-if="selection" class="layout">
        <h3>{{ $t('previewLayout.title') }}</h3>
        <p v-if="!selection.projects.length" class="hint">
          {{ $t('previewLayout.noProjects') }} <router-link to="/profile">{{ $t('welcome.profile') }}</router-link>
        </p>
        <template v-else>
          <p class="hint">{{ $t('previewLayout.scope') }}</p>
          <p v-if="selection.identity.name">{{ selection.identity.name }} {{ selection.identity.contact }}</p>
          <div v-for="p in selection.projects" :key="p.key" class="project">
            <p class="t-primary">{{ p.title || p.bullets[0] }}</p>
            <p v-if="!stale && p.reason" class="hint">
              {{ $t(p.selected ? 'previewLayout.selected' : 'previewLayout.other') }} ·
              {{ p.reason === 'locked' ? $t('previewLayout.lock') : $t('materialPlan.reason.' + p.reason) }}
              {{ listed(p.hits) }}
            </p>
            <ul v-if="p.selected && !stale">
              <li v-for="(bullet, n) in p.bullets" :key="n">{{ bullet }} <span class="hint">{{ $t('previewLayout.line', { n: p.ranges[n] }) }}</span></li>
            </ul>
            <span v-if="p.scope === 'lock'" class="hint">{{ $t('materialPlan.scope.lock') }}</span>
            <div v-else class="choices">
              <label v-for="mode in projectChoices" :key="mode">
                <input :name="'preview-' + p.key" type="radio" :value="mode" :checked="(choices[p.key] || 'auto') === mode"
                       :disabled="!!busy" @change="choices[p.key] = mode" />
                {{ $t('previewLayout.' + mode) }}
              </label>
            </div>
          </div>
          <label class="f">{{ $t('materialPlan.file') }}
            <AaSelect v-model="template" :disabled="!!busy" :aria-label="$t('materialPlan.file')">
              <option value="">{{ $t('materialPlan.builtin') }}</option>
              <option v-for="d in templates" :key="d.version_id" :value="String(d.version_id)">
                {{ $t('onboarding.file', { name: d.name, id: d.version_id }) }}
              </option>
            </AaSelect>
          </label>
          <p v-if="!templates.length" class="hint">{{ $t('previewLayout.templates') }} <router-link to="/files">{{ $t('onboarding.addFiles') }}</router-link></p>
          <div class="actions form-acts">
            <button type="button" class="sm render" :disabled="!!busy || !selection.identity.name" @click="previewLayout">
              {{ $t('previewLayout.render') }}
            </button>
          </div>
          <p v-if="busy === 'layout'" role="status">{{ $t('previewLayout.rendering') }}</p>
          <p v-else-if="stale" class="hint">{{ $t('previewLayout.changed') }}</p>
          <div v-else aria-live="polite">
            <p v-for="reason in [...selection.problems, ...(rendered?.problems || [])]" :key="reason" class="callout warn">{{ problem(reason) }}</p>
            <PdfView v-if="pdf" :src="pdf" />
          </div>
        </template>
      </section>
      <div v-if="local.service" class="field">
        <p v-if="!noticed" class="hint">{{ $t('onboarding.disclose', { model: local.service.model, endpoint: local.service.endpoint }) }}</p>
        <button :disabled="!!busy || !selected.length" @click="run(true)">{{ $t('onboarding.analyse') }}</button>
        <p v-if="answer" class="quote">{{ answer }}</p>
      </div>
      <p v-else class="hint">{{ $t('onboarding.localOnly') }}</p>
      <button class="ghost sm" @click="exit(); emit('close')">{{ $t('onboarding.exit') }}</button>
    </template>
  </div>
</template>

<style scoped>
.preview { min-width: 0; overflow-wrap: anywhere; }
.preview h2[tabindex="-1"]:focus-visible { outline: 2px solid var(--primary); }
.preview .set-check { display: flex; min-width: 0; align-items: center; gap: var(--s2); }
.preview .set-check:focus-within .cut { white-space: normal; overflow-wrap: anywhere; }
.layout { margin-block: var(--s4); min-width: 0; }
.layout .project { padding-block: var(--s2); }
.layout .choices { display: flex; flex-wrap: wrap; gap: var(--s2); }
.layout .choices label { display: inline-flex; align-items: center; gap: var(--s1); }
.quote { white-space: pre-wrap; }
</style>
