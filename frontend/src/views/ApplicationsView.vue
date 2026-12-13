<script setup>
import { versioned } from '../materialForms'
import { t as T, lang } from '../i18n/catalog'
// Applications: every one the applicant began, from preparing it to its outcome (plan §8.4). Listed by where it stands,
// with whose move it is and, when it is the applicant's, the one thing to press. What was the drafts page is the
// "Action required" group here; each row opens the application's own page.
//
// A column says one thing: the stage is where the hiring stands, the next step is what to do (and whose move it is),
// the next event is a dated point, the latest is what happened last - in a few words; the application's page has the
// whole of each.
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ROOT } from '../api'
import { reviewAction, reviewBatch, reviewReason } from '../materialReview'
import BulkBar from '../components/BulkBar.vue'
import DataState from '../components/DataState.vue'
import DataTable from '../components/DataTable.vue'
import DateTimeCell from '../components/cells/DateTimeCell.vue'
import EmptyState from '../components/EmptyState.vue'
import EntityCell from '../components/cells/EntityCell.vue'
import Icon from '../components/Icon.vue'
import Menu from '../components/Menu.vue'
import Popover from '../components/Popover.vue'
import { actionName, activeRounds, mainRound, nextAction, pipelineLink, reviewLink, roundMatchesDates, roundMatchesTiming, roundName, roundState, roundVisual, ROUND_TYPES, ROUND_STATES, ROUND_OUTCOMES, ROUND_TIMES } from '../recruitment'
import PageHead from '../components/PageHead.vue'
import SideDrawer from '../components/SideDrawer.vue'
import Status from '../components/Status.vue'
import Tabs from '../components/Tabs.vue'
import Trunc from '../components/Trunc.vue'
import { at } from '../calendar'
import { dataState, useRefresh } from '../data'
import { deadlineLabel, keepVisible, parseDeadline } from '../dates'
import { fromQuery, sameQuery, toQuery } from '../urlstate'
import { ask, fmtTime, run } from '../ui'
import { dateOf, dateTimeOf, stampDay } from '../i18n/format'

const route = useRoute()
const router = useRouter()
const rows = ref([])
const GROUPS = ['me', 'agent', 'sent', 'progress', 'ended', 'archived']
const WHO = { me: 'applications.who.me', agent: 'applications.who.agent', them: 'applications.who.them' }
const ACT = { answer: 'applications.act.answer', approve: 'applications.act.approve', handle: 'applications.act.handle', rerun: 'applications.act.rerun', budget: 'applications.act.budget', check_mail: 'applications.act.checkMail' }
const LIST0 = { group: '', q: '', who: '', ats: '', round: '', execution: '', outcome: '', timing: '', range: '', owner: '', history: false }
const f = reactive({ ...LIST0 })
const recruitmentFilters = [
  { key: 'round', label: 'roundType', values: ROUND_TYPES, group: 'type' },
  { key: 'execution', label: 'execution', values: ROUND_STATES, group: 'state' },
  { key: 'outcome', label: 'result', values: ROUND_OUTCOMES, group: 'outcome' },
  { key: 'timing', label: 'eventTime', values: ROUND_TIMES, group: 'time' },
  { key: 'range', label: 'calendar', values: ['today', 'pastWeek', 'overdue', 'dateUnknown'] },
  { key: 'owner', label: 'actionOwner', values: ['user', 'employer', 'agent', 'external_party', 'none'], group: 'owner' },
]
const filterLabel = ({ key, label }) => key === 'range' ? 'calendar.nav' : 'recruitment.' + label
const rangeLabels = { today: 'recruitment.today', pastWeek: 'recruitment.pastWeek', overdue: 'recruitment.time.overdue', dateUnknown: 'recruitment.dateUnknown' }
const filterOption = ({ group }, value) => group ? 'recruitment.' + group + '.' + value : rangeLabels[value]
const filterCount = computed(() => recruitmentFilters.filter(({ key }) => f[key]).length + Number(f.history))
const additionalRounds = (row) => activeRounds(row).filter((round) => round.id !== mainRound(row)?.id)
const matchesOwner = (actions) => !f.owner || (f.owner === 'none' ? !actions.length : actions.some((action) => action.owner === f.owner))
const applicationOwner = { me: 'user', agent: 'agent', them: 'employer' }
function matchesRecruitment(row) {
  const actions = row.recruitment?.actions || []
  if (!(f.round || f.execution || f.outcome || f.timing || f.range)) {
    const legacy = applicationOwner[row.who]
    return matchesOwner(actions.length || !legacy ? actions : [{ owner: legacy }])
  }
  const scope = f.history ? row.recruitment?.rounds || [] : activeRounds(row)
  return scope.some((round) => (!f.round || f.round === round.type) && (!f.execution || f.execution === round.execution_status)
    && (!f.outcome || f.outcome === round.outcome) && (!f.timing || roundMatchesTiming(round, f.timing))
    && (!f.range || roundMatchesDates(round, f.range, row.recruitment?.today))
    && matchesOwner(actions.filter((action) => action.round_id === round.id)))
}
const picked = ref(new Set())

