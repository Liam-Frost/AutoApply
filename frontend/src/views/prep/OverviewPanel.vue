<script setup>
import { t as T } from '../../i18n/catalog'
// The Overview tab: what to do next (one step, its minutes, its button), how far the plan is, the parts of the round,
// the few facts that matter most (from the summary, each with how sure it is), earlier rounds of the applicant's own
// that match, and their notes for the day. Everything else is on its own tab: this page is read in a glance.
import { computed, inject, ref, watch } from 'vue'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Trunc from '../../components/Trunc.vue'
import ExperienceDrawer from './ExperienceDrawer.vue'
import { useUnsaved } from '../../dirty'
import { listed } from '../../i18n/format'
import { assessmentOf, intelStatus, planItems, planMinutes, planTotals, roundParts, whyMatched } from '../../prep'
import { run } from '../../ui'

const props = defineProps({ next: { type: Object, default: null } })
const ctx = inject('prep')
const acts = inject('prepActions')
const d = computed(() => ctx.data)
const s = computed(() => d.value.session)

// --- the next step ---------------------------------------------------------------------------------------------------------
const nextTitle = computed(() => {
  const n = props.next
  if (!n) return ''
  if (n.kind === 'confirm_completion') return T('recruitment.time.completion_unconfirmed')
  return n.item && n.item.title ? n.item.title : T('prep.ws.nextWhat.' + n.kind)
})
const nextWhy = computed(() => (props.next && props.next.item ? props.next.item.summary || props.next.item.why || '' : ''))

// --- the plan's progress -----------------------------------------------------------------------------------------------------
const plan = computed(() => planItems(s.value.plan))
const totals = computed(() => planTotals(plan.value, s.value.budget_minutes))
const mins = computed(() => planMinutes(plan.value))
const share = computed(() => (totals.value.total ? Math.round((totals.value.done / totals.value.total) * 100) : 0))

// --- the round and what is known -------------------------------------------------------------------------------------------
const parts = computed(() => roundParts(s.value))
const assessment = computed(() => assessmentOf(s.value))
const keyFacts = computed(() => assessment.value.overview.slice(0, 5))
const TAG = { confirmed: 'info', reported: '', inferred: '', unknown: 'quiet', conflict: 'warn' }

// --- earlier rounds ---------------------------------------------------------------------------------------------------------
const earlier = computed(() => d.value.experiences || [])
const opened = ref(null)
const whyOf = (e) => listed(whyMatched(e))

// --- notes for the day --------------------------------------------------------------------------------------------------------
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
useUnsaved({ id: 'prep-notes', label: T('prep.notes.title'), dirty: notesDirty, save: saveNotes, discard: () => { notes.value = savedNotes } })
</script>

