<script setup>
import { computed, inject, ref } from 'vue'
import { useRouter } from 'vue-router'
import CardHead from '../../components/CardHead.vue'
import Icon from '../../components/Icon.vue'
import Trunc from '../../components/Trunc.vue'
import { t as T } from '../../i18n/catalog'
import { num } from '../../i18n/format'
import { activityAction, activityOf, artifactFor, planItems, planMinutes, planTotals, practiceFigures, practicesOf } from '../../prep'
import { formatPercent, preferredPractice, progressRatio, resourceProgress } from '../../prep-visual'
import { ask } from '../../ui'

const ctx = inject('prep')
const acts = inject('prepActions')
const router = useRouter()
const data = computed(() => ctx.data)
const session = computed(() => data.value.session)
const plan = computed(() => planItems(session.value.plan))
const totals = computed(() => planTotals(plan.value, session.value.budget_minutes))
const remaining = computed(() => planMinutes(plan.value).left)
const donePercent = computed(() => progressRatio(totals.value.done, totals.value.total))
const currentId = computed(() => session.value.next_action?.plan_item_id)
const expanded = ref(new Set())

const bases = ['employer_ask', 'posting_requirement', 'unverified_topic', 'applicant_material', 'earlier_debrief', 'final_check']
const manualTypes = ['intel', 'experience', 'external', 'custom']
const practiceTypes = ['practice', 'timed', 'mock']
const resumeLabels = { practice: 'prep.planx.path.resumePractice', mock: 'prep.planx.path.resumeMock', timed: 'prep.planx.path.resumeTimed' }
const icons = {
  intel: 'search', study: 'book', motivation: 'briefcase', story: 'star', practice: 'clipboard',
  timed: 'clock', mock: 'clock', checklist: 'check', experience: 'activity', external: 'external', custom: 'file',
}
const widthOf = (ratio) => ({ width: `${ratio * 100}%` })

async function planAgain() {
  if (plan.value.length && !(await ask(T('prep.planx.againAsk'), { ok: T('prep.plan.again') }))) return
  await acts.makePlan()
}

function toggleDetails(id) {
  const ids = new Set(expanded.value)
  if (ids.has(id)) ids.delete(id)
  else ids.add(id)
  expanded.value = ids
}

const steps = computed(() => plan.value.map((item) => {
  const activity = activityOf(item)
  const action = activityAction(item)
  const practice = practiceTypes.includes(activity.type)
  const mode = activity.type === 'practice' ? 'learning' : 'mock'
  const runs = practice && activity.root ? practicesOf(data.value.practices, activity.root) : []
  const preferred = preferredPractice(runs, activity.root, mode)
  const finished = runs.find((run) => run.mode === mode && run.state === 'finished')
  const run = preferred?.state === 'active' ? preferred : item.done ? finished : null
  const progress = resourceProgress(artifactFor(activity.root, data.value.artifacts), session.value.progress)
  let label = action ? `prep.planx.act.${action}` : ''
  if (run) label = run.state === 'active' ? resumeLabels[activity.type] : 'prep.planx.reviewIt'
  else if (action === 'study' && progress?.done > 0 && !item.done) label = 'prep.planx.path.continueStudy'
  return {
    item, activity, action, progress, run, label,
    status: item.done ? 'done' : item.id === currentId.value ? 'current' : 'pending',
    manual: manualTypes.includes(activity.type),
    detail: !!(item.why || item.done_when || bases.includes(item.basis)),
    figures: practiceFigures(finished),
  }
}))

function openStep(step) {
  if (step.run) return router.push(`/preparation/sessions/${ctx.id}/practice/${step.run.id}`)
  return acts.doActivity(step.item)
}
</script>

