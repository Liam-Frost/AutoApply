<script setup>
import { t as T } from '../../i18n/catalog'
// The Overview tab: what to do next (one step, its minutes, its button), how far the plan is, the parts of the round,
// the few facts that matter most (from the summary, each with how sure it is), earlier rounds of the applicant's own
// that match, and their notes for the day. Everything else is on its own tab: this page is read in a glance.
import { computed, inject, ref, watch } from 'vue'
import { api } from '../../api'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Trunc from '../../components/Trunc.vue'
import ExperienceDrawer from './ExperienceDrawer.vue'
import { useUnsaved } from '../../dirty'
import { listed } from '../../i18n/format'
import { activityAction, artifactFor, assessmentOf, intelStatus, isAssessment, planItems, planMinutes, planTotals,
  practiceFigures, rootOf, roundParts, whenOf, whyMatched } from '../../prep'
import { formatPercent, practiceMode, preferredPractice, progressRatio, resourceProgress } from '../../prep-visual'
import { run } from '../../ui'

const props = defineProps({ next: { type: Object, default: null } })
const ctx = inject('prep')
const acts = inject('prepActions')
const d = computed(() => ctx.data)
const s = computed(() => d.value.session)
const recommended = computed(() => artifactFor(props.next?.artifactId, d.value.artifacts))
const nextProgress = computed(() => resourceProgress(recommended.value, s.value.progress))

// --- the next step ---------------------------------------------------------------------------------------------------------
const nextTitle = computed(() => {
  const n = props.next
  if (!n) return ''
  if (n.kind === 'confirm_completion') return T('recruitment.time.completion_unconfirmed')
  return n.item && n.item.title ? n.item.title : T('prep.ws.nextWhat.' + n.kind)
})
const nextWhy = computed(() => (props.next && props.next.item ? props.next.item.summary || props.next.item.why || '' : ''))
const nextLabel = computed(() => {
  const n = props.next
  const activity = n?.item && activityAction(n.item)
  if (!n) return ''
  if (activity === 'study' && nextProgress.value?.done && !nextProgress.value.complete) return T('prep.visual.continueStudy')
  if (['practice', 'mock', 'timed'].includes(activity) && recommended.value) {
    const mode = activity === 'practice' ? 'learning' : 'mock'
    if (preferredPractice(d.value.practices, rootOf(recommended.value), mode)?.state === 'active') return T('prep.planx.resume')
  }
  return T(activity ? 'prep.planx.act.' + activity : n?.kind === 'confirm_completion'
    ? 'recruitment.action.confirm_completion' : 'prep.ws.next.' + n?.kind)
})

// --- the plan's progress -----------------------------------------------------------------------------------------------------
const plan = computed(() => planItems(s.value.plan))
const totals = computed(() => planTotals(plan.value, s.value.budget_minutes))
const mins = computed(() => planMinutes(plan.value))
const hasPlannedTime = computed(() => plan.value.some((item) => Number(item.minutes) > 0))
const share = computed(() => progressRatio(totals.value.done, totals.value.total))
const due = computed(() => s.value.round_availability === 'expired' || (s.value.deadline && s.value.deadline.status !== 'confirmed')
  ? null : whenOf(s.value.due_at, s.value.date_only))
const latestResult = computed(() => practiceFigures((d.value.practices || []).filter((p) => p.state === 'finished')
  .sort((a, b) => String(b.finished_at || '').localeCompare(String(a.finished_at || '')))[0]))