async function read() { rows.value = (await api.get('/applications')).applications }
const count = (g) => rows.value.filter((r) => r.group === g).length
const inGroup = computed(() => rows.value.filter((r) => r.group === f.group))
const atsOptions = computed(() => [...new Set(inGroup.value.map((r) => r.ats_label).filter(Boolean))].sort())
// (a group is mostly one owner's: the filter is offered where it can tell rows apart - or is set and must be seen to be cleared)
const whoOptions = computed(() => Object.keys(WHO).filter((k) => inGroup.value.some((r) => r.who === k)))
const shown = computed(() => {
  const needle = f.q.trim().toLowerCase()
  const out = inGroup.value.filter((r) => (!f.who || r.who === f.who) && (!f.ats || r.ats_label === f.ats)
    && matchesRecruitment(r)
    && (!needle || `${r.company} ${r.title} ${r.location || ''}`.toLowerCase().includes(needle) || (r.recruitment?.rounds || []).some((round) => roundName(round).toLowerCase().includes(needle))))
  // what waits for the applicant or the agent: the nearest deadline first; the rest: the latest change first
  const byDeadline = ['me', 'agent'].includes(f.group)
  const due = (r) => nextAction(r)?.due_at || r.next_date?.start || (byDeadline ? r.deadline : '') || '9999'
  const byRecruitment = f.group === 'progress' || byDeadline
  return out.sort((a, b) => (byRecruitment ? due(a).localeCompare(due(b)) : 0) || (b.updated_at || '').localeCompare(a.updated_at || ''))
})
function pickGroup(g) { f.group = g; picked.value = new Set() }
// (whose move it is says something only where the rows differ: when one owner has every row shown, the group says it)
const oneOwner = computed(() => new Set(shown.value.map((r) => r.who).filter(Boolean)).size <= 1)

