<script setup>
import { t as T } from '../../i18n/catalog'
// The Review tab: the applicant's notes before the round; what their own earlier rounds taught ("from your last ...",
// with why it is shown here); and, after the round, the debrief - a line or a longer account, which the AI drafts into
// four parts that the applicant edits and confirms, choosing whether later rounds may use it. Nothing here moves the
// application's stage.
import { computed, inject, ref, watch } from 'vue'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import DataState from '../../components/DataState.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Trunc from '../../components/Trunc.vue'
import ExperienceDrawer from './ExperienceDrawer.vue'
import { dataState, useRefresh } from '../../data'
import { useUnsaved } from '../../dirty'
import { ownDebrief, whyMatched } from '../../prep'
import { run } from '../../ui'

const ctx = inject('prep')
const s = computed(() => ctx.data.session)
const over = computed(() => ['to_review', 'done'].includes(s.value.prep_status) || ['to_review', 'done'].includes(s.value.status))

// --- notes before the round ---------------------------------------------------------------------------------------------------
const notes = ref(s.value.notes || '')
let savedNotes = s.value.notes || ''
watch(() => s.value.notes, (v) => { if (notes.value === savedNotes) notes.value = v || ''; savedNotes = v || '' })      // (read afresh: what is being typed stays)
const notesDirty = () => notes.value !== savedNotes
async function saveNotes() {
  const r = await run(() => api.patch('/preparation/sessions/' + ctx.id, { notes: notes.value }), T('prep.notes.saved'), ctx.load, { form: 'prep-notes' })
  if (r === false) return false
  savedNotes = notes.value
  return true
}
useUnsaved({ id: 'prep-notes', label: T('prep.notes.title'), dirty: notesDirty, save: saveNotes, discard: () => { notes.value = savedNotes }, scope: '/preparation/sessions/' + ctx.id })

// --- earlier rounds ---------------------------------------------------------------------------------------------------------
const earlier = computed(() => ctx.data.experiences || [])
const opened = ref(null)
const WHY = { company: 'prep.earlier.whyCompany', stage: 'prep.earlier.whyStage', family: 'prep.earlier.whyFamily' }
const whyOf = (e) => { const w = whyMatched(e, s.value); return w ? T(WHY[w]) : '' }

// --- the debrief ------------------------------------------------------------------------------------------------------------
const mine = ref(null)
async function readMine() { mine.value = ownDebrief(((await api.get('/preparation/experiences')).experiences || []), s.value.id) }
const { st, load } = dataState(readMine)
load()
const drafting = computed(() => !!mine.value && !mine.value.confirmed && mine.value.draft && !mine.value.draft.parts && !mine.value.draft.error)
useRefresh(load, { every: 3000, when: () => drafting.value })

const writeNow = ref(false)
const how = ref('quick')
const form = ref({ text: '', platform: '', topics: '', difficulty: '', helped: '', surprised: '' })
const more = ref(false)
const topicsOf = (v) => String(v || '').split(/[,，\n]/).map((x) => x.trim()).filter(Boolean)
async function send() {
  const f = form.value
  const body = { text: f.text.trim(), mode: how.value === 'deep' ? 'deep' : 'quick',
    ...Object.fromEntries(['platform', 'difficulty', 'helped', 'surprised'].filter((k) => f[k].trim()).map((k) => [k, f[k].trim()])),
    ...(topicsOf(f.topics).length ? { topics: topicsOf(f.topics) } : {}) }
  const r = await run(() => api.post(`/preparation/sessions/${ctx.id}/reflections`, body), T('prep.debrief.queued'), load, { form: 'prep-debrief' })
  if (r) form.value = { text: '', platform: '', topics: '', difficulty: '', helped: '', surprised: '' }
}
useUnsaved({ id: 'prep-debrief', label: T('prep.debrief.title'), dirty: () => !!form.value.text.trim(), discard: () => { form.value.text = '' }, scope: '/preparation/sessions/' + ctx.id })