// --- the round and what is known -------------------------------------------------------------------------------------------
const parts = computed(() => roundParts(s.value))
const assessment = computed(() => assessmentOf(s.value))
const briefStats = computed(() => {
  const field = (name) => assessment.value.overview.find((x) => x.field === name && x.value && intelStatus(x.status) !== 'unknown')
  const duration = field('duration')
  const format = field('format')
  return [
    ...(duration ? [{ label: T('prep.visual.duration'), value: duration.value, status: duration.status }] : []),
    ...(parts.value.length ? [{ label: T('prep.visual.components'), value: String(parts.value.length),
      status: parts.value[0].generic ? 'inferred' : '' }] : []),
    ...(format ? [{ label: T('prep.visual.format'), value: format.value, status: format.status }] : []),
  ]
})
const alerts = computed(() => [...new Set([
  ...assessment.value.overview.filter((x) => x.status === 'conflict').map((x) => x.label || x.field),
  ...parts.value.filter((x) => x.status === 'conflict').map((x) => x.name),
  ...assessment.value.unknown,
])].filter(Boolean))
const TAG = { confirmed: 'info', reported: '', inferred: '', unknown: 'quiet', conflict: 'warn' }
function partIcon(part) {
  const words = [part.key, part.format, part.name].join(' ').toLowerCase()
  if (/\bsql\b|database/.test(words)) return 'database'
  if (/judg|scenario|behavio|communic/.test(words)) return 'messages'
  if (/game|pattern|reasoning/.test(words)) return 'puzzle'
  return 'clipboard'
}

