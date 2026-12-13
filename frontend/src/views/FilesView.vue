<script setup>
import { t as T } from '../i18n/catalog'
import { computed, onMounted, ref, watch } from 'vue'
import { api, ROOT } from '../api'
import { requestId } from '../onboarding'
import { versioned, materials, channels, uploadKind } from '../materialForms'
import MaterialPermissions from '../components/MaterialPermissions.vue'
import MaterialTexProject from '../components/MaterialTexProject.vue'
import BulkBar from '../components/BulkBar.vue'
import EmptyState from '../components/EmptyState.vue'
import FileButton from '../components/FileButton.vue'
import HelpPop from '../components/HelpPop.vue'
import Icon from '../components/Icon.vue'
import Menu from '../components/Menu.vue'
import PageHead from '../components/PageHead.vue'
import Popover from '../components/Popover.vue'
import Status from '../components/Status.vue'
import Trunc from '../components/Trunc.vue'
import DataState from '../components/DataState.vue'
import { dataState, useRefresh } from '../data'
import PdfView from '../components/PdfView.vue'
import { fmtTime, run, toast, ask, persona, visibleKind, visibleChannel } from '../ui'
import { t } from '../i18n/catalog'
import { listed } from '../i18n/format'
import { useRoute } from 'vue-router'
const route = useRoute()

const docs = ref([])
const folder = ref('base') // base | generated | all | kind:<k> | job:<id>
const q = ref('')
const showInactive = ref(false)
const cur = ref(null)
const applications = ref(null)
async function chooseApp() {
  const { applications: list } = await api.get('/applications')
  applications.value = list.filter(a => !a.sent && !a.unknown && a.draft_id && !a.archived && a.status !== 'withdrawn')
}
const requests = ref([])
const matchError = ref(false)
watch(() => cur.value?.version_id, async (version, _, cleanup) => {
  let stale = false
  cleanup(() => { stale = true })
  applications.value = null
  requests.value = []
  matchError.value = false
  if (!version || cur.value.job_id) return
  try {
    const found = await api.get('/documents/' + cur.value.id + '/supplements')
    if (!stale) requests.value = found.filter(x => x.version_id === version)
  } catch { if (!stale) matchError.value = true }
})
// where a file went: one line, the rest on request - the preview is what the panel is for
const wentOpen = ref(false)
watch(() => cur.value && cur.value.id, () => { wentOpen.value = false })
const renaming = ref(false)
const newName = ref('')
const upKind = ref('resume_site')
const picked = ref(new Set())
const seen = new Map()
const role = ref('')
const channel = ref('')
const language = ref('')
const direction = ref('')
const failed = ref([])
const renameRev = ref('')

// What a file is used as. `base` kinds are things you upload once; `generated` are written per job.
const KINDS = {
  resume_docx: T('files.page.originalRSumIn'), resume_site: T('files.page.rSumForCompany'), resume_portal: T('files.page.rSumForPd'), transcript: T('files.page.transcript'), summary_sheet: T('discovery.summary'),
  cl_template: T('files.page.coverLetterTemplate'), cl_example: T('files.page.sampleCoverLetter'), portfolio: T('files.page.portfolio'), certificate: T('files.page.certificatesProof'), reference: T('files.page.referenceLetter'), research_statement: T('files.page.researchStatement'), teaching_statement: T('files.page.teachingStatement'), publications: T('files.page.publications'), writing_sample: T('files.page.writingWorkSamples'), diversity_statement: T('files.page.diversityStatement'), source: T('files.page.materialForBuildingYour'), other: T('files.page.other'),
  cover_letter: T('files.page.coverLetter'), tailored_resume: T('files.page.tailorRSum'), made: t('files.kind.made'),
}
const GENERATED = ['cover_letter', 'tailored_resume', 'made']
const UPLOADABLE = computed(() => Object.keys(KINDS).filter((k) => visibleKind(k) && !GENERATED.includes(k) && (!persona.features.doc_kinds || persona.features.doc_kinds.includes(k))))
const kindLabel = d => visibleKind(d.kind) ? (KINDS[d.kind] || d.kind) : T('discovery.history')
const GROUPS = [
  [T('files.page.rSum'), ['resume_site', 'resume_portal', 'resume_docx']], [T('files.page.transcriptsAndCertificates'), ['transcript', 'summary_sheet', 'certificate', 'reference']],
  [T('files.page.coverLetterTemplatesAnd'), ['cl_template', 'cl_example']], [T('files.page.portfolioAndStatements'), ['portfolio', 'writing_sample', 'research_statement', 'teaching_statement', 'publications', 'diversity_statement']], [T('files.page.other'), ['source', 'other']],
]
const isGen = (d) => GENERATED.includes(d.kind)
// What a row's controls are called: two writings of one letter have the same file name, so the version is part of it.
const rowName = (d) => (d.version ? T('files.page.version2', { p0: d.name, p1: d.version }) : d.name)
const openLabel = (d) => T('files.page.open', { p0: rowName(d) })
const pickLabel = (d) => T('files.page.select', { p0: rowName(d) })
const base = computed(() => docs.value.filter((d) => !isGen(d)))
const generated = computed(() => docs.value.filter(isGen))
const count = (kinds) => base.value.filter((d) => kinds.includes(d.kind) && d.active).length

