<script setup>
// A coding question, laid out as a coding workspace: on a wide screen the problem on the left (what to do, the input
// and the output, examples, constraints) and the editor on the right, with the languages the question offers and its
// starter code; the code written in each language is kept when another is chosen. Under it the page's feedback bar.
// Nothing is ever run: the feedback is an AI review of the code as text. Once the reference is known: the approach, the
// reference solution in each language, its time and space complexity, the reference tests as a table.
import { computed, ref, watch } from 'vue'
import Icon from '../../components/Icon.vue'
import RichText from '../content/RichText.vue'
import CodeEditor from './CodeEditor.vue'
import GridTable from './GridTable.vue'
import { switchLanguage } from './logic'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Object, default: null },
  disabled: Boolean,
  solution: { type: Object, default: null },
  score: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])
const p = computed(() => props.question.payload || {})
const languages = computed(() => (p.value.languages || []).map(String).filter(Boolean))
const r = computed(() => props.modelValue || { language: languages.value[0] || '', code: '' })
const lang = computed(() => r.value.language || languages.value[0] || '')
function setLang(v) { if (v !== lang.value) emit('update:modelValue', { ...switchLanguage(r.value, v, p.value) }) }
function setCode(v) { emit('update:modelValue', { ...r.value, language: lang.value, code: v }) }
const starter = computed(() => String((p.value.starter || {})[lang.value] || ''))
const canReset = computed(() => !props.disabled && starter.value && r.value.code !== starter.value)
function reset() { setCode(starter.value) }
const examples = computed(() => (Array.isArray(p.value.examples) ? p.value.examples : []))
const constraints = computed(() => (Array.isArray(p.value.constraints) ? p.value.constraints.filter(Boolean) : []))

// the reference: its code in the language chosen above it (the applicant's own first, where it has one)
const refLangs = computed(() => Object.keys((props.solution && props.solution.code) || {}))
const refLang = ref('')
watch([refLangs, lang], () => { if (!refLangs.value.includes(refLang.value)) refLang.value = refLangs.value.includes(lang.value) ? lang.value : refLangs.value[0] || '' }, { immediate: true })
const tests = computed(() => ((props.solution && props.solution.tests) || []).map((x) => [x.input, x.output]))
const points = computed(() => ((props.solution && props.solution.points) || []).filter(Boolean))
</script>

<template>
  <div class="q-coding">
    <div class="q-work">
      <section class="q-problem" :aria-label="$t('prep.q.code.problem')">
        <RichText v-if="question.prompt" :text="question.prompt" />
        <div v-if="p.input" class="q-given-part"><div class="q-given-head">{{ $t('prep.q.code.input') }}</div><RichText :text="p.input" /></div>
        <div v-if="p.output" class="q-given-part"><div class="q-given-head">{{ $t('prep.q.code.output') }}</div><RichText :text="p.output" /></div>
        <div v-for="(ex, i) in examples" :key="i" class="q-example">
          <div class="q-given-head">{{ $t('prep.q.code.example', { n: i + 1 }) }}</div>
          <div class="q-io"><span class="t-meta">{{ $t('prep.q.code.in') }}</span><pre data-notr>{{ ex.input }}</pre></div>
          <div class="q-io"><span class="t-meta">{{ $t('prep.q.code.out') }}</span><pre data-notr>{{ ex.output }}</pre></div>
          <div v-if="ex.explanation" class="q-io-why t-secondary"><RichText :text="ex.explanation" inline /></div>
        </div>
        <div v-if="constraints.length" class="q-given-part"><div class="q-given-head">{{ $t('prep.q.constraints') }}</div>
          <ul class="q-list q-mono-list"><li v-for="(c, i) in constraints" :key="i"><RichText :text="c" inline /></li></ul></div>
      </section>
      <section class="q-editor" :aria-label="$t('prep.q.code.editor')">
        <div class="q-editor-bar">
          <AaSelect v-if="languages.length > 1" :model-value="lang" small :disabled="disabled" :aria-label="$t('prep.q.code.language')" @update:model-value="setLang">
            <option v-for="l in languages" :key="l" :value="l">{{ l }}</option>
          </AaSelect>
          <span v-else-if="lang" class="meta">{{ lang }}</span>
          <span class="grow"></span>
          <button v-if="canReset" type="button" class="sm ghost" @click="reset"><Icon name="refresh" />{{ $t('prep.q.code.reset') }}</button>
        </div>
        <CodeEditor :model-value="r.code || ''" :language="lang" :disabled="disabled" :label="$t('prep.q.code.editorOf', { lang: lang || '—' })" :rows="18" @update:model-value="setCode" />
        <p class="t-meta q-editor-note"><Icon name="info" />{{ $t('prep.q.code.notRun') }} · {{ $t('prep.q.code.tabHint') }}</p>
      </section>
    </div>

    <slot name="feedback" />

    <div v-if="solution" class="q-reference">
      <div class="q-ref-title">{{ $t('prep.q.reference') }}</div>
      <div v-if="solution.approach" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.code.approach') }}</div><RichText :text="solution.approach" /></div>
      <div v-if="refLangs.length" class="q-ref-part">
        <div class="q-ref-code-head">
          <div class="q-given-head">{{ $t('prep.q.code.refCode') }}</div>
          <div v-if="refLangs.length > 1" class="seg" role="group" :aria-label="$t('prep.q.code.language')">
            <button v-for="l in refLangs" :key="l" type="button" :class="{ on: refLang === l }" :aria-pressed="refLang === l" @click="refLang = l">{{ l }}</button>
          </div>
        </div>
        <CodeEditor :model-value="solution.code[refLang] || ''" :language="refLang" disabled :label="$t('prep.q.code.refCodeOf', { lang: refLang })" :rows="8" />
      </div>
      <div v-if="solution.complexity && (solution.complexity.time || solution.complexity.space)" class="q-ref-part q-complexity">
        <span v-if="solution.complexity.time"><span class="t-meta">{{ $t('prep.q.code.time') }}</span> <code data-notr>{{ solution.complexity.time }}</code></span>
        <span v-if="solution.complexity.space"><span class="t-meta">{{ $t('prep.q.code.space') }}</span> <code data-notr>{{ solution.complexity.space }}</code></span>
      </div>
      <div v-if="tests.length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.code.tests') }}</div>
        <GridTable :columns="[$t('prep.q.code.in'), $t('prep.q.code.out')]" :rows="tests" :label="$t('prep.q.code.tests')" />
        <p class="t-meta">{{ $t('prep.q.code.testsNote') }}</p></div>
      <div v-if="points.length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.points') }}</div>
        <ul class="q-list"><li v-for="(x, i) in points" :key="i"><RichText :text="x" inline /></li></ul></div>
      <p class="t-meta">{{ $t('prep.q.refByModel') }}</p>
    </div>
  </div>
</template>