const quickLinks = computed(() => {
  const artifacts = d.value.artifacts || []
  const pick = (keep) => (recommended.value && keep(recommended.value) ? recommended.value : artifacts.find(keep))
  const bestSet = (mode) => {
    const sets = artifacts.filter((a) => a.ctype === 'question_set' && a.question_count && practiceMode(a, plan.value) === mode)
    return sets.find((a) => preferredPractice(d.value.practices, rootOf(a), mode)?.state === 'active') || pick((a) => sets.includes(a))
  }
  return [
    { id: 'study', icon: 'book', artifact: pick((a) => a.ctype === 'knowledge_module'), label: T('prep.visual.quickStudy') },
    { id: 'learning', icon: 'clipboard', artifact: bestSet('learning'), label: T('prep.visual.quickPractice') },
    { id: 'mock', icon: 'clock', artifact: bestSet('mock'), label: T('prep.create.simulation') },
    { id: 'checklist', icon: 'check', artifact: pick((a) => a.ctype === 'checklist'), label: T('prep.visual.quickChecklist') },
  ].filter((item) => item.artifact).map((item) => {
    const a = item.artifact
    const progress = resourceProgress(a, s.value.progress)
    const attempt = preferredPractice(d.value.practices, rootOf(a), item.id)
    const result = practiceFigures(attempt)
    const subtitle = item.id === 'study' && progress.total
      ? T('prep.study.sectionsDone', progress)
      : item.id === 'checklist' && progress.done ? T('prep.ws.itemsChecked', { n: progress.done }, progress.done)
        : attempt?.state === 'active' ? T('prep.planx.underway')
          : result?.points != null ? T('prep.visual.points', result) : a.title
    const questions = item.id === 'learning'
      ? T('prep.create.questions', { n: a.question_count }, a.question_count)
      : ''
    return { ...item, subtitle: [questions, subtitle].filter(Boolean).join(' · ') }
  })
})
function openQuick(item) {
  if (item.id === 'study' || item.id === 'checklist') return acts.openLearn(rootOf(item.artifact))
  return acts.startPractice(rootOf(item.artifact), item.id)
}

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
    <section class="card overview-hero" aria-labelledby="overview-progress">
      <div class="overview-head">
        <h3 id="overview-progress">{{ $t('prep.visual.yourPrep') }}</h3>
        <span v-if="due && !due.past" class="overview-due" :class="{ 'warn-text': due.tone === 'warn' }"><Icon name="calendar" />{{ due.secondary }}</span>
        <button v-else-if="totals.total" class="sm ghost" @click="ctx.openTab('plan')">{{ $t('prep.ws.openPlan') }}<Icon name="forward" /></button>
      </div>
      <div v-if="share !== null || next" class="overview-hero-body">
        <div v-if="share !== null" class="overview-ring" :style="{ '--filled': (share * 100) + '%' }"
          role="progressbar" :aria-valuenow="totals.done" aria-valuemin="0" :aria-valuemax="totals.total" :aria-label="$t('prep.ws.planTitle')">
          <div class="overview-ring-center">
            <strong class="num">{{ formatPercent(share) }}</strong>
            <small class="num">{{ $t('prep.visual.taskCount', totals) }}</small>
          </div>
        </div>
        <div v-if="next" class="overview-recommended">
          <div class="overview-kicker">{{ $t('prep.visual.nextActivity') }}</div>
          <Trunc as="h4" :text="nextTitle" :lines="2" data-notr />
          <div v-if="nextProgress?.total || next.minutes" class="overview-activity-meta t-secondary">
            <span v-if="nextProgress?.total && recommended?.ctype !== 'checklist'">{{ $t('prep.study.sectionsDone', nextProgress) }}</span>
            <span v-else-if="nextProgress?.total">{{ $t('prep.visual.itemCount', nextProgress) }}</span>
            <span v-if="next.minutes">{{ $t('prep.visual.plannedMinutes', { n: next.minutes }) }}</span>
          </div>
          <Trunc v-else-if="nextWhy" as="p" class="t-secondary" :text="nextWhy" :lines="2" data-notr />
          <button class="primary overview-cta" @click="acts.doNext()"><Icon name="play" />{{ nextLabel }}</button>
        </div>
        <p v-else class="t-secondary">{{ $t('prep.ws.nothingNext') }}</p>
      </div>
      <p v-else class="t-secondary">{{ $t('prep.ws.nothingNext') }}</p>
      <dl v-if="hasPlannedTime || latestResult" class="overview-metrics">
        <div v-if="hasPlannedTime">
          <dt>{{ $t('prep.visual.timeDone') }}</dt>
          <dd class="num">{{ $t('prep.plan.min', { n: mins.done }, mins.done) }}</dd>
        </div>
        <div v-if="hasPlannedTime">
          <dt>{{ $t('prep.visual.timeLeft') }}</dt>
          <dd class="num">{{ $t('prep.plan.min', { n: mins.left }, mins.left) }}</dd>
        </div>
        <div v-if="latestResult">
          <dt>{{ $t('prep.visual.lastPractice') }}</dt>
          <dd class="num">
            {{ latestResult.points === null ? $t('prep.planx.lastAnswered', latestResult) : $t('prep.visual.points', latestResult) }}
          </dd>
        </div>
      </dl>
    </section>

    <section class="card overview-brief" aria-labelledby="overview-brief">
      <div class="overview-head">
        <h3 id="overview-brief">{{ $t(isAssessment(s.stage) ? 'prep.visual.assessmentBrief' : 'prep.visual.roundBrief') }}</h3>
        <button class="sm ghost" @click="ctx.openTab('intel')">{{ $t('prep.ws.openIntel') }}<Icon name="forward" /></button>
      </div>
      <dl v-if="briefStats.length" class="overview-metrics overview-brief-metrics">
        <div v-for="item in briefStats" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd><Trunc :text="item.value" :lines="2" data-notr /></dd>
          <dd v-if="item.status" class="overview-evidence"><span class="tag prep-st" :class="[TAG[intelStatus(item.status)], 'st-' + intelStatus(item.status)]">{{ $t('prep.intel.status.' + intelStatus(item.status)) }}</span></dd>
        </div>
      </dl>
      <ul v-if="parts.length" class="overview-parts">
        <li v-for="part in parts" :key="part.key">
          <span class="overview-icon" :class="{ 'is-assessment': isAssessment(s.stage) }"><Icon :name="partIcon(part)" /></span>
          <div class="overview-part-text">
            <Trunc class="t-primary" :text="part.name" />
            <Trunc v-if="part.format || part.summary" class="t-secondary" :text="part.format || part.summary" :lines="2" data-notr />
          </div>
          <div class="overview-part-end">
            <span v-if="part.status || part.minutes" class="num">{{ part.minutes ? $t('prep.plan.min', { n: part.minutes }, part.minutes) : $t('prep.intel.status.unknown') }}</span>
            <span v-if="part.status" class="tag prep-st" :class="[TAG[part.status], 'st-' + part.status]">{{ $t('prep.intel.status.' + part.status) }}</span>
          </div>
        </li>
      </ul>
      <p v-else-if="!briefStats.length" class="t-secondary">{{ d.claims.length ? $t('prep.ws.keyNotSummed', { n: d.claims.length }, d.claims.length) : $t('prep.ws.keyNone') }}</p>
      <div v-if="alerts.length || parts[0]?.generic" class="overview-alert">
        <Icon name="alert" />
        <div>
          <strong>{{ $t('prep.visual.verifyFacts') }}</strong>
          <Trunc as="p" :lines="2" :text="alerts.length ? listed(alerts) : $t('prep.ws.partsGuessed')" />
        </div>
      </div>
    </section>

    <section v-if="quickLinks.length" class="overview-quick" aria-labelledby="overview-quick">
      <div class="overview-head"><h3 id="overview-quick">{{ $t('prep.visual.quickAccess') }}</h3></div>
      <div class="overview-quick-grid">
        <button v-for="item in quickLinks" :key="item.id" type="button" class="overview-quick-link"
          :class="'access-' + item.id" @click="openQuick(item)">
          <span class="overview-icon"><Icon :name="item.icon" /></span>
          <span class="overview-quick-copy">
            <Trunc class="t-primary" :text="item.label" />
            <Trunc class="t-meta" :text="item.subtitle" />
          </span>
          <Icon name="forward" />
        </button>
      </div>
    </section>

    <details v-if="earlier.length" class="card prep-overview-notes">
      <summary>{{ $t('prep.earlier.title') }}</summary>
      <div class="rows tight">
        <div v-for="e in earlier" :key="e.id" class="r">
          <div class="entity">
            <div class="entity-1"><Trunc class="t-primary" :text="$t('prep.earlier.from', { stage: $t('prep.stage.' + (e.stage || 'other')), company: e.company || '—' })" /></div>
            <Trunc as="div" class="t-secondary entity-2" :text="whyOf(e) || e.advice" />
          </div>
          <div class="end"><button class="ghost sm" aria-haspopup="dialog" @click="opened = e">{{ $t('prep.earlier.open') }}</button></div>
        </div>
      </div>
    </details>
    <details class="card prep-overview-notes" :open="notesDirty() || undefined">
      <summary>{{ $t('prep.notes.title') }}</summary>
      <textarea v-model="notes" class="prose" rows="4" maxlength="20000" :aria-label="$t('prep.notes.title')" :placeholder="$t('prep.notes.hint')"></textarea>
      <FormError name="prep-notes" />
      <div class="actions form-acts"><span v-if="notesDirty()" class="t-meta grow">{{ $t('prep.notes.unsaved') }}</span><span v-else class="grow"></span>
        <button class="sm" :disabled="!notesDirty()" @click="saveNotes"><Icon name="check" />{{ $t('common.save') }}</button>
      </div>
    </details>
  </div>
  <ExperienceDrawer v-if="opened" :key="opened.id" :exp="opened" @close="opened = null" @changed="(x) => { opened = x; ctx.load() }" @deleted="() => { opened = null; ctx.load() }" />