// --- the columns: what must stay, and what goes first when the table is narrow (the highest priority first). Words in
// a Latin script take more room than the same in Chinese: there the columns that hold phrases get their comfortable
// width when the box has room for it (the optional columns give way), and a tighter one in a narrow window.
const box = ref(null)
const boxWidth = ref(0)
let sized = null
watch(box, (el) => {
  sized?.disconnect()
  if (!el || typeof ResizeObserver === 'undefined') return
  sized = new ResizeObserver(() => { boxWidth.value = el.clientWidth })
  sized.observe(el)
})
onBeforeUnmount(() => sized?.disconnect())
const columns = computed(() => {
  const latin = !/^(zh|ja|ko)/.test(lang.value)
  const wide = latin && boxWidth.value >= 900
  const narrow = boxWidth.value > 0 && boxWidth.value < 760      // (a phone-wide window: the four that stay, at their least)
  const [job, stage, next, schedule] = narrow ? (latin ? [166, 204, 124, 128] : [184, 144, 128, 128])
    : !latin ? [232, 144, 160, 140] : wide ? [240, 204, 172, 148] : [194, 204, 142, 138]
  return [
    { id: 'job', header: T('applications.col.job'), min: job, max: 360, flex: 4 },
    { id: 'stage', header: T('recruitment.progress'), min: stage, max: latin ? 250 : 180, flex: 2 },      // (a stage cut short says little: it is next to take what room is left)
    { id: 'next', header: T('applications.col.next'), min: next, max: 220, flex: 1 },
    { id: 'schedule', header: T('applications.col.schedule'), min: schedule, max: 168, flex: 1 },
    // (a group where nothing has gone out has no use for the day it went out: the room goes to the posting)
    ...(shown.value.some((r) => r.submitted_at) ? [{ id: 'sent', header: T('applications.col.sent'), min: 104, max: 120, flex: 0, priority: 1 }] : []),
    { id: 'latest', header: T('applications.col.latest'), min: 160, max: 240, flex: 1, priority: 3 },
    { id: 'updated', header: T('applications.col.updated'), min: 112, max: 136, flex: 0, priority: 2 },
    { id: 'more', header: '', width: 44, align: 'end' },
  ]
})

// --- stage: a filled tag for the few that must be seen - a dated step of the hiring (in the calendar's colour of its
// kind), a failure, something that waits on the applicant with nothing else moving; the rest a dot and words
const EV = { interview: 'ev-interview', assessment: 'ev-assessment', offer: 'ev-offer' }
const LOUD = ['needs_human', 'waiting', 'failed']

// --- the next event: the next item on the calendar (its time is the applicant's own clock, as the calendar reads it);
// for an application that has not gone out, the posting's deadline
function eventOf(r) {
  const x = r.next_date
  if (x) {
    const d = at(x)
    const kind = T('calendar.kind.' + x.kind)
    const passed = !x.all_day && d.getTime() < Date.now()
    return { primary: x.all_day ? dateOf(d) : dateTimeOf(d), secondary: kind, tone: passed ? 'muted' : '', tip: T('applications.eventTip', { kind, title: x.title || '' }) }
  }
  const d = ['me', 'agent'].includes(r.group) || (r.group === 'archived' && !r.sent) ? parseDeadline(r.deadline) : null
  if (!d) return null
  const dl = deadlineLabel(r.deadline)
  return { primary: dateOf(d), secondary: dl.text, tone: dl.tone === 'soon' ? 'warn' : dl.tone === 'past' ? 'muted' : '', tip: T('applications.dueTip', { when: dateTimeOf(d) }) }
}

// --- the one thing to press on a row ----------------------------------------------------------------------------------
async function press(r) {
  if (r.supplements === 'waiting' || r.supplements === 'queued') return router.push('/applications/' + r.id + '#materials')
  if (r.act === 'answer' || r.act === 'approve') return router.push(`/applications/${r.id}#record`)
  if (r.act === 'handle') return router.push(`/applications/${r.id}`)
  if (r.act === 'rerun') return run(() => api.post(`/jobs/${r.job_id}/draft`, versioned(r.material_revision)), T('applications.rerunStarted'), load)
  if (r.act === 'budget') return run(() => api.post(`/applications/${r.id}/budget`), T('applications.budgetGiven'), load)
  if (r.act === 'check_mail') return run(() => api.post(`/applications/${r.id}/check-mail`), T('applications.checkingMail'), load)
}

