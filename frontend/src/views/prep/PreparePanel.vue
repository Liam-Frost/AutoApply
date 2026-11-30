<script setup>
import { t as T } from '../../i18n/catalog'
// The Prepare tab: what is known about this round (the claims, by topic, each with how sure it is and where it was
// said; conflicting reports side by side; the applicant's correction over the original, which stays readable), what is
// still unknown, the research (which search is used, the live steps, cancel, try again) and the plan.
//
// "Unknown" and "unverified" are said in plain words and quiet colours: they are the common outcome, not an error.
import { computed, inject, ref } from 'vue'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import FormError from '../../components/FormError.vue'
import HelpPop from '../../components/HelpPop.vue'
import Icon from '../../components/Icon.vue'
import Status from '../../components/Status.vue'
import Trunc from '../../components/Trunc.vue'
import SourcesDrawer from './SourcesDrawer.vue'
import { byTopic, CLAIM_STATUSES, evidenceOf, nowSays, planTotals, providerName, researching, stepText, topicName, unknownText, whyText } from '../../prep'
import { ask, fmtTime, run } from '../../ui'

const ctx = inject('prep')
const acts = inject('prepActions')
const d = computed(() => ctx.data)
const s = computed(() => d.value.session)
const r = computed(() => s.value.research)
const search = computed(() => d.value.search || { provider: 'none', ready: false })
const topics = computed(() => byTopic(d.value.claims))
// (the program's own notes among them - no web search, a time limit - in the page's language; the rest is the model's)
const unknown = computed(() => (r.value.unknown || []).filter(Boolean).map(unknownText))

// --- claims ------------------------------------------------------------------------------------------------------------------
const TAG = { confirmed: 'info', reported: '', inferred: '', unknown: 'quiet' }
const EVIDENCE = { verified: 'prep.ev.verified', search_only: 'prep.ev.searchOnly', unreadable: 'prep.ev.unreadable', quote_missing: 'prep.ev.quoteMissing' }
const fixing = ref(null)       // { id, statement, status, reason }
function startFix(c) { const now = nowSays(c); fixing.value = { id: c.id, statement: now.statement, status: now.status, reason: '' } }
async function saveFix(c) {
  const f = fixing.value
  const body = { reason: f.reason.trim() }
  if (f.statement.trim() && f.statement.trim() !== nowSays(c).statement) body.statement = f.statement.trim()
  if (f.status !== nowSays(c).status) body.status = f.status
  if ((await run(() => api.post(`/preparation/claims/${c.id}/correct`, body), T('prep.claim.corrected'), ctx.load, { form: 'prep-fix' })) !== false) fixing.value = null
}

// --- sources ------------------------------------------------------------------------------------------------------------------
const sourcesOpen = ref(false)
const sourceFocus = ref(null)
function openSource(id) { sourceFocus.value = id || null; sourcesOpen.value = true }

// --- research --------------------------------------------------------------------------------------------------------------
const ENGINES = { bing: 'Bing', google: 'Google' }
const PROVIDER = (p) => providerName(p) + (p === 'browser' && ENGINES[search.value.engine] ? ` (${ENGINES[search.value.engine]})` : '')
const busy = computed(() => researching(r.value))
// (each step is worded from its code: research.py writes "<code>" or "<code>: <detail>")
const lastStep = computed(() => { const st = r.value.steps || []; return st.length ? stepText(st[st.length - 1].text) : '' })
const cancel = () => run(() => api.post(`/preparation/sessions/${ctx.id}/research/cancel`), T('prep.research.cancelled'), ctx.load)
async function again(mode) {
  // (a new run replaces what the last one found; the applicant's corrections are kept)
  if (r.value.state === 'done' && !(await ask(T('prep.research.againAsk'), { ok: T('prep.research.again') }))) return
  await acts.research(mode)
}

// --- the plan ---------------------------------------------------------------------------------------------------------------
const plan = computed(() => (s.value.plan || []).filter((p) => p && typeof p === 'object'))
const totals = computed(() => planTotals(plan.value, s.value.budget_minutes))
async function tick(p, done) {
  const next = plan.value.map((x) => (x.id === p.id ? { ...x, done } : x))
  await run(() => api.patch('/preparation/sessions/' + ctx.id, { plan: next }), '', ctx.load)
}
async function planAgain() {
  if (plan.value.length && !(await ask(T('prep.plan.againAsk'), { ok: T('prep.plan.again') }))) return
  await acts.makePlan()
}
const artifactTitle = (id) => { const a = d.value.artifacts.find((x) => x.id === id); return a ? a.title : '' }
</script>

