<script setup>
import { t as T } from '../../i18n/catalog'
// One piece of preparation, open to study (/preparation/sessions/:id/learn/:artifactId): a compact head (what it is,
// how long, what it teaches), the contents at the left with what is done, one section at a time in a column of reading
// width with "previous / next" and "done", and beside it the round's date, the practice that goes with it and the
// applicant's notes for the round. A checklist is ticked here; a question set is started from here. The piece's menu:
// edit it (by its structure), write it again, its versions, its details, delete it. An earlier version opens read-only.
import { computed, nextTick, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { api } from '../../api'
import DataState from '../../components/DataState.vue'
import EmptyState from '../../components/EmptyState.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Menu from '../../components/Menu.vue'
import PageHead from '../../components/PageHead.vue'
import Status from '../../components/Status.vue'
import { dataState } from '../../data'
import { useUnsaved } from '../../dirty'
import { ask, run, toast } from '../../ui'
import ContentEditor from '../../prep/content/ContentEditor.vue'
import PieceInfo from '../../prep/content/PieceInfo.vue'
import { artifactUrl } from '../../prep/content/edit'
import SetRef from '../../prep/content/blocks/SetRef.vue'
import ContextRef from '../../prep/content/blocks/ContextRef.vue'
import { plainText } from '../../prep/content/cite'
import { ctypeOf, rendererKey, rendererOf, sectionsOf } from '../../prep/content/registry'
import { neighbours, sectionAfter, startSection, studyState } from '../../prep/content/progress'
import { makeStudy, provideStudy } from '../../prep/content/study'

const props = defineProps({ id: { type: String, default: '' }, artifactId: { type: String, default: '' } })
const route = useRoute()
const router = useRouter()
const sid = computed(() => String(props.id || route.params.id))
const aid = computed(() => String(props.artifactId || route.params.artifactId))
// (?exact=1: that very version - an earlier one opened from its versions; without it any id of the family opens the current one)
const exact = computed(() => route.query.exact === '1')

// --- reading: the piece (with its content, claims, progress) and the session (its date, assessment, pieces, notes) -------
const page = ref(null)        // GET /artifacts/{id}
const ws = ref(null)          // GET /sessions/{id}
async function read() {
  const [d, s] = await Promise.all([api.get(artifactUrl(aid.value, { sessionId: sid.value, exact: exact.value })),api.get('/preparation/sessions/' + sid.value).catch(() => null)])
  page.value = d
  if (s) ws.value = s
}
const { st, load } = dataState(read)
load()

const a = computed(() => (page.value ? page.value.artifact : null))
const content = computed(() => (a.value ? a.value.content : null))
const claims = computed(() => (page.value && page.value.claims) || [])
const root = computed(() => (a.value ? a.value.root ?? a.value.id : null))
const session = computed(() => {
  const s = { ...((page.value && page.value.session) || {}), ...((ws.value && ws.value.session) || {}) }
  if (ws.value && Array.isArray(ws.value.practices) && !Array.isArray(s.practices)) s.practices = ws.value.practices
  return s
})
const artifacts = computed(() => (ws.value && ws.value.artifacts) || [])
const study = makeStudy({ sessionId: sid.value, artifacts: () => artifacts.value, router })
provideStudy(study)
const latest = computed(() => (root.value !== null ? study.current(root.value) : null))
// (an older version, or a shared piece another session made and this one's plan uses: read and worked through here, changed only there)
const readonly = computed(() => !!a.value && (a.value.current === false || !!a.value.linked))
const ctype = computed(() => (a.value ? ctypeOf(a.value) : ''))
const key = computed(() => (a.value ? rendererKey(a.value) : ''))
const Renderer = computed(() => (a.value ? rendererOf(a.value) : null))
const workspace = computed(() => `/preparation/sessions/${sid.value}/study`)

// --- sections and where the applicant is ---------------------------------------------------------------------------------
const sections = computed(() => (a.value && key.value !== 'fallback' ? sectionsOf(a.value) : []))
const progress = computed(() => studyState(page.value && page.value.progress, root.value))
const doneSet = computed(() => new Set(progress.value.sections))
const cur = computed(() => startSection(sections.value, String(route.query.s || ''), progress.value.sections))
const near = computed(() => neighbours(sections.value, cur.value))
const curDone = computed(() => doneSet.value.has(cur.value))
const tocOpen = ref(false)
const main = ref(null)
async function go(id) {
  tocOpen.value = false
  if (id === cur.value && route.query.s === id) return
  await router.replace({ query: { ...route.query, s: id } })
  await nextTick()
  const h = main.value && main.value.querySelector('.pc-section-title')
  if (h) { h.focus({ preventScroll: true }); main.value.scrollIntoView({ block: 'start', behavior: 'smooth' }) }
}

// what the server answers to a tick or a "done" (its progress), or - when that is not in it - the piece read again
function applyProgress(r) {
  if (r && typeof r === 'object' && r.progress && typeof r.progress === 'object') page.value = { ...page.value, progress: r.progress }
  else return load()
}
async function markSection(done, thenNext = false) {
  // (the next section is the one after this one now: with no section in the address the open one moves once it is done)
  const next = sectionAfter(sections.value, String(route.query.s || ''), progress.value.sections)
  const r = await run(() => api.post(`/preparation/artifacts/${a.value.id}/progress`, { section_id: cur.value, section_done: done, session_id: Number(sid.value) }), '', null)
  if (r === false) return
  await applyProgress(r)
  if (thenNext && next) go(next)
}
const moduleDone = computed(() => progress.value.done)
// (a checklist is done by its items, a question set by its practice: neither has a "done" of its own here)
const ownDone = computed(() => !readonly.value && !['checklist', 'question_set'].includes(ctype.value))
async function markModule(done) {
  const r = await run(() => api.post(`/preparation/artifacts/${a.value.id}/progress`, { done, session_id: Number(sid.value) }), done ? T('prep.study.markedDone') : '', null)
  if (r !== false) await applyProgress(r)
}
const allSectionsDone = computed(() => sections.value.length > 0 && sections.value.every((s) => doneSet.value.has(s.id)))

// --- practice that goes with it ------------------------------------------------------------------------------------------
const setIds = computed(() => (content.value && Array.isArray(content.value.set_ids) ? content.value.set_ids : []).filter((r) => study.current(r)))
const startPractice = () => study.practise(setIds.value[0], { mode: 'learning' })

// --- the applicant's notes for the round (the session's, PATCH /sessions/{id}) -------------------------------------------
const notes = ref(null)          // what is typed; null: as saved
const savedNotes = computed(() => (ws.value && ws.value.session ? ws.value.session.notes || '' : ''))
const notesText = computed({ get: () => (notes.value === null ? savedNotes.value : notes.value), set: (v) => { notes.value = v } })
const notesDirty = () => notes.value !== null && notes.value !== savedNotes.value
async function saveNotes() {
  const r = await run(() => api.patch('/preparation/sessions/' + sid.value, { notes: notes.value }), T('prep.study.notesSaved'), null, { form: 'st-notes' })
  if (r === false) return false
  if (ws.value && ws.value.session) ws.value = { ...ws.value, session: { ...ws.value.session, notes: r && r.notes !== undefined ? r.notes : notes.value } }
  notes.value = null
  return true
}
useUnsaved({ id: 'prep-study-notes', label: T('prep.study.notes'), dirty: notesDirty, save: saveNotes, discard: () => { notes.value = null }, scope: '/preparation/sessions/' + sid.value })

// --- the piece's menu ------------------------------------------------------------------------------------------------------
const editing = ref(false)
const answers = ref(null)        // a legacy piece's answers, once revealed (the editor edits them there)
const info = ref('')             // '' | details | versions
watch([aid, exact], () => { editing.value = false; info.value = ''; answers.value = null; load() })
const menu = computed(() => [
  ...(readonly.value ? [] : [{ id: 'edit', label: T('prep.study.edit'), icon: 'edit' }, { id: 'regenerate', label: T('prep.mat.regenerate'), icon: 'refresh' }]),
  { id: 'versions', label: T('prep.study.versions'), icon: 'branch' },
  { id: 'details', label: T('prep.study.details'), icon: 'info' },
  ...(readonly.value ? [] : [{ divider: true }, { id: 'delete', label: T('prep.mat.delete'), icon: 'trash', danger: true }]),
])
function pick(id) {
  if (id === 'edit') editing.value = true
  else if (id === 'regenerate') regenerate()
  else if (id === 'delete') remove()
  else info.value = id
}
async function reveal() {
  const r = await run(() => api.post(`/preparation/artifacts/${a.value.id}/reveal`), '', null)
  if (r !== false) answers.value = r.answers || ''
}
function saved(r) {
  editing.value = false
  const id = r && (r.id ?? (r.artifact && r.artifact.id))
  if (id != null && String(id) !== aid.value) router.replace(study.learnPath(id))
  else load()
}
async function remove() {
  if (!(await ask(T('prep.mat.deleteAsk', { title: plainText(a.value.title) }), { danger: true }))) return
  const r = await run(() => api.del('/preparation/artifacts/' + a.value.id), T('prep.mat.deleted'), null)
  if (r !== false) router.push(workspace.value)
}
// Written again in the background: the page looks for the new version every few seconds (at most four minutes) and
// offers to open it.
let watching = 0
async function regenerate() {
  if (!(await ask(T('prep.mat.regenerateAsk', { title: plainText(a.value.title) }), { ok: T('prep.mat.regenerate') }))) return
  const from = a.value.id
  const r = await run(() => api.post(`/preparation/artifacts/${from}/regenerate`), T('prep.mat.regenerating'), null)
  if (r === false) return
  const mine = ++watching
  const until = Date.now() + 4 * 60 * 1000
  while (mine === watching && Date.now() < until) {
    await new Promise((res) => setTimeout(res, 5000))
    if (mine !== watching) return
    const s = await api.get('/preparation/sessions/' + sid.value).catch(() => null)
    const got = s && (s.artifacts || []).find((x) => x.replaces_id === from)
    if (got) { ws.value = s; toast(T('prep.study.newVersion'), 'ok', { to: study.learnPath(got.id), link: T('prep.study.openIt') }); return }
  }
}
watch(aid, () => { watching++ })

const kindName = computed(() => (a.value ? T('prep.content.ctype.' + ctype.value) : ''))
const objectives = computed(() => (a.value && Array.isArray(a.value.objectives) ? a.value.objectives.filter((x) => typeof x === 'string' && x.trim()) : []))
const company = computed(() => session.value.company || '')
const doneCount = computed(() => sections.value.filter((s) => doneSet.value.has(s.id)).length)
</script>

<template>
  <div class="st-page">
    <DataState v-if="!a" :s="st" :what="$t('prep.study.what')" @retry="load" />
    <template v-else>
      <DataState :s="st" :what="$t('prep.study.what')" @retry="load" />
      <PageHead :title="plainText(a.title) || kindName">
        <template #sub>
          <div class="st-sub">
            <RouterLink :to="workspace" class="app-back"><Icon name="back" />{{ company ? $t('prep.study.back', { company }) : $t('prep.study.backPlain') }}</RouterLink>
            <span class="meta">{{ kindName }}</span>
            <span v-if="a.minutes" class="meta">{{ $t('prep.content.minutes', { n: a.minutes }, a.minutes) }}</span>
            <span v-if="sections.length" class="meta num">{{ $t('prep.study.sectionsDone', { done: doneCount, total: sections.length }) }}</span>
            <Status v-if="ownDone && moduleDone" tone="ok" :label="$t('prep.study.done')" />
            <span v-if="readonly" class="tag warn">{{ $t('prep.study.earlierN', { v: a.version }) }}</span>
          </div>
        </template>
        <template v-if="!editing">
          <Menu :label="$t('prep.mat.menu', { title: plainText(a.title) })" :items="menu" @pick="pick" />
          <button v-if="ownDone" type="button" @click="markModule(!moduleDone)"><Icon :name="moduleDone ? 'x' : 'check'" />{{ moduleDone ? $t('prep.study.undoDone') : $t('prep.study.markDone') }}</button>
          <button v-if="setIds.length && !readonly" type="button" class="primary" @click="startPractice"><Icon name="play" />{{ $t('prep.study.startPractice') }}</button>
        </template>
      </PageHead>

      <div v-if="readonly" class="callout warn st-old" role="note">
        <Icon name="info" />
        <span class="grow">{{ $t('prep.study.readonly') }}</span>
        <RouterLink v-if="latest" class="btn sm" :to="study.learnPath(latest.id)">{{ $t('prep.study.openCurrent') }}</RouterLink>
      </div>

      <div v-if="!editing && (a.summary || objectives.length)" class="st-intro">
        <p v-if="a.summary" class="st-summary" data-notr>{{ plainText(a.summary) }}</p>
        <div v-if="objectives.length" class="st-objectives">
          <span class="pc-label">{{ $t('prep.study.objectives') }}</span>
          <ul><li v-for="(o, i) in objectives" :key="i" data-notr>{{ plainText(o) }}</li></ul>
        </div>
      </div>

      <div v-if="editing" class="st-edit">
        <ContentEditor :artifact="a" :answers="answers" :scope="'/preparation/sessions/' + sid + '/learn'" @cancel="editing = false" @saved="saved" @reveal="reveal" />
      </div>

      <div v-else class="st-grid" :class="{ 'has-toc': sections.length > 1 }">
        <!-- the contents: one line per section, done ones ticked; behind a button where the window is narrow -->
        <nav v-if="sections.length > 1" class="st-toc" :class="{ open: tocOpen }" :aria-label="$t('prep.study.contents')">
          <button type="button" class="st-toc-toggle" :aria-expanded="tocOpen ? 'true' : 'false'" aria-controls="st-toc-list" @click="tocOpen = !tocOpen">
            <Icon name="menu" /><span>{{ $t('prep.study.contents') }}</span><span class="t-meta num">{{ $t('prep.study.sectionsDone', { done: doneCount, total: sections.length }) }}</span><Icon name="chevron" class="st-toc-chev" />
          </button>
          <div class="st-toc-head pc-label">{{ $t('prep.study.contents') }}</div>
          <ol id="st-toc-list" class="st-toc-list">
            <li v-for="(s, i) in sections" :key="s.id">
              <button type="button" class="st-toc-item" :class="{ on: s.id === cur, done: doneSet.has(s.id) }" :aria-current="s.id === cur ? 'step' : undefined" @click="go(s.id)">
                <span class="st-toc-mark" aria-hidden="true"><Icon v-if="doneSet.has(s.id)" name="check" /><span v-else class="num">{{ i + 1 }}</span></span>
                <span class="st-toc-title" data-notr>{{ plainText(s.title) || $t('prep.content.untitled') }}</span>
                <span v-if="doneSet.has(s.id)" class="sr-only">{{ $t('prep.study.sectionDoneSr') }}</span>
              </button>
            </li>
          </ol>
        </nav>

        <article ref="main" class="st-main" :class="'st-' + key">
          <component :is="Renderer" :artifact="a" :content="content || {}" :claims="claims" :session="session" :section-id="sections.length ? cur : null"
            :questions="(page && page.questions) || []" :progress="page && page.progress" :readonly="readonly" @progress="(p) => applyProgress({ progress: p })" @reload="load" @answers="(v) => (answers = v)" />

          <!-- the end of a section: done, and on to the next -->
          <footer v-if="sections.length" class="st-foot">
            <button v-if="near.prev" type="button" class="ghost" @click="go(near.prev.id)"><Icon name="back" /><span class="st-foot-name">{{ plainText(near.prev.title) || $t('prep.study.prev') }}</span></button>
            <span class="grow"></span>
            <template v-if="!readonly">
              <template v-if="curDone">
                <Status tone="ok" :label="$t('prep.study.sectionDone')" />
                <button type="button" class="ghost sm" @click="markSection(false)">{{ $t('prep.study.undo') }}</button>
              </template>
              <button v-else-if="near.next" type="button" class="primary" @click="markSection(true, true)"><Icon name="check" />{{ $t('prep.study.doneNext') }}</button>
              <button v-else type="button" class="primary" @click="markSection(true)"><Icon name="check" />{{ $t('prep.study.markSection') }}</button>
            </template>
            <button v-if="near.next && (curDone || readonly)" type="button" @click="go(near.next.id)"><span class="st-foot-name">{{ plainText(near.next.title) || $t('prep.study.next') }}</span><Icon name="forward" /></button>
          </footer>
          <div v-if="ownDone && sections.length && allSectionsDone && !moduleDone" class="callout ok st-all" role="status">
            <Icon name="check" /><span class="grow">{{ $t('prep.study.allSections') }}</span>
            <button type="button" class="sm primary" @click="markModule(true)">{{ $t('prep.study.markDone') }}</button>
          </div>
        </article>

        <aside class="st-side" :aria-label="$t('prep.study.side')">
          <ContextRef :block="{ type: 'context_ref', what: 'due' }" :session="session" />
          <section v-if="setIds.length" class="st-card">
            <h3 class="st-card-title">{{ $t('prep.study.practice') }}</h3>
            <SetRef v-for="r in setIds" :key="r" :block="{ type: 'set_ref', set_id: r }" :session="session" :artifact="a" />
          </section>
          <section class="st-card st-notes">
            <h3 class="st-card-title"><label for="st-notes">{{ $t('prep.study.notes') }}</label></h3>
            <textarea id="st-notes" v-model="notesText" class="prose" rows="6" :placeholder="$t('prep.study.notesHint')"></textarea>
            <FormError name="st-notes" />
            <div class="actions">
              <span class="t-meta grow">{{ $t('prep.study.notesWhere') }}</span>
              <button type="button" class="sm" :disabled="!notesDirty()" @click="saveNotes">{{ $t('common.save') }}</button>
            </div>
          </section>
        </aside>
      </div>
      <EmptyState v-if="!editing && key === 'fallback' && !content && !a.body" icon="file" :title="$t('prep.content.empty')" />
    </template>

    <PieceInfo v-if="a && info" :artifact="a" :latest="latest" :session="session" :what="info" :learn-path="study.learnPath" @close="info = ''" />
  </div>
</template>
