<script setup>
// An SQL question: the tables it gives (columns with their types, and sample rows) beside an editor for the query. The
// query is never run - not here, not on the server; the feedback is an AI review of it as text. Once the reference is
// known: the reference query, the result it is expected to give, and why.
import { computed } from 'vue'
import Icon from '../../components/Icon.vue'
import RichText from '../content/RichText.vue'
import CodeEditor from './CodeEditor.vue'
import GridTable from './GridTable.vue'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Object, default: null },
  disabled: Boolean,
  solution: { type: Object, default: null },
  score: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])
const p = computed(() => props.question.payload || {})
const tables = computed(() => (Array.isArray(p.value.tables) ? p.value.tables : []))
const colNames = (tb) => (tb.columns || []).map((c) => (typeof c === 'string' ? c : c.name))
const typeOf = (c) => (typeof c === 'string' ? '' : c.type || '')
const expected = computed(() => (Array.isArray(p.value.expected_columns) ? p.value.expected_columns : []))
const result = computed(() => (props.solution && props.solution.result) || null)
const points = computed(() => ((props.solution && props.solution.points) || []).filter(Boolean))
</script>

<template>
  <div class="q-sql">
    <div class="q-work">
      <section class="q-problem" :aria-label="$t('prep.q.sql.schema')">
        <RichText v-if="question.prompt" :text="question.prompt" />
        <div v-for="tb in tables" :key="tb.name" class="q-table-def">
          <div class="q-table-name"><Icon name="table" /><code data-notr>{{ tb.name }}</code></div>
          <div class="q-cols" data-notr>
            <span v-for="c in tb.columns || []" :key="typeof c === 'string' ? c : c.name" class="q-col"><code>{{ typeof c === 'string' ? c : c.name }}</code><span v-if="typeOf(c)" class="t-meta">{{ typeOf(c) }}</span></span>
          </div>
          <GridTable v-if="(tb.rows || []).length" :columns="colNames(tb)" :rows="tb.rows" :label="$t('prep.q.sql.sample', { table: tb.name })" />
        </div>
        <p v-if="expected.length" class="t-secondary q-expected">{{ $t('prep.q.sql.expectedCols') }} <code v-for="c in expected" :key="c" class="q-col-chip" data-notr>{{ c }}</code></p>
      </section>
      <section class="q-editor" :aria-label="$t('prep.q.code.editor')">
        <div class="q-editor-bar"><span class="meta">{{ p.dialect || 'SQL' }}</span></div>
        <CodeEditor :model-value="(modelValue && modelValue.query) || ''" language="sql" :dialect="p.dialect || ''" :disabled="disabled" :label="$t('prep.q.sql.editor')"
          :placeholder="$t('prep.q.sql.placeholder')" :rows="14" @update:model-value="emit('update:modelValue', { query: $event })" />
        <p class="t-meta q-editor-note"><Icon name="info" />{{ $t('prep.q.sql.notRun') }}</p>
      </section>
    </div>

    <slot name="feedback" />

    <div v-if="solution" class="q-reference">
      <div class="q-ref-title">{{ $t('prep.q.reference') }}</div>
      <div v-if="solution.query" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.sql.refQuery') }}</div>
        <CodeEditor :model-value="solution.query" language="sql" :dialect="p.dialect || ''" disabled :label="$t('prep.q.sql.refQuery')" :rows="5" /></div>
      <div v-if="result && (result.columns || []).length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.sql.expected') }}</div>
        <GridTable :columns="result.columns" :rows="result.rows || []" :label="$t('prep.q.sql.expected')" />
        <p class="t-meta">{{ $t('prep.q.sql.expectedNote') }}</p></div>
      <div v-if="solution.explanation" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.explanation') }}</div><RichText :text="solution.explanation" /></div>
      <div v-if="points.length" class="q-ref-part"><div class="q-given-head">{{ $t('prep.q.points') }}</div>
        <ul class="q-list"><li v-for="(x, i) in points" :key="i"><RichText :text="x" inline /></li></ul></div>
      <p class="t-meta">{{ $t('prep.q.refByModel') }}</p>
    </div>
  </div>
</template>
