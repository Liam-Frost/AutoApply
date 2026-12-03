<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api'
import DataState from '../../components/DataState.vue'
import FormError from '../../components/FormError.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import Status from '../../components/Status.vue'
import Trunc from '../../components/Trunc.vue'
import { dataState, useRefresh } from '../../data'
import { t as T } from '../../i18n/catalog'
import { ask, run, toast } from '../../ui'

const props = defineProps({ sessionId: { type: Number, required: true }, planItemId: { type: String, default: '' } })
const emit = defineEmits(['close', 'changed'])
const stories = ref([])
const questions = ref([])
const draft = ref(null)
const taskId = ref(null)
const outcome = ref(null)
const questionKey = ref('')
const variants = ref(null)
const variant = ref('concise')
const pending = computed(() => taskId.value !== null)
const fields = ['situation', 'task', 'action', 'result']
const { st, load } = dataState(async () => {
  const [bank, related] = await Promise.all([
    api.get('/preparation/stories'),
    api.get(`/preparation/sessions/${props.sessionId}/story-questions`),
  ])
  stories.value = bank
  questions.value = related
})
onMounted(load)
useRefresh(pollTask, { every: 3000, when: () => pending.value })

const edit = (story = {}) => {
  draft.value = { ...story, title: story.title || '', competenciesText: (story.competencies || []).join('\n'),
    question_keys: [...(story.question_keys || [])], reusable: story.reusable !== false }
  variants.value = null
  questionKey.value = ''
}
const select = () => { draft.value = null }
async function pollTask() {
  const id = taskId.value
  if (id === null) return
  const result = await api.get(`/tasks?task_id=${id}`).catch(() => null)
  if (!result || taskId.value !== id) return
  const [task] = result
  if (task && !['done', 'failed', 'cancelled'].includes(task.status)) return
  taskId.value = null
  if (task?.status === 'done') {
    const count = task.result?.story_ids?.length || 0
    outcome.value = count ? { key: 'draftsReady', params: { n: count }, tone: 'ok' } : { key: 'noDrafts', tone: 'info' }
    await load()
  } else {
    outcome.value = { key: task?.status === 'cancelled' ? 'cancelled' : 'draftFailed', tone: task?.status === 'cancelled' ? 'info' : 'bad',
      detail: task?.error || '' }
  }
}
async function generate() {
  const result = await run(() => api.post(`/preparation/sessions/${props.sessionId}/stories/generate`), T('prep.story.queued'), null, { form: 'prep-story' })
  if (result) {
    outcome.value = null
    taskId.value = result.task_id
    await pollTask()
  }
}
async function save(confirmed) {
  const row = draft.value
  const body = {
    title: row.title.trim(),
    ...Object.fromEntries(fields.map((field) => [field, row[field] || ''])),
    competencies: row.competenciesText.split('\n').map((s) => s.trim()).filter(Boolean),
    question_keys: row.question_keys,
    reusable: row.reusable,
  }
  const saved = await run(() => row.id
    ? api.patch(`/preparation/stories/${row.id}`, { ...body, revision: row.revision, confirmed: confirmed || undefined, session_id: props.sessionId, plan_item_id: props.planItemId || undefined })
    : api.post('/preparation/stories', body), T('prep.story.saved'), null, { form: 'prep-story' })
  if (!saved) return
  edit(saved)
  await load()
  emit('changed')
}
async function confirm() {
  if (await ask(T('prep.story.confirmAsk'), { ok: T('prep.story.confirm') })) await save(true)
}
const complete = (row) => row?.title.trim() && fields.every((f) => row[f]?.trim())
const factsChanged = computed(() => {
  const saved = stories.value.find((story) => story.id === draft.value?.id)
  return !!saved && ['title', ...fields].some((field) => (draft.value[field] || '').trim() !== (saved[field] || '').trim())
})
const needsConfirm = computed(() => draft.value?.id && (!draft.value.confirmed_at || factsChanged.value || props.planItemId))
const attachable = computed(() => questions.value.filter((q) => q.local && !draft.value?.question_keys.includes(q.key)))
const questionTitle = (key) => questions.value.find((q) => q.key === key)?.title || T('prep.story.questionUnavailable')
function attachQuestion(key) {
  if (key && !draft.value.question_keys.includes(key)) draft.value.question_keys.push(key)
  questionKey.value = ''
}
function detachQuestion(key) {
  draft.value.question_keys = draft.value.question_keys.filter((x) => x !== key)
}
function sourceKey(source) {
  const type = String(source || '').split(':')[0]
  return ['profile', 'stories', 'resume', 'debrief'].includes(type) ? type : 'other'
}
async function makeVariants() {
  const id = draft.value?.id
  const result = await run(() => api.post(`/preparation/stories/${id}/answer-variants`), '', null, { form: 'prep-story' })
  if (result && draft.value?.id === id) variants.value = result
}
async function copyVariant() {
  try {
    await navigator.clipboard.writeText(variants.value[variant.value])
    toast(T('prep.content.copied'))
  } catch {
    toast(T('prep.content.copyFailed'), 'bad')
  }
}
</script>

