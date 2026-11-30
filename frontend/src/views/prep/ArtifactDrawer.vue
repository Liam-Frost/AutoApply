<script setup>
import { t as T } from '../../i18n/catalog'
// One piece of material, opened: its text (Markdown, rendered safely - md.js escapes everything; tables and code scroll
// inside themselves), the answers kept apart and shown only when asked for, editing (a new version by the applicant;
// what is typed and not saved is asked about before it is lost), writing it again, practising with it, deleting it.
import { computed, inject, nextTick, ref } from 'vue'
import { api } from '../../api'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Menu from '../../components/Menu.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import { mayLeave, useUnsaved } from '../../dirty'
import { renderMarkdown } from '../../md'
import { fmtTime, run } from '../../ui'

const props = defineProps({ artifact: { type: Object, required: true } })
const emit = defineEmits(['close', 'practise', 'regenerate', 'delete'])
const ctx = inject('prep')
const a = computed(() => props.artifact)

// --- the answers: hidden until asked for (asking is what the program records) -----------------------------------------------
const answers = ref(null)
const answersHead = ref(null)
async function reveal() {
  const r = await run(() => api.post(`/preparation/artifacts/${a.value.id}/reveal`), '', null)
  if (r === false) return
  answers.value = r.answers || ''
  await nextTick()
  if (answersHead.value) answersHead.value.focus()
}

// --- editing ---------------------------------------------------------------------------------------------------------------
const editing = ref(null)      // { title, body, answers }
async function startEdit() {
  let ans = answers.value
  if (ans === null && a.value.has_answers) {
    // (the answers are edited where they are seen: reading them to edit them is revealing them)
    const r = await run(() => api.post(`/preparation/artifacts/${a.value.id}/reveal`), '', null)
    if (r === false) return
    ans = answers.value = r.answers || ''
  }
  editing.value = { title: a.value.title, body: a.value.body, answers: ans || '' }
}
const dirty = () => !!editing.value && (editing.value.title !== a.value.title || editing.value.body !== a.value.body || editing.value.answers !== (answers.value || ''))
async function save() {
  const body = {}
  if (editing.value.title !== a.value.title) body.title = editing.value.title
  if (editing.value.body !== a.value.body) body.body = editing.value.body
  if (editing.value.answers !== (answers.value || '')) body.answers = editing.value.answers
  if (!Object.keys(body).length) { editing.value = null; return true }
  const r = await run(() => api.patch('/preparation/artifacts/' + a.value.id, body), T('prep.mat.savedVersion'), ctx.load, { form: 'prep-art' })
  if (r === false) return false
  editing.value = null
  return true
}
useUnsaved({ id: 'prep-art-' + a.value.id, label: T('prep.mat.editing'), dirty, save, discard: () => { editing.value = null }, scope: '/preparation/sessions/' + ctx.id + '/materials' })
const close = async () => { if (await mayLeave(['prep-art-' + a.value.id])) emit('close') }
const sub = computed(() => T(a.value.by === 'user' ? 'prep.art.subUser' : 'prep.art.subModel', { kind: T('prep.kind.' + a.value.kind), v: a.value.version, when: fmtTime(a.value.created_at) }))
const more = computed(() => [
  { id: 'regenerate', label: T('prep.mat.regenerate'), icon: 'refresh' },
  { divider: true },
  { id: 'delete', label: T('prep.mat.delete'), icon: 'trash', danger: true },
])
</script>

<template>
  <SideDrawer :title="a.title || $t('prep.kind.' + a.kind)" :sub="sub" @close="close">
    <template v-if="!editing">
      <p v-if="a.objective" class="t-secondary prep-objective"><span class="t-meta">{{ $t('prep.art.objective') }}</span> <span data-notr>{{ a.objective }}</span></p>
      <!-- eslint-disable-next-line vue/no-v-html (md.js escapes everything first: only its own tags reach the page) -->
      <div class="md prep-md" data-notr v-html="renderMarkdown(a.body)"></div>
      <section v-if="a.has_answers" class="prep-answers">
        <h4 ref="answersHead" tabindex="-1">{{ $t('prep.art.answers') }}</h4>
        <template v-if="answers === null">
          <p class="t-secondary">{{ a.revealed_at ? $t('prep.art.answersSeen', { when: fmtTime(a.revealed_at) }) : $t('prep.art.answersHidden') }}</p>
          <button @click="reveal"><Icon name="eye" />{{ $t('prep.art.showAnswers') }}</button>
        </template>
        <!-- eslint-disable-next-line vue/no-v-html -->
        <div v-else-if="answers" class="md prep-md" data-notr v-html="renderMarkdown(answers)"></div>
        <p v-else class="t-secondary">{{ $t('prep.art.noAnswers') }}</p>
      </section>
    </template>
    <form v-else class="fields prep-edit" @submit.prevent="save">
      <label class="f all">{{ $t('prep.art.titleLabel') }}<input v-model="editing.title" maxlength="300" /></label>
      <label class="f all">{{ $t('prep.art.body') }}<textarea v-model="editing.body" class="editor tall" rows="16"></textarea></label>
      <label class="f all">{{ $t('prep.art.answers') }}<textarea v-model="editing.answers" class="editor" rows="8"></textarea></label>
      <p class="hint f all">{{ $t('prep.art.editHint') }}</p>
      <FormError name="prep-art" class="f all" />
    </form>
    <template #footer>
      <template v-if="editing">
        <button type="button" class="ghost" @click="editing = null">{{ $t('common.cancel') }}</button>
        <span class="grow"></span>
        <button type="button" class="primary" @click="save">{{ $t('prep.art.saveVersion') }}</button>
      </template>
      <template v-else>
        <Menu :label="$t('prep.mat.menu', { title: a.title })" :items="more" placement="top" align="start" @pick="(id) => emit(id)" />
        <span class="grow"></span>
        <button type="button" @click="startEdit"><Icon name="edit" />{{ $t('prep.art.edit') }}</button>
        <button type="button" class="primary" @click="emit('practise')"><Icon name="play" />{{ $t('prep.mat.practise') }}</button>
      </template>
    </template>
  </SideDrawer>
</template>