// generated files grouped by the job they were written for, newest job first
const jobs = computed(() => {
  const m = new Map()
  for (const d of generated.value) {
    const k = d.job_id || 0
    if (!m.has(k)) m.set(k, { id: k, name: d.for_job || T('files.page.noLinkedPosting'), company: d.job_company || '', title: d.job_title || '', where: d.job_where || '', stage: d.job_stage, tone: d.job_tone, archived: d.job_archived, sent: d.job_sent, over: d.job_over, files: [] })
    m.get(k).files.push(d)
  }
  return [...m.values()].sort((a, b) => b.files[0].id - a.files[0].id)
})
// The jobs in three groups, by where the application stands. What is being prepared is what one looks for; what was
// sent or shelved is kept, folded away, so that the list stays as short as the work in hand.
// (what was begun and never sent - withdrawn, not applying, the posting gone - is not "in preparation": its own group)
const SECTIONS = [['open', T('files.page.inPreparation')], ['sent', T('files.page.submitted')], ['over', T('files.page.notSent')], ['old', T('files.page.archived')]]
const sectionOf = (j) => (j.archived ? 'old' : j.sent ? 'sent' : j.over ? 'over' : 'open')
const bySection = computed(() => Object.fromEntries(SECTIONS.map(([k]) => [k, jobs.value.filter((j) => sectionOf(j) === k)])))
const unfolded = ref(new Set(['open']))
function fold(k) { const s = new Set(unfolded.value); s.has(k) ? s.delete(k) : s.add(k); unfolded.value = s }
const isOpen = (k) => unfolded.value.has(k) || bySection.value[k].some((j) => folder.value === 'job:' + j.id)
// what is narrowed to: files that went out with an application, files an application being prepared still uses; and
// whether the archived ones are shown (archived: put away, kept - a file that went out is what was sent)
const onlySent = ref(false)
const onlyInUse = ref(false)
const showArchived = ref(false)
const archivedCount = computed(() => docs.value.filter((d) => d.archived).length)
const filtersOn = computed(() => [onlySent.value, onlyInUse.value, showArchived.value, showInactive.value, role.value, channel.value, language.value, direction.value].filter(Boolean).length)
const shown = computed(() => {
  const needle = q.value.trim().toLowerCase()
  let rows = docs.value.filter((d) => showArchived.value || !d.archived)
  if (role.value) rows = rows.filter(d => d.role === role.value)
  if (channel.value) rows = rows.filter(d => !d.channels?.length || d.channels.includes(channel.value))
  if (language.value) rows = rows.filter(d => d.language === language.value)
  if (direction.value) rows = rows.filter(d => !d.directions?.length || d.directions.includes(direction.value))
  if (onlySent.value) rows = rows.filter((d) => d.sent)
  if (onlyInUse.value) rows = rows.filter((d) => d.in_use)
  if (folder.value === 'base') rows = rows.filter((d) => !isGen(d))
  else if (folder.value === 'generated') rows = rows.filter(isGen)
  else if (folder.value.startsWith('group:')) rows = rows.filter((d) => !isGen(d) && GROUPS[+folder.value.slice(6)][1].includes(d.kind))
  else if (folder.value.startsWith('job:')) rows = rows.filter((d) => isGen(d) && String(d.job_id || 0) === folder.value.slice(4))
  if (!showInactive.value && !folder.value.startsWith('job:')) rows = rows.filter((d) => d.active)
  if (needle) rows = rows.filter((d) => `${d.name} ${d.for_job} ${kindLabel(d)}`.toLowerCase().includes(needle))
  return rows
})
const inactiveCount = computed(() => docs.value.filter((d) => !d.active).length)
const totalSize = computed(() => docs.value.reduce((a, d) => a + (d.size || 0), 0))
// several things in one line, joined the way the language joins them
// A row's second line (what the file is, for which posting, since when) and its one state. Of the states only a
// missing file is loud (a .tag, in the template); the others are ordinary, the reason behind an (i).
const subOf = (d) => [kindLabel(d) + (d.version ? ' ' + T('files.page.version', { p0: d.version }) : ''), d.for_job && !folder.value.startsWith('job:') ? d.for_job : '', fmtTime(d.created_at)].filter(Boolean).join(' · ')
const metaOf = (d) => [kindLabel(d), fmtTime(d.created_at), sizeText(d.size) + (d.pages ? ' ' + T('files.page.pages', { p0: d.pages }) : '') + (d.version ? ' ' + T('files.page.version', { p0: d.version }) : '')].join(' · ')
function stateOf(d) {
  if (d.problems.length) return { tone: 'warn', label: T('files.page.hasIssues'), tip: T('files.page.selfCheckFoundProblems') }
  if (d.overwritten) return { tone: 'warn', label: T('files.page.overwritten'), tip: T('files.page.theFileOfThis') }
  if (d.archived) return { tone: '', label: t('files.archivedBadge') }
  if (d.sent) return { tone: 'ok', label: t('files.sentBadge') }
  if (!d.active) return { tone: '', label: isGen(d) ? T('files.page.versionNotInUse') : T('files.page.notInUse') }
  return null
}
const sizeText = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB')
const title = computed(() => {
  if (folder.value === 'base') return T('files.page.filesIUploaded')
  if (folder.value === 'generated') return T('files.page.filesMadeForPostings')
  if (folder.value === 'all') return T('files.page.allFiles')
  if (folder.value.startsWith('group:')) return GROUPS[+folder.value.slice(6)][0]
  const j = jobs.value.find((x) => String(x.id) === folder.value.slice(4))
  return j ? j.name : ''
})

