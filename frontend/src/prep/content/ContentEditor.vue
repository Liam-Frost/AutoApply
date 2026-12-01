<script setup>
// Editing a piece by its structure, in the form its type has: the title, the line under it and the objectives; then
// per section its title and its blocks - Markdown as text, a definition as a term and its meaning, steps, pitfalls and
// a checklist's items as lists, code as code - blocks moved up or down, removed, added. A checklist's items with
// "required" and a group; a question set's introduction and time; a guide's format rows; a link's address. What has
// no form of its own (a table, a block of a type this page does not know) is edited as JSON under "Advanced". Links the
// program made (a question, a set, the round's date) are kept, moved or removed - not written.
//
// Saving sends only what changed (PATCH /artifacts/{id}); the server keeps the version before and answers with the new
// one, which is emitted (`saved`). Leaving with changes asks first (dirty.js).
import { computed, reactive, ref, watch } from 'vue'
import { t as T } from '../../i18n/catalog'
import { api } from '../../api'
import AaSelect from '../../components/Select.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import IconButton from '../../components/IconButton.vue'
import Menu from '../../components/Menu.vue'
import { useUnsaved } from '../../dirty'
import { run, toast } from '../../ui'
import JsonField from './JsonField.vue'
import LineList from './LineList.vue'
import { editBody, editModel, editorOf, FIELDS, isDirty, newBlock, newId, usedIds } from './edit'
import { ctypeOf, rendererKey } from './kinds'

const props = defineProps({
  artifact: { type: Object, required: true },
  answers: { type: String, default: null },       // a legacy piece's answers when they were revealed (else null)
  scope: { type: String, default: '' },           // the address under which the edit stays on the page
})
const emit = defineEmits(['cancel', 'saved', 'reveal'])
const a = computed(() => props.artifact)
const ctype = computed(() => ctypeOf(a.value))
const legacy = computed(() => ctype.value === 'legacy_document')
const known = computed(() => rendererKey(a.value) !== 'fallback')
const m = reactive(editModel(a.value, props.answers))
const ids = usedIds(m.content)
// (a legacy piece's answers, revealed while editing: from then on they are edited too)
watch(() => props.answers, (v) => { if (typeof v === 'string' && m.answers === null) { m.answers = v; m.answersBefore = v } })
const sectioned = computed(() => known.value && m.content && Array.isArray(m.content.sections))
const invalid = ref(new Set())
const valid = (key, ok) => { const s = new Set(invalid.value); if (ok) s.delete(key); else s.add(key); invalid.value = s }

const ADDABLE = ['markdown', 'takeaway', 'definition', 'steps', 'pitfalls', 'example', 'code', 'checklist', 'resource']
const addItems = computed(() => ADDABLE.map((t) => ({ id: t, label: T('prep.content.blockType.' + t) })))
const typeName = (b) => T('prep.content.blockType.' + (ADDABLE.includes(b.type) || ['table', 'question_ref', 'set_ref', 'context_ref'].includes(b.type) ? b.type : 'other'))
const FIXED = { question_ref: 'prep.study.ed.fixedQuestion', set_ref: 'prep.study.ed.fixedSet', context_ref: 'prep.study.ed.fixedContext' }
const fieldName = (type, f) => T('prep.study.ed.field.' + f)

function move(list, i, d) { const j = i + d; if (j < 0 || j >= list.length) return; const [x] = list.splice(i, 1); list.splice(j, 0, x) }
const addBlock = (s, type) => { if (!Array.isArray(s.blocks)) s.blocks = []; s.blocks.push(newBlock(type, ids)) }
const addSection = () => m.content.sections.push({ id: newId('s', m.content.sections), title: '', blocks: [newBlock('markdown', ids)] })
const addItem = () => m.content.items.push({ id: newId('i', m.content.items), text: '', required: false, claim_ids: [], group: '' })
const addFormat = () => { if (!Array.isArray(m.content.format)) m.content.format = []; m.content.format.push({ label: '', value: '', status: 'unknown', claim_ids: [] }) }
// (a set's config is made only when something in it is changed: opening the editor changes nothing)
const config = computed(() => (m.content && m.content.config) || {})
const setConfig = (k, v) => { m.content.config = { ...config.value, [k]: v } }
const KINDS = ['', 'article', 'video', 'course', 'practice', 'official', 'book', 'tool']