// --- several at once, and the same for one row (its menu) -------------------------------------------------------------
watch(() => shown.value, (now) => { picked.value = keepVisible(picked.value, now) })
const exportUrl = (ids) => ROOT + '/api/applications.csv' + (ids && ids.size ? '?ids=' + [...ids].join(',') : '')
const said = (r) => {
  const reason = Object.values(r.errors || {}).filter(Boolean)[0] || ''
  const why = /^[a-z_]+$/.test(reason) ? reviewReason(reason) : reason
  return T('applications.bulkDone', { n: r.done }, r.done) + (r.skipped ? T('applications.bulkSkipped', { n: r.skipped, why }, r.skipped) : '')
}
// -> false when it was not done (the applicant said no, or the server did)
async function several(action, ids) {
  if (action === 'withdraw' && !(await ask(T('applications.withdrawAsk', { n: ids.length }, ids.length), { ok: T('applications.bulk.withdraw'), danger: true }))) return false
  return run(() => api.post('/applications/bulk', { action, ids }), (r) => said(r), load)
}
async function bulk(action) { if ((await several(action, [...picked.value])) !== false) picked.value = new Set() }
// what a row can do besides its main action: what the bar offers for its group, where it applies to this row
const canRerun = (r) => ['me', 'agent', 'ended'].includes(r.group) && !r.sent && !r.unknown && r.status !== 'withdrawn'
const canWithdraw = (r) => ['me', 'agent'].includes(r.group) && !r.sent && !r.unknown
function menuOf(r) {
  return [
    { id: 'job', label: T('applications.row.openJob'), icon: 'briefcase' },
    ...(r.apply_url ? [{ id: 'link', label: T('applications.row.openLink'), icon: 'external' }] : []),
    { divider: true },
    ...(canRerun(r) ? [{ id: 'rerun', label: T('applications.bulk.rerun'), icon: 'refresh' }] : []),
    ...(canWithdraw(r) ? [{ id: 'withdraw', label: T('applications.bulk.withdraw'), icon: 'x' }] : []),
    r.archived ? { id: 'unarchive', label: T('applications.bulk.unarchive'), icon: 'inbox' } : { id: 'archive', label: T('applications.bulk.archive'), icon: 'inbox' },
  ]
}
function onMenu(r, id) {
  if (id === 'job') return router.push({ path: '/jobs', query: { open: r.job_id } })
  if (id === 'link') return window.open(r.apply_url, '_blank', 'noopener')
  return several(id, [r.id])
}
// Approving several: each one's open answers and changes are listed first; only what has nothing open is approved.
const review = ref(null)
async function openReview() {
  review.value = { loading: true, items: [] }
  try { review.value = { loading: false, items: await api.get('/applications/review?ids=' + [...picked.value].join(',')) } } catch (e) { review.value = null; throw e }
}
const approvable = computed(() => (review.value ? review.value.items.filter((x) => x.can) : []))
async function approveReviewed() {
  const body = reviewBatch('approve', approvable.value)
  if ((await run(() => reviewAction(() => api.post('/applications/bulk', body)), (r) => said(r), load)) !== false) { review.value = null; picked.value = new Set() }
}
// (reads the mailbox for messages about applications and updates them: nothing is written back to the mailbox)
const mailNow = () => run(() => api.post('/tasks', { kind: 'mail' }), T('applications.checkingMailbox'))

// --- what the list shows is in the address (?group=me&q=...) ----------------------------------------------------------
function readAddress() {
  const allowed = Object.fromEntries(recruitmentFilters.map(({ key, values }) => [key, values]))
  const st = fromQuery(route.query, LIST0, allowed)
  Object.assign(f, st)
  if (!GROUPS.includes(f.group)) f.group = ''
}
readAddress()
watch(() => ({ ...f }), (now) => { const q = toQuery(now, LIST0); if (!sameQuery(q, route.query)) router.replace({ query: q }) }, { deep: true })
watch(() => route.query, (q) => { if (!sameQuery(q, toQuery({ ...f }, LIST0))) readAddress() })
const { st, load } = dataState(read)
useRefresh(load)
onMounted(async () => {
  await load()
  // Opened without a group: what waits for the applicant, or - when nothing does - the first group that has anything.
  if (!f.group) f.group = GROUPS.find((g) => g !== 'archived' && count(g)) || 'me'
})
</script>

