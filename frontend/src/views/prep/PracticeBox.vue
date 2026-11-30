<script setup>
import { t as T } from '../../i18n/catalog'
// Practising one question: from a piece of material or freely; as text, timed, or video-style (a time to prepare,
// then a time to answer - practised as timed text, or recorded elsewhere and the time noted). The clock counts down
// and says so aloud only at its start, a minute left, ten seconds left and its end; it never stops the answer from
// being sent. The answer is saved even when the feedback cannot be written now.
import { computed, inject, onBeforeUnmount, ref } from 'vue'
import { api } from '../../api'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import { useUnsaved } from '../../dirty'
import { clockText, MODES, sayAt } from '../../prep'
import { run } from '../../ui'

const props = defineProps({ artifact: { type: Object, default: null } })
const emit = defineEmits(['clear'])
const ctx = inject('prep')
const question = ref('')
const answer = ref('')
const mode = ref(props.artifact && props.artifact.kind === 'va_guide' ? 'va' : 'text')
const minutes = ref(5)            // timed: the time to answer
const prepSec = ref(30)           // video-style: the time to prepare
const answerSec = ref(90)         // video-style: the time to answer
const qBox = ref(null)
defineExpose({ focus: () => qBox.value && qBox.value.focus() })

// --- the clock -------------------------------------------------------------------------------------------------------------
const phase = ref('idle')         // idle | prep | answer | over
const left = ref(0)
const total = ref(0)
const said = ref('')              // what the polite live region says (only at the moments above)
let timer = null
let startedAt = null
let answerFrom = null
const tickOnce = () => {
  left.value = Math.max(0, left.value - 1)
  const moment = sayAt(left.value, total.value)
  if (moment) said.value = T('prep.say.' + (phase.value === 'prep' ? 'prep_' : '') + moment, { t: clockText(left.value) })
  if (left.value > 0) return
  if (phase.value === 'prep') return begin('answer', answerSec.value)
  phase.value = 'over'
  clearInterval(timer)
}
function begin(p, seconds) {
  clearInterval(timer)
  phase.value = p
  total.value = left.value = Math.max(1, Math.round(seconds))
  if (p === 'answer') answerFrom = Date.now()
  said.value = T('prep.say.' + (p === 'prep' ? 'prep_' : '') + 'start', { t: clockText(left.value) })
  timer = setInterval(tickOnce, 1000)
}
function start() {
  startedAt = new Date()
  if (mode.value === 'va') begin('prep', prepSec.value)
  else begin('answer', minutes.value * 60)
}
function stopClock() { clearInterval(timer); timer = null }
onBeforeUnmount(stopClock)
const timedMode = computed(() => mode.value !== 'text')
const allowed = computed(() => (mode.value === 'timed' ? Math.round(minutes.value * 60) : mode.value === 'va' ? Math.round(answerSec.value) : null))

// --- sending -------------------------------------------------------------------------------------------------------------
// (a video-style answer may be recorded elsewhere: saved without text, with the time it took)
const ready = computed(() => !!question.value.trim() && (!!answer.value.trim() || mode.value === 'va'))
const dirty = () => !!answer.value.trim()
async function submit() {
  const used = answerFrom ? Math.round((Date.now() - answerFrom) / 1000) : null
  const body = { question: question.value.trim(), answer: answer.value, mode: mode.value,
    ...(props.artifact ? { artifact_id: props.artifact.id } : {}), ...(allowed.value ? { seconds_allowed: allowed.value } : {}),
    ...(used !== null ? { seconds_used: Math.min(used, 24 * 3600) } : {}), ...(startedAt ? { started_at: startedAt.toISOString().slice(0, 19) } : {}) }
  const r = await run(() => api.post(`/preparation/sessions/${ctx.id}/attempts`, body), T('prep.practice.saved'), ctx.load, { form: 'prep-practice' })
  if (!r || !r.attempt) return false      // (refused: what was typed stays here, the reason beside the button)
  const id = r.attempt.id
  if (answer.value.trim()) ctx.expect('eval-' + id, T('prep.wait.evaluation'), (d) => (d.attempts || []).some((x) => x.id === id && x.evaluation), r.task_id)
  stopClock()
  phase.value = 'idle'
  answer.value = ''
  answerFrom = startedAt = null
  return true
}
useUnsaved({ id: 'prep-practice', label: T('prep.practice.title'), dirty, save: submit, discard: () => { answer.value = '' }, scope: '/preparation/sessions/' + ctx.id + '/materials' })
</script>

