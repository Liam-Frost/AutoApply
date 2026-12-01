<script setup>
// A question answered in words (technical, behavioural, a project in depth, system design, a case, an open one): what
// the question gives to go on (context, requirements, constraints), a proper place to write, and - for a behavioural or
// project question - a STAR helper that can be switched on: four parts (Situation, Task, Action, Result) that make up
// the answer. The AI's evaluation is drawn by the page in the `feedback` slot; once the reference is known it is shown
// under it: the points a good answer covers, an outline, a model answer where there is one, follow-up questions and
// pitfalls.
import { computed, ref, watch } from 'vue'
import { t as T } from '../../i18n/catalog'
import Icon from '../../components/Icon.vue'
import RichText from '../content/RichText.vue'
import { STAR_TYPES, starText, wordCount } from './logic'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Object, default: null },
  disabled: Boolean,
  solution: { type: Object, default: null },
  score: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])
const p = computed(() => props.question.payload || {})
const r = computed(() => props.modelValue || { text: '' })
const starOffered = computed(() => STAR_TYPES.includes(props.question.qtype) || !!p.value.star)
const starOn = ref(!!(props.modelValue && props.modelValue.star))
watch(() => props.question.id, () => { starOn.value = !!(props.modelValue && props.modelValue.star) })
const PARTS = ['s', 't', 'a', 'r']
const labels = () => Object.fromEntries(PARTS.map((k) => [k, T('prep.q.star.' + k)]))
function setText(v) { emit('update:modelValue', { ...r.value, text: v }) }
function setPart(k, v) {
  const star = { s: '', t: '', a: '', r: '', ...(r.value.star || {}), [k]: v }
  emit('update:modelValue', { ...r.value, star, text: starText(star, labels()) })
}
// Switching the helper on keeps what was written: it starts as the Situation when the parts are empty. Switching it off
// keeps the composed text and drops the parts.
function toggleStar() {
  if (!starOn.value) {
    const star = r.value.star || { s: r.value.text || '', t: '', a: '', r: '' }
    emit('update:modelValue', { ...r.value, star, text: starText(star, labels()) })
  } else {
    const { star, ...rest } = r.value
    emit('update:modelValue', rest)
  }
  starOn.value = !starOn.value
}
const words = computed(() => wordCount(r.value.text))
const listOf = (v) => (Array.isArray(v) ? v.filter((x) => String(x || '').trim()) : [])
</script>

<template>
  <div class="q-open">
    <div v-if="p.context || listOf(p.requirements).length || listOf(p.constraints).length" class="q-given">
      <div v-if="p.context" class="q-given-part"><div class="q-given-head">{{ $t('prep.q.context') }}</div><RichText :text="p.context" /></div>
      <div v-if="listOf(p.requirements).length" class="q-given-part"><div class="q-given-head">{{ $t('prep.q.requirements') }}</div>
        <ul class="q-list"><li v-for="(x, i) in listOf(p.requirements)" :key="i"><RichText :text="x" inline /></li></ul></div>
      <div v-if="listOf(p.constraints).length" class="q-given-part"><div class="q-given-head">{{ $t('prep.q.constraints') }}</div>
        <ul class="q-list"><li v-for="(x, i) in listOf(p.constraints)" :key="i"><RichText :text="x" inline /></li></ul></div>
    </div>

    <div class="q-answer-head">
      <span class="q-answer-label">{{ $t('prep.q.yourAnswer') }}</span>
      <span class="grow"></span>
      <button v-if="starOffered && !disabled" type="button" class="sm ghost" :aria-pressed="starOn" @click="toggleStar"><Icon name="clipboard" />{{ starOn ? $t('prep.q.star.off') : $t('prep.q.star.on') }}</button>
    </div>
    <div v-if="starOn && !disabled" class="q-star">
      <label v-for="k in PARTS" :key="k" class="q-star-part">
        <span class="q-star-name"><b>{{ $t('prep.q.star.' + k) }}</b> <span class="t-meta">{{ $t('prep.q.star.' + k + 'Hint') }}</span></span>
        <textarea class="prose" rows="3" maxlength="6000" :value="(r.star || {})[k] || ''" @input="setPart(k, $event.target.value)"></textarea>
      </label>
      <p class="t-meta">{{ $t('prep.q.star.composed') }}</p>
    </div>
    <textarea v-else class="prose q-answer" rows="10" maxlength="20000" :value="r.text || ''" :readonly="disabled" :aria-label="$t('prep.q.yourAnswer')"
      :placeholder="$t('prep.q.answerHint')" @input="setText($event.target.value)"></textarea>
    <div class="q-answer-foot t-meta"><span>{{ $t('prep.q.words', { n: words }, words) }}</span></div>

    <slot name="feedback" />

    <div v-if="solution" class="q-reference">
      <div class="q-ref-title">{{ $t('prep.q.reference') }}</div>
      <div v-if="listOf(solution.points).length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.points') }}</div>
        <ul class="q-list"><li v-for="(x, i) in listOf(solution.points)" :key="i"><RichText :text="x" inline /></li></ul></div>
      <div v-if="solution.outline" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.outline') }}</div><RichText :text="solution.outline" /></div>
      <details v-if="solution.model_answer" class="q-ref-part tech"><summary>{{ $t('prep.q.modelAnswer') }}</summary><RichText :text="solution.model_answer" /></details>
      <div v-if="listOf(solution.follow_ups).length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.followUps') }}</div>
        <ul class="q-list"><li v-for="(x, i) in listOf(solution.follow_ups)" :key="i"><RichText :text="x" inline /></li></ul></div>
      <div v-if="listOf(solution.pitfalls).length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.pitfalls') }}</div>
        <ul class="q-list"><li v-for="(x, i) in listOf(solution.pitfalls)" :key="i"><RichText :text="x" inline /></li></ul></div>
      <p class="t-meta">{{ $t('prep.q.refByModel') }}</p>
    </div>
  </div>
</template>