<template>
  <SideDrawer :title="$t(draft ? 'prep.story.editor' : 'prep.story.bank')" :back="draft ? $t('prep.story.bank') : ''" :wide="false" @back="select" @close="emit('close')">
    <div v-if="draft" class="stack">
      <form id="prep-story-editor" class="fields" @submit.prevent="save(false)">
        <label class="f all">{{ $t('prep.story.title') }}<input v-model="draft.title" maxlength="180" required /></label>
        <label v-for="field in fields" :key="field" class="f span2">{{ $t('prep.story.' + field) }}<textarea v-model="draft[field]" class="prose" rows="3" maxlength="4000"></textarea></label>
        <label class="f all">{{ $t('prep.story.competencies') }}<textarea v-model="draft.competenciesText" class="prose" rows="2" :placeholder="$t('prep.story.onePerLine')"></textarea></label>
        <label class="check span2"><input v-model="draft.reusable" type="checkbox" />{{ $t('prep.story.reusable') }}</label>
      </form>
      <details v-if="draft.sources?.length" class="tech">
        <summary>{{ $t('prep.story.sources') }}</summary>
        <dl>
          <template v-for="source in draft.sources" :key="source.field">
            <dt>{{ $t('prep.story.' + source.field) }} · {{ $t('prep.story.source.' + sourceKey(source.source)) }}</dt>
            <dd data-notr>{{ source.quote }}</dd>
          </template>
        </dl>
      </details>
      <section v-if="attachable.length || draft.question_keys.length" class="stack">
        <h4>{{ $t('prep.story.questions') }}</h4>
        <div v-if="draft.question_keys.length" class="rows tight">
          <div v-for="key in draft.question_keys" :key="key" class="r">
            <Trunc class="grow" :text="questionTitle(key)" data-notr />
            <button type="button" class="sm ghost" @click="detachQuestion(key)">{{ $t('prep.story.unlink') }}</button>
          </div>
        </div>
        <div v-if="attachable.length && draft.question_keys.length < 30" class="fields">
          <label class="f all">
            {{ $t('prep.story.linkQuestion') }}
            <AaSelect :model-value="questionKey" @update:model-value="attachQuestion">
              <option disabled value="">{{ $t('prep.story.chooseQuestion') }}</option>
              <option v-for="q in attachable" :key="q.key" :value="q.key" data-notr>{{ q.title }}</option>
            </AaSelect>
          </label>
        </div>
      </section>
      <section v-if="draft.confirmed_at && !factsChanged" class="stack">
        <h4>{{ $t('prep.story.answerVariants') }}</h4>
        <div v-if="!variants" class="actions">
          <button class="sm" type="button" @click="makeVariants">{{ $t('prep.story.draftAnswers') }}</button>
        </div>
        <template v-else>
          <label class="f">{{ $t('prep.story.answerLength') }}
            <AaSelect v-model="variant">
              <option value="concise">{{ $t('prep.story.concise') }}</option>
              <option value="full">{{ $t('prep.story.full') }}</option>
            </AaSelect>
          </label>
          <textarea class="prose" readonly rows="5" :value="variants[variant]" :aria-label="$t('prep.story.answerText')" />
          <div class="actions">
            <button class="sm" type="button" @click="copyVariant">{{ $t('prep.story.copyAnswer') }}</button>
          </div>
        </template>
      </section>
    </div>
    <template v-else>
      <DataState :s="st" :what="$t('prep.story.bank')" @retry="load" />
      <Status v-if="pending" tone="info" :label="$t('prep.story.queued')" />
      <template v-else-if="outcome">
        <Status :tone="outcome.tone" :label="$t('prep.story.' + outcome.key, outcome.params || {}, outcome.params?.n)" />
        <details v-if="outcome.detail" class="tech"><summary>{{ $t('prep.story.generationDetails') }}</summary><p data-notr>{{ outcome.detail }}</p></details>
      </template>
      <p v-else-if="st.at && !stories.length" class="hint">{{ $t('prep.story.none') }}</p>
      <div class="rows tight">
        <div v-for="story in stories" :key="story.id" class="r">
          <Trunc class="grow" :text="story.title" data-notr />
          <Status v-if="story.confirmed_at" tone="ok" :label="$t('prep.story.confirmed')" />
          <button class="sm ghost" @click="edit(story)">{{ $t('prep.story.open') }}</button>
        </div>
      </div>
    </template>
    <FormError name="prep-story" />
    <template #footer>
      <template v-if="draft">
        <button type="submit" form="prep-story-editor" :class="{ primary: !needsConfirm }">{{ $t('common.save') }}</button>
        <button v-if="needsConfirm" type="button" class="primary" :disabled="!complete(draft)" @click="confirm">{{ $t('prep.story.confirm') }}</button>
      </template>
      <template v-else>
        <button @click="edit()">{{ $t('prep.story.new') }}</button>
        <button class="primary" :disabled="pending" @click="generate">{{ $t('prep.story.generate') }}</button>
      </template>
    </template>
  </SideDrawer>
</template>
