<script setup>
import { t as T } from '../../i18n/catalog'
// The Plan tab: a learning path. Each step says what it is and how long it takes, and has one button that opens the
// activity itself - a module to study, a set to practise, a mock, a checklist, the intelligence, a page outside - and
// a mark the applicant can tick or untick. Why it is there, what it rests on and when it is done open under it.
// Below the path: how the practices went (each set's latest result), apart from the plan's progress - a task done is
// not a score.
import { computed, inject, ref } from 'vue'
import CardHead from '../../components/CardHead.vue'
import Icon from '../../components/Icon.vue'
import Trunc from '../../components/Trunc.vue'
import { activityOf, artifactFor, planItems, planMinutes, planTotals, practiceFigures, practicesOf, rootOf } from '../../prep'
import { ask, fmtTime } from '../../ui'

const ctx = inject('prep')
const acts = inject('prepActions')
const d = computed(() => ctx.data)
const s = computed(() => d.value.session)
const plan = computed(() => planItems(s.value.plan))
const totals = computed(() => planTotals(plan.value, s.value.budget_minutes))
const mins = computed(() => planMinutes(plan.value))

async function planAgain() {
  if (plan.value.length && !(await ask(T('prep.planx.againAsk'), { ok: T('prep.plan.again') }))) return
  await acts.makePlan()
}

// --- a step -------------------------------------------------------------------------------------------------------------------
const open = ref(new Set())
const toggle = (id) => { const n = new Set(open.value); if (n.has(id)) n.delete(id); else n.add(id); open.value = n }
const pieceOf = (p) => { const a = activityOf(p); return a.root ? artifactFor(a.root, d.value.artifacts) : null }
// the step's button: none for a task the applicant only ticks, or one whose piece is gone
function actionOf(p) {
  const a = activityOf(p)
  if (a.type === 'custom') return ''
  if (a.type === 'external') return a.url ? 'external' : ''
  if (['study', 'checklist', 'practice', 'mock'].includes(a.type) && !pieceOf(p)) return ''
  return a.type
}
const BASES = ['employer_ask', 'posting_requirement', 'unverified_topic', 'applicant_material', 'earlier_debrief', 'final_check']
const hasDetail = (p) => !!(p.why || p.done_when || BASES.includes(p.basis) || (p.summary && p.why))
const lastOf = (p) => { const a = activityOf(p); return (a.type === 'practice' || a.type === 'mock') && a.root ? practicesOf(d.value.practices, rootOf(pieceOf(p)) ?? a.root)[0] || null : null }

// --- practice results ------------------------------------------------------------------------------------------------------------
const sets = computed(() => (d.value.artifacts || []).filter((a) => a.ctype === 'question_set'))
const results = computed(() => sets.value.map((a) => ({ a, last: practicesOf(d.value.practices, rootOf(a))[0] || null })).filter((x) => x.last))
</script>

