<script setup>
// The advanced way to edit a block (or a piece) the structured editor has no form for: its data as JSON. What is typed
// is taken only once it is valid JSON of an object; until then the field says so and the piece cannot be saved. The
// keys in `keep` (a block's id and type) are not shown and are kept as they were.
import { ref, watch } from 'vue'

const props = defineProps({
  modelValue: { type: Object, required: true },
  label: { type: String, required: true },
  keep: { type: Array, default: () => ['id', 'type'] },
})
const emit = defineEmits(['update:modelValue', 'valid'])
const shown = (v) => JSON.stringify(Object.fromEntries(Object.entries(v || {}).filter(([k]) => !props.keep.includes(k))), null, 2)
const text = ref(shown(props.modelValue))
const bad = ref(false)
let mine = null
watch(() => props.modelValue, (v) => { if (v !== mine) { text.value = shown(v); bad.value = false } })
function input(v) {
  text.value = v
  const kept = Object.fromEntries(props.keep.filter((k) => k in (props.modelValue || {})).map((k) => [k, props.modelValue[k]]))
  let got = null
  try { const o = JSON.parse(v); got = o && typeof o === 'object' && !Array.isArray(o) ? o : null } catch (e) { got = null }
  bad.value = !got
  emit('valid', !!got)
  if (got) { mine = { ...got, ...kept }; emit('update:modelValue', mine) }
}
</script>

<template>
  <div class="pc-json">
    <textarea class="editor pc-json-text" rows="8" spellcheck="false" :value="text" :aria-label="label" :aria-invalid="bad ? 'true' : undefined" @input="input($event.target.value)"></textarea>
    <p v-if="bad" class="pc-json-bad" role="alert">{{ $t('prep.study.ed.badJson') }}</p>
  </div>
</template>
