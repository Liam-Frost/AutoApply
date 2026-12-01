<script setup>
// Putting responses in order (a ranking, or a situational judgement question that asks for one): drag a row by its
// handle, or move it with its up and down buttons - the keyboard's way, and what a screen reader hears said after each
// move. After the answer each row says whether it stands where the reference puts it, and where that is.
import { computed, ref } from 'vue'
import Icon from '../../components/Icon.vue'
import IconButton from '../../components/IconButton.vue'
import RichText from '../content/RichText.vue'
import { emptyResponse, moveItem, positionsRight } from './logic'

const props = defineProps({
  question: { type: Object, required: true },
  modelValue: { type: Object, default: null },
  disabled: Boolean,
  solution: { type: Object, default: null },
  score: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])
const options = computed(() => (props.question.payload && props.question.payload.options) || [])
const scenario = computed(() => (props.question.qtype === 'sjt' && props.question.payload && props.question.payload.scenario) || '')
const textOf = (id) => (options.value.find((o) => String(o.id) === String(id)) || {}).text || ''
const letterOf = (id) => String.fromCharCode(65 + Math.max(0, options.value.findIndex((o) => String(o.id) === String(id))))
const order = computed(() => {
  const o = (props.modelValue && props.modelValue.order) || []
  return o.length ? o.map(String) : emptyResponse('ranking', props.question.payload).order
})
const said = ref('')
const list = ref(null)
function move(from, to, focusAfter = true) {
  if (props.disabled || to < 0 || to >= order.value.length || from === to) return
  const next = moveItem(order.value, from, to)
  emit('update:modelValue', { order: next })
  said.value = ''
  requestAnimationFrame(() => {
    said.value = `${letterOf(next[to])}: ${to + 1} / ${next.length}`
    // (the keyboard stays with the row it moved: on the same button, unless that button is now at an end)
    if (!focusAfter || !list.value) return
    const row = list.value.children[to]
    const btn = row && (row.querySelector(from > to ? '.q-up:not([disabled])' : '.q-down:not([disabled])') || row.querySelector('.icon-btn:not([disabled])'))
    if (btn) btn.focus()
  })
}
// --- dragging ----------------------------------------------------------------------------------------------------------------
const dragging = ref(-1)
const over = ref(-1)
function dragStart(i, e) { if (props.disabled) return; dragging.value = i; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(i)) }
function dragOver(i, e) { if (dragging.value < 0) return; e.preventDefault(); over.value = i }
function drop(i) { if (dragging.value >= 0) move(dragging.value, i, false); dragging.value = over.value = -1 }
function dragEnd() { dragging.value = over.value = -1 }

const reference = computed(() => (props.solution && props.solution.order ? props.solution.order.map(String) : null))
const right = computed(() => (reference.value ? positionsRight(order.value, reference.value) : 0))
const refPos = (id) => (reference.value ? reference.value.indexOf(String(id)) + 1 : 0)
</script>

<template>
  <div class="q-rank">
    <div v-if="scenario" class="q-scenario"><RichText :text="scenario" /></div>
    <p class="q-ask t-secondary">{{ $t('prep.q.rank.ask') }}</p>
    <ol ref="list" class="q-rank-list" :aria-label="$t('prep.q.rank.list')">
      <li v-for="(id, i) in order" :key="id" class="q-rank-row" :class="{ dragging: dragging === i, over: over === i && dragging !== i, off: disabled, right: reference && reference[i] === id, wrong: reference && reference[i] !== id }"
        :draggable="!disabled" @dragstart="dragStart(i, $event)" @dragover="dragOver(i, $event)" @drop.prevent="drop(i)" @dragend="dragEnd">
        <span class="q-rank-pos num" aria-hidden="true">{{ i + 1 }}</span>
        <span v-if="!disabled" class="q-rank-handle" aria-hidden="true"><Icon name="menu" /></span>
        <span class="q-option-key" aria-hidden="true">{{ letterOf(id) }}</span>
        <span class="q-option-body">
          <RichText :text="textOf(id)" inline />
          <span v-if="reference" class="q-verdict" :class="reference[i] === id ? 'right' : 'wrong'">
            <Icon :name="reference[i] === id ? 'check' : 'x'" />{{ reference[i] === id ? $t('prep.q.rank.inPlace') : $t('prep.q.rank.refAt', { n: refPos(id) }) }}
          </span>
          <span v-if="solution && solution.why && solution.why[id]" class="q-why t-secondary" data-notr>{{ solution.why[id] }}</span>
        </span>
        <span v-if="!disabled" class="q-rank-btns">
          <IconButton class="q-up" icon="chevron_up" size="sm" :label="$t('prep.q.rank.up', { option: letterOf(id) })" :disabled="i === 0" @click="move(i, i - 1)" />
          <IconButton class="q-down" icon="chevron" size="sm" :label="$t('prep.q.rank.down', { option: letterOf(id) })" :disabled="i === order.length - 1" @click="move(i, i + 1)" />
        </span>
      </li>
    </ol>
    <span class="sr-only" role="status" aria-live="polite">{{ said }}</span>
    <slot name="feedback" />
    <div v-if="solution" class="q-explain">
      <div class="q-explain-head">{{ $t('prep.q.rank.result', { n: right, total: order.length }) }}</div>
      <RichText v-if="solution.explanation" :text="solution.explanation" />
      <p v-if="question.qtype === 'sjt'" class="q-ref-note t-meta"><Icon name="info" />{{ $t('prep.q.sjt.refNote') }}</p>
    </div>
  </div>
</template>
