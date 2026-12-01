<script setup>
// A list of short lines to edit (objectives, pitfalls, a static checklist, an example's steps): one field each, a way to
// remove one, a way to add one (the focus goes to the new field). Empty lines are dropped when the piece is saved.
import { nextTick, ref } from 'vue'
import IconButton from '../../components/IconButton.vue'
import Icon from '../../components/Icon.vue'

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  label: { type: String, required: true },           // what a line is: names each field ("Objective 2") and the add button
  multiline: Boolean,
})
const emit = defineEmits(['update:modelValue'])
const box = ref(null)
const set = (i, v) => { const l = [...props.modelValue]; l[i] = v; emit('update:modelValue', l) }
const drop = (i) => { const l = [...props.modelValue]; l.splice(i, 1); emit('update:modelValue', l) }
async function add() {
  emit('update:modelValue', [...props.modelValue, ''])
  await nextTick()
  const fields = box.value ? box.value.querySelectorAll('input, textarea') : []
  if (fields.length) fields[fields.length - 1].focus()
}
</script>

<template>
  <div ref="box" class="pc-lines">
    <div v-for="(v, i) in modelValue" :key="i" class="pc-line">
      <textarea v-if="multiline" class="prose" rows="2" :value="v" :aria-label="$t('prep.study.ed.lineN', { what: label, n: i + 1 })" @input="set(i, $event.target.value)"></textarea>
      <input v-else :value="v" maxlength="500" :aria-label="$t('prep.study.ed.lineN', { what: label, n: i + 1 })" @input="set(i, $event.target.value)" />
      <IconButton icon="x" size="sm" :label="$t('prep.study.ed.removeLine', { what: label, n: i + 1 })" @click="drop(i)" />
    </div>
    <button type="button" class="ghost sm pc-line-add" @click="add"><Icon name="plus" />{{ $t('prep.study.ed.addLine', { what: label }) }}</button>
  </div>
</template>
