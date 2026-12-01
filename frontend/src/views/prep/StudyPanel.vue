<script setup>
import { t as T } from '../../i18n/catalog'
// The Study & practice tab: the content of this round by kind - knowledge modules, question sets, guides and briefs,
// checklists, and the older documents (Markdown) - one line each: what it is, how long, the part of the round it is
// for, how far it was studied or how the last practice went. A piece opens in the study workspace; a set is practised
// (learning: the solution after each answer) or taken as a mock. An older document can be turned into structured
// content (the AI does it; the original stays). Below: the practices of this round, and free practice on a question of
// the applicant's own (the older practice box, with its answers).
import { computed, inject, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Menu from '../../components/Menu.vue'
import Popover from '../../components/Popover.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import Trunc from '../../components/Trunc.vue'
import AttemptItem from './AttemptItem.vue'
import PracticeBox from './PracticeBox.vue'
import { ARTIFACT_KINDS, assessmentOf, contentGroups, isLegacy, practiceFigures, practicesOf, rootOf, studyProgress } from '../../prep'
import { ask, fmtTime, run } from '../../ui'

const ctx = inject('prep')
const acts = inject('prepActions')
const route = useRoute()
const d = computed(() => ctx.data)
const s = computed(() => d.value.session)
const arts = computed(() => d.value.artifacts || [])
const groups = computed(() => contentGroups(arts.value))

// --- a piece's line -------------------------------------------------------------------------------------------------------------
const COMPONENTS = ['coding', 'sql', 'system_design', 'tech_knowledge', 'project_deep_dive', 'behavioral', 'motivation', 'situational', 'case', 'domain', 'communication', 'other']
function componentName(key) {
  if (!key) return ''
  const c = assessmentOf(s.value).components.find((x) => x.key === key)
  if (c && c.name) return c.name
  return COMPONENTS.includes(key) ? T('prep.component.' + key) : key
}
function progressText(a) {
  if (a.ctype === 'question_set') {
    const last = practicesOf(d.value.practices, rootOf(a))[0]
    const f = practiceFigures(last)
    if (f) return f.points !== null ? T('prep.planx.lastScored', { answered: f.answered, total: f.total, points: f.points, max: f.max }) : T('prep.planx.lastAnswered', { answered: f.answered, total: f.total })
    return last && last.state === 'active' ? T('prep.planx.underway') : T('prep.ws.notPractised')
  }
  const p = studyProgress(s.value.progress, rootOf(a))
  if (!p) return ''
  if (p.done) return T('prep.ws.studied')
  return p.kind === 'study' ? T('prep.ws.sectionsDone', { n: p.n }, p.n) : T('prep.ws.itemsChecked', { n: p.n }, p.n)
}
const kindName = (a) => (isLegacy(a) ? T('prep.kind.' + (ARTIFACT_KINDS.includes(a.kind) ? a.kind : 'brief')) : '')

// --- what a piece does --------------------------------------------------------------------------------------------------------
function menuOf(a) {
  if (a.linked) return [{ id: 'open', label: T('prep.mat.open'), icon: 'book' }]      // (a shared piece of another session: changed only there)
  return [
    { id: 'open', label: T('prep.mat.open'), icon: 'book' },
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
  if (id === 'open') return acts.openLearn(rootOf(a))
  if (id === 'convert') return convert(a)
  if (id === 'regenerate') return regenerate(a)
  if (id === 'delete') return remove(a)
}

// --- a new piece (of a kind, with what it is for) ---------------------------------------------------------------------------------
const kind = ref('questions')
const objective = ref('')
async function make(closePop) {
  const before = new Set(arts.value.map((a) => a.id))
  const r = await run(() => api.post(`/preparation/sessions/${ctx.id}/artifacts`, { kind: kind.value, objective: objective.value.trim() }), T('prep.mat.queued'), null, { form: 'prep-new-mat' })
  if (!r) return
  closePop()
  objective.value = ''
  ctx.expect('art-' + kind.value, T('prep.wait.material', { kind: T('prep.kind.' + kind.value) }), (x) => x.artifacts.some((a) => !before.has(a.id)), r.task_id)
}

// --- practices -------------------------------------------------------------------------------------------------------------------
const practices = computed(() => [...(d.value.practices || [])].sort((a, b) => String(b.started_at || '').localeCompare(String(a.started_at || '')) || b.id - a.id))
const setTitle = (p) => { const a = arts.value.find((x) => Number(rootOf(x)) === Number(p.set_id)); return a ? a.title : T('prep.ws.setGone') }
const practiceLink = (p) => '/preparation/sessions/' + ctx.id + '/practice/' + p.id
function resultOf(p) {
  if (p.state === 'active') return T('prep.planx.underway')
  if (p.state === 'abandoned') return T('prep.ws.abandoned')
  const f = practiceFigures(p)
  if (!f) return ''
  return f.points !== null ? T('prep.planx.lastScored', { answered: f.answered, total: f.total, points: f.points, max: f.max }) : T('prep.planx.lastAnswered', { answered: f.answered, total: f.total })
}

// --- free practice (a question of the applicant's own) -------------------------------------------------------------------------------
const attempts = computed(() => (d.value.attempts || []).filter((x) => !x.kind || x.kind === 'custom'))
const customOpen = ref(!!route.query.attempt)
const openAttempt = computed(() => String(route.query.attempt || ''))
</script>

<template>
  <div class="card">
    <CardHead :title="$t('prep.ws.contentTitle')" :note="arts.length ? String(arts.length) : ''">
      <Popover :label="$t('prep.mat.new')" align="end" :width="360">
        <template #trigger="{ toggle, attrs }"><button class="sm" v-bind="attrs" @click="toggle"><Icon name="plus" />{{ $t('prep.mat.new') }}</button></template>
        <template #default="{ close: closePop }">
          <form class="prep-pop-form" @submit.prevent="make(closePop)">
            <label class="field"><span>{{ $t('prep.mat.kind') }}</span>
              <AaSelect v-model="kind" data-first><option v-for="k in ARTIFACT_KINDS" :key="k" :value="k">{{ $t('prep.kind.' + k) }}</option></AaSelect></label>
            <label class="field"><span>{{ $t('prep.mat.objective') }}</span>
              <textarea v-model="objective" class="prose" rows="3" maxlength="2000" :placeholder="$t('prep.mat.objectiveHint')"></textarea></label>
            <FormError name="prep-new-mat" />
            <div class="actions form-acts"><span class="grow"></span><button type="submit" class="primary sm">{{ $t('prep.mat.write') }}</button></div>
          </form>
        </template>
      </Popover>
    </CardHead>
    <p v-if="!arts.length" class="t-secondary prep-empty-line">{{ $t('prep.mat.none') }}</p>
    <section v-for="g in groups" :key="g.group" class="prep-group">
      <h4 class="prep-group-name">{{ $t('prep.ws.group.' + g.group) }} <span class="t-meta num">{{ g.items.length }}</span></h4>
      <div class="rows tight prep-content">
        <div v-for="a in g.items" :key="a.id" class="r">
          <div class="entity">
            <div class="entity-1">
              <RouterLink v-slot="{ href, navigate }" :to="'/preparation/sessions/' + ctx.id + '/learn/' + a.id" custom>
                <Trunc as="a" class="t-primary entity-link" :href="href" :text="a.title || kindName(a)" data-notr @click="navigate" /></RouterLink>
            </div>
            <Trunc v-if="a.summary" as="div" class="t-secondary entity-2" :text="a.summary" data-notr />
            <div v-else-if="kindName(a)" class="t-secondary entity-2">{{ kindName(a) }}</div>
          </div>
          <span class="prep-content-meta t-meta">
            <Trunc v-if="a.component" class="atomic" :text="componentName(a.component)" />
            <span v-if="a.minutes" class="atomic num">{{ $t('prep.plan.min', { n: a.minutes }, a.minutes) }}</span>
            <span v-if="progressText(a)" class="atomic">{{ progressText(a) }}</span>
          </span>
          <div class="end row-acts">
            <template v-if="a.ctype === 'question_set'">
              <button class="sm" @click="acts.startPractice(rootOf(a), 'learning')">{{ $t('prep.planx.practise') }}</button>
              <button class="sm ghost" @click="acts.startPractice(rootOf(a), 'mock')">{{ $t('prep.planx.mock') }}</button>
            </template>
            <button v-else class="sm ghost" @click="acts.openLearn(rootOf(a))">{{ $t('prep.mat.open') }}</button>
            <Menu :label="$t('prep.mat.menu', { title: a.title })" :items="menuOf(a)" @pick="(id) => onPick(a, id)" />
          </div>
        </div>
      </div>
    </section>
  </div>

  <div class="card">
    <CardHead :title="$t('prep.ws.practices')" :note="practices.length ? String(practices.length) : ''">
      <button class="sm ghost" aria-haspopup="dialog" @click="customOpen = true"><Icon name="edit" />{{ $t('prep.ws.custom') }}<span v-if="attempts.length" class="t-meta num">{{ attempts.length }}</span></button>
    </CardHead>
    <p v-if="!practices.length" class="t-secondary prep-empty-line">{{ $t('prep.ws.noPractices') }}</p>
    <div v-else class="rows tight">
      <div v-for="p in practices" :key="p.id" class="r">
        <div class="entity">
          <div class="entity-1"><Trunc class="t-primary" :text="setTitle(p)" data-notr /></div>
          <div class="t-secondary entity-2">{{ $t('prep.planx.mode.' + (p.mode === 'mock' ? 'mock' : 'learning')) }} · {{ fmtTime(p.finished_at || p.started_at) }}</div>
        </div>
        <span class="t-secondary atomic num">{{ resultOf(p) }}</span>
        <div class="end"><router-link class="btn ghost sm" :to="practiceLink(p)">{{ p.state === 'active' ? $t('prep.planx.resume') : $t('prep.planx.reviewIt') }}</router-link></div>
      </div>
    </div>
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