async function save() {
  if (invalid.value.size) { toast(T('prep.study.ed.fixJson'), 'warn'); return false }
  const body = editBody(a.value, m)
  if (!Object.keys(body).length) { emit('cancel'); return true }
  if ('title' in body && !body.title) { toast(T('prep.study.ed.needTitle'), 'warn'); return false }
  const r = await run(() => api.patch('/preparation/artifacts/' + a.value.id, body), T('prep.mat.savedVersion'), null, { form: 'pc-edit' })
  if (r === false) return false
  saved = true
  emit('saved', r)
  return true
}
let saved = false
useUnsaved({ id: 'prep-study-edit-' + a.value.id, label: T('prep.study.ed.area'), dirty: () => !saved && isDirty(a.value, m), save, discard: () => emit('cancel'), scope: props.scope })
</script>

<template>
  <form class="pc-editor" @submit.prevent="save">
    <div class="fields">
      <label class="f all">{{ $t('prep.art.titleLabel') }}<input v-model="m.title" maxlength="300" data-first /></label>
      <label v-if="!legacy" class="f all">{{ $t('prep.study.ed.summary') }}<input v-model="m.summary" maxlength="300" /></label>
    </div>
    <fieldset v-if="!legacy" class="pc-ed-group">
      <legend>{{ $t('prep.study.objectives') }}</legend>
      <LineList v-model="m.objectives" :label="$t('prep.study.ed.objective')" />
    </fieldset>

    <!-- a piece from before typed content: its Markdown and its answers -->
    <template v-if="legacy">
      <label class="f all pc-ed-wide">{{ $t('prep.art.body') }}<textarea v-model="m.body" class="editor tall" rows="18"></textarea></label>
      <label v-if="m.answers !== null" class="f all pc-ed-wide">{{ $t('prep.art.answers') }}<textarea v-model="m.answers" class="editor" rows="8"></textarea></label>
      <p v-else-if="a.has_answers" class="pc-ed-note"><span class="t-secondary">{{ $t('prep.study.ed.answersHidden') }}</span> <button type="button" class="sm" @click="emit('reveal')"><Icon name="eye" />{{ $t('prep.art.showAnswers') }}</button></p>
    </template>

    <!-- a question set: its introduction and its time -->
    <template v-else-if="known && ctype === 'question_set'">
      <label class="f all pc-ed-wide">{{ $t('prep.study.ed.intro') }}<textarea v-model="m.content.intro" class="prose" rows="5"></textarea></label>
      <div class="fields">
        <label class="f">{{ $t('prep.study.ed.minutes') }}<input :value="config.minutes ?? ''" type="number" min="0" max="600" class="w-num" @input="setConfig('minutes', $event.target.value === '' ? null : Number($event.target.value))" /></label>
        <label class="check"><input :checked="config.allow_back !== false" type="checkbox" @change="setConfig('allow_back', $event.target.checked)" />{{ $t('prep.study.ed.allowBack') }}</label>
      </div>
      <p class="t-meta">{{ $t('prep.study.ed.questionsElsewhere') }}</p>
    </template>

    <!-- a link elsewhere -->
    <div v-else-if="known && ctype === 'external_resource'" class="fields">
      <label class="f all">{{ $t('prep.study.ed.field.url') }}<input v-model="m.content.url" type="url" maxlength="2000" /></label>
      <label class="f all">{{ $t('prep.study.ed.field.title') }}<input v-model="m.content.title" maxlength="300" /></label>
      <label class="f">{{ $t('prep.study.ed.resKind') }}<AaSelect v-model="m.content.kind"><option v-for="k in KINDS" :key="k" :value="k">{{ k ? $t('prep.content.resKind.' + k) : $t('prep.study.ed.noKind') }}</option></AaSelect></label>
      <label class="f all">{{ $t('prep.study.ed.field.note') }}<textarea v-model="m.content.note" class="prose" rows="3"></textarea></label>
    </div>

    <!-- a checklist: its items -->
    <fieldset v-else-if="known && ctype === 'checklist'" class="pc-ed-group">
      <legend>{{ $t('prep.study.ed.items') }}</legend>
      <div v-for="(it, i) in m.content.items" :key="it.id" class="pc-ed-item">
        <input v-model="it.text" class="grow" maxlength="500" :aria-label="$t('prep.study.ed.lineN', { what: $t('prep.study.ed.item'), n: i + 1 })" />
        <input v-model="it.group" class="w-short" maxlength="80" :placeholder="$t('prep.study.ed.group')" :aria-label="$t('prep.study.ed.groupOf', { n: i + 1 })" />
        <label class="check"><input v-model="it.required" type="checkbox" />{{ $t('prep.study.ed.required') }}</label>
        <IconButton icon="chevron_up" size="sm" :label="$t('prep.study.ed.up')" :disabled="i === 0" @click="move(m.content.items, i, -1)" />
        <IconButton icon="x" size="sm" :label="$t('prep.study.ed.removeLine', { what: $t('prep.study.ed.item'), n: i + 1 })" @click="m.content.items.splice(i, 1)" />
      </div>
      <button type="button" class="ghost sm" @click="addItem"><Icon name="plus" />{{ $t('prep.study.ed.addLine', { what: $t('prep.study.ed.item') }) }}</button>
    </fieldset>

    <!-- sections and their blocks (a module, a guide, a brief) -->
    <template v-else-if="sectioned">
      <fieldset v-if="ctype === 'interview_guide'" class="pc-ed-group">
        <legend>{{ $t('prep.content.guideFormat') }}</legend>
        <div v-for="(r, i) in m.content.format || []" :key="i" class="pc-ed-item">
          <input v-model="r.label" class="w-mid" maxlength="120" :aria-label="$t('prep.study.ed.formatLabel', { n: i + 1 })" :placeholder="$t('prep.study.ed.formatLabelHint')" />
          <input v-model="r.value" class="grow" maxlength="500" :aria-label="$t('prep.study.ed.formatValue', { n: i + 1 })" />
          <IconButton icon="x" size="sm" :label="$t('prep.study.ed.removeLine', { what: $t('prep.study.ed.formatRow'), n: i + 1 })" @click="m.content.format.splice(i, 1)" />
        </div>
        <button type="button" class="ghost sm" @click="addFormat"><Icon name="plus" />{{ $t('prep.study.ed.addLine', { what: $t('prep.study.ed.formatRow') }) }}</button>
      </fieldset>
      <section v-for="(s, si) in m.content.sections" :key="s.id" class="pc-ed-section" :aria-label="$t('prep.study.ed.sectionN', { n: si + 1 })">
        <div class="pc-ed-sec-head">
          <label class="f grow">{{ $t('prep.study.ed.sectionN', { n: si + 1 }) }}<input v-model="s.title" maxlength="200" /></label>
          <div class="actions">
            <IconButton icon="chevron_up" size="sm" :label="$t('prep.study.ed.sectionUp')" :disabled="si === 0" @click="move(m.content.sections, si, -1)" />
            <IconButton icon="chevron" size="sm" :label="$t('prep.study.ed.sectionDown')" :disabled="si === m.content.sections.length - 1" @click="move(m.content.sections, si, 1)" />
            <IconButton icon="trash" size="sm" tone="danger" :label="$t('prep.study.ed.removeSection', { n: si + 1 })" @click="m.content.sections.splice(si, 1)" />
          </div>
        </div>
        <div v-for="(b, bi) in s.blocks || []" :key="b.id || bi" class="pc-ed-block">
          <div class="pc-ed-block-head">
            <span class="pc-label">{{ typeName(b) }}</span>
            <span class="grow"></span>
            <IconButton icon="chevron_up" size="sm" :label="$t('prep.study.ed.blockUp')" :disabled="bi === 0" @click="move(s.blocks, bi, -1)" />
            <IconButton icon="chevron" size="sm" :label="$t('prep.study.ed.blockDown')" :disabled="bi === s.blocks.length - 1" @click="move(s.blocks, bi, 1)" />
            <IconButton icon="x" size="sm" :label="$t('prep.study.ed.removeBlock', { what: typeName(b) })" @click="s.blocks.splice(bi, 1)" />
          </div>
          <textarea v-if="editorOf(b) === 'text'" v-model="b.text" class="prose pc-ed-md" :rows="Math.min(16, Math.max(4, String(b.text || '').split('\n').length + 1))" :aria-label="typeName(b)"></textarea>
          <div v-else-if="editorOf(b) === 'fields' || editorOf(b) === 'example'" class="fields">
            <label v-for="[f, multi] in FIELDS[b.type]" :key="f" class="f all">{{ fieldName(b.type, f) }}
              <textarea v-if="multi" v-model="b[f]" :class="b.type === 'code' ? 'editor pc-ed-code' : 'prose'" :rows="b.type === 'code' ? 8 : 3" :spellcheck="b.type !== 'code'"></textarea>
              <input v-else v-model="b[f]" maxlength="2000" />
            </label>
            <div v-if="b.type === 'example'" class="f all">
              <span>{{ $t('prep.study.ed.field.steps') }}</span>
              <LineList v-model="b.steps" :label="$t('prep.study.ed.step')" />
            </div>
          </div>
          <LineList v-else-if="editorOf(b) === 'list'" v-model="b.items" :label="b.type === 'pitfalls' ? $t('prep.study.ed.pitfall') : $t('prep.study.ed.item')" />
          <div v-else-if="editorOf(b) === 'steps'" class="pc-ed-steps">
            <div v-for="(st, i) in b.items" :key="i" class="pc-ed-step">
              <span class="num t-meta">{{ i + 1 }}</span>
              <div class="grow fields">
                <label class="f all">{{ $t('prep.study.ed.field.title') }}<input v-model="st.title" maxlength="200" /></label>
                <label class="f all">{{ $t('prep.study.ed.field.text') }}<textarea v-model="st.text" class="prose" rows="2"></textarea></label>
              </div>
              <IconButton icon="x" size="sm" :label="$t('prep.study.ed.removeLine', { what: $t('prep.study.ed.step'), n: i + 1 })" @click="b.items.splice(i, 1)" />
            </div>
            <button type="button" class="ghost sm" @click="b.items.push({ title: '', text: '' })"><Icon name="plus" />{{ $t('prep.study.ed.addLine', { what: $t('prep.study.ed.step') }) }}</button>
          </div>
          <p v-else-if="editorOf(b) === 'fixed'" class="t-meta">{{ $t(FIXED[b.type]) }}</p>
          <details v-else class="pc-ed-adv">
            <summary>{{ $t('prep.study.ed.advanced') }}</summary>
            <p class="t-meta">{{ $t('prep.study.ed.advancedHint') }}</p>
            <JsonField :model-value="b" :label="typeName(b)" @update:model-value="(v) => s.blocks.splice(bi, 1, v)" @valid="(ok) => valid(s.id + ':' + (b.id || bi), ok)" />
          </details>
        </div>
        <Menu :label="$t('prep.study.ed.addBlock')" :items="addItems" align="start" @pick="(t) => addBlock(s, t)">
          <template #trigger="{ toggle, attrs }"><button type="button" class="ghost sm" v-bind="attrs" @click="toggle"><Icon name="plus" />{{ $t('prep.study.ed.addBlock') }}</button></template>
        </Menu>
      </section>
      <button type="button" class="sm" @click="addSection"><Icon name="plus" />{{ $t('prep.study.ed.addSection') }}</button>
    </template>

    <!-- a piece of a type (or schema) this page cannot draw: its data as JSON -->
    <details v-else-if="m.content" class="pc-ed-adv" open>
      <summary>{{ $t('prep.study.ed.advanced') }}</summary>
      <p class="t-meta">{{ $t('prep.study.ed.advancedWhole') }}</p>
      <JsonField v-model="m.content" :keep="[]" :label="$t('prep.study.ed.contentJson')" @valid="(ok) => valid('content', ok)" />
    </details>

    <p class="hint">{{ $t('prep.art.editHint') }}</p>
    <FormError name="pc-edit" />
    <div class="actions form-acts">
      <button type="button" class="ghost" @click="emit('cancel')">{{ $t('common.cancel') }}</button>
      <span class="grow"></span>
      <button type="submit" class="primary" :disabled="invalid.size > 0">{{ $t('prep.art.saveVersion') }}</button>
    </div>
  </form>
</template>