<template>
  <form class="prep-practice" @submit.prevent="submit">
    <div v-if="artifact" class="prep-from t-secondary"><Icon name="file" /><span class="grow">{{ $t('prep.practice.from', { title: artifact.title }) }}</span>
      <button type="button" class="ghost sm" @click="emit('clear')">{{ $t('prep.practice.freely') }}</button></div>
    <div class="fields">
      <label class="f all">{{ $t('prep.practice.question') }}<textarea ref="qBox" v-model="question" class="prose" rows="2" maxlength="4000" :placeholder="artifact ? $t('prep.practice.questionFromHint') : $t('prep.practice.questionHint')"></textarea></label>
    </div>
    <div class="prep-mode-line">
      <div class="seg" role="group" :aria-label="$t('prep.practice.mode')">
        <button v-for="m in MODES" :key="m" type="button" :class="{ on: mode === m }" :aria-pressed="mode === m" :disabled="phase === 'prep' || phase === 'answer'" @click="mode = m">{{ $t('prep.mode.' + m) }}</button>
      </div>
      <label v-if="mode === 'timed'" class="prep-num">{{ $t('prep.practice.minutes') }}<input v-model.number="minutes" class="w-num" type="number" min="1" max="120" :disabled="phase !== 'idle' && phase !== 'over'" /></label>
      <template v-if="mode === 'va'">
        <label class="prep-num">{{ $t('prep.practice.prepSeconds') }}<input v-model.number="prepSec" class="w-num" type="number" min="0" max="600" step="5" :disabled="phase !== 'idle' && phase !== 'over'" /></label>
        <label class="prep-num">{{ $t('prep.practice.answerSeconds') }}<input v-model.number="answerSec" class="w-num" type="number" min="10" max="1800" step="10" :disabled="phase !== 'idle' && phase !== 'over'" /></label>
      </template>
    </div>
    <p v-if="mode === 'va'" class="hint">{{ $t('prep.practice.vaHint') }}</p>

    <div v-if="timedMode" class="prep-clock">
      <template v-if="phase === 'idle' || phase === 'over'">
        <button type="button" @click="start"><Icon name="play" />{{ phase === 'over' ? $t('prep.clock.again') : $t('prep.clock.start') }}</button>
        <span v-if="phase === 'over'" class="t-secondary">{{ $t('prep.clock.over') }}</span>
      </template>
      <template v-else>
        <span class="prep-clock-face num" :class="{ low: left <= 10 }" aria-hidden="true">{{ clockText(left) }}</span>
        <span class="t-secondary">{{ phase === 'prep' ? $t('prep.clock.preparing') : $t('prep.clock.answering') }}</span>
        <button v-if="phase === 'prep'" type="button" class="sm" @click="begin('answer', answerSec)">{{ $t('prep.clock.skipPrep') }}</button>
        <button type="button" class="sm ghost" @click="stopClock(); phase = 'idle'">{{ $t('prep.clock.stop') }}</button>
      </template>
      <span class="sr-only" role="status" aria-live="polite">{{ said }}</span>
    </div>

    <div class="fields">
      <label class="f all">{{ $t('prep.practice.answer') }}<textarea v-model="answer" class="prose" rows="7" maxlength="20000" :placeholder="mode === 'va' ? $t('prep.practice.answerVaHint') : $t('prep.practice.answerHint')"></textarea></label>
    </div>
    <FormError name="prep-practice" />
    <div class="actions form-acts">
      <span class="hint grow">{{ $t('prep.practice.keptHint') }}</span>
      <button type="submit" :disabled="!ready"><Icon name="send" />{{ $t('prep.practice.submit') }}</button>
    </div>
  </form>
</template>
