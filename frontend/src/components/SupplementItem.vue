<script setup>
import { computed, ref, watch } from 'vue'
import { ROOT } from '../api'
import { reviewReason } from '../materialReview'
import { canGenerate, canCombine, draftText } from '../supplements'
import PdfView from './PdfView.vue'
import FileButton from './FileButton.vue'

const props = defineProps({ item: Object, history: Array, locked: Boolean, busy: Boolean, suggestion: Number })
const emit = defineEmits(['change', 'edit'])
const reading = ref(0)
const show = file => { reading.value = reading.value === file.version_id ? 0 : file.version_id }
const bytes = file => ROOT + '/api/documents/' + (file.document_id || file.id) + '/bytes?version_id=' + file.version_id
const mode = ref('')
const library = ref(false)
const text = ref('')
const sources = ref([])
const originals = ref([])
const confirmed = ref(false)
const address = ref('')
const file = computed(() => props.item.preview || props.item.choice)
const files = computed(() => props.item.candidates.filter(c => !c.reason))
const pdfs = computed(() => files.value.filter(c => c.format === 'pdf'))
const suggested = computed(() => files.value.find(c => c.version_id === props.suggestion))
const preview = c => ROOT + '/api/documents/' + (c.document_id || c.id) + '/versions/' + c.version_id + '/file'
const change = (action, more = {}) => emit('change', { action, item: props.item.id, ...more })
watch(() => props.item, (now, old) => {
  if (!old || now.choice?.version_id !== old.choice?.version_id || now.building !== old.building || now.skip !== old.skip || now.url !== old.url) {
    mode.value = ''
    reading.value = now.preview?.version_id || 0
    address.value = now.url || ''
  }
}, { immediate: true })

function upload(event) {
  const chosen = event.target.files[0]
  event.target.value = ''
  if (chosen) emit('change', { item: props.item.id, library: library.value }, chosen)
}
function compose() {
  mode.value = 'generate'
  const recipe = props.item.recipe
  sources.value = recipe?.history.filter(id => props.history.some(h => h.id === id)) || []
  originals.value = recipe?.refs.map(c => c.version_id).filter(id => pdfs.value.some(c => c.version_id === id)) || []
  text.value = recipe && sources.value.length === recipe.history.length ? recipe.text : ''
  confirmed.value = false
}
function generate() {
  change('generate', { sources: sources.value, originals: originals.value, text: text.value, confirmed: confirmed.value })
}
</script>