</template>

<style scoped>
.prep-ov { max-inline-size: 59rem; gap: var(--s5); }
.overview-hero, .overview-brief { padding: var(--s5); }
.overview-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--s2) var(--s4);
}
.overview-head h3 { margin: 0; font-size: var(--fs-lg); }
.overview-due { display: inline-flex; align-items: center; gap: var(--s2); font-size: var(--fs-sm); }
.overview-due > svg, .overview-alert > svg { inline-size: var(--s4); block-size: var(--s4); }
.overview-hero-body {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: var(--s5);
  padding-block: var(--s5);
}
.overview-hero-body:not(:has(.overview-ring)) { grid-template-columns: minmax(0, 1fr); }
.overview-ring {
  display: grid;
  place-items: center;
  inline-size: 7.25rem;
  aspect-ratio: 1;
  border-radius: 50%;
  background: conic-gradient(var(--primary) var(--filled), var(--surface-2) 0);
  padding: var(--s2);
}
.overview-ring-center {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  inline-size: 100%;
  block-size: 100%;
  border-radius: 50%;
  background: var(--surface);
}
.overview-ring strong { font-size: var(--fs-2xl); line-height: 1.1; }
.overview-ring small, .overview-kicker { color: var(--text-2); font-size: var(--fs-xs); }
.overview-recommended { min-width: 0; }
.overview-recommended h4 { margin: var(--s1) 0; font-size: var(--fs-xl); overflow-wrap: anywhere; }
.overview-kicker { font-weight: var(--fw-medium); }
.overview-activity-meta { display: flex; flex-wrap: wrap; gap: var(--s1) var(--s3); }
.overview-cta { margin-top: var(--s3); min-inline-size: min(100%, 15rem); white-space: normal; }
.overview-metrics {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 1fr);
  gap: var(--s2) var(--s4);
  margin: 0;
  padding-top: var(--s4);
  border-top: 1px solid var(--border);
}
.overview-metrics > div { min-width: 0; }
.overview-metrics dt { color: var(--text-2); font-size: var(--fs-xs); overflow-wrap: anywhere; }
.overview-metrics dd { margin: var(--s1) 0 0; font-size: var(--fs-lg); font-weight: var(--fw-medium); overflow-wrap: anywhere; }
.overview-brief-metrics {
  grid-auto-columns: minmax(0, 1fr);
  margin-top: var(--s3);
  padding: var(--s3) var(--s4);
  background: var(--surface-2);
  border: 0;
  border-radius: var(--r-sm);
}
.overview-brief-metrics dd { font-size: var(--fs-md); }
.overview-brief-metrics .overview-evidence { margin-top: var(--s2); }
.overview-parts { padding: 0; margin: var(--s2) 0 0; list-style: none; }
.overview-parts li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: var(--s3); padding: var(--s2) 0; }
.overview-parts li + li { border-top: 1px solid var(--border); }
.overview-part-end { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--s1) var(--s2); max-inline-size: 16rem; }
.overview-icon { display: grid; place-items: center; inline-size: 2rem; block-size: 2rem; border-radius: var(--r-sm); color: var(--primary); background: var(--primary-soft); }
.overview-icon > svg { inline-size: var(--s4); block-size: var(--s4); }
.overview-icon.is-assessment, .access-mock .overview-icon { color: var(--ev-assessment-fg); background: var(--ev-assessment-bg); }
.access-checklist .overview-icon { color: var(--ok); background: var(--ok-soft); }
.overview-alert { display: flex; align-items: flex-start; gap: var(--s2); padding: var(--s3); margin-top: var(--s2); border-radius: var(--r-sm); background: var(--warn-soft); }
.overview-alert > svg { flex-shrink: 0; color: var(--warn); }
.overview-alert > div { min-width: 0; }
.overview-alert p { margin: var(--s1) 0 0; color: var(--text-2); }
.overview-quick-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s3); margin-top: var(--s3); }
.overview-quick-link {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--s2);
  min-width: 0;
  height: auto;
  padding: var(--s3);
  border-color: var(--border);
  border-radius: var(--r-md);
  text-align: start;
  white-space: normal;
}
.overview-quick-link:hover { border-color: var(--primary); background: var(--primary-soft); }
.overview-quick-copy { min-width: 0; }
.overview-quick-copy > * { display: block; }
.overview-quick-copy .t-meta { margin-top: var(--s1); }
@media (max-width: 620px) {
  .overview-hero, .overview-brief { padding: var(--s4); }
  .overview-hero-body { gap: var(--s3); }
  .overview-ring { inline-size: 5.5rem; }
  .overview-ring strong { font-size: var(--fs-xl); }
  .overview-part-end { flex-direction: column; align-items: flex-end; }
}
@media (max-width: 480px) {
  .overview-quick-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