<template>
  <section class="card prep-plan-page">
    <CardHead :title="$t('prep.planx.title')">
      <button class="sm" @click="planAgain"><Icon name="refresh" />{{ plan.length ? $t('prep.plan.again') : $t('prep.plan.make') }}</button>
    </CardHead>
    <p v-if="!plan.length" class="t-secondary prep-empty-line">{{ $t('prep.plan.none', { n: session.budget_minutes }, session.budget_minutes) }}</p>
    <template v-else>
      <div class="path-summary">
        <dl class="path-metrics">
          <div><dt>{{ $t('prep.planx.path.completed') }}</dt><dd class="num">{{ num(totals.done) }}<span class="path-metric-total">/{{ num(totals.total) }}</span></dd></div>
          <div><dt>{{ $t('prep.planx.path.planned') }}</dt><dd class="num">{{ $t('prep.plan.min', { n: num(totals.planned) }, totals.planned) }}</dd></div>
          <div><dt>{{ $t('prep.planx.path.remaining') }}</dt><dd class="num">{{ $t('prep.plan.min', { n: num(remaining) }, remaining) }}</dd></div>
        </dl>
        <div class="path-overall-progress">
          <div class="path-meter" role="progressbar" :aria-label="$t('prep.planx.path.completed')" :aria-valuemax="totals.total" :aria-valuenow="totals.done">
            <span :style="widthOf(donePercent)" />
          </div>
          <span class="t-secondary num atomic">{{ formatPercent(donePercent) }}</span>
        </div>
        <span v-if="totals.over" class="t-secondary prep-over"><Icon name="alert" />{{ $t('prep.plan.over', { n: totals.over }, totals.over) }}</span>
      </div>

      <ol class="prep-path path-rail">
        <li v-for="step in steps" :key="step.item.id" class="path-node" :data-state="step.status" :aria-current="step.status === 'current' ? 'step' : undefined">
          <span class="path-marker">
            <Icon v-if="step.status === 'done'" name="check" />
            <span v-else class="path-marker-dot" aria-hidden="true" />
            <input v-if="step.manual" type="checkbox" class="prep-step-mark path-marker-control" :checked="!!step.item.done"
              :aria-label="$t('prep.plan.tick', { title: step.item.title })" @change="acts.tick(step.item, $event.target.checked)" />
            <span v-else-if="step.status === 'pending'" class="sr-only">{{ $t('prep.planx.path.pending') }}</span>
          </span>
          <div class="path-step">
            <div class="path-step-main">
              <div class="path-step-meta t-meta">
                <span class="path-kind"><Icon :name="icons[step.activity.type]" />{{ $t('prep.planx.type.' + step.activity.type) }}</span>
                <span v-if="step.item.minutes" class="num">{{ $t('prep.plan.min', { n: num(step.item.minutes) }, step.item.minutes) }}</span>
                <span v-if="step.status === 'current'" class="path-current-label">{{ $t('prep.planx.path.current') }}</span>
                <span v-else-if="step.item.done">{{ $t('prep.planx.path.done') }}</span>
              </div>
              <Trunc as="h3" :lines="2" class="path-step-title" :text="step.item.title" data-notr />
              <Trunc v-if="step.item.summary" as="p" class="path-step-summary t-secondary" :lines="2" :text="step.item.summary" data-notr />
              <div v-if="step.figures || step.run?.state === 'active' || step.detail || step.item.locked" class="path-step-meta t-meta">
                <span v-if="step.run?.state === 'active'">{{ $t('prep.planx.underway') }}</span>
                <span v-else-if="step.figures">{{ step.figures.points !== null
                  ? $t('prep.planx.lastScored', step.figures)
                  : $t('prep.planx.lastAnswered', step.figures) }}</span>
                <span v-if="step.item.locked">{{ $t('prep.planx.kept') }}</span>
                <button v-if="step.detail" class="link-btn" :aria-expanded="expanded.has(step.item.id)" @click="toggleDetails(step.item.id)">
                  {{ expanded.has(step.item.id) ? $t('prep.planx.less') : $t('prep.planx.why') }}
                </button>
              </div>
              <div v-if="step.status === 'current' && step.progress?.ratio != null" class="path-section-progress">
                <div class="path-section-label t-secondary">
                  <span>{{ $t(step.activity.type === 'checklist' ? 'prep.planx.path.itemsChecked' : 'prep.planx.path.sectionsRead', {
                    done: num(step.progress.done), total: num(step.progress.total),
                  }) }}</span>
                  <span class="num atomic">{{ formatPercent(step.progress.ratio) }}</span>
                </div>
                <div class="path-meter" role="progressbar" :aria-label="$t('prep.planx.path.activityProgress')" :aria-valuemax="step.progress.total" :aria-valuenow="step.progress.done">
                  <span :style="widthOf(step.progress.ratio)" />
                </div>
              </div>
              <div v-if="expanded.has(step.item.id)" class="path-step-detail">
                <p v-if="step.item.why" class="t-secondary" data-notr>{{ step.item.why }}</p>
                <p v-if="bases.includes(step.item.basis)" class="t-meta">{{ $t('prep.planx.basis.' + step.item.basis) }}</p>
                <p v-if="step.item.done_when" class="t-meta">{{ $t('prep.plan.doneWhen', { what: step.item.done_when }) }}</p>
              </div>
            </div>
            <div v-if="step.label" class="path-step-action">
              <a v-if="step.action === 'external'" class="btn sm" :class="{ primary: step.status === 'current', ghost: step.item.done }"
                :href="step.activity.url" target="_blank" rel="noopener noreferrer"><Icon name="external" />{{ $t(step.label) }}</a>
              <button v-else class="sm" :class="{ primary: step.status === 'current', ghost: step.item.done }"
                @click="openStep(step)">{{ $t(step.label) }}</button>
            </div>
          </div>
        </li>
      </ol>
    </template>
  </section>
</template>