// the draft, being edited before it is confirmed
const PARTS = ['facts', 'feelings', 'employer_said', 'advice']
const edit = ref(null)
watch(mine, (m) => {
  if (!m || m.confirmed || edit.value) return
  const p = (m.draft && m.draft.parts) || null
  if (p || (m.draft && m.draft.error)) edit.value = { ...Object.fromEntries(PARTS.map((k) => [k, (p && p[k]) || m[k] || ''])), topics: ((p && p.topics) || m.topics || []).join(', '), reusable: true }
}, { immediate: true })
async function confirm() {
  const e = edit.value
  const body = { ...Object.fromEntries(PARTS.map((k) => [k, e[k]])), topics: topicsOf(e.topics), reusable: !!e.reusable }
  if ((await run(() => api.post(`/preparation/experiences/${mine.value.id}/confirm`, body), T('prep.debrief.confirmed'), async () => { await load(); await ctx.load() }, { form: 'prep-confirm' })) !== false) edit.value = null
}
useUnsaved({ id: 'prep-draft', label: T('prep.debrief.title'), dirty: () => !!edit.value && !!mine.value && !mine.value.confirmed, save: async () => (await confirm(), !edit.value), discard: () => {}, scope: '/preparation/sessions/' + ctx.id })
</script>

<template>
  <div class="card">
    <CardHead :title="$t('prep.notes.title')" :help="$t('prep.notes.help')" />
    <textarea v-model="notes" class="prose" rows="5" maxlength="20000" :aria-label="$t('prep.notes.title')" :placeholder="$t('prep.notes.hint')"></textarea>
    <FormError name="prep-notes" />
    <div class="actions form-acts"><span v-if="notesDirty()" class="t-meta grow">{{ $t('prep.notes.unsaved') }}</span><span v-else class="grow"></span>
      <button :disabled="!notesDirty()" @click="saveNotes">{{ $t('common.save') }}</button></div>
  </div>

  <div class="card">
    <CardHead :title="$t('prep.earlier.title')" :help="$t('prep.earlier.help')" />
    <p v-if="!earlier.length" class="t-secondary prep-empty-line">{{ $t('prep.earlier.none') }}</p>
    <div v-else class="rows">
      <div v-for="e in earlier" :key="e.id" class="r">
        <div class="entity">
          <div class="entity-1"><Trunc class="t-primary" :text="$t('prep.earlier.from', { stage: $t('prep.stage.' + (e.stage || 'other')), company: e.company || '—' })" /></div>
          <Trunc as="div" class="t-secondary entity-2" :text="whyOf(e) || e.advice" />
        </div>
        <div class="end"><button class="ghost sm" aria-haspopup="dialog" @click="opened = e">{{ $t('prep.earlier.open') }}</button></div>
      </div>
    </div>
  </div>

  <div class="card">
    <CardHead :title="$t('prep.debrief.title')" :help="$t('prep.debrief.help')" />
    <DataState :s="st" :what="$t('prep.debrief.what')" @retry="load" />
    <template v-if="st.at">
      <!-- confirmed: what it says, and where to change it -->
      <template v-if="mine && mine.confirmed">
        <p class="t-secondary">{{ mine.reusable ? $t('prep.debrief.isReused') : $t('prep.debrief.notReused') }}</p>
        <p class="prep-prose" data-notr>{{ mine.facts || mine.advice }}</p>
        <button class="sm" aria-haspopup="dialog" @click="opened = mine"><Icon name="edit" />{{ $t('prep.debrief.openIt') }}</button>
      </template>
      <!-- the AI is drafting it -->
      <p v-else-if="drafting" class="prep-wait" role="status"><span class="spin" aria-hidden="true"></span>{{ $t('prep.debrief.drafting') }}</p>
      <!-- the draft to edit and confirm -->
      <form v-else-if="edit" class="prep-draft" @submit.prevent="confirm">
        <div v-if="mine.draft && mine.draft.error" class="callout warn"><Icon name="alert" /><div>{{ $t('prep.debrief.draftFailed') }}<div class="small" data-notr>{{ mine.draft.error }}</div></div></div>
        <p v-else class="hint">{{ $t('prep.debrief.checkDraft') }}</p>
        <div class="fields">
          <label v-for="k in PARTS" :key="k" class="f all">{{ $t('prep.part.' + k) }}<textarea v-model="edit[k]" class="prose" rows="3" maxlength="8000"></textarea></label>
          <label class="f all">{{ $t('prep.exp.topics') }}<input v-model="edit.topics" :placeholder="$t('prep.exp.topicsHint')" /></label>
          <label class="check f all"><input v-model="edit.reusable" type="checkbox" />{{ $t('prep.exp.reuse') }}</label>
        </div>
        <p class="hint">{{ $t('prep.exp.reuseHint') }}</p>
        <FormError name="prep-confirm" />
        <div class="actions form-acts"><span class="grow"></span><button type="submit" class="primary">{{ $t('prep.debrief.confirm') }}</button></div>
      </form>
      <!-- nothing written yet -->
      <template v-else>
        <p v-if="!over && !writeNow" class="t-secondary prep-empty-line">{{ $t('prep.debrief.after') }}
          <button class="ghost sm" @click="writeNow = true">{{ $t('prep.debrief.writeNow') }}</button></p>
        <form v-else class="prep-debrief" @submit.prevent="send">
          <div class="seg" role="group" :aria-label="$t('prep.debrief.how')">
            <button type="button" :class="{ on: how === 'quick' }" :aria-pressed="how === 'quick'" @click="how = 'quick'">{{ $t('prep.debrief.quick') }}</button>
            <button type="button" :class="{ on: how === 'deep' }" :aria-pressed="how === 'deep'" @click="how = 'deep'; more = true">{{ $t('prep.debrief.deep') }}</button>
          </div>
          <div class="fields">
            <label v-if="how === 'quick'" class="f all">{{ $t('prep.debrief.line') }}<input v-model="form.text" maxlength="2000" :placeholder="$t('prep.debrief.lineHint')" /></label>
            <label v-else class="f all">{{ $t('prep.debrief.text') }}<textarea v-model="form.text" class="prose" rows="6" maxlength="20000" :placeholder="$t('prep.debrief.textHint')"></textarea></label>
          </div>
          <button v-if="!more" type="button" class="ghost sm" :aria-expanded="more" @click="more = true"><Icon name="plus" />{{ $t('prep.debrief.addDetails') }}</button>
          <div v-else class="fields">
            <label class="f">{{ $t('prep.debrief.platform') }}<input v-model="form.platform" maxlength="200" /></label>
            <label class="f">{{ $t('prep.debrief.difficulty') }}<input v-model="form.difficulty" maxlength="200" /></label>
            <label class="f span2">{{ $t('prep.exp.topics') }}<input v-model="form.topics" :placeholder="$t('prep.exp.topicsHint')" /></label>
            <label class="f span2">{{ $t('prep.debrief.helped') }}<input v-model="form.helped" maxlength="1000" /></label>
            <label class="f span2">{{ $t('prep.debrief.surprised') }}<input v-model="form.surprised" maxlength="1000" /></label>
          </div>
          <FormError name="prep-debrief" />
          <div class="actions form-acts"><span class="hint grow">{{ $t('prep.debrief.private') }}</span>
            <button type="submit" class="primary" :disabled="!form.text.trim()">{{ $t('prep.debrief.send') }}</button></div>
        </form>
      </template>
    </template>
  </div>

  <ExperienceDrawer v-if="opened" :key="opened.id" :exp="opened" @close="opened = null" @changed="(x) => { opened = x; load(); ctx.load() }" @deleted="() => { opened = null; load(); ctx.load() }" />
</template>