async function read() { docs.value = await api.get('/documents'); if (cur.value) cur.value = docs.value.find((d) => d.id === cur.value.id) || null }
const act = (fn, ok) => run(fn, ok, load)
function go(f) { folder.value = f; picked.value = new Set(); cur.value = null }
function pick(d) { cur.value = d; renaming.value = false }
function togglePick(id) {
  const s = new Set(picked.value)
  if (s.has(id)) s.delete(id)
  else { s.add(id); seen.set(id, docs.value.find(d => d.id === id)?.revision) }
  picked.value = s
}
function upload(ev) {
  const files = [...ev.target.files]
  if (!files.length) return
  uploadFiles(files.map(file => ({ file, kind: uploadKind(file.name, upKind.value), request: requestId() })))
  ev.target.value = ''
}
function uploadFiles(files) {
  run(async () => {
    let last = null
    const errors = []
    for (const item of files) {
      const fd = new FormData()
      fd.append('kind', item.kind)
      fd.append('file', item.file)
      fd.append('request_id', item.request)
      try { last = await api.upload('/documents', fd) }
      catch (e) { errors.push({ ...item, message: e.message }) }
    }
    failed.value = errors
    await load()
    if (last) cur.value = docs.value.find((d) => d.id === last.id) || null
    if (last) toast(T('files.page.uploadedFiles', { p0: files.length - errors.length }))
  }, '')
}
const rename = () => act(async () => { await api.patch('/documents/' + cur.value.id, versioned(renameRev.value, { name: newName.value })); renaming.value = false }, T('files.page.renamed'))
const setKind = (k) => act(() => api.patch('/documents/' + cur.value.id, versioned(cur.value.revision, { kind: k })), T('files.page.purposeChanged'))
const setActive = (on) => act(() => api.patch('/documents/' + cur.value.id, versioned(cur.value.revision, { active: on })), on ? (isGen(cur.value) ? T('files.page.thisVersionIsNow') : T('profile.saved')) : T('files.page.turnedOffFutureDrafts'))
const destroy = async (doc = cur.value) => (await ask(T('files.page.permanentlyDeleteTheFile', { p0: doc.name }), { danger: true })) && act(async () => { await api.del('/documents/' + doc.id + '?permanent=true&expected_revision=' + doc.revision + '&request_id=' + requestId()); cur.value = null }, T('files.page.deleted'))
const batch = (action, items) => api.post('/documents/bulk', { action, items, request_id: requestId() })
const refOf = (d) => ({ id: d.id, expected_revision: d.revision })
async function bulk(action) {
  const ids = [...picked.value]
  const items = ids.map(id => ({ id, expected_revision: seen.get(id) }))
  if (action === 'delete' && !(await ask(t('files.deleteAsk', { n: ids.length }, ids.length), { danger: true }))) return
  await act(async () => {
    const result = await batch(action, items)
    const errors = Object.keys(result.errors || {}).map(Number)
    picked.value = new Set(errors)
    if (errors.length) toast(t('materialPlan.stale'), 'bad')
    return result
  }, r => t('materialPlan.batch', { n: r.done, total: ids.length }))
}
// Files made for applications that are over (or versions no longer used), that nothing being prepared still uses: put
// away in one go. Archived, never deleted - one that went out is what was sent (the server says which, `cleanable`).
const stale = computed(() => docs.value.filter((d) => d.cleanable))
async function cleanUp() {
  if (!stale.value.length) return toast(t('files.nothingToClean'))
  const items = stale.value.map(refOf)
  if (!(await ask(t('files.cleanAsk', { n: items.length }, items.length)))) return
  await act(() => batch('archive', items), r => t('materialPlan.batch', { n: r.done, total: items.length }))
}
const setArchived = (on) => act(() => batch(on ? 'archive' : 'unarchive', [refOf(cur.value)]), r => r.done ? (on ? t('files.archived', { n: 1 }, 1) : t('files.unarchived')) : t('materialPlan.stale'))
// what else can be done with the open file: rarely, so behind a menu - the one that cannot be undone last
const curMenu = computed(() => {
  const d = cur.value
  if (!d) return []
  return [
    d.active ? { id: 'stop', label: T('files.page.disable'), icon: 'pause' } : { id: 'use', label: isGen(d) ? T('files.page.useThisVersion') : T('files.page.reEnable'), icon: 'check', disabled: d.missing || d.overwritten },
    { id: 'archive', label: d.archived ? t('files.unarchive') : t('files.archive'), icon: 'inbox' },
    ...(d.sent ? [] : [{ divider: true }, { id: 'delete', label: T('files.page.deletePermanently'), icon: 'trash', danger: true }]),
  ]
})
const onCur = (id) => (id === 'stop' ? setActive(false) : id === 'use' ? setActive(true) : id === 'archive' ? setArchived(!cur.value.archived) : destroy())
const PURPOSE = { mine: 'files.purpose.mine', for_job: 'files.purpose.forJob', made: 'files.purpose.made' }
const previewable = (d) => ['pdf', 'docx', 'doc'].includes(d.ext)
// (data.js: what is shown is being read, could not be read, or was read earlier - the page says which)
const { st, load } = dataState(read)
useRefresh(load)
onMounted(async () => {
  if (UPLOADABLE.value.includes(route.query.kind)) upKind.value = route.query.kind
  await load()
  const doc = docs.value.find(d => String(d.id) === route.query.open)
  if (doc && !cur.value) pick(doc)
})
</script>