<template>
  <!-- what is known about this round -->
  <div class="card">
    <CardHead :title="$t('prep.known.title')" :help="$t('prep.known.help')">
      <button v-if="d.sources.length" class="sm" aria-haspopup="dialog" @click="openSource(null)"><Icon name="link" />{{ $t('prep.known.sources', { n: d.sources.length }, d.sources.length) }}</button>
    </CardHead>
    <p v-if="!d.claims.length" class="t-secondary prep-empty-line">{{ busy ? $t('prep.known.noneYetBusy') : r.state === 'done' ? $t('prep.known.noneFound') : $t('prep.known.none') }}</p>
    <div v-for="g in topics" :key="g.topic" class="prep-topic">
      <div class="prep-topic-head">
        <span class="prep-topic-name">{{ topicName(g.topic) }}</span>
        <span v-if="g.differ" class="meta small">{{ $t('prep.known.differ') }}</span>
      </div>
      <div class="prep-claims" :class="{ side: g.differ }">
        <div v-for="c in g.claims" :id="'claim-' + c.id" :key="c.id" class="prep-claim">
          <div class="prep-claim-line">
            <span class="tag prep-st" :class="[TAG[nowSays(c).status], 'st-' + nowSays(c).status]">{{ $t('prep.claimStatus.' + nowSays(c).status) }}</span>
            <span class="prep-statement" data-notr>{{ nowSays(c).statement }}</span>
          </div>
          <p v-if="c.correction" class="prep-original">
            <span class="t-meta">{{ $t('prep.claim.yourCorrection', { reason: c.correction.reason }) }}</span>
            <span class="t-meta">{{ $t('prep.claim.original', { status: $t('prep.claimStatus.' + c.status) }) }} <s data-notr>{{ c.statement }}</s></span>
          </p>
          <blockquote v-if="c.quote && c.quote !== c.statement" class="prep-quote" data-notr>{{ c.quote }}</blockquote>
          <div class="prep-claim-meta">
            <button v-if="c.source" type="button" class="link-btn prep-src" aria-haspopup="dialog" @click="openSource(c.source.id)"><Trunc :text="c.source.title || c.source.url" /></button>
            <span v-else-if="nowSays(c).status === 'confirmed'" class="t-meta">{{ $t('prep.ev.invitation') }}</span>
            <span v-if="EVIDENCE[evidenceOf(c)]" class="t-meta atomic prep-ev" :class="evidenceOf(c)"><Icon v-if="evidenceOf(c) === 'verified'" name="check" />{{ $t(EVIDENCE[evidenceOf(c)]) }}</span>
            <span v-if="c.scope" class="t-meta"><Trunc :text="$t('prep.claim.scope', { scope: c.scope })" /></span>
            <span v-if="c.said_on" class="t-meta atomic">{{ $t('prep.claim.saidOn', { day: c.said_on }) }}</span>
            <span class="grow"></span>
            <button v-if="!fixing || fixing.id !== c.id" type="button" class="ghost sm" @click="startFix(c)">{{ $t('prep.claim.correct') }}</button>
          </div>
          <form v-if="fixing && fixing.id === c.id" class="prep-fix" @submit.prevent="saveFix(c)" @keydown.esc.stop="fixing = null">
            <div class="fields">
              <label class="f all">{{ $t('prep.claim.statement') }}<textarea v-model="fixing.statement" class="prose" rows="2" maxlength="2000"></textarea></label>
              <label class="f">{{ $t('prep.claim.status') }}<AaSelect v-model="fixing.status"><option v-for="k in CLAIM_STATUSES" :key="k" :value="k">{{ $t('prep.claimStatus.' + k) }}</option></AaSelect></label>
              <label class="f span2">{{ $t('prep.claim.reason') }}<input v-model="fixing.reason" maxlength="1000" required :placeholder="$t('prep.claim.reasonHint')" /></label>
            </div>
            <FormError name="prep-fix" />
            <div class="actions form-acts"><button type="button" class="ghost sm" @click="fixing = null">{{ $t('common.cancel') }}</button><span class="grow"></span><button type="submit" class="sm primary" :disabled="!fixing.reason.trim()">{{ $t('prep.claim.saveCorrection') }}</button></div>
          </form>
        </div>
      </div>
    </div>
    <div v-if="unknown.length" class="prep-unknown">
      <div class="prep-topic-name">{{ $t('prep.known.unknown') }}</div>
      <ul><li v-for="(u, i) in unknown" :key="i" :data-notr="u.own ? null : ''">{{ u.text }}</li></ul>
      <p class="t-meta">{{ $t('prep.known.unknownHint') }}</p>
    </div>
  </div>

  <!-- the research -->
  <div class="card">
    <CardHead :title="$t('prep.research.title')" :help="$t('prep.research.help')" />
    <p v-if="search.ready" class="t-secondary prep-search">{{ $t('prep.research.using', { provider: PROVIDER(search.provider) }) }}
      <router-link to="/settings/materials/preparation">{{ $t('prep.research.settings') }}</router-link></p>
    <div v-else class="callout"><Icon name="info" />
      <div>{{ search.why ? $t('prep.research.noSearchWhy', { why: whyText(search.why) }) : $t('prep.research.noSearch') }}
        <router-link to="/settings/materials/preparation">{{ $t('prep.research.settings') }}</router-link></div></div>

    <div v-if="busy" class="prep-running">
      <div class="prep-run-line" role="status" aria-live="polite">
        <span class="spin" aria-hidden="true"></span>
        <span class="grow">{{ r.state === 'queued' ? $t('prep.research.waiting') : lastStep || $t('prep.research.starting') }}</span>
        <button class="sm" @click="cancel">{{ $t('prep.research.cancel') }}</button>
      </div>
      <ol v-if="(r.steps || []).length > 1" class="prep-steps">
        <li v-for="(x, i) in r.steps.slice(0, -1)" :key="i"><span class="t-meta num">{{ fmtTime(x.at) }}</span> <span>{{ stepText(x.text) }}</span></li>
      </ol>
    </div>
    <template v-else>
      <p v-if="r.state === 'none'" class="t-secondary">{{ $t('prep.research.notYet') }}</p>
      <p v-else-if="r.state === 'done'" class="t-secondary">{{ $t('prep.research.done', { when: fmtTime(r.finished_at), mode: $t('prep.mode.' + (r.mode || 'quick')) }) }}</p>
      <p v-else-if="r.state === 'cancelled'" class="t-secondary">{{ r.finished_at ? $t('prep.research.cancelledAt', { when: fmtTime(r.finished_at) }) : $t('prep.research.cancelledPlain') }}</p>
      <div v-else-if="r.state === 'failed'" class="callout warn" role="alert"><Icon name="alert" />
        <div><b>{{ $t('prep.research.failed') }}</b><div class="small" data-notr>{{ r.error || $t('prep.research.noReason') }}</div><div class="small">{{ $t('prep.research.failedStill') }}</div></div></div>
      <details v-if="(r.steps || []).length && r.state !== 'none'" class="tech"><summary>{{ $t('prep.research.steps', { n: r.steps.length }, r.steps.length) }}</summary>
        <ol class="prep-steps"><li v-for="(x, i) in r.steps" :key="i"><span class="t-meta num">{{ fmtTime(x.at) }}</span> <span>{{ stepText(x.text) }}</span></li></ol></details>
      <div class="actions prep-acts">
        <button :disabled="!search.ready" @click="again('quick')"><Icon name="search" />{{ r.state === 'failed' ? $t('prep.research.tryAgain') : r.state === 'none' ? $t('prep.research.quick') : $t('prep.research.againQuick') }}</button>
        <button :disabled="!search.ready" @click="again('standard')">{{ $t('prep.research.standard') }}</button>
        <HelpPop :text="$t('prep.research.modes')" :label="$t('prep.research.title')" />
      </div>
    </template>
  </div>

  <!-- the plan -->
  <div class="card">
    <CardHead :title="$t('prep.plan.title')" :note="plan.length ? $t('prep.plan.minutes', { planned: totals.planned, budget: s.budget_minutes }) : ''">
      <button class="sm" @click="planAgain">{{ plan.length ? $t('prep.plan.again') : $t('prep.plan.make') }}</button>
    </CardHead>
    <p v-if="totals.over" class="t-secondary prep-over"><Icon name="alert" />{{ $t('prep.plan.over', { n: totals.over }, totals.over) }}</p>
    <p v-if="!plan.length" class="t-secondary prep-empty-line">{{ $t('prep.plan.none', { n: s.budget_minutes }, s.budget_minutes) }}</p>
    <ul v-else class="prep-plan">
      <li v-for="p in plan" :key="p.id" class="prep-task" :class="{ done: p.done }">
        <input type="checkbox" :checked="!!p.done" :aria-label="$t('prep.plan.tick', { title: p.title })" @change="tick(p, $event.target.checked)" />
        <div class="grow">
          <div class="t-primary prep-task-title" data-notr>{{ p.title }}</div>
          <div v-if="p.why" class="t-secondary prep-task-why" data-notr>{{ p.why }}</div>
          <div v-if="p.done_when" class="t-meta prep-task-why">{{ $t('prep.plan.doneWhen', { what: p.done_when }) }}</div>
          <router-link v-if="p.artifact_id && artifactTitle(p.artifact_id)" class="prep-task-link small" :to="{ path: '/preparation/sessions/' + ctx.id + '/materials', query: { artifact: String(p.artifact_id) } }">
            <Icon name="file" /><Trunc :text="$t('prep.plan.material', { title: artifactTitle(p.artifact_id) })" /></router-link>
        </div>
        <span class="t-secondary num atomic prep-task-min">{{ $t('prep.plan.min', { n: p.minutes }, p.minutes) }}</span>
      </li>
    </ul>
  </div>

  <SourcesDrawer v-if="sourcesOpen" :sources="d.sources" :claims="d.claims" :focus="sourceFocus" @close="sourcesOpen = false" />
</template>
