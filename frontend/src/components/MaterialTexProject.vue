<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { api, ROOT } from '../api'
import { requestId } from '../onboarding'
import { t } from '../i18n/catalog'
import { listed } from '../i18n/format'
import { toast } from '../ui'

const props = defineProps({ row: { type: Object, required: true } })
const emit = defineEmits(['saved'])
const project = computed(() => props.row.project || {})
const entry = ref(''), engine = ref(''), selected = ref(''), identity = ref(false)
const first = ref(''), last = ref(''), preview = ref(''), error = ref(''), busy = ref(false)
const fields = computed(() => (project.value.regions || []).filter(r => r.entries.includes(entry.value)))
const region = computed(() => fields.value.find(r => r.id === selected.value))
const url = computed(() => '/documents/' + props.row.id + '/versions/' + props.row.version_id + '/file')
const engines = ['pdflatex', 'xelatex', 'lualatex']
const errors = ['latex_isolation_missing', 'latex_image_missing', 'latex_engine_missing', 'latex_bibliography_failed',
  'latex_missing_package', 'latex_missing_font', 'latex_missing_glyph', 'latex_timeout', 'latex_output_limit',
  'latex_invalid_project', 'latex_compile_failed', 'mapping', 'unsupported_encoding', 'no_entry', 'too_large', 'unsafe_path',
  'unsupported_resource', 'duplicate_path', 'invalid_archive', 'document_changed']
function reason(code) { return t('texFile.' + (errors.includes(code) ? code : 'failed')) }
function clearPreview() {
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = ''
}
function loadMapping(name) {
  const row = props.row.entries?.[name] || (props.row.entry === name ? props.row : {})
  engine.value = row.engine || ''
  selected.value = row.fields?.body || row.fields?.projects || ''
  identity.value = !!row.fields?.identity
  first.value = row.fields?.lines?.[0] || ''
  last.value = row.fields?.lines?.[1] || ''
  clearPreview()
  error.value = ''
}
watch(() => props.row.revision, () => {
  entry.value = props.row.entry || (project.value.entries?.length === 1 ? project.value.entries[0] : '')
  loadMapping(entry.value)
}, { immediate: true })
watch(entry, loadMapping)
watch([entry, engine], clearPreview)
onUnmounted(clearPreview)
async function handle(baseline) {
  if (busy.value) return
  const row = props.row
  const body = { entry: entry.value, engine: engine.value, expected_revision: row.revision, request_id: requestId() }
  const path = '/documents/' + row.id + '/inspect'
  busy.value = true
  error.value = ''
  try {
    if (baseline) {
      const blob = await api.preview(path, { ...body, baseline })
      if (props.row.revision !== body.expected_revision || entry.value !== body.entry || engine.value !== body.engine) return
      clearPreview()
      preview.value = URL.createObjectURL(blob)
    } else {
      const fields = { body: selected.value, identity: identity.value }
      if (first.value || last.value) fields.lines = [Number(first.value), Number(last.value)]
      await api.post(path, { ...body, fields })
      toast(t('discovery.rangeSaved'))
      emit('saved')
    }
  } catch (e) { error.value = reason(e.message) }
  finally { busy.value = false }
}
</script>

<template>
  <section v-if="project.entries || project.generated" class="tex-project">
    <h3>{{ $t('texFile.title') }}</h3>
    <template v-if="project.generated">
      <a :href="ROOT + '/api' + url + '?artifact=project'" download>{{ $t('texFile.export') }}</a>
      <a :href="ROOT + '/api' + url" download>{{ $t('texFile.pdf') }}</a>
      <details v-for="change in project.changes" :key="change.file + change.start">
        <summary>{{ change.file }} · {{ change.label }}</summary>
        <p>{{ $t('texFile.shared') }} {{ listed(change.entries) }}</p>
        <h4>{{ $t('texFile.before') }}</h4><pre>{{ change.before }}</pre>
        <h4>{{ $t('texFile.after') }}</h4><pre>{{ change.after }}</pre>
      </details>
    </template>
    <template v-else-if="project.entries.length">
      <p class="hint">{{ $t('texFile.note') }}</p>
      <p class="hint">{{ $t('discovery.engine') }}</p>
      <p v-if="row.entry && (row.fields?.body || row.fields?.projects || row.fields?.lines)" class="hint">{{ $t(row.kind === 'cl_template' ? 'discovery.letterReady' : 'discovery.resumeReady') }}</p>
      <label>{{ $t('texFile.entry') }}
        <AaSelect :aria-label="$t('texFile.entry')" v-model="entry">
          <option disabled value="">{{ $t('texFile.choose') }}</option>
          <option v-for="name in project.entries" :key="name">{{ name }}</option>
        </AaSelect>
      </label>
      <label>{{ $t('texFile.engine') }}
        <AaSelect :aria-label="$t('texFile.engine')" v-model="engine">
          <option value="">{{ $t('texFile.detect') }}</option>
          <option v-for="name in engines" :key="name">{{ name }}</option>
        </AaSelect>
      </label>
      <button class="sm" :disabled="busy || !entry" @click="handle(true)">{{ $t('texFile.compile') }}</button>
      <a v-if="preview" :href="preview" rel="noopener" target="_blank">{{ $t('texFile.open') }}</a>
      <label>{{ $t('texFile.replace') }}
        <AaSelect :aria-label="$t('texFile.replace')" v-model="selected" :disabled="!entry" @change="first = ''; last = ''">
          <option disabled value="">{{ $t('texFile.choose') }}</option>
          <option v-for="r in fields" :key="r.id" :value="r.id">{{ r.file }} · {{ r.label }} ({{ r.from_line }}–{{ r.to_line }})</option>
        </AaSelect>
      </label>
      <template v-if="region">
        <pre>{{ region.sample }}</pre>
        <p v-if="region.entries.length > 1" class="callout warn">{{ $t('texFile.shared') }} {{ listed(region.entries) }}</p>
        <details>
          <summary>{{ $t('texFile.specific') }}</summary>
          <label>{{ $t('texFile.first') }}<input v-model="first" type="number" min="1"></label>
          <label>{{ $t('texFile.last') }}<input v-model="last" type="number" min="1"></label>
        </details>
        <label><input v-model="identity" type="checkbox"> {{ $t('texFile.identity') }}</label>
        <button class="sm" :disabled="busy" @click="handle(false)">{{ $t('texFile.save') }}</button>
      </template>
      <p v-if="busy" role="status">{{ $t('texFile.working') }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
    </template>
    <p v-for="code in project.errors" :key="code" class="callout warn">{{ reason(code) }}</p>
  </section>
</template>

<style scoped>
.tex-project { display: grid; gap: 10px; min-width: 0; overflow-wrap: anywhere }
.tex-project label { min-width: 0; }
.tex-project .sel, .tex-project input { max-width: 100% }
.tex-project pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 14rem; overflow: auto }
</style>
