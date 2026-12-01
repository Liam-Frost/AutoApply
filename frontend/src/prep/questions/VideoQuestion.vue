<script setup>
// A video-interview question, practised as the platforms run it: the question shows when the time to prepare starts,
// then the time to answer runs. The answer is written here, or given aloud (to a mirror, a recording of one's own) and
// said so, with notes on how it went. Nothing is recorded by this page and it has no controls that pretend to. The
// clock says itself aloud only at its start, a minute left, ten seconds left and its end; it never stops an answer.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { t as T } from '../../i18n/catalog'
import Icon from '../../components/Icon.vue'
import RichText from '../content/RichText.vue'
import { clockText, sayAt } from '../../prep'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Object, default: null },
  disabled: Boolean,
  solution: { type: Object, default: null },
  score: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])
const p = computed(() => props.question.payload || {})
const prepSec = computed(() => Math.max(0, Math.round(Number(p.value.prep_seconds) || 30)))
const answerSec = computed(() => Math.max(10, Math.round(Number(p.value.answer_seconds) || 90)))
const r = computed(() => props.modelValue || { text: '', aloud: false, prep_used: 0, answer_used: 0 })
const set = (patch) => emit('update:modelValue', { ...r.value, ...patch })

// idle | prep | answer | over. (An answer already written or sent starts "over": the question is shown, the clock is not.)
const started = computed(() => !!String(r.value.text || '').trim() || r.value.aloud || props.disabled || (r.value.answer_used || 0) > 0)
const phase = ref(started.value ? 'over' : 'idle')
watch(() => props.question.id, () => { stop(); phase.value = started.value ? 'over' : 'idle' })
const left = ref(0)
const total = ref(0)
const said = ref('')
let timer = null, endAt = 0, phaseFrom = 0
function begin(ph, seconds) {
  clearInterval(timer)
  phase.value = ph
  total.value = left.value = seconds
  phaseFrom = Date.now()
  endAt = phaseFrom + seconds * 1000
  said.value = T('prep.say.' + (ph === 'prep' ? 'prep_' : '') + 'start', { t: clockText(seconds) })
  timer = setInterval(tick, 250)
}
function tick() {
  const now = Math.max(0, Math.ceil((endAt - Date.now()) / 1000))
  if (now === left.value) return
  left.value = now
  const moment = sayAt(now, total.value)
  if (moment && moment !== 'start') said.value = T('prep.say.' + (phase.value === 'prep' ? 'prep_' : '') + moment, { t: clockText(now) })
  if (now > 0) return
  if (phase.value === 'prep') { set({ prep_used: prepSec.value }); return begin('answer', answerSec.value) }
  finishAnswer()
}
function start() { prepSec.value > 0 ? begin('prep', prepSec.value) : begin('answer', answerSec.value) }
function answerNow() { set({ prep_used: Math.round((Date.now() - phaseFrom) / 1000) }); begin('answer', answerSec.value) }
function finishAnswer() {
  const used = Math.min(answerSec.value, Math.round((Date.now() - phaseFrom) / 1000))
  stop()
  phase.value = 'over'
  set({ answer_used: used })
}
function stop() { clearInterval(timer); timer = null }
onBeforeUnmount(stop)
const showQuestion = computed(() => phase.value !== 'idle')
</script>

<template>
  <div class="q-video">
    <div class="q-video-clock" :class="phase">
      <template v-if="phase === 'idle'">
        <div class="grow">
          <div class="t-primary">{{ $t('prep.q.video.ready') }}</div>
          <div class="t-secondary">{{ $t('prep.q.video.times', { prep: clockText(prepSec), answer: clockText(answerSec) }) }}</div>
        </div>
        <button type="button" class="primary" :disabled="disabled" @click="start"><Icon name="play" />{{ $t('prep.q.video.start') }}</button>
      </template>
      <template v-else-if="phase === 'prep' || phase === 'answer'">
        <span class="q-clock-face num" :class="{ low: left <= 10 }" aria-hidden="true">{{ clockText(left) }}</span>
        <span class="grow t-secondary">{{ phase === 'prep' ? $t('prep.q.video.preparing') : $t('prep.q.video.answering') }}</span>
        <button v-if="phase === 'prep'" type="button" class="sm" @click="answerNow">{{ $t('prep.clock.skipPrep') }}</button>
        <button v-else type="button" class="sm" @click="finishAnswer"><Icon name="check" />{{ $t('prep.q.video.done') }}</button>
      </template>
      <template v-else>
        <span class="grow t-secondary">{{ r.answer_used ? $t('prep.q.video.used', { t: clockText(r.answer_used), of: clockText(answerSec) }) : $t('prep.q.video.over') }}</span>
        <button v-if="!disabled" type="button" class="sm ghost" @click="start"><Icon name="refresh" />{{ $t('prep.clock.again') }}</button>
      </template>
      <span class="sr-only" role="status" aria-live="polite">{{ said }}</span>
    </div>

    <template v-if="showQuestion">
      <div class="q-video-prompt"><RichText :text="question.prompt || ''" /></div>
      <label class="q-aloud"><input type="checkbox" :checked="!!r.aloud" :disabled="disabled" @change="set({ aloud: $event.target.checked })" />{{ $t('prep.q.video.aloud') }}</label>
      <textarea class="prose q-answer" rows="8" maxlength="20000" :value="r.text || ''" :readonly="disabled" :aria-label="r.aloud ? $t('prep.q.video.notes') : $t('prep.q.yourAnswer')"
        :placeholder="r.aloud ? $t('prep.q.video.notesHint') : $t('prep.q.video.textHint')" @input="set({ text: $event.target.value })"></textarea>
    </template>
    <p v-else class="t-meta">{{ $t('prep.q.video.hidden') }}</p>

    <slot name="feedback" />

    <div v-if="solution" class="q-reference">
      <div class="q-ref-title">{{ $t('prep.q.reference') }}</div>
      <div v-if="(solution.points || []).length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.points') }}</div>
        <ul class="q-list"><li v-for="(x, i) in solution.points" :key="i"><RichText :text="x" inline /></li></ul></div>
      <div v-if="solution.outline" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.outline') }}</div><RichText :text="solution.outline" /></div>
      <div v-if="(solution.follow_ups || []).length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.followUps') }}</div>
        <ul class="q-list"><li v-for="(x, i) in solution.follow_ups" :key="i"><RichText :text="x" inline /></li></ul></div>
      <p class="t-meta">{{ $t('prep.q.refByModel') }}</p>
    </div>
  </div>
</template>
