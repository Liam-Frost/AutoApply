<script setup>
// A situational judgement question that asks for the most and the least effective response: one row per response,
// two columns of radio buttons. One response cannot be both - choosing it in one column clears it in the other
// (logic.sjtPick). Each column is a group of radio buttons of its own, so the arrows move within it. After the answer:
// the applicant's picks beside the reference judgement, each response's explanation - and, always, that the reference is
// a model's judgement, not the employer's scoring key.
import { computed } from 'vue'
import Icon from '../../components/Icon.vue'
import RichText from '../content/RichText.vue'
import { sjtPick } from './logic'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Object, default: null },
  disabled: Boolean,
  solution: { type: Object, default: null },
  score: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])
const options = computed(() => (props.question.payload && props.question.payload.options) || [])
const scenario = computed(() => (props.question.payload && props.question.payload.scenario) || '')
const r = computed(() => props.modelValue || { most: '', least: '' })
const is = (col, id) => String(r.value[col] || '') === String(id)
function pick(col, id) { if (!props.disabled) emit('update:modelValue', sjtPick(r.value, id, col)) }
const refIs = (col, id) => !!props.solution && String(props.solution[col] || '') === String(id)
// a pick against the reference: right / wrong; '' where nothing was picked or nothing is known
const mark = (col, id) => (!props.solution || !is(col, id) ? '' : refIs(col, id) ? 'right' : 'wrong')
const letter = (i) => String.fromCharCode(65 + i)
</script>

<template>
  <div class="q-sjt">
    <div v-if="scenario" class="q-scenario"><RichText :text="scenario" /></div>
    <p class="q-ask t-secondary">{{ $t('prep.q.sjt.ask') }}</p>
    <div class="q-sjt-grid" :class="{ solved: !!solution }">
      <div class="q-sjt-head" aria-hidden="true">
        <span>{{ $t('prep.q.sjt.response') }}</span>
        <span class="c">{{ $t('prep.q.sjt.most') }}</span>
        <span class="c">{{ $t('prep.q.sjt.least') }}</span>
      </div>
      <div v-for="(o, i) in options" :key="o.id" class="q-sjt-row" :class="{ on: is('most', o.id) || is('least', o.id) }">
        <div class="q-sjt-text">
          <span class="q-option-key" aria-hidden="true">{{ letter(i) }}</span>
          <span class="q-option-body">
            <RichText :text="o.text" inline />
            <span v-if="solution && (refIs('most', o.id) || refIs('least', o.id))" class="q-sjt-ref">
              <span class="tag info"><Icon name="star" />{{ refIs('most', o.id) ? $t('prep.q.sjt.refMost') : $t('prep.q.sjt.refLeast') }}</span>
            </span>
            <span v-if="solution && solution.why && solution.why[o.id]" class="q-why t-secondary" data-notr>{{ solution.why[o.id] }}</span>
          </span>
        </div>
        <label v-for="col in ['most', 'least']" :key="col" class="q-sjt-cell" :class="[mark(col, o.id), { on: is(col, o.id), off: disabled }]">
          <input type="radio" :name="'q' + question.id + '-' + col" :value="o.id" :checked="is(col, o.id)" :disabled="disabled"
            :aria-label="$t('prep.q.sjt.cell', { col: $t('prep.q.sjt.' + col), option: letter(i) })" @change="pick(col, o.id)" />
          <span class="q-sjt-col-name">{{ $t('prep.q.sjt.' + col) }}</span>
          <Icon v-if="mark(col, o.id)" :name="mark(col, o.id) === 'right' ? 'check' : 'x'" class="q-sjt-mark" />
          <span v-if="mark(col, o.id)" class="sr-only">{{ $t('prep.q.verdict.' + mark(col, o.id)) }}</span>
        </label>
      </div>
    </div>
    <slot name="feedback" />
    <div v-if="solution" class="q-explain">
      <div class="q-explain-head">{{ $t('prep.q.explanation') }}</div>
      <RichText v-if="solution.explanation" :text="solution.explanation" />
      <p class="q-ref-note t-meta"><Icon name="info" />{{ $t('prep.q.sjt.refNote') }}</p>
    </div>
    <p v-else class="q-ref-note t-meta"><Icon name="info" />{{ $t('prep.q.sjt.refNoteBefore') }}</p>
  </div>
</template>