<template>
  <div class="card">
    <CardHead :title="$t('prep.planx.title')" :note="plan.length ? $t('prep.plan.minutes', { planned: totals.planned, budget: s.budget_minutes }) : ''">
      <button class="sm" @click="planAgain"><Icon name="refresh" />{{ plan.length ? $t('prep.plan.again') : $t('prep.plan.make') }}</button>
    </CardHead>
    <div v-if="plan.length" class="prep-figs prep-path-figs">
      <span class="atomic"><b class="num">{{ totals.done }}/{{ totals.total }}</b> <span class="t-secondary">{{ $t('prep.ws.tasksDone') }}</span></span>
      <span class="atomic t-secondary">{{ $t('prep.planx.minutesLeft', { n: mins.left }, mins.left) }}</span>
      <span v-if="totals.over" class="atomic prep-over"><Icon name="alert" />{{ $t('prep.plan.over', { n: totals.over }, totals.over) }}</span>
    </div>
    <p v-if="!plan.length" class="t-secondary prep-empty-line">{{ $t('prep.plan.none', { n: s.budget_minutes }, s.budget_minutes) }}</p>
    <ol v-else class="prep-path">
      <li v-for="(p, i) in plan" :key="p.id" class="prep-step" :class="{ done: p.done }">
        <input type="checkbox" class="prep-step-mark" :checked="!!p.done" :aria-label="$t('prep.plan.tick', { title: p.title })" @change="acts.tick(p, $event.target.checked)" />
        <div class="prep-step-main">
          <div class="prep-step-line">
            <span class="t-meta num prep-step-n">{{ i + 1 }}</span>
            <Trunc class="t-primary prep-step-title" :text="p.title" data-notr />
            <span v-if="p.locked" class="meta small atomic">{{ $t('prep.planx.kept') }}</span>
          </div>
          <Trunc v-if="p.summary || (!hasDetail(p) && p.why)" as="div" class="t-secondary small" :lines="2" :text="p.summary || p.why" data-notr />
          <div class="prep-step-meta t-meta">
            <span class="atomic">{{ $t('prep.planx.type.' + activityOf(p).type) }}</span>
            <span v-if="p.minutes" class="atomic num">{{ $t('prep.plan.min', { n: p.minutes }, p.minutes) }}</span>
            <span v-if="lastOf(p) && practiceFigures(lastOf(p))" class="atomic">{{ practiceFigures(lastOf(p)).points !== null
              ? $t('prep.planx.lastScored', { answered: practiceFigures(lastOf(p)).answered, total: practiceFigures(lastOf(p)).total, points: practiceFigures(lastOf(p)).points, max: practiceFigures(lastOf(p)).max })
              : $t('prep.planx.lastAnswered', { answered: practiceFigures(lastOf(p)).answered, total: practiceFigures(lastOf(p)).total }) }}</span>
            <span v-else-if="lastOf(p) && lastOf(p).state === 'active'" class="atomic">{{ $t('prep.planx.underway') }}</span>
            <button v-if="hasDetail(p)" type="button" class="link-btn atomic" :aria-expanded="open.has(p.id)" @click="toggle(p.id)">{{ open.has(p.id) ? $t('prep.planx.less') : $t('prep.planx.why') }}</button>
          </div>
          <div v-if="open.has(p.id)" class="prep-step-detail">
            <p v-if="p.why && p.summary" class="t-secondary small" data-notr>{{ p.why }}</p>
            <p v-if="BASES.includes(p.basis)" class="t-meta">{{ $t('prep.planx.basis.' + p.basis) }}</p>
            <p v-if="p.done_when" class="t-meta">{{ $t('prep.plan.doneWhen', { what: p.done_when }) }}</p>
          </div>
        </div>
        <div class="prep-step-act">
          <a v-if="actionOf(p) === 'external'" class="btn sm" :href="activityOf(p).url" target="_blank" rel="noopener noreferrer"><Icon name="external" />{{ $t('prep.planx.act.external') }}</a>
          <button v-else-if="actionOf(p)" class="sm" :class="{ ghost: p.done }" @click="acts.doActivity(p)">{{ $t('prep.planx.act.' + actionOf(p)) }}</button>
        </div>
      </li>
    </ol>
  </div>

  <div v-if="results.length" class="card">
    <CardHead :title="$t('prep.planx.results')" :help="$t('prep.planx.resultsHelp')" />
    <div class="rows tight">
      <div v-for="x in results" :key="x.a.id" class="r">
        <div class="entity">
          <div class="entity-1"><Trunc class="t-primary" :text="x.a.title" data-notr /></div>
          <div class="t-secondary entity-2">{{ $t('prep.planx.mode.' + (x.last.mode === 'mock' ? 'mock' : 'learning')) }} · {{ fmtTime(x.last.finished_at || x.last.started_at) }}</div>
        </div>
        <span v-if="practiceFigures(x.last)" class="t-secondary num atomic">{{ practiceFigures(x.last).points !== null
          ? $t('prep.planx.lastScored', { answered: practiceFigures(x.last).answered, total: practiceFigures(x.last).total, points: practiceFigures(x.last).points, max: practiceFigures(x.last).max })
          : $t('prep.planx.lastAnswered', { answered: practiceFigures(x.last).answered, total: practiceFigures(x.last).total }) }}</span>
        <span v-else class="t-secondary atomic">{{ $t('prep.planx.underway') }}</span>
        <div class="end"><router-link class="btn ghost sm" :to="'/preparation/sessions/' + ctx.id + '/practice/' + x.last.id">{{ x.last.state === 'active' ? $t('prep.planx.resume') : $t('prep.planx.reviewIt') }}</router-link></div>
      </div>
    </div>
  </div>
</template>
