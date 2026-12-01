<script setup>
// What was said about one answer, in the renderer's feedback slot: the program's score of a question with a fixed answer;
// for the others the AI's evaluation (code and SQL: a review of the text - never "tests passed", the code was not run)
// and where it stands - being written (the page asks again until it is there), failed (the answer is kept; ask again),
// or held back until the end of a mock. And the analysis of a mistake, when one was asked for.
import { computed } from 'vue'
import Icon from '../../components/Icon.vue'
import RichText from '../content/RichText.vue'
import { evalState, isDeterministic, REVIEWED } from './logic'

const props = defineProps({
  question: { type: Object, required: true },
  attempt: { type: Object, default: null },
  reveal: Boolean,           // the result may be shown (learning, or a finished practice)
  held: Boolean,             // a mock under way: saved, said nothing about
  timedOut: Boolean,         // the page waited long and nothing came
  expecting: Boolean,
  failed: Boolean,           // its evaluation task ended without an evaluation        // the page has just sent it and waits for the evaluation (before the server says it is queued)
})
const emit = defineEmits(['retry'])
// (an answer given aloud and not written has nothing for the AI to judge: the server asks it nothing)
const hasText = computed(() => !!String((props.attempt && props.attempt.answer) || '').trim() || !!props.attempt?.evaluation)
const det = computed(() => isDeterministic(props.question.qtype))
const reviewed = computed(() => REVIEWED.includes(props.question.qtype))
const score = computed(() => (props.attempt && props.attempt.score) || null)
const ev = computed(() => (props.attempt && props.attempt.evaluation && props.attempt.evaluation.by !== 'self' ? props.attempt.evaluation : null))
const state = computed(() => {
  const s = evalState(props.attempt)
  if (s !== 'done' && props.failed) return 'failed'
  if (s === 'waiting' && props.timedOut) return 'failed'
  return s === 'none' && props.expecting ? 'waiting' : s
})
const list = (v) => (Array.isArray(v) ? v.map((x) => (typeof x === 'string' ? { text: x } : { text: x.point || x.text || '', quote: x.quote || '', note: x.feedback || x.note || '' })).filter((x) => x.text) : [])
// The evaluation as covered / missing / suggestions: in those words where the evaluation gives them, else from its
// points (a point with a quote of the answer is covered; one without is not shown in it).
const covered = computed(() => (ev.value ? (ev.value.covered ? list(ev.value.covered) : list((ev.value.items || []).filter((x) => x.quote))) : []))
const missing = computed(() => (ev.value ? (ev.value.missing ? list(ev.value.missing) : list((ev.value.items || []).filter((x) => !x.quote))) : []))
const suggestions = computed(() => (ev.value ? list(ev.value.suggestions || ev.value.improvements || []) : []))
const analysis = computed(() => {
  const a = ev.value && ev.value.assist
  if (!a) return []
  return (Array.isArray(a) ? a : [a]).map((x) => (typeof x === 'string' ? x : x.text || '')).filter(Boolean)
})
// (a multiple choice scores only the exact set; how much of it was right is in its detail)
const partial = computed(() => !!score.value && score.value.correct === false && (Number(score.value.points) > 0 || Number(score.value.detail && score.value.detail.partial) > 0))
</script>