<template>
  <div class="prep-ov">
    <div class="prep-ov-main">
      <!-- the next step -->
      <div class="card prep-next">
        <div class="prep-next-label t-meta">{{ $t('prep.ws.nextLabel') }}</div>
        <template v-if="next">
          <div class="prep-next-line">
            <div class="grow prep-next-what">
              <Trunc as="div" class="prep-next-title" :text="nextTitle" :lines="2" data-notr />
              <Trunc v-if="nextWhy" as="div" class="t-secondary small" :text="nextWhy" :lines="2" data-notr />
            </div>
            <span v-if="next.minutes" class="t-secondary num atomic">{{ $t('prep.plan.min', { n: next.minutes }, next.minutes) }}</span>
            <button class="primary" @click="acts.doNext()">{{ $t(next.kind === 'confirm_completion' ? 'recruitment.action.confirm_completion' : 'prep.ws.next.' + next.kind) }}</button>
          </div>
        </template>
        <p v-else class="t-secondary prep-empty-line">{{ $t('prep.ws.nothingNext') }}</p>
      </div>

      <!-- the plan -->
      <div class="card">
        <CardHead :title="$t('prep.ws.planTitle')">
          <button class="sm ghost" @click="ctx.openTab('plan')">{{ $t('prep.ws.openPlan') }}</button>
        </CardHead>
        <p v-if="!totals.total" class="t-secondary prep-empty-line">{{ $t('prep.plan.none', { n: s.budget_minutes }, s.budget_minutes) }}</p>
        <template v-else>
          <div class="prep-meter" role="progressbar" :aria-valuenow="totals.done" aria-valuemin="0" :aria-valuemax="totals.total" :aria-label="$t('prep.ws.planTitle')">
            <span :style="{ width: share + '%' }"></span>
          </div>
          <div class="prep-figs">
            <span class="atomic"><b class="num">{{ totals.done }}/{{ totals.total }}</b> <span class="t-secondary">{{ $t('prep.ws.tasksDone') }}</span></span>
            <span class="atomic t-secondary">{{ $t('prep.ws.minutesDone', { done: mins.done, planned: totals.planned }) }}</span>
            <span class="atomic t-secondary">{{ $t('prep.budget.line', { n: s.budget_minutes }, s.budget_minutes) }}</span>
          </div>
        </template>
      </div>

      <!-- the parts of the round -->
      <div class="card">
        <CardHead :title="$t('prep.ws.partsTitle')" :help="parts.length && parts[0].generic ? $t('prep.ws.partsGuessed') : ''" />
        <p v-if="!parts.length" class="t-secondary prep-empty-line">{{ $t('prep.ws.partsNone') }}</p>
        <ul v-else class="prep-parts">
          <li v-for="p in parts" :key="p.key">
            <Trunc class="t-primary" :text="p.name" :data-notr="p.generic ? null : ''" />
            <Trunc v-if="p.format" class="t-secondary small" :text="p.format" data-notr />
            <span class="grow"></span>
            <span v-if="p.minutes" class="t-secondary small num atomic">{{ $t('prep.plan.min', { n: p.minutes }, p.minutes) }}</span>
            <span v-if="p.status" class="tag prep-st" :class="[TAG[p.status], 'st-' + p.status]">{{ $t('prep.intel.status.' + p.status) }}</span>
          </li>
        </ul>
      </div>
    </div>

    <div class="prep-ov-side">
      <!-- the facts that matter most -->
      <div class="card">
        <CardHead :title="$t('prep.ws.keyTitle')">
          <button class="sm ghost" @click="ctx.openTab('intel')">{{ $t('prep.ws.openIntel') }}</button>
        </CardHead>
        <p v-if="!keyFacts.length" class="t-secondary prep-empty-line">{{ d.claims.length ? $t('prep.ws.keyNotSummed', { n: d.claims.length }, d.claims.length) : $t('prep.ws.keyNone') }}</p>
        <dl v-else class="prep-dl">
          <template v-for="(o, i) in keyFacts" :key="i">
            <dt><Trunc :text="o.label || o.field" data-notr /></dt>
            <dd><span class="prep-dl-val" data-notr>{{ o.value || '—' }}</span>
              <span class="tag prep-st" :class="[TAG[intelStatus(o.status)], 'st-' + intelStatus(o.status)]">{{ $t('prep.intel.status.' + intelStatus(o.status)) }}</span></dd>
          </template>
        </dl>
      </div>

      <!-- earlier rounds -->
      <div class="card">
        <CardHead :title="$t('prep.earlier.title')" :help="$t('prep.earlier.help')" />
        <p v-if="!earlier.length" class="t-secondary prep-empty-line">{{ $t('prep.earlier.none') }}</p>
        <div v-else class="rows tight">
          <div v-for="e in earlier" :key="e.id" class="r">
            <div class="entity">
              <div class="entity-1"><Trunc class="t-primary" :text="$t('prep.earlier.from', { stage: $t('prep.stage.' + (e.stage || 'other')), company: e.company || '—' })" /></div>
              <Trunc as="div" class="t-secondary entity-2" :text="whyOf(e) || e.advice" />
            </div>
            <div class="end"><button class="ghost sm" aria-haspopup="dialog" @click="opened = e">{{ $t('prep.earlier.open') }}</button></div>
          </div>
        </div>
      </div>

      <!-- notes for the day -->
      <div class="card">
        <CardHead :title="$t('prep.notes.title')" :help="$t('prep.notes.help')" />
        <textarea v-model="notes" class="prose" rows="4" maxlength="20000" :aria-label="$t('prep.notes.title')" :placeholder="$t('prep.notes.hint')"></textarea>
        <FormError name="prep-notes" />
        <div class="actions form-acts"><span v-if="notesDirty()" class="t-meta grow">{{ $t('prep.notes.unsaved') }}</span><span v-else class="grow"></span>
          <button class="sm" :disabled="!notesDirty()" @click="saveNotes"><Icon name="check" />{{ $t('common.save') }}</button></div>
      </div>
    </div>
  </div>

  <ExperienceDrawer v-if="opened" :key="opened.id" :exp="opened" @close="opened = null" @changed="(x) => { opened = x; ctx.load() }" @deleted="() => { opened = null; ctx.load() }" />
</template>
