<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { t as T } from '../i18n/catalog'
import { requestId } from '../onboarding'
import { reviewReason } from '../materialReview'
import { canPrepare, kinds, levels, ready } from '../supplements'
import SectionHead from './SectionHead.vue'
import SupplementItem from './SupplementItem.vue'

const props = defineProps({ inputId: Number, aid: { type: Number, required: true } })
const emit = defineEmits(['changed'])
const route = useRoute()
const router = useRouter()
const url = '/applications/' + props.aid + '/supplements'
const sheet = ref()
const busy = ref(false)
const error = ref('')
const editing = ref(null)
const legacy = computed(() => sheet.value?.questions.filter(q => !q.pdf) || [])
const question = computed(() => sheet.value?.questions.find(q => !q.pdf && q.id === route.query.question))
const later = ref(false)
const added = ref('')
const destination = computed(() => {
  try { return new URL(sheet.value.target).hostname } catch { return '' }
})
const done = computed(() => sheet.value?.items.filter(ready).length)
const locked = computed(() => sheet.value?.locked || sheet.value?.phase === 'queued')
let timer
let seq = 0
let disposed = false

function show(value) {
  const previous = sheet.value
  sheet.value = value
  clearTimeout(timer)
  if (value.phase === 'queued' || (value.locked && !value.closed && value.items.length) || value.items.some(i => i.building && !i.failed)) {
    timer = setTimeout(() => load(), 2500)
  }
  if (previous && (previous.revision !== value.revision || previous.phase !== value.phase)) emit('changed')
}
async function load(initial = false) {
  const id = ++seq
  try {
    const value = await api.get(url)
    if (id !== seq || disposed) return
    if (!initial && sheet.value?.locked && !value.locked) emit('changed')
    show(value)
    error.value = ''
    if (initial && question.value) edit(null, question.value)
    else if (initial && route.query.version && !route.query.item) edit()
    if (initial && route.query.item) {
      await nextTick()
      document.getElementById('request-' + route.query.item)?.focus()
    }
  } catch (e) { error.value = e.offline ? e.message : T('supplement.refresh') }
}
onMounted(() => load(true))
onBeforeUnmount(() => { disposed = true; clearTimeout(timer) })

function edit(item, q) {
  editing.value = { action: item ? 'correct' : q ? 'convert' : 'add', item: item?.id || '', question: q?.id || '',
    label: item?.label || q?.label || '', kind: item?.kind || '', level: item?.level || '' }
}
async function save(fields, file) {
  if (busy.value || locked.value) return
  busy.value = true
  error.value = ''
  ++seq
  clearTimeout(timer)
  const body = { ...fields, expected_revision: sheet.value.revision, request_id: requestId() }
  try {
    let result
    if (file) {
      const data = new FormData()
      for (const k of ['request_id', 'expected_revision', 'item', 'library']) data.append(k, body[k])
      data.append('file', file)
      result = await api.upload(url + '/upload', data)
    } else result = await api.post(url, body)
    if (disposed) return
    if (fields.action === 'add' && route.query.version && !route.query.item) added.value = result.items.at(-1).id
    show(result)
    later.value = false
    editing.value = null
    if (route.query.question || route.query.item || (added.value && fields.action === 'choose')) router.replace({ hash: '#materials', query: {} })
  } catch (e) {
    error.value = e.offline ? e.message : e.status === 422 || e.message === 'invalid_format'
      ? T('supplement.invalid') : e.message === 'duplicate' ? T('supplement.duplicate') : reviewReason(e.message)
  } finally { busy.value = false }
}
</script>