<template>
  <div v-if="attempt" class="q-feedback">
    <!-- a question with a fixed answer: the program's own score -->
    <template v-if="det">
      <div v-if="held" class="q-fb-line t-secondary"><Icon name="check" />{{ $t('prep.practice.savedHeld') }}</div>
      <div v-else-if="reveal && score" class="q-fb-line q-score" :class="score.correct ? 'ok' : partial ? 'warn' : 'bad'">
        <Icon :name="score.correct ? 'check' : 'x'" />
        <b>{{ score.correct ? $t('prep.q.score.correct') : partial ? $t('prep.q.score.partial') : $t('prep.q.score.wrong') }}</b>
        <span class="t-secondary">{{ $t('prep.q.score.points', { n: score.points, max: score.max }) }}</span>
        <span class="t-meta">{{ $t('prep.q.score.byProgram') }}</span>
      </div>
    </template>
    <!-- code, SQL and answers in words: the AI's word -->
    <template v-else>
      <div v-if="held" class="q-fb-line t-secondary"><Icon name="check" />{{ $t('prep.practice.savedHeldAi') }}</div>
      <div v-else-if="!hasText" class="q-fb-line t-secondary">{{ $t('prep.q.eval.spoken') }}</div>
      <div v-else-if="state === 'waiting'" class="q-fb-line t-secondary" role="status"><span class="spin" aria-hidden="true"></span>{{ reviewed ? $t('prep.q.eval.reviewing') : $t('prep.q.eval.evaluating') }}</div>
      <div v-else-if="state === 'failed'" class="callout warn q-fb-fail" role="alert"><Icon name="alert" />
        <div class="grow"><b>{{ $t('prep.q.eval.failed') }}</b><div class="small">{{ (attempt && attempt.evaluation_error) || $t('prep.q.eval.failedKept') }}</div></div>
        <button type="button" class="sm" @click="emit('retry')"><Icon name="refresh" />{{ $t('prep.q.eval.retry') }}</button>
      </div>
      <div v-else-if="state === 'none' && reveal" class="q-fb-line t-secondary">{{ $t('prep.q.eval.none') }}
        <button type="button" class="sm ghost" @click="emit('retry')"><Icon name="refresh" />{{ $t('prep.q.eval.ask') }}</button></div>
      <section v-if="ev && !held" class="q-eval" :aria-label="reviewed ? $t('prep.q.eval.reviewTitle') : $t('prep.q.eval.title')">
        <div class="q-eval-head">
          <Icon name="bot" /><b>{{ reviewed ? $t('prep.q.eval.reviewTitle') : $t('prep.q.eval.title') }}</b>
          <span v-if="reviewed" class="tag warn">{{ $t('prep.q.eval.notRun') }}</span>
        </div>
        <RichText v-if="ev.summary" :text="ev.summary" />
        <div v-if="covered.length" class="q-eval-part ok"><div class="q-given-head"><Icon name="check" />{{ $t('prep.q.eval.covered') }}</div>
          <ul class="q-list"><li v-for="(x, i) in covered" :key="i"><RichText :text="x.text" inline /><blockquote v-if="x.quote" class="prep-quote" data-notr>{{ x.quote }}</blockquote><div v-if="x.note" class="t-secondary" data-notr>{{ x.note }}</div></li></ul></div>
        <div v-if="missing.length" class="q-eval-part bad"><div class="q-given-head"><Icon name="x" />{{ $t('prep.q.eval.missing') }}</div>
          <ul class="q-list"><li v-for="(x, i) in missing" :key="i"><RichText :text="x.text" inline /><div v-if="x.note" class="t-secondary" data-notr>{{ x.note }}</div></li></ul></div>
        <div v-if="suggestions.length" class="q-eval-part"><div class="q-given-head"><Icon name="edit" />{{ $t('prep.q.eval.suggestions') }}</div>
          <ul class="q-list"><li v-for="(x, i) in suggestions" :key="i"><RichText :text="x.text" inline /></li></ul></div>
        <p class="t-meta">{{ ev.limits || (reviewed ? $t('prep.q.eval.reviewLimits') : $t('prep.att.modelLimits')) }}</p>
      </section>
    </template>
    <section v-if="analysis.length && !held" class="q-eval q-analysis" :aria-label="$t('prep.practice.assist.analyseTitle')">
      <div class="q-eval-head"><Icon name="search" /><b>{{ $t('prep.practice.assist.analyseTitle') }}</b></div>
      <RichText v-for="(x, i) in analysis" :key="i" :text="x" />
    </section>
  </div>
</template>
