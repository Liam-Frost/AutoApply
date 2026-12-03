<script setup>
import { t as T } from '../../i18n/catalog'
import { computed, inject, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import DataTable from '../../components/DataTable.vue'
import DateTimeCell from '../../components/cells/DateTimeCell.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Menu from '../../components/Menu.vue'
import Popover from '../../components/Popover.vue'
import SectionHead from '../../components/SectionHead.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import Status from '../../components/Status.vue'
import Trunc from '../../components/Trunc.vue'
import AttemptItem from './AttemptItem.vue'
import PracticeBox from './PracticeBox.vue'
import { GENERATION_FORMATS, activityOf, assessmentOf, contentGroups, formatName, isLegacy, planItems, practiceFigures, practicesOf, rootOf } from '../../prep'
import { formatPercent, practiceMode, preferredPractice, progressRatio, resourceProgress } from '../../prep-visual'
import { asDate, num } from '../../i18n/format'
import { ask, fmtTime, run } from '../../ui'

const ctx = inject('prep')
const acts = inject('prepActions')
const route = useRoute()
const d = computed(() => ctx.data)
const s = computed(() => d.value.session)
const arts = computed(() => (d.value.artifacts || []).map((a) => a.ctype === 'question_set'
  ? { ...a, prefer_mock: practiceMode(a, s.value.plan) === 'mock' } : a))
const orders = ['modules', 'sets', 'simulations', 'checklists', 'guides', 'legacy']
const icons = { modules: 'book', sets: 'clipboard', simulations: 'clock', checklists: 'check', guides: 'file', legacy: 'file' }
const cards = computed(() => contentGroups(arts.value).sort((a, b) => orders.indexOf(a.group) - orders.indexOf(b.group))
  .flatMap(({ group, items }) => items.map((a) => cardOf(a, group))))
const practiceMinutes = computed(() => new Map(planItems(s.value.plan).flatMap((item) => {
  const activity = activityOf(item)
  return activity.type === 'practice' && activity.root && item.minutes > 0 ? [[Number(activity.root), item.minutes]] : []
})))

// --- a piece's line -------------------------------------------------------------------------------------------------------------
const COMPONENTS = ['coding', 'sql', 'system_design', 'tech_knowledge', 'project_deep_dive', 'behavioral', 'motivation', 'situational', 'case', 'domain', 'communication', 'other']
function componentName(key) {
  if (!key) return ''
  const c = assessmentOf(s.value).components.find((x) => x.key === key)
  if (c && c.name) return c.name
  return COMPONENTS.includes(key) ? T('prep.component.' + key) : key
}
const preferredMode = (a) => a.prefer_mock ? 'mock' : 'learning'
const practiceLabel = (mode, minutes) => T(mode === 'learning' ? 'prep.planx.practise' : minutes > 0 ? 'prep.planx.act.timed' : 'prep.planx.act.mock')
const fraction = (done, total) => T('prep.cards.fraction', { done: num(done), total: num(total) })
const durationLabel = (minutes) => T('prep.plan.min', { n: num(minutes) }, minutes)
const questionLabel = (count) => T('prep.create.questions', { n: num(count) }, count)
const activityDate = (p) => p.finished_at || p.started_at
function resultLabel(f) {
  if (!f) return T('prep.cards.noResult')
  return f.points !== null ? T('prep.visual.points', { points: num(f.points), max: num(f.max) }) : T('prep.cards.answered', { count: fraction(f.answered, f.total) })
}

function cardOf(a, group) {
  const root = rootOf(a)
  const type = group === 'simulations' ? formatName('simulation') : isLegacy(a) ? T('prep.cards.legacy')
    : a.ctype === 'external_resource' ? T('prep.content.ctype.external_resource') : formatName(a.ctype)
  const card = { a, root, group, type, component: componentName(a.component), icon: icons[group], status: '', tone: '', metric: null,
    action: T('prep.mat.open'), minutes: a.minutes }
  if (a.ctype === 'question_set') {
    const mode = preferredMode(a)
    const attempts = practicesOf(d.value.practices, root)
    const active = preferredPractice(attempts, root, mode)
    const underway = active?.state === 'active'
    const finished = attempts.find((p) => p.mode === mode && p.state === 'finished')
    const result = practiceFigures(finished)
    card.mode = mode
    card.minutes = mode === 'learning' ? a.minutes || practiceMinutes.value.get(Number(root)) : 0
    card.questions = Number.isInteger(a.question_count) ? questionLabel(a.question_count) : ''
    const allowed = underway && active.deadline_at && active.started_at ? (asDate(active.deadline_at) - asDate(active.started_at)) / 60000 : a.timed_minutes
    card.attempt = underway ? active : finished
    card.action = underway ? T('prep.planx.resume') : finished ? T('prep.planx.reviewIt') : practiceLabel(mode, allowed)
    card.status = underway ? T('prep.planx.underway') : result ? T(result.points == null ? 'prep.cards.unscored' : 'prep.cards.practised')
      : T(finished ? 'prep.cards.noResult' : 'prep.ws.notPractised')
    card.tone = underway ? 'info' : result?.points != null ? 'ok' : ''
    if (group === 'simulations') {
      if (!(allowed > 0)) card.type = T('prep.planx.mode.mock')
      card.metric = allowed > 0 ? { value: durationLabel(Math.round(allowed)), label: T('prep.cards.timeLimit') } : null
    } else if (result?.points != null) {
      const ratio = progressRatio(result.points, result.max)
      card.metric = { value: formatPercent(ratio), label: T('prep.cards.points', { count: fraction(result.points, result.max) }), ratio, color: 'score' }
    } else if (result) {
      card.metric = { value: fraction(result.answered, result.total), label: T('prep.cards.questionsAnswered') }
    } else if (Number.isInteger(a.question_count)) {
      card.metric = { value: num(a.question_count), label: T('prep.cards.questions') }
      card.questions = ''
    }
  } else if (group === 'modules' || group === 'checklists') {
    const p = resourceProgress(a, s.value.progress)
    const checklist = group === 'checklists'
    card.status = p.complete ? T(checklist ? 'prep.cards.checklistComplete' : 'prep.ws.studied') : p.done > 0 ? T('prep.planx.underway') : T('prep.cards.notStarted')
    card.tone = p.complete ? 'ok' : p.done > 0 ? 'info' : ''
    card.action = checklist ? T('prep.planx.act.checklist') : p.complete ? T('prep.mat.open') : p.done > 0 ? T('prep.cards.continueStudy') : T('prep.planx.act.study')
    if (p.total > 0) card.metric = { value: fraction(p.done, p.total), label: T(checklist ? 'prep.cards.itemsChecked' : 'prep.cards.sectionsDone'), ratio: p.ratio,
      color: checklist ? 'checklist' : '' }
  } else if (group === 'legacy') {
    card.status = formatName(a.kind)
  }
  return { ...card, menu: menuOf(a) }
}

// --- what a piece does --------------------------------------------------------------------------------------------------------
function menuOf(a) {
  const otherMode = preferredMode(a) === 'mock' ? 'learning' : 'mock'
  const mode = preferredMode(a)
  const latest = a.ctype === 'question_set' ? preferredPractice(d.value.practices, rootOf(a), mode) : null
  const practice = a.ctype === 'question_set' ? [
    ...(latest?.state === 'finished' ? [{ id: mode, label: practiceLabel(mode, a.timed_minutes), icon: 'refresh' }] : []),
    { id: otherMode, label: practiceLabel(otherMode, a.timed_minutes), icon: 'play' },
    { id: 'open', label: T('prep.cards.viewQuestions'), icon: 'book' }] : []
  if (a.linked) return practice
  return [
    ...practice,
    ...(isLegacy(a) ? [{ id: 'convert', label: T('prep.ws.convert'), icon: 'refresh' }] : []),
    { id: 'regenerate', label: T('prep.mat.regenerate'), icon: 'refresh' },
    { divider: true },
    { id: 'delete', label: T('prep.mat.delete'), icon: 'trash', danger: true },
  ]
}
async function regenerate(a) {
  if (!(await ask(T('prep.mat.regenerateAsk', { title: a.title }), { ok: T('prep.mat.regenerate') }))) return
  const r = await run(() => api.post(`/preparation/artifacts/${a.id}/regenerate`), T('prep.mat.regenerating'), null)
  if (r) ctx.expect('regen-' + a.id, T('prep.wait.regenerate', { title: a.title }), (x) => x.artifacts.some((y) => y.replaces_id === a.id), r.task_id)
}
async function convert(a) {
  if (!(await ask(T('prep.ws.convertAsk', { title: a.title }), { ok: T('prep.ws.convert') }))) return
  // (the typed piece is the next version of this one; the Markdown stays as the version before it)
  const r = await run(() => api.post(`/preparation/artifacts/${a.id}/convert`), T('prep.ws.converting'), null)
  if (r) ctx.expect('convert-' + a.id, T('prep.ws.convertWait', { title: a.title }), (x) => x.artifacts.some((y) => y.replaces_id === a.id && y.ctype), r.task_id)
}
async function remove(a) {
  if (!(await ask(T('prep.mat.deleteAsk', { title: a.title }), { danger: true }))) return
  await run(() => api.del('/preparation/artifacts/' + a.id), T('prep.mat.deleted'), ctx.load)
}
function onPick(a, id) {
  if (id === 'mock' || id === 'learning') return acts.startPractice(rootOf(a), id)
  if (id === 'open') return acts.openLearn(rootOf(a))
  if (id === 'convert') return convert(a)
  if (id === 'regenerate') return regenerate(a)
  if (id === 'delete') return remove(a)
}

// --- a new piece (of a kind, with what it is for) ---------------------------------------------------------------------------------
const form = ref({ kind: 'question_set', purpose: 'custom', objective: '' })
const purposes = ['technical', 'behavioral', 'project', 'company', 'format', 'checklist', 'custom']
async function make(close) {
  const { kind, purpose, objective } = form.value
  const before = new Set(arts.value.map((a) => a.id))
  const focus = [purpose === 'custom' ? '' : T('prep.create.purpose.' + purpose), objective.trim()].filter(Boolean).join('\n')
  const r = await run(() => api.post(`/preparation/sessions/${ctx.id}/artifacts`, { kind, objective: focus.slice(0, 2000) }), T('prep.mat.queued'), null, { form: 'prep-new-mat' })
  if (!r) return
  close()
  form.value.objective = ''
  ctx.expect('art-' + kind, T('prep.wait.material', { kind: formatName(kind) }), (x) => x.artifacts.some((a) => !before.has(a.id) && a.ctype === (kind === 'simulation' ? 'question_set' : kind)), r.task_id)
}

// --- practices -------------------------------------------------------------------------------------------------------------------
const practices = computed(() => [...(d.value.practices || [])].sort((a, b) => String(b.started_at || '').localeCompare(String(a.started_at || '')) || b.id - a.id))
const setTitle = (p) => { const a = arts.value.find((x) => Number(rootOf(x)) === Number(p.set_id)); return a ? a.title : T('prep.ws.setGone') }
const practiceLink = (p) => '/preparation/sessions/' + ctx.id + '/practice/' + p.id
const practiceColumns = computed(() => [
  { id: 'title', header: T('prep.cards.history.title'), min: 112, flex: 2 },
  { id: 'mode', header: T('prep.cards.history.mode'), min: 83, max: 140, flex: 1 },
  { id: 'date', header: T('prep.cards.history.date'), min: 112, max: 176, flex: 1, priority: 1 },
  { id: 'result', header: T('prep.practice.result.title'), min: 130, flex: 1 },
  { id: 'action', header: T('prep.cards.history.action'), width: 118, align: 'end' },
])

// --- free practice (a question of the applicant's own) -------------------------------------------------------------------------------
const attempts = computed(() => (d.value.attempts || []).filter((x) => !x.kind || x.kind === 'custom'))
const customOpen = ref(!!route.query.attempt)
const openAttempt = computed(() => String(route.query.attempt || ''))
</script>

<template>
  <section class="prep-library" :aria-label="$t('prep.cards.resources')">
    <SectionHead :title="$t('prep.cards.resources')" :count="arts.length || null">
      <button class="sm ghost" @click="acts.openStories()">{{ $t('prep.story.bank') }}</button>
      <Popover :label="$t('prep.mat.new')" align="end" :width="420">
        <template #trigger="{ attrs, toggle }">
          <button class="sm primary" v-bind="attrs" @click="toggle"><Icon name="plus" />{{ $t('prep.mat.new') }}</button>
        </template>
        <template #default="{ close }">
          <form class="prep-pop-form" @submit.prevent="make(close)">
            <label class="field">{{ $t('prep.create.format') }}
              <AaSelect v-model="form.kind" data-first><option v-for="kind in GENERATION_FORMATS" :key="kind" :value="kind">{{ formatName(kind) }}</option></AaSelect>
            </label>
            <label class="field">{{ $t('prep.create.focus') }}
              <AaSelect v-model="form.purpose"><option v-for="purpose in purposes" :key="purpose" :value="purpose">{{ $t('prep.create.purpose.' + purpose) }}</option></AaSelect>
            </label>
            <label class="field">{{ $t('prep.mat.objective') }}
              <textarea v-model="form.objective" class="prose" rows="3" maxlength="2000" :placeholder="$t('prep.mat.objectiveHint')"></textarea>
            </label>
            <FormError name="prep-new-mat" />
            <div class="actions form-acts">
              <span class="grow"></span>
              <button type="submit" class="primary sm">{{ $t('prep.mat.write') }}</button>
            </div>
          </form>
        </template>
      </Popover>
    </SectionHead>
    <p v-if="!cards.length" class="t-secondary prep-empty-line">{{ $t('prep.mat.none') }}</p>
    <div v-else class="prep-library-grid">
      <article v-for="card in cards" :key="card.a.id" class="card prep-resource" :class="'prep-resource-' + card.group">
        <header class="prep-resource-head">
          <span class="prep-resource-icon"><Icon :name="card.icon" /></span>
          <Trunc class="t-secondary" :text="card.type" />
          <Menu v-if="card.menu.length" size="sm" :label="$t('prep.mat.menu', { title: card.a.title || card.type })" :items="card.menu" @pick="(id) => onPick(card.a, id)" />
        </header>
        <Trunc as="h4" class="prep-resource-title" :text="card.a.title || card.type" data-notr />
        <div v-if="card.component || card.minutes || (card.questions && card.group !== 'simulations')" class="prep-resource-meta t-meta">
          <Trunc v-if="card.component" :text="card.component" />
          <span v-if="card.minutes" class="num">{{ durationLabel(card.minutes) }}</span>
          <span v-if="card.questions && card.group !== 'simulations'" class="num">{{ card.questions }}</span>
        </div>
        <div v-if="card.metric || (card.group === 'simulations' && card.questions)" class="prep-resource-figures">
          <div class="prep-resource-values">
            <div v-if="card.metric">
              <strong class="num">{{ card.metric.value }}</strong>
              <span class="t-meta">{{ card.metric.label }}</span>
            </div>
            <div v-if="card.group === 'simulations' && card.questions">
              <strong class="num">{{ num(card.a.question_count) }}</strong>
              <span class="t-meta">{{ $t('prep.cards.questions') }}</span>
            </div>
          </div>
          <progress v-if="card.metric?.ratio != null" :class="card.metric.color" :value="card.metric.ratio" max="1" :aria-label="card.metric.label" :aria-valuetext="card.metric.value" />
        </div>
        <Trunc v-else-if="card.a.summary" as="p" :lines="2" class="prep-resource-summary t-secondary" :text="card.a.summary" data-notr />
        <footer class="prep-resource-foot">
          <Status v-if="card.status" :label="card.status" :tone="card.tone" />
          <RouterLink v-if="card.attempt" class="btn sm ghost" :to="practiceLink(card.attempt)">{{ card.action }}<Icon name="forward" /></RouterLink>
          <button v-else-if="card.mode" class="sm ghost" @click="acts.startPractice(card.root, card.mode)">{{ card.action }}<Icon name="forward" /></button>
          <button v-else class="sm ghost" @click="acts.openLearn(card.root)">{{ card.action }}<Icon name="forward" /></button>
        </footer>
      </article>
    </div>
  </section>

  <div class="card prep-practice-history">
    <CardHead :title="$t('prep.ws.practices')" :note="practices.length ? String(practices.length) : ''">
      <button class="sm ghost" aria-haspopup="dialog" @click="customOpen = true"><Icon name="edit" />{{ $t('prep.ws.custom') }}<span v-if="attempts.length" class="t-meta num">{{ attempts.length }}</span></button>
    </CardHead>
    <p v-if="!practices.length" class="t-secondary prep-empty-line">{{ $t('prep.ws.noPractices') }}</p>
    <DataTable v-else :columns="practiceColumns" :rows="practices" density="compact" :label="$t('prep.ws.practices')">
      <template #cell-title="{ row }"><Trunc class="t-primary" :text="setTitle(row)" data-notr /></template>
      <template #cell-mode="{ row }"><Trunc class="t-secondary" :text="$t(row.mode === 'mock' ? 'prep.planx.mode.mock' : 'prep.planx.mode.learning')" /></template>
      <template #cell-date="{ row }"><DateTimeCell :primary="fmtTime(activityDate(row))" /></template>
      <template #cell-result="{ row }">
        <Status v-if="row.state === 'active'" tone="info" :label="$t('prep.planx.underway')" />
        <Status v-else-if="row.state === 'abandoned'" :label="$t('prep.ws.abandoned')" />
        <Trunc v-else class="t-secondary num" :text="resultLabel(practiceFigures(row))" />
      </template>
      <template #cell-action="{ row }">
        <router-link class="btn ghost sm" :to="practiceLink(row)">{{ row.state === 'active' ? $t('prep.planx.resume') : $t('prep.planx.reviewIt') }}</router-link>
      </template>
    </DataTable>
  </div>

  <SideDrawer v-if="customOpen" :title="$t('prep.ws.custom')" :sub="$t('prep.ws.customSub')" @close="customOpen = false">
    <PracticeBox :artifact="null" />
    <h4 class="prep-group-name prep-custom-att">{{ $t('prep.att.title') }} <span v-if="attempts.length" class="t-meta num">{{ attempts.length }}</span></h4>
    <p v-if="!attempts.length" class="t-secondary">{{ $t('prep.att.none') }}</p>
    <ol v-else class="prep-attempts">
      <AttemptItem v-for="x in attempts" :key="x.id" :attempt="x" :artifact="arts.find((a) => a.id === x.artifact_id) || null" :start-open="openAttempt === String(x.id)" />
    </ol>
  </SideDrawer>
</template>

<style scoped>
.prep-library { container-type: inline-size; max-inline-size: 59rem; }
.prep-library-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s4); }
.prep-resource { display: flex; flex-direction: column; gap: var(--s2); min-width: 0; margin: 0; padding: var(--s4); box-shadow: none; }
.prep-resource-head, .prep-resource-meta, .prep-resource-foot { display: flex; align-items: center; gap: var(--s2); min-width: 0; }
.prep-resource-head > .cut { flex: 1; }
.prep-resource-icon { display: grid; place-items: center; flex: none; width: var(--h-xs); height: var(--h-xs); border-radius: var(--r-sm); color: var(--primary); background: var(--info-soft); }
.prep-resource-icon svg { width: var(--s4); height: var(--s4); }
.prep-resource-checklists .prep-resource-icon { color: var(--ok); background: var(--ok-soft); }
.prep-resource-simulations .prep-resource-icon { color: var(--ev-assessment-fg); background: var(--ev-assessment-bg); }
.prep-resource-guides .prep-resource-icon, .prep-resource-legacy .prep-resource-icon { color: var(--text-2); background: var(--neutral-soft); }
.prep-resource-title { font-size: var(--fs-ml); font-weight: var(--fw-semibold); margin: 0; }
.prep-resource-meta { flex-wrap: wrap; }
.prep-resource-meta > .cut { max-width: 100%; }
.prep-resource-summary { margin: 0; }
.prep-resource-figures { display: grid; gap: var(--s2); padding-block: var(--s1); }
.prep-resource-values { display: flex; flex-wrap: wrap; gap: var(--s2) var(--s5); }
.prep-resource-values > div { display: grid; gap: var(--s1); }
.prep-resource-values strong { font-size: var(--fs-2xl); font-weight: var(--fw-semibold); line-height: 1.1; }
.prep-resource-figures progress { --resource-meter: var(--primary); appearance: none; width: 100%; height: var(--s1); border: 0; border-radius: var(--r-pill); background: var(--neutral-soft); }
.prep-resource-figures progress.score, .prep-resource-figures progress.checklist { --resource-meter: var(--ok); }
.prep-resource-figures progress::-webkit-progress-bar { background: var(--neutral-soft); border-radius: inherit; }
.prep-resource-figures progress::-webkit-progress-value { background: var(--resource-meter); border-radius: inherit; }
.prep-resource-figures progress::-moz-progress-bar { background: var(--resource-meter); border-radius: inherit; }
.prep-resource-foot { flex-wrap: wrap; justify-content: space-between; margin-top: auto; border-top: 1px solid var(--border); padding-top: var(--s2); }
.prep-resource-foot > :is(button, a) { margin-inline-start: auto; color: var(--primary); }
.prep-practice-history { max-inline-size: 59rem; margin-top: var(--s5); }
@container (max-width: 35rem) {
  .prep-library-grid { grid-template-columns: minmax(0, 1fr); }
  .prep-library :deep(.section-head), .prep-library :deep(.section-head > .actions) { flex-wrap: wrap; }
}
</style>
