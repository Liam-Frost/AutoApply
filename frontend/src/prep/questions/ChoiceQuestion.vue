<script setup>
// One answer of several, or several of several. The options are the browser's own radio buttons and check boxes in a
// row each - so the arrows move through a group of radio buttons, Space picks, and a screen reader says what it is.
// Once the solution is known each option says whether it was right, wrong or missed, and why.
import { computed } from 'vue'
import Icon from '../../components/Icon.vue'
import RichText from '../content/RichText.vue'
import { optionVerdict } from './logic'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Object, default: null },
  disabled: Boolean,
  solution: { type: Object, default: null },
  score: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])
const multi = computed(() => props.question.qtype === 'multiple_choice')
const options = computed(() => (props.question.payload && props.question.payload.options) || [])
const name = computed(() => 'q' + props.question.id)
const chosen = (id) => (multi.value ? ((props.modelValue && props.modelValue.choices) || []).map(String).includes(String(id)) : String((props.modelValue && props.modelValue.choice) || '') === String(id))
function pick(id) {
  if (props.disabled) return
  if (!multi.value) return emit('update:modelValue', { choice: String(id) })
  const now = ((props.modelValue && props.modelValue.choices) || []).map(String)
  emit('update:modelValue', { choices: now.includes(String(id)) ? now.filter((x) => x !== String(id)) : [...now, String(id)] })
}
const verdict = (id) => optionVerdict(props.question.qtype, id, props.solution, props.modelValue)
const VICON = { right: 'check', wrong: 'x', missed: 'check' }
const limits = computed(() => {
  const p = props.question.payload || {}
  return multi.value && (p.min || p.max) ? { min: p.min || 1, max: p.max || options.value.length } : null
})
</script>

<template>
  <div class="q-choice">
    <p class="q-ask t-secondary">
      {{ multi ? $t('prep.q.pickSeveral') : $t('prep.q.pickOne') }}<template v-if="limits"> · {{ $t('prep.q.pickRange', { min: limits.min, max: limits.max }) }}</template>
    </p>
    <div class="q-options" :role="multi ? 'group' : 'radiogroup'" :aria-label="multi ? $t('prep.q.pickSeveral') : $t('prep.q.pickOne')">
      <label v-for="(o, i) in options" :key="o.id" class="q-option" :class="[verdict(o.id), { on: chosen(o.id), off: disabled }]">
        <input :type="multi ? 'checkbox' : 'radio'" :name="name" :value="o.id" :checked="chosen(o.id)" :disabled="disabled" @change="pick(o.id)" />
        <span class="q-option-key" aria-hidden="true">{{ String.fromCharCode(65 + i) }}</span>
        <span class="q-option-body">
          <RichText class="q-option-text" :text="o.text" inline />
          <span v-if="verdict(o.id)" class="q-verdict" :class="verdict(o.id)"><Icon :name="VICON[verdict(o.id)]" />{{ $t('prep.q.verdict.' + verdict(o.id)) }}</span>
          <span v-if="solution && solution.why && solution.why[o.id]" class="q-why t-secondary" data-notr>{{ solution.why[o.id] }}</span>
        </span>
      </label>
    </div>
    <slot name="feedback" />
    <div v-if="solution && solution.explanation" class="q-explain">
      <div class="q-explain-head">{{ $t('prep.q.explanation') }}</div>
      <RichText :text="solution.explanation" />
    </div>
  </div>
</template>