<template>
  <section class="card supplement-panel" :aria-busy="busy">
    <SectionHead :title="$t('supplement.heading')">
      <button v-if="sheet && !locked" class="sm" :disabled="busy" @click="edit()">{{ $t('supplement.add') }}</button>
    </SectionHead>
    <div v-if="error" role="alert" class="callout warn">{{ error }}
      <button class="sm" @click="load()">{{ $t('deliveryReview.reload') }}</button>
    </div>
    <template v-if="sheet">
      <div aria-live="polite" class="t-secondary">
        <span v-if="sheet.items.length">{{ $t('supplement.progress', { done, total: sheet.items.length }) }} · </span>
        <span>{{ $t(canPrepare(sheet) ? 'supplement.ready' : 'supplement.' + sheet.phase) }}</span>
      </div>
      <p v-if="editing && $route.query.version && !$route.query.item">{{ $t('supplement.willUse') }}</p>
      <div v-if="sheet.posting_changed" class="callout warn">{{ $t('supplement.changed') }}</div>
      <form v-if="editing && !locked" class="editor" @submit.prevent="save(editing)">
        <label>{{ $t('supplement.label') }}<input v-model.trim="editing.label" required maxlength="400" /></label>
        <div class="actions">
          <label>{{ $t('supplement.type') }}
            <AaSelect v-model="editing.kind" :aria-label="$t('supplement.type')"><option value="">{{ $t('supplement.detect') }}</option>
              <option v-for="k in kinds" :key="k" :value="k">{{ $t('supplement.' + k) }}</option>
            </AaSelect>
          </label>
          <label>{{ $t('supplement.level') }}
            <AaSelect v-model="editing.level" :aria-label="$t('supplement.level')"><option value="">{{ $t('supplement.detect') }}</option>
              <option v-for="l in levels" :key="l" :value="l">{{ $t('supplement.' + l) }}</option>
            </AaSelect>
          </label>
        </div>
        <p v-if="editing.item" class="t-meta">{{ $t('supplement.reset') }}</p>
        <div class="actions">
          <button class="primary" :disabled="busy || !editing.label">{{ $t(editing.question ? 'supplement.convert' : 'application.save') }}</button>
          <button type="button" @click="editing = null">{{ $t('application.cancel') }}</button>
        </div>
      </form>
      <SupplementItem v-for="i in sheet.items" :key="i.id" :item="i" :history="sheet.history" :locked="locked"
        :busy="busy" :suggestion="(route.query.item || added) === i.id ? Number(route.query.version) : 0"
        @change="save" @edit="edit(i)" />
      <div v-if="legacy.length && !locked && !editing">
        <div v-for="q in legacy" :key="q.id" class="actions">
          {{ q.label }}
          <button class="sm ghost" @click="edit(null, q)">{{ $t('supplement.convert') }}</button>
        </div>
      </div>
      <RouterLink v-if="sheet.questions.length" :to="'/applications/' + aid + '#record'">
        {{ $t('supplement.counts', { questions: sheet.questions.filter(q => !q.pdf).length, pdf: sheet.questions.filter(q => q.pdf).length }) }}
      </RouterLink>
      <div v-if="sheet.items.length && !locked && sheet.phase !== 'prepared'">
        <p v-if="sheet.items.length > done">{{ $t('supplement.missing', { n: sheet.items.length - done }) }}</p>
        <p v-else class="t-primary">{{ $t('supplement.' + sheet.channel + 'Target') }} {{ sheet.channel === 'mail' ? '' : destination }}</p>
        <div class="actions">
          <button class="primary" :disabled="busy || !canPrepare(sheet) || !!editing" @click="save({ action: 'continue', input_id: inputId })">{{ $t(sheet.channel === 'mail' ? 'supplement.mailAction' : 'supplement.continue') }}</button>
          <button v-if="sheet.items.length > done" class="ghost" @click="later = true">{{ $t('supplement.waitingFile') }}</button>
        </div>
        <p v-if="later" role="status">{{ $t('supplement.later') }}</p>
        <p class="t-meta">{{ $t('supplement.noSend') }}</p>
      </div>
      <RouterLink v-if="sheet.phase === 'prepared'" :to="'/applications/' + aid + (sheet.channel === 'mail' ? '#mail' : '#record')">
        {{ $t(sheet.channel === 'mail' ? 'application.tab.mail' : 'application.tab.record') }}
      </RouterLink>
    </template>
  </section>
</template>

<style scoped>
.supplement-panel, .editor { display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); margin-bottom: 16px; }
.editor label { display: grid; gap: 4px; min-width: 0; }
.editor input { min-width: 0; width: 100%; }
.actions { flex-wrap: wrap; }
.supplement-panel { overflow-wrap: anywhere; }
.supplement-panel :deep(button) { max-width: 100%; white-space: normal; height: auto; min-height: var(--h-md); padding-block: 5px; }
.supplement-panel :deep(.section-head) { flex-wrap: wrap; }
.supplement-panel :deep(button.sm) { min-height: var(--h-sm); }
</style>
