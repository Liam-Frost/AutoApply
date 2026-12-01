<script setup>
import { t as T } from '../../i18n/catalog'
// The Review tab: after the round. The debrief - a line, or a longer account the AI drafts into four parts that the
// applicant edits and confirms, choosing whether later rounds may use it - and, once it is confirmed, what was known
// before the round (the summary, the plan) beside what happened (the debrief), read-only: nothing is rewritten.
// Nothing here moves the application's stage. (The notes for the day are on the Overview tab.)
import { computed, inject, ref, watch } from 'vue'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import DataState from '../../components/DataState.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import ExperienceDrawer from './ExperienceDrawer.vue'
import { dataState, useRefresh } from '../../data'
import { useUnsaved } from '../../dirty'
import { assessmentOf, compareRows, ownDebrief } from '../../prep'
import { run } from '../../ui'

const ctx = inject('prep')
const s = computed(() => ctx.data.session)
const over = computed(() => ['to_review', 'done'].includes(s.value.prep_status) || ['to_review', 'done'].includes(s.value.status))
const opened = ref(null)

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
useUnsaved({ id: 'prep-debrief', label: T('prep.debrief.title'), dirty: () => !!form.value.text.trim(), discard: () => { form.value.text = '' }, scope: '/preparation/sessions/' + ctx.id + '/review' })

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
useUnsaved({ id: 'prep-draft', label: T('prep.debrief.title'), dirty: () => !!edit.value && !!mine.value && !mine.value.confirmed, save: async () => (await confirm(), !edit.value), discard: () => {}, scope: '/preparation/sessions/' + ctx.id + '/review' })

// --- before and after -------------------------------------------------------------------------------------------------------
const rows = computed(() => (mine.value && mine.value.confirmed ? compareRows(assessmentOf(s.value), s.value.plan, mine.value) : []))
</script>

<template>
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

  <!-- what was known before, beside what happened -->
  <div v-if="mine && mine.confirmed" class="card">
    <CardHead :title="$t('prep.retro.title')" :help="$t('prep.retro.help')" />
    <p v-if="!rows.length" class="t-secondary prep-empty-line">{{ $t('prep.retro.none') }}</p>
    <div v-else class="prep-cmp" role="table" :aria-label="$t('prep.retro.title')">
      <div class="prep-cmp-row prep-cmp-head" role="row">
        <span role="columnheader"></span>
        <span role="columnheader">{{ $t('prep.retro.before') }}</span>
        <span role="columnheader">{{ $t('prep.retro.after') }}</span>
      </div>
      <div v-for="r in rows" :key="r.key" class="prep-cmp-row" role="row">
        <span role="rowheader" class="prep-cmp-k">{{ $t('prep.retro.row.' + r.key) }}</span>
        <div role="cell">
          <ul v-if="r.before.length" class="prep-cmp-list" data-notr><li v-for="(x, i) in r.before" :key="i">{{ x }}</li></ul>
          <span v-else class="none">—</span>
        </div>
        <div role="cell">
          <ul v-if="r.after.length" class="prep-cmp-list" data-notr><li v-for="(x, i) in r.after" :key="i">{{ x }}</li></ul>
          <span v-else class="none">—</span>
        </div>
      </div>
    </div>
  </div>

  <ExperienceDrawer v-if="opened" :key="opened.id" :exp="opened" @close="opened = null" @changed="(x) => { opened = x; load(); ctx.load() }" @deleted="() => { opened = null; load(); ctx.load() }" />
</template>