<template>
  <PageHead :title="$t('applications.title')">
    <button @click="mailNow"><Icon name="mail" />{{ $t('applications.checkMailbox') }}</button>
    <a class="btn" :href="exportUrl()" download><Icon name="download" />{{ $t('applications.export') }}</a>
  </PageHead>
  <DataState :s="st" :what="$t('applications.what')" @retry="load" />
  <template v-if="st.at">
    <Tabs class="list-tabs" :model-value="f.group" :label="$t('applications.groupsLabel')" :items="GROUPS.map((g) => ({ id: g, label: $t('applications.group.' + g), count: count(g) }))" @update:model-value="pickGroup" />

    <div class="filters" role="group" :aria-label="$t('applications.filters')">
      <input v-model="f.q" class="search" type="search" :placeholder="$t('applications.search')" :aria-label="$t('applications.search')" />
      <AaSelect v-if="whoOptions.length > 1 || f.who" v-model="f.who" :aria-label="$t('applications.whoFilter')"><option value="">{{ $t('applications.whoAll') }}</option><option v-for="k in Object.keys(WHO)" :key="k" :value="k">{{ $t(WHO[k]) }}</option></AaSelect>
      <AaSelect v-if="atsOptions.length > 1 || f.ats" v-model="f.ats" :aria-label="$t('applications.atsFilter')"><option value="">{{ $t('applications.atsAll') }}</option><option v-for="x in atsOptions" :key="x" :value="x">{{ x }}</option></AaSelect>
      <Popover :label="$t('recruitment.filters')" :width="360">
        <template #trigger="{ attrs, toggle }">
          <button type="button" v-bind="attrs" @click="toggle">{{ $t('recruitment.filters') }}<span v-if="filterCount" class="count">{{ filterCount }}</span></button>
        </template>
        <div class="fields">
          <label v-for="filter in recruitmentFilters" :key="filter.key" class="f all">{{ $t(filterLabel(filter)) }}
            <AaSelect v-model="f[filter.key]">
              <option value="">{{ $t('recruitment.any') }}</option>
              <option v-for="value in filter.values" :key="value" :value="value">{{ $t(filterOption(filter, value)) }}</option>
            </AaSelect>
          </label>
          <label class="check recruitment-history"><input v-model="f.history" type="checkbox" />{{ $t('recruitment.historicalRounds') }}</label>
        </div>
      </Popover>
      <span class="grow"></span>
      <span class="count">{{ $t('applications.count', { n: shown.length }, shown.length) }}</span>
    </div>

    <div ref="box">
    <DataTable v-model:selected="picked" :columns="columns" :rows="shown" row-key="id" density="comfortable" selectable clickable :label="$t('applications.title')"
               :select-all-label="$t('applications.pickAll')" :select-label="(r) => $t('applications.pick', { name: r.company })" @row="(r) => router.push('/applications/' + r.id)">
      <template #cell-job="{ row }"><EntityCell :primary="row.company" :secondary="row.title" :to="'/applications/' + row.id" /></template>
      <template #cell-stage="{ row }">
        <Status v-if="['accepted', 'closed', 'rejected', 'withdrawn'].includes(row.lifecycle)" :label="$t('recruitment.lifecycle.' + row.lifecycle)" :tone="row.tone" />
        <div v-else-if="mainRound(row)" class="recruitment-cell" :class="roundVisual(mainRound(row))">
          <div class="recruitment-cell-name">
            <Trunc :text="roundName(mainRound(row))">{{ [$t('recruitment.type.' + mainRound(row).type), mainRound(row).name].filter(Boolean).join(' · ') }}</Trunc>
            <span v-if="mainRound(row).round_number" v-tip="$t('recruitment.number', { n: mainRound(row).round_number })" class="atomic t-meta recruitment-round-number">
              {{ $t('recruitment.numberCompact', { n: mainRound(row).round_number }) }}
            </span>
            <Popover v-if="additionalRounds(row).length" :label="$t('recruitment.otherRounds')" :width="310">
              <template #trigger="{ attrs, toggle }">
                <button class="sm ghost recruitment-round-count" type="button" :aria-label="$t('recruitment.otherRounds')" v-bind="attrs" @click.stop="toggle">+{{ additionalRounds(row).length }}</button>
              </template>
              <div v-for="extra in additionalRounds(row)" :key="extra.id" class="recruitment-cell">
                <Trunc :text="roundName(extra)" /><Trunc class="t-secondary" :text="roundState(extra)" />
              </div>
              <RouterLink :to="'/applications/' + row.id + '#pipeline'">{{ $t('recruitment.pipeline') }}</RouterLink>
            </Popover>
          </div>
          <Trunc class="t-secondary" :text="row.lifecycle === 'inactive' ? [$t('recruitment.lifecycle.inactive'), roundState(mainRound(row))].join(' · ') : roundState(mainRound(row))" />
        </div>
        <Trunc v-else-if="EV[row.stage]" class="tag ev-tag" :class="EV[row.stage]" :text="row.stage_label" />
        <Trunc v-else-if="LOUD.includes(row.stage)" class="tag" :class="row.tone" :text="row.stage_label" />
        <Status v-else :tone="row.tone" :label="row.stage_label" />
      </template>
      <template #cell-next="{ row }">
        <RouterLink v-if="row.pending_recruitment_count" class="recruitment-cell" :to="reviewLink(row)" @click.stop>
          <Trunc class="tag warn" :text="$t('recruitment.review.count', { n: row.pending_recruitment_count })" />
          <Trunc v-if="nextAction(row)" class="t-secondary" :text="actionName(nextAction(row))" />
        </RouterLink>
        <RouterLink v-else-if="nextAction(row)" class="recruitment-cell" :to="pipelineLink(row, nextAction(row))" @click.stop>
          <Trunc :text="actionName(nextAction(row))" />
          <Trunc class="t-secondary" :text="$t('recruitment.owner.' + nextAction(row).owner)" />
        </RouterLink>
        <div v-else-if="row.next || row.act" class="next-step">
          <button v-if="row.act && ACT[row.act]" class="sm ghost" @click.stop="press(row)">{{ $t(row.supplements === 'waiting' ? 'supplement.title' : row.supplements === 'queued' ? 'supplement.track' : ACT[row.act]) }}</button>
          <Trunc v-else class="next-what" :text="row.next" />
          <span v-if="WHO[row.who] && !oneOwner" class="t-meta atomic">{{ $t('applications.owner', { who: $t(WHO[row.who]) }) }}</span>
        </div>
        <span v-else class="none">—</span>
      </template>
      <template #cell-schedule="{ row }">
        <RouterLink v-if="row.next_date && eventOf(row)" :to="{ path: '/calendar', query: { date: row.next_date.start.slice(0, 10), item: row.next_date.id } }" @click.stop>
          <DateTimeCell v-bind="eventOf(row)" />
        </RouterLink>
        <DateTimeCell v-else-if="eventOf(row)" v-bind="eventOf(row)" />
        <span v-else class="none">—</span>
      </template>
      <template #cell-sent="{ row }"><span v-if="row.submitted_at" class="num atomic">{{ stampDay(row.submitted_at) }}</span><span v-else class="none">—</span></template>
      <template #cell-latest="{ row }"><Trunc v-if="row.latest" class="t-secondary" :text="row.latest" /><span v-else class="none">—</span></template>
      <template #cell-updated="{ row }"><span class="t-secondary num atomic">{{ fmtTime(row.updated_at) }}</span></template>
      <template #cell-more="{ row }"><Menu :label="$t('applications.row.menu')" :items="menuOf(row)" @pick="(id) => onMenu(row, id)" /></template>
      <template #empty>
        <EmptyState v-if="!rows.length" icon="briefcase" :title="$t('applications.emptyTitle')" :text="$t('applications.emptyText')"><router-link to="/jobs" class="btn">{{ $t('applications.toPostings') }}</router-link></EmptyState>
        <EmptyState v-else icon="check" :title="$t('applications.groupEmpty.' + f.group)" :text="f.q || f.who || f.ats || filterCount ? $t('applications.filteredOut') : ''" />
      </template>
    </DataTable>
    </div>

    <BulkBar :count="picked.size" @clear="picked = new Set()">
      <button v-if="f.group === 'me'" class="sm primary" @click="openReview">{{ $t('applications.bulk.approve') }}</button>
      <button v-if="['me', 'agent', 'ended'].includes(f.group)" class="sm" @click="bulk('rerun')">{{ $t('applications.bulk.rerun') }}</button>
      <button v-if="['me', 'agent'].includes(f.group)" class="sm" @click="bulk('withdraw')">{{ $t('applications.bulk.withdraw') }}</button>
      <button v-if="f.group !== 'archived'" class="sm" @click="bulk('archive')">{{ $t('applications.bulk.archive') }}</button>
      <button v-else class="sm" @click="bulk('unarchive')">{{ $t('applications.bulk.unarchive') }}</button>
      <a class="btn sm" :href="exportUrl(picked)" download>{{ $t('applications.export') }}</a>
    </BulkBar>

    <SideDrawer v-if="review" :title="$t('applications.reviewTitle', { n: picked.size }, picked.size)" :sub="$t('applications.reviewSub')" @close="review = null">
      <div v-if="review.loading" class="review-note">{{ $t('applications.reviewLoading') }}</div>
      <template v-else>
        <div v-for="x in review.items" :key="x.id" class="card review-item">
          <div class="review-head">
            <EntityCell :primary="x.company" :secondary="x.title" />
            <router-link :to="'/applications/' + x.id + '#record'" class="btn sm ghost" @click="review = null">{{ $t('applications.reviewOpen') }}</router-link>
          </div>
          <div v-if="!x.draft_id" class="review-note">{{ $t('applications.reviewNothing') }}</div>
          <div v-else-if="x.unresolved" class="review-part"><span class="tag bad">{{ $t('applications.reviewOpenQuestions', { n: x.unresolved }, x.unresolved) }}</span></div>
          <div v-else-if="!x.can" class="review-note">{{ reviewReason(x.reasons?.[0]) }}</div>
          <template v-else>
            <div v-if="x.attachments?.length" class="review-part">
              <div class="t-meta">{{ $t('record.files') }}</div>
              <Trunc v-for="(name, i) in x.attachments" :key="i" :text="name" data-notr />
            </div>
            <div v-if="x.unsure.length" class="review-part"><div class="t-meta">{{ $t('applications.reviewUnsure') }}</div><ul><li v-for="u in x.unsure" :key="u">{{ u }}</li></ul></div>
            <div v-if="x.changed.length" class="review-part"><div class="t-meta">{{ $t('applications.reviewChanged') }}</div><ul><li v-for="c in x.changed" :key="c">{{ c }}</li></ul></div>
            <div v-if="!x.unsure.length && !x.changed.length" class="review-note">{{ $t('applications.reviewClean') }}</div>
          </template>
        </div>
      </template>
      <template v-if="!review.loading" #footer>
        <button class="ghost" @click="review = null">{{ $t('applications.cancel') }}</button>
        <button class="primary" :disabled="!approvable.length" @click="approveReviewed">{{ $t('applications.reviewApprove', { n: approvable.length }, approvable.length) }}</button>
      </template>
    </SideDrawer>
  </template>
</template>

<style scoped>

.recruitment-cell { display: grid; align-content: center; min-width: 0; }
.recruitment-cell-name { display: flex; align-items: center; gap: var(--s2); min-width: 0; }
.recruitment-cell-name > :first-child { min-width: 0; flex: 1; }
.recruitment-cell-name::before { content: ''; flex: none; border-radius: var(--r-pill); width: var(--s1); height: var(--s2); background: var(--a, var(--border-strong)); }
.recruitment-round-number { flex: none; }
.recruitment-round-count { padding-inline: var(--s1); }
.recruitment-history { grid-column: 1 / -1; }
</style>