<template>
  <article :id="'request-' + item.id" tabindex="-1" class="request">
    <div class="actions">
      <strong>{{ item.label }}</strong>
      <span class="tag" :class="{ warn: !item.choice && !item.skip && !item.url }">{{ $t('supplement.' + item.level) }}</span>
      <button v-if="!locked" class="sm ghost" :disabled="busy" @click="emit('edit')">{{ $t('supplement.correct') }}</button>
    </div>
    <div class="t-meta">
      {{ $t('supplement.' + item.source) }} · {{ $t('supplement.' + item.kind) }}
      <span v-if="item.formats.length"> · {{ item.formats.join(' / ').toUpperCase() }}</span>
      <span v-if="item.limit"> · {{ $t('supplement.limit', { kb: Math.round(item.limit / 1024) }) }}</span>
    </div>
    <p v-if="item.original_label || item.question" class="t-secondary">{{ $t('supplement.checkOriginal') }} · {{ item.original_label || item.question }}</p>
    <p v-if="item.target && item.target !== item.label" class="t-secondary">{{ $t('supplement.form') }} · {{ item.target }}</p>
    <div v-if="item.error" class="callout warn">{{ reviewReason(item.error) }}</div>
    <div v-if="item.building" role="status">{{ $t(item.failed ? 'supplement.failed' : 'supplement.building') }}</div>
    <div v-if="item.evidence" class="callout" :class="{ warn: ['library', 'unverified'].includes(item.evidence) }">{{ $t('supplement.' + item.evidence) }}</div>
    <div v-if="file" class="actions">
      <span class="tag" :class="item.preview ? 'info' : 'ok'">{{ $t(item.preview ? 'supplement.preview' : 'supplement.selected') }}</span>
      <span v-if="file.pages" class="t-meta">{{ $t('supplement.pages', { n: file.pages }, file.pages) }}</span>
      <button class="sm ghost" :aria-expanded="reading === file.version_id" @click="show(file)">{{ file.name }} · {{ $t('supplement.version', { n: file.revision }) }}</button>
      <a :href="preview(file)" download>{{ $t('files.page.download') }}</a>
    </div>
    <PdfView v-if="file && reading === file.version_id" :key="file.version_id" :src="bytes(file)" />
    <details v-if="file && item.recipe && file.generated">
      <summary>{{ $t('supplement.sourcesUsed') }}</summary>
      <p v-for="r in item.recipe.refs" :key="r.version_id">{{ r.name }} · {{ $t('supplement.version', { n: r.revision }) }}</p>
      <p class="source-text">{{ item.recipe.text }}</p>
    </details>
    <div v-else-if="item.skip">{{ $t('supplement.skipped') }}</div>
    <div v-else-if="item.url">{{ item.url }}</div>
    <p v-else-if="!file && ['official', 'proof'].includes(item.kind)" class="t-secondary">{{ $t('supplement.real') }}</p>
    <fieldset v-if="!locked" :disabled="busy">
      <div v-if="suggestion" class="callout">
        <button v-if="suggested" class="primary sm" @click="change('choose', { version_id: suggestion })">{{ $t('supplement.confirmFile', { name: suggested.name }) }}</button>
        <span v-else>{{ $t('supplement.unavailable') }}</span>
      </div>
      <form v-if="item.kind === 'link'" class="actions" @submit.prevent="change('link', { text: address })">
        <input v-model.trim="address" type="url" required pattern="https://.+" :aria-label="$t('supplement.link')" />
        <button>{{ $t('application.save') }}</button>
      </form>
      <div class="actions">
        <button v-if="item.preview" class="primary" :disabled="!!item.error" @click="change('choose', { version_id: file.version_id })">{{ $t('supplement.use') }}</button>
        <template v-if="item.kind !== 'link'">
          <FileButton :accept="item.formats.length ? item.formats.map(x => '.' + x).join(',') : '.pdf,.docx'" @change="upload">{{ $t('supplement.upload') }}</FileButton>
          <button @click="mode = mode === 'choose' ? '' : 'choose'">{{ $t('supplement.choose') }}</button>
          <button v-if="canCombine(item) && (!item.building || item.failed)" @click="compose">{{ $t('supplement.combine') }}</button>
          <button v-if="canGenerate(item) && (!item.building || item.failed)" @click="compose">{{ $t(item.recipe ? 'supplement.regenerate' : 'supplement.generate') }}</button>
        </template>
        <button v-if="file || item.skip || item.url || item.building" class="sm ghost" @click="change('clear')">{{ $t('supplement.clear') }}</button>
        <button v-else-if="['conditional', 'optional'].includes(item.level)" class="sm ghost" @click="change('skip', { confirmed: true })">{{ $t(item.level === 'conditional' ? 'supplement.na' : 'supplement.omit') }}</button>
      </div>
      <label v-if="item.kind !== 'link'"><input v-model="library" type="checkbox" /> {{ $t('supplement.keep') }}</label>
      <div v-if="mode === 'choose'">
        <div v-if="!files.length">{{ $t('supplement.unavailable') }}</div>
        <div v-for="c in item.candidates" :key="c.version_id" class="actions">
          <button class="sm ghost" :aria-expanded="reading === c.version_id" @click="show(c)">{{ c.name }} · {{ $t('supplement.version', { n: c.revision }) }}</button>
          <PdfView v-if="reading === c.version_id && c.version_id !== file?.version_id" :key="c.version_id" :src="bytes(c)" />
          <span v-if="c.reason" class="t-meta">{{ c.reason === 'invalid_format' ? $t('supplement.invalid') : reviewReason(c.reason) }}</span>
          <button v-else class="sm" @click="change('choose', { version_id: c.version_id })">{{ $t('supplement.use') }}</button>
        </div>
      </div>
      <form v-if="mode === 'generate'" class="composer" @submit.prevent="generate">
        <template v-if="item.kind === 'history'">
          <p>{{ $t('supplement.sources') }}</p>
          <label v-for="h in history" :key="h.id"><input v-model="sources" type="checkbox" :value="h.id" @change="confirmed = false; text = draftText(history, sources)" /> {{ h.text }}</label>
          <button v-if="history.length" type="button" :disabled="!sources.length" @click="text = draftText(history, sources); confirmed = false">{{ $t('supplement.insert') }}</button>
        </template>
        <label v-if="item.kind === 'history'">{{ $t('supplement.body') }}
          <textarea v-model="text" rows="6" maxlength="24000" @input="confirmed = false"></textarea>
        </label>
        <template v-if="item.kind !== 'history'">
          <p>{{ $t(item.kind === 'portfolio' ? 'supplement.portfolioHow' : 'supplement.merge') }}</p>
          <RouterLink v-if="!pdfs.length" to="/files">{{ $t('record.openFiles') }}</RouterLink>
          <label v-for="c in pdfs" :key="c.version_id"><input v-model="originals" type="checkbox" :value="c.version_id" @change="confirmed = false" />
            {{ originals.includes(c.version_id) ? originals.indexOf(c.version_id) + 1 + '. ' : '' }}{{ c.name }}</label>
        </template>
        <label><input v-model="confirmed" type="checkbox" /> {{ $t('supplement.confirm') }}</label>
        <div class="actions">
          <button class="primary" :disabled="!confirmed || (!originals.length && !text.trim())">{{ $t('supplement.make') }}</button>
          <button type="button" @click="mode = ''">{{ $t('application.cancel') }}</button>
        </div>
      </form>
    </fieldset>
  </article>
</template>

<style scoped>
.request, fieldset, .composer { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; min-width: 0; overflow-wrap: anywhere; }
.request { padding-block: 16px; border-top: 1px solid var(--line); }
fieldset { margin: 0; padding: 0; border: 0; }
.actions { flex-wrap: wrap; }
.actions > * { min-width: 0; max-width: 100%; white-space: normal; }
textarea, .request :deep(.pdf) { width: 100%; }
.request :deep(.pdf-pages) { max-height: 55vh; overflow: auto; }
label, .source-text { white-space: pre-line; }
</style>