<template>
  <PageHead :title="$t('files.page.files2')">
    <AaSelect v-model="upKind" :aria-label="$t('files.page.whatTheUploadedFile')"><option v-for="k in UPLOADABLE" :key="k" :value="k">{{ KINDS[k] }}</option></AaSelect>
    <FileButton class="primary" multiple @change="upload"><Icon name="draft" />{{ $t('files.page.upload') }}</FileButton>
  </PageHead>
  <p class="hint material-guide">{{ $t('discovery.upload') }}
    <router-link to="/settings/materials/cover">{{ $t('settings.page.coverLetter') }}</router-link>
  </p>
  <details class="material-guide">
    <summary>{{ $t('discovery.choose') }}</summary>
    <p class="hint">{{ $t('discovery.plan') }} <router-link to="/jobs">{{ $t('materialPlan.title') }}</router-link></p>
    <p class="hint">{{ $t('discovery.changes') }}</p>
  </details>
  <DataState :s="st" :what="$t('files.page.files2')" @retry="load" />
  <div v-if="failed.length" class="callout warn">
    <div class="grow"><Trunc v-for="item in failed" :key="item.request" as="div" :text="item.file.name + ' · ' + item.message" /></div>
    <button class="sm" @click="uploadFiles(failed)">{{ $t('materialPlan.retry') }}</button>
  </div>
  <template v-if="st.at">

  <!-- (the three panes are laid out by the width of this box, not of the window: the side bar and a narrow page are the same to it) -->
  <div class="fm-box">
  <div class="fm">
    <!-- folders -->
    <nav class="card fm-nav" :aria-label="$t('files.page.folders')">
      <button :class="{ on: folder === 'base' }" @click="go('base')"><Icon name="user" /><Trunc :text="$t('files.page.filesIUploaded')" /><span class="n">{{ base.filter((d) => d.active).length }}</span></button>
      <button v-for="(g, i) in GROUPS" :key="i" class="sub" :class="{ on: folder === 'group:' + i }" @click="go('group:' + i)"><Trunc :text="g[0]" /><span class="n">{{ count(g[1]) }}</span></button>

      <button class="fm-top" :class="{ on: folder === 'generated' }" @click="go('generated')"><Icon name="briefcase" /><Trunc :text="$t('files.page.generatedForThisPosting')" /><span class="n">{{ generated.length }}</span></button>
      <template v-for="[k, label] in SECTIONS" :key="k">
        <template v-if="bySection[k].length">
          <button class="sub fold" :aria-expanded="isOpen(k)" @click="fold(k)"><Icon :name="isOpen(k) ? 'chevron_up' : 'chevron'" />{{ label }}<span class="n">{{ bySection[k].length }}</span></button>
          <template v-if="isOpen(k)">
            <button v-for="j in bySection[k]" :key="j.id" class="sub deep" :class="{ on: folder === 'job:' + j.id }" @click="go('job:' + j.id)">
              <span v-if="j.company" class="fm-job"><Trunc class="fm-co" :text="j.company" /><Trunc :text="j.where ? j.title + ' · ' + j.where : j.title" /></span>
              <Trunc v-else :text="j.name" /><span class="n">{{ j.files.length }}</span>
            </button>
          </template>
        </template>
      </template>
      <div v-if="!jobs.length" class="hint fm-hint">{{ $t('files.page.coverLettersAppearHere') }}</div>

      <button class="fm-top" :class="{ on: folder === 'all' }" @click="go('all')"><Icon name="inbox" /><Trunc :text="$t('files.page.allFiles')" /><span class="n">{{ docs.length }}</span></button>
      <div class="fm-foot">
        <div>{{ $t('files.page.files', { p0: docs.length, p1: sizeText(totalSize) }) }}</div>
        <button v-if="stale.length" class="sm ghost fm-clean" @click="cleanUp">{{ $t('files.clean', { n: stale.length }, stale.length) }}</button>
      </div>
    </nav>

    <!-- list -->
    <div class="card fm-list">
      <div class="fm-list-head">
        <Trunc class="t-primary grow" :text="title" />
        <Popover :label="$t('files.filter.label')" :width="280" align="end">
          <template #trigger="{ toggle, attrs }"><button class="sm" v-bind="attrs" @click="toggle"><Icon name="filter" />{{ $t('files.filter.label') }}<span v-if="filtersOn" class="n">{{ filtersOn }}</span></button></template>
          <div class="fm-filters">
            <AaSelect v-model="role" small :aria-label="$t('materialPlan.roleLabel')">
              <option value="">{{ $t('materialPlan.allRoles') }}</option>
              <option v-for="r in materials" :key="r" :value="r">{{ $t('materialPlan.role.' + r) }}</option>
            </AaSelect>
            <AaSelect v-model="channel" small :aria-label="$t('materialPlan.channel')">
              <option value="">{{ $t('materialPlan.allChannels') }}</option>
              <option v-for="c in channels.filter(visibleChannel)" :key="c" :value="c">{{ $t('materialPlan.channels.' + c) }}</option>
            </AaSelect>
            <input v-model.trim="language" :placeholder="$t('materialPlan.language')" :aria-label="$t('materialPlan.language')" />
            <input v-model.trim="direction" :placeholder="$t('materialPlan.directions')" :aria-label="$t('materialPlan.directions')" />
            <label><input v-model="onlySent" type="checkbox" /> {{ $t('files.filter.sent') }}</label>
            <label><input v-model="onlyInUse" type="checkbox" /> {{ $t('files.filter.inUse') }}</label>
            <label v-if="archivedCount"><input v-model="showArchived" type="checkbox" /> {{ $t('files.filter.archived', { n: archivedCount }) }}</label>
            <label v-if="inactiveCount && !folder.startsWith('job:')"><input v-model="showInactive" type="checkbox" /> {{ $t('files.page.alsoShowUnused', { p0: inactiveCount }) }}</label>
          </div>
        </Popover>
      </div>
      <input v-model="q" class="w-full fm-search" type="search" :placeholder="$t('files.page.searchFileNamesOr')" :aria-label="$t('files.page.searchFileNamesOr')" />
      <div class="fm-rows">
        <div v-for="d in shown" :key="d.id" class="mat-item" :class="{ on: cur && cur.id === d.id }" @click="pick(d)">
          <input type="checkbox" :checked="picked.has(d.id)" :aria-label="pickLabel(d)" @click.stop @change="togglePick(d.id)" />
          <span class="ext" :class="d.ext">{{ (d.ext || '?').toUpperCase().slice(0, 4) }}</span>
          <span class="mat-main">
            <button v-tip.overflow="d.name" type="button" class="name mat-open" :aria-current="cur && cur.id === d.id ? 'true' : undefined" :aria-label="openLabel(d)" @click.stop="pick(d)">{{ d.name }}</button>
            <Trunc class="sub" :text="subOf(d)" />
          </span>
          <span v-if="d.missing" class="tag bad">{{ $t('files.page.fileMissing') }}</span>
          <Status v-else-if="stateOf(d)" :tone="stateOf(d).tone" :label="stateOf(d).label" :tip="stateOf(d).tip" />
        </div>
        <EmptyState v-if="!shown.length" icon="draft" :title="q ? $t('files.page.notFound') : $t('files.page.noFilesHereYet')" :text="folder === 'base' && !q ? $t('files.page.uploadARSum') : ''" />
      </div>
    </div>

    <!-- preview -->
    <div class="card fm-view" :class="{ idle: !cur }">
      <template v-if="cur">
        <div v-if="requests.length" class="callout">
          <div class="t-primary">{{ $t('supplement.related') }}</div>
          <p class="t-secondary">{{ $t('supplement.libraryHint') }}</p>
          <div v-for="r in requests" :key="r.item">
            <RouterLink :to="{ path: '/applications/' + r.aid, query: { item: r.item, version: r.version_id }, hash: '#materials' }">
              {{ r.job }} · {{ r.label }}
            </RouterLink>
          </div>
        </div>
        <RouterLink v-if="matchError" to="/applications">{{ $t('supplement.matchError') }}</RouterLink>
        <div v-if="cur.active && !cur.job_id && cur.version_id">
          <button class="sm ghost" @click="chooseApp">{{ $t(requests.length ? 'supplement.more' : 'supplement.useFor') }}</button>
          <div v-if="applications">
            <RouterLink v-if="!applications.length" to="/applications">{{ $t('supplement.chooseApp') }}</RouterLink>
            <div v-for="a in applications" :key="a.id">
              <RouterLink :to="{ path: '/applications/' + a.id, query: { version: cur.version_id }, hash: '#materials' }">{{ a.company }} · {{ a.title }}</RouterLink>
            </div>
          </div>
        </div>
        <div class="fm-view-head">
          <div class="grow">
            <form v-if="renaming" class="actions" @submit.prevent="rename"><input v-model="newName" v-focus class="grow" :aria-label="$t('files.page.rename')" /><button type="submit" class="primary sm">{{ $t('files.page.save') }}</button><button type="button" class="sm ghost" @click="renaming = false">{{ $t('files.page.cancel') }}</button></form>
            <Trunc v-else as="div" class="card-title" :text="cur.name" />
            <Trunc as="div" class="t-meta" :text="metaOf(cur)" />
          </div>
          <span v-if="cur.missing" class="tag bad">{{ $t('files.page.fileMissing') }}</span>
          <Status v-else :tone="cur.active ? 'ok' : ''" :label="cur.active ? $t('files.page.inUse') : isGen(cur) ? $t('files.page.versionNotInUse') : $t('files.page.notInUse')" />
        </div>
        <dl class="fm-facts">
          <template v-if="cur.for_job"><dt>{{ $t('files.writtenFor') }}</dt>
            <dd><router-link :to="{ path: '/jobs', query: { open: cur.job_id } }">{{ cur.for_job }}</router-link> <Status v-if="cur.job_stage" :tone="cur.job_tone" :label="cur.job_stage" /></dd></template>
          <dt>{{ $t('files.purpose.label') }}</dt><dd>{{ $t(PURPOSE[cur.purpose] || 'files.purpose.mine') }}</dd>
          <template v-if="!isGen(cur) && visibleKind(cur.kind)"><dt><label id="fm-kind">{{ $t('files.page.whatThisFileIs') }}</label></dt>
            <dd><AaSelect small :model-value="cur.kind" aria-labelledby="fm-kind" @update:model-value="setKind"><option v-for="k in UPLOADABLE" :key="k" :value="k">{{ KINDS[k] }}</option></AaSelect></dd></template>
          <template v-if="cur.made_from.length"><dt>{{ $t('files.madeFrom') }}</dt><dd>{{ listed(cur.made_from) }}</dd></template>
          <template v-if="cur.application"><dt>{{ $t('files.belongs') }}</dt>
            <dd><router-link :to="`/applications/${cur.application.id}`">{{ cur.for_job }}</router-link> <span class="meta small">{{ cur.application.label }}</span> <span v-if="cur.application.ended" class="meta small">· {{ $t('files.ended') }}</span></dd></template>
          <dt>{{ $t('files.went') }}</dt>
          <dd>
            <span v-if="!cur.went.length" class="none">{{ $t('files.wentNowhere') }}</span>
            <div v-else class="fm-went-box" :class="{ open: wentOpen }">
            <div class="fm-went-list">
              <div v-for="(w, k) in (wentOpen ? cur.went : cur.went.slice(0, 1))" :key="k" class="fm-went">
                <Status :tone="w.sent ? 'ok' : ''" :label="w.how === 'mail' ? $t('files.how.mail') : w.sent ? $t('files.how.sent') : $t('files.how.record')" />
                <router-link v-if="w.application_id" class="fm-went-to" :to="`/applications/${w.application_id}`"><Trunc :text="w.company + ' · ' + w.title" /></router-link>
                <Trunc v-if="w.field" class="muted fm-went-field" :text="w.field" />
              </div>
            </div>
            <button v-if="cur.went.length > 1" type="button" class="ghost sm fm-went-more" @click="wentOpen = !wentOpen">
              {{ wentOpen ? $t('files.wentFewer') : $t('files.wentAll', { n: cur.went_total || cur.went.length }) }}</button>
            </div>
          </dd>
        </dl>
        <MaterialPermissions v-if="cur.capabilities" :key="cur.id + '/' + cur.revision" :row="cur" @saved="load" />
        <MaterialTexProject v-if="cur.capabilities?.project || cur.project?.generated" :key="'tex/' + cur.id + '/' + cur.revision" :row="cur" @saved="load" />
        <p v-if="cur.in_draft && !cur.active" class="callout fm-note"><Icon name="info" /><span>{{ $t('files.page.theDraftThatExists') }}</span></p>
        <p v-if="cur.overwritten" class="callout warn fm-note"><Icon name="alert" /><span class="grow">{{ $t('files.page.thisVersionsFileHas') }}</span><HelpPop :label="$t('files.page.overwritten')" :text="$t('files.page.earlierVersionsOfThe')" /></p>
        <div v-if="cur.problems.length" class="callout warn fm-note"><Icon name="alert" /><div><div class="t-primary">{{ $t('files.page.issuesFoundInSelf') }}</div><div v-for="(x, k) in cur.problems" :key="k" class="small">{{ x }}</div></div></div>
        <div class="actions fm-acts">
          <a :href="`api/documents/${cur.id}/versions/${cur.version_id}/file`" :download="cur.name" class="btn sm"><Icon name="download" />{{ $t('files.page.download') }}</a>
          <button v-if="!renaming" class="sm" @click="renaming = true; newName = cur.name; renameRev = cur.revision"><Icon name="edit" />{{ $t('files.page.rename') }}</button>
          <Menu :label="$t('common.more')" :items="curMenu" @pick="onCur" />
        </div>
        <div v-if="cur.missing" class="empty"><div class="t">{{ $t('files.page.theFileIsNo') }}</div><div>{{ $t('files.page.onlyOneRecordLeft') }}</div></div>
        <PdfView v-else-if="previewable(cur)" :key="cur.version_id" :src="`${ROOT}/api/documents/${cur.id}/bytes?version_id=${cur.version_id}`" />
        <div v-else-if="!cur.capabilities?.project" class="empty"><div class="t">{{ $t('files.page.thisFileTypeCant') }}</div><div>{{ $t('files.page.clickDownloadToView') }}</div></div>
      </template>
      <EmptyState v-else icon="search" :title="$t('files.page.clickAFileTo')" :text="$t('files.page.youCanViewPdf')" />
    </div>
  </div>
  </div>
  </template>

  <BulkBar :count="picked.size" @clear="picked = new Set()">
    <button class="sm" @click="bulk('archive')">{{ $t('files.archive') }}</button>
    <button class="sm" @click="bulk('stop')">{{ $t('files.page.disable') }}</button>
    <Menu :label="$t('common.more')" :items="[{ id: 'delete', label: $t('files.page.deletePermanently'), icon: 'trash', danger: true }]" placement="top" @pick="bulk('delete')" />
  </BulkBar>
</template>

<style scoped>
.material-guide { margin: 0 0 var(--s2); overflow-wrap: anywhere; }
.material-guide a { display: inline-block; }
.fm-view { overflow-y: auto; }
.fm-view > * { flex-shrink: 0; }
</style>
