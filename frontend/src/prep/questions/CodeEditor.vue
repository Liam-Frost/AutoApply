<script setup>
// The editor of code and SQL answers. CodeMirror (cm.js) is loaded when the first one opens; until it is there - and
// if it cannot be loaded at all - a plain editor stands in: monospace, numbered lines, Tab indents (Escape, then Tab,
// leaves it, as in CodeMirror). What is written is the same either way, and it is never run.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { langKey } from './logic'

const props = defineProps({
  modelValue: { type: String, default: '' },
  language: { type: String, default: '' },      // as the question names it ("Python 3"); langKey() finds the editor's
  dialect: { type: String, default: '' },       // of SQL
  disabled: Boolean,
  label: { type: String, required: true },
  placeholder: { type: String, default: '' },
  rows: { type: Number, default: 16 },
})
const emit = defineEmits(['update:modelValue'])

const host = ref(null)
const ready = ref(false)      // CodeMirror is drawn
let ed = null
let alive = true
onMounted(async () => {
  try {
    const { createEditor } = await import('./cm.js')
    if (!alive || !host.value) return
    ed = createEditor(host.value, { doc: props.modelValue, lang: langKey(props.language), dialect: props.dialect, readOnly: props.disabled, label: props.label, placeholder: props.placeholder, onChange: (v) => emit('update:modelValue', v) })
    ready.value = true
    // (measured again once it is laid out: drawn while the page was still settling, its line numbers can come out squeezed)
    requestAnimationFrame(() => { if (ed) ed.view.requestMeasure() })
    setTimeout(() => { if (ed) ed.view.requestMeasure() }, 300)
  } catch (e) { /* the plain editor stays */ }
})
onBeforeUnmount(() => { alive = false; if (ed) ed.destroy() })
watch(() => props.modelValue, (v) => { if (ed) ed.setDoc(v || '') })
watch(() => [props.language, props.dialect], () => { if (ed) ed.setLang(langKey(props.language), props.dialect) })
watch(() => props.disabled, (d) => { if (ed) ed.setReadOnly(d) })

// --- the plain editor ----------------------------------------------------------------------------------------------------------
const area = ref(null)
const gutter = ref(null)
const lines = () => Math.max(props.rows, String(props.modelValue || '').split('\n').length)
let escaped = false
function key(e) {
  if (e.key === 'Escape') { escaped = true; return }
  if (e.key !== 'Tab' || escaped || props.disabled) { escaped = false; return }
  e.preventDefault()
  const el = e.target, v = el.value, a = el.selectionStart, b = el.selectionEnd
  const next = e.shiftKey ? v.slice(0, a).replace(/(^|\n) {1,4}([^\n]*)$/, '$1$2') + v.slice(a) : v.slice(0, a) + '    ' + v.slice(b)
  const at = e.shiftKey ? Math.max(0, a - (v.length - next.length)) : a + 4
  emit('update:modelValue', next)
  requestAnimationFrame(() => { el.selectionStart = el.selectionEnd = at })
}
function sync() { if (gutter.value && area.value) gutter.value.scrollTop = area.value.scrollTop }
</script>

<template>
  <div class="q-code" :class="{ off: disabled }" :style="{ '--rows': rows }">
    <div ref="host" class="q-code-cm" :class="{ wait: !ready }"></div>
    <div v-if="!ready" class="q-code-plain">
      <div ref="gutter" class="q-code-gutter" aria-hidden="true"><span v-for="n in lines()" :key="n">{{ n }}</span></div>
      <textarea ref="area" class="q-code-area" :value="modelValue" :readonly="disabled" :aria-label="label" :placeholder="placeholder" spellcheck="false" autocapitalize="off" autocomplete="off"
        wrap="off" @input="emit('update:modelValue', $event.target.value)" @keydown="key" @scroll="sync"></textarea>
    </div>
  </div>
</template>

<style scoped>
.q-code { border: 1px solid var(--border); border-radius: var(--r-sm); overflow: hidden; background: var(--surface); min-height: calc(var(--rows) * 1.6em + var(--s4)); display: flex; font-size: var(--fs-sm); }
.q-code:focus-within { border-color: var(--primary); box-shadow: 0 0 0 3px var(--focus); }
.q-code.off { background: var(--surface-2); }
.q-code-cm { flex: 1; min-width: 0; display: flex; }
.q-code-cm.wait { flex: 0; }
.q-code-cm :deep(.cm-editor) { flex: 1; min-width: 0; max-height: 70vh; }
.q-code-plain { flex: 1; display: flex; min-width: 0; }
.q-code-gutter { flex: none; overflow: hidden; padding: var(--s2) var(--s2) var(--s2) var(--s3); background: var(--surface-2); color: var(--text-3); border-right: 1px solid var(--border); font: var(--fs-sm)/1.6 var(--mono); text-align: right; user-select: none; display: flex; flex-direction: column; }
.q-code-area { flex: 1; min-width: 0; border: 0; border-radius: 0; resize: vertical; padding: var(--s2) var(--s3); font: var(--fs-sm)/1.6 var(--mono); color: var(--text); background: transparent; white-space: pre; overflow: auto; tab-size: 4; box-shadow: none; min-height: calc(var(--rows) * 1.6em + var(--s4)); }
.q-code-area:focus, .q-code-area:focus-visible { outline: none; box-shadow: none; }
</style>