<style scoped>
.prep-plan-page { container-type: inline-size; max-inline-size: 59rem; }
.path-summary {
  display: grid;
  gap: var(--s3);
  padding-block: var(--s2) var(--s4);
  margin-block-end: var(--s3);
  border-bottom: 1px solid var(--border);
}
.path-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--s2) var(--s5);
  margin: 0;
}
.path-metrics > div { border-inline-start: 1px solid var(--border); padding-inline-start: var(--s4); }
.path-metrics > div:first-child { border: 0; padding-inline-start: 0; }
.path-metrics dt { color: var(--text-2); font-size: var(--fs-sm); }
.path-metrics dd {
  margin: var(--s1) 0 0;
  color: var(--text);
  font-size: var(--fs-xl);
  font-weight: var(--fw-semibold);
  line-height: 1.1;
}
.path-metric-total { color: var(--text-2); font-weight: var(--fw-regular); }
.path-overall-progress { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s3); }
.path-meter { block-size: var(--s2); overflow: hidden; border-radius: var(--r-sm); background: var(--surface-2); }
.path-meter > span { display: block; block-size: 100%; border-radius: inherit; background: var(--primary); }
.path-rail { display: grid; }
.path-node {
  position: relative;
  display: grid;
  grid-template-columns: var(--h-sm) minmax(0, 1fr);
  align-items: start;
  gap: var(--s3);
  min-width: 0;
  padding-block-end: var(--s2);
}
.path-node:not(:last-child)::before {
  position: absolute;
  content: "";
  inset-block: var(--s4) calc(-1 * var(--s4));
  inset-inline-start: calc(var(--h-sm) / 2 - 1px);
  width: 2px;
  background: var(--border);
}
.path-marker {
  display: grid;
  place-items: center;
  position: relative;
  align-self: start;
  inline-size: var(--h-sm);
  block-size: var(--h-sm);
  margin-block-start: var(--s3);
}
.path-marker > svg, .path-marker-dot { box-sizing: border-box; inline-size: var(--s4); block-size: var(--s4); border-radius: 50%; }
.path-marker-dot { border: 2px solid var(--border-strong); background: var(--surface); }
.path-node[data-state="done"] .path-marker > svg { background: var(--ok); color: var(--surface); padding: var(--s1); }
.path-node[data-state="current"] .path-marker-dot {
  background: var(--primary);
  border-color: var(--primary);
  box-shadow: inset 0 0 0 2px var(--surface);
}
.path-marker-control { position: absolute; inset: 0; opacity: 0; inline-size: 100%; block-size: 100%; margin: 0; cursor: pointer; }
.path-marker:focus-within { outline: 2px solid var(--primary); border-radius: var(--r-sm); }
.path-step {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: var(--s2) var(--s4);
  min-width: 0;
  padding: var(--s3) var(--s4);
  border: 1px solid transparent;
}
.path-node[data-state="current"] .path-step {
  grid-template-columns: minmax(0, 1fr);
  padding-block: var(--s4);
  border-color: color-mix(in srgb, var(--primary) 50%, var(--border));
  border-radius: var(--r-md);
  background: color-mix(in srgb, var(--primary-soft) 43%, var(--surface));
}
.path-node[data-state="current"] .path-marker { margin-block-start: var(--s4); }
.path-step-main { display: grid; gap: var(--s1); min-width: 0; }
.path-step-title { margin: 0; font-size: var(--fs-md); font-weight: var(--fw-semibold); }
.path-node[data-state="current"] .path-step-title { font-size: var(--fs-lg); }
.path-step-summary { margin: 0; }
.path-step-meta, .path-kind { display: flex; gap: var(--s1) var(--s3); align-items: center; flex-wrap: wrap; }
.path-kind { gap: var(--s1); }
.path-kind > svg { inline-size: 1em; block-size: 1em; }
.path-step-meta > .link-btn { font-size: inherit; }
.path-current-label { color: var(--primary); font-weight: var(--fw-semibold); }
.path-step-action { align-self: center; justify-self: start; }
.path-node[data-state="current"] .path-step-action { margin-top: var(--s1); }
.path-section-progress { display: grid; gap: var(--s2); margin-block-start: var(--s2); }
.path-section-label { display: flex; justify-content: space-between; gap: var(--s2); }
.path-section-progress .path-meter { background: color-mix(in srgb, var(--border) 65%, var(--surface)); }
.path-step-detail { margin-block-start: var(--s2); display: grid; gap: var(--s1); overflow-wrap: anywhere; }
.path-step-detail p { margin: 0; }

@container (max-width: 480px) {
  .path-metrics { gap: var(--s2); }
  .path-metrics > div { padding-inline-start: var(--s2); }
  .path-metrics dd { font-size: var(--fs-lg); }
  .path-node { gap: var(--s1); }
  .path-step { grid-template-columns: minmax(0, 1fr); padding-inline: var(--s2); }
  .path-step-action { justify-self: start; max-width: 100%; }
}
</style>
