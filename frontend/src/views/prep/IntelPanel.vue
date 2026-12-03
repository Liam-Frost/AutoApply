<script setup>
import { t as T } from '../../i18n/catalog'
// The Intelligence tab, in three levels: the summary (a short list of what the round is - each value with how sure it
// is and the claims it rests on - and what is still unknown), the parts of the round (each one line, opened for its
// areas, the claims about it, the content made for it and "research this part"), and every claim and source in a
// drawer (EvidenceDrawer). The research itself is one compact bar above them: which search is used, where it stands,
// its steps, cancel, again.
//
// The summary is the model's reading of the claims (session.assessment, made after every research); when it is older
// than the newest claim, or there is none, the page offers to make it again - quietly: the claims are all there.
import { computed, inject, ref } from 'vue'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import HelpPop from '../../components/HelpPop.vue'
import Icon from '../../components/Icon.vue'
import Trunc from '../../components/Trunc.vue'
import EvidenceDrawer from './EvidenceDrawer.vue'
import { assessmentOf, byTopic, intelStatus, nowSays, providerName, researching, rootOf, roundParts, stepText, summaryStale, topicName, unknownText, whyText } from '../../prep'
import { ask, fmtTime, run } from '../../ui'

const ctx = inject('prep')
const acts = inject('prepActions')
const d = computed(() => ctx.data)
const s = computed(() => d.value.session)
const r = computed(() => s.value.research)
const search = computed(() => d.value.search || { provider: 'none', ready: false })

// --- the research --------------------------------------------------------------------------------------------------------------
const ENGINES = { bing: 'Bing', google: 'Google' }
const PROVIDER = (p) => providerName(p) + (p === 'browser' && ENGINES[search.value.engine] ? ` (${ENGINES[search.value.engine]})` : '')
const busy = computed(() => researching(r.value))
const awaiting = computed(() => d.value.sources.filter((source) => source.access?.state === 'awaiting_human').length)
// (each step is worded from its code: research.py writes "<code>" or "<code>: <detail>")
const lastStep = computed(() => { const st = r.value.steps || []; return st.length ? stepText(st[st.length - 1].text) : '' })
const cancel = () => run(() => api.post(`/preparation/sessions/${ctx.id}/research/cancel`), T('prep.research.cancelled'), ctx.load)
async function again(mode) {
  if (r.value.state === 'done' && !(await ask(T('prep.research.againAsk'), { ok: T('prep.research.again') }))) return
  await acts.research(mode)
}
const stateLine = computed(() => {
  const x = r.value
  if (x.state === 'done') return T('prep.research.done', { when: fmtTime(x.finished_at), mode: T('prep.mode.' + (x.mode || 'quick')) })
  if (x.state === 'cancelled') return x.finished_at ? T('prep.research.cancelledAt', { when: fmtTime(x.finished_at) }) : T('prep.research.cancelledPlain')
  if (x.state === 'failed') return T('prep.research.failed')
  return T('prep.research.notYet')
})

// --- the summary -----------------------------------------------------------------------------------------------------------------
const a = computed(() => assessmentOf(s.value))
const stale = computed(() => summaryStale(a.value, d.value.claims))
const synthWaiting = computed(() => (ctx.waits || []).some((w) => w.id === 'synth'))
const TAG = { confirmed: 'info', reported: '', inferred: '', unknown: 'quiet', conflict: 'warn' }
const topics = computed(() => byTopic(d.value.claims))
// what is still unknown: the summary's list (the model's), and the program's own notes from the research (no web
// search, a time limit) in the page's language; without a summary, the research's list as it is
const unknown = computed(() => {
  const own = (r.value.unknown || []).filter(Boolean).map(unknownText)
  if (!a.value.unknown.length) return own
  return [...a.value.unknown.map((text) => ({ text: String(text), own: false })), ...own.filter((u) => u.own)]
})

// --- the parts of the round --------------------------------------------------------------------------------------------------
const parts = computed(() => roundParts(s.value))
const open = ref(new Set())
const toggle = (k) => { const n = new Set(open.value); if (n.has(k)) n.delete(k); else n.add(k); open.value = n }
const claimOf = (id) => d.value.claims.find((c) => c.id === id) || null
const contentOf = (key) => (d.value.artifacts || []).filter((x) => x.component && x.component === key)
async function researchPart(p) { await acts.research('quick', { component: p.key }) }

// --- the evidence drawer ------------------------------------------------------------------------------------------------------
const drawer = ref(null)      // { claim?, source? }
const showEvidence = (claim = null) => { drawer.value = { claim } }
</script>

<template>
  <!-- the research: one bar -->
  <div class="card prep-rbar">
    <div class="prep-rbar-line" :role="busy ? 'status' : null" :aria-live="busy ? 'polite' : null">
      <span v-if="busy" class="spin" aria-hidden="true"></span>
      <Icon v-else :name="r.state === 'failed' ? 'alert' : r.state === 'done' ? 'check' : 'search'" />
      <Trunc class="grow" :text="busy ? (r.state === 'queued' ? $t('prep.research.waiting') : lastStep || $t('prep.research.starting')) : stateLine" />
      <template v-if="busy">
        <button class="sm" @click="cancel">{{ $t('prep.research.cancel') }}</button>
      </template>
      <template v-else>
        <button class="sm" :disabled="!search.ready" @click="again('quick')"><Icon name="search" />{{ r.state === 'failed' ? $t('prep.research.tryAgain') : r.state === 'none' ? $t('prep.research.quick') : $t('prep.research.againQuick') }}</button>
        <button class="sm ghost" :disabled="!search.ready" @click="again('standard')">{{ $t('prep.research.standard') }}</button>
        <HelpPop :text="$t('prep.research.modes')" :label="$t('prep.research.title')" />
      </template>
    </div>
    <div class="prep-rbar-sub t-meta">
      <span v-if="search.ready">{{ $t('prep.research.using', { provider: PROVIDER(search.provider) }) }}</span>
      <span v-else>{{ search.why ? $t('prep.research.noSearchWhy', { why: whyText(search.why) }) : $t('prep.research.noSearch') }}</span>
      <router-link to="/settings/materials/preparation">{{ $t('prep.research.settings') }}</router-link>
    </div>
    <div v-if="awaiting" class="callout warn prep-rbar-fail">
      <Icon name="shield" />
      <router-link to="/todos">{{ $t('prep.access.waiting', { n: awaiting }, awaiting) }}</router-link>
      <button v-if="!busy" class="sm ghost" @click="cancel">{{ $t('prep.access.cancel') }}</button>
    </div>
    <div v-if="r.state === 'failed' && !busy" class="callout warn prep-rbar-fail" role="alert"><Icon name="alert" />
      <div><div class="small" data-notr>{{ r.error || $t('prep.research.noReason') }}</div><div class="small">{{ $t('prep.research.failedStill') }}</div></div></div>
    <details v-if="(r.steps || []).length && r.state !== 'none'" class="tech prep-rbar-steps"><summary>{{ $t('prep.research.steps', { n: r.steps.length }, r.steps.length) }}</summary>
      <ol class="prep-steps"><li v-for="(x, i) in r.steps" :key="i"><span class="t-meta num">{{ fmtTime(x.at) }}</span> <span>{{ stepText(x.text) }}</span></li></ol></details>
  </div>

  <!-- 1. the summary -->
  <div class="card">
    <CardHead :title="$t('prep.intel.summary')" :help="$t('prep.intel.summaryHelp')" :note="a.madeAt ? $t('prep.intel.madeAt', { when: fmtTime(a.madeAt) }) : ''">
      <button class="sm" aria-haspopup="dialog" :disabled="!d.claims.length && !d.sources.length" @click="showEvidence()"><Icon name="link" />{{ $t('prep.intel.evidenceN', { claims: d.claims.length, sources: d.sources.length }) }}</button>
    </CardHead>
    <p v-if="synthWaiting" class="prep-wait" role="status"><span class="spin" aria-hidden="true"></span>{{ $t('prep.intel.synthWait') }}</p>
    <p v-else-if="stale && d.claims.length" class="t-secondary prep-empty-line">
      {{ a.overview.length ? $t('prep.intel.stale') : $t('prep.intel.notSummed', { n: d.claims.length }, d.claims.length) }}
      <button class="sm ghost" :disabled="busy" @click="acts.synthesize()">{{ a.overview.length ? $t('prep.intel.update') : $t('prep.intel.summarise') }}</button>
    </p>
    <p v-if="!a.overview.length && !d.claims.length" class="t-secondary prep-empty-line">{{ busy ? $t('prep.known.noneYetBusy') : r.state === 'done' ? $t('prep.known.noneFound') : $t('prep.known.none') }}</p>
    <!-- no summary yet: the findings by topic, a line each (all of each in the drawer) -->
    <dl v-if="!a.overview.length && d.claims.length" class="prep-dl">
      <template v-for="g in topics" :key="g.topic">
        <dt><Trunc :text="topicName(g.topic)" /></dt>
        <dd>
          <ul class="prep-cited prep-brief">
            <li v-for="c in g.claims" :key="c.id">
              <button type="button" class="link-btn prep-brief-line" aria-haspopup="dialog" @click="showEvidence(c.id)"><Trunc :text="nowSays(c).statement" data-notr /></button>
              <span class="tag prep-st" :class="[TAG[nowSays(c).status], 'st-' + nowSays(c).status]">{{ $t('prep.claimStatus.' + nowSays(c).status) }}</span>
            </li>
          </ul>
          <span v-if="g.differ" class="meta small">{{ $t('prep.known.differ') }}</span>
        </dd>
      </template>
    </dl>
    <dl v-if="a.overview.length" class="prep-dl prep-dl-intel">
      <template v-for="(o, i) in a.overview" :key="i">
        <dt><Trunc :text="o.label || o.field" data-notr /></dt>
        <dd>
          <span class="prep-dl-val" data-notr>{{ o.value || '—' }}</span>
          <span class="prep-dl-end">
            <span class="tag prep-st" :class="[TAG[intelStatus(o.status)], 'st-' + intelStatus(o.status)]">{{ $t('prep.intel.status.' + intelStatus(o.status)) }}</span>
            <button v-if="(o.claim_ids || []).length" type="button" class="link-btn small atomic" aria-haspopup="dialog" @click="showEvidence(o.claim_ids[0])">{{ $t('prep.intel.cites', { n: o.claim_ids.length }, o.claim_ids.length) }}</button>
          </span>
        </dd>
      </template>
    </dl>
    <div v-if="unknown.length" class="prep-unknown">
      <div class="prep-topic-name">{{ $t('prep.known.unknown') }}</div>
      <ul><li v-for="(u, i) in unknown" :key="i" :data-notr="u.own ? null : ''">{{ u.text }}</li></ul>
      <p class="t-meta">{{ $t('prep.known.unknownHint') }}</p>
    </div>
  </div>

  <!-- 2. the parts of the round -->
  <div v-if="parts.length" class="card">
    <CardHead :title="$t('prep.intel.parts')" :help="parts[0].generic ? $t('prep.ws.partsGuessed') : $t('prep.intel.partsHelp')" />
    <ul class="prep-comps-list">
      <li v-for="p in parts" :key="p.key" class="prep-comp" :class="{ open: open.has(p.key) }">
        <button type="button" class="prep-comp-head" :aria-expanded="open.has(p.key)" @click="toggle(p.key)">
          <Icon name="chevron_right" class="prep-comp-chev" />
          <span class="prep-comp-name"><Trunc class="t-primary" :text="p.name" :data-notr="p.generic ? null : ''" /></span>
          <Trunc v-if="p.summary" class="t-secondary prep-comp-sum" :text="p.summary" data-notr />
          <span v-else class="grow"></span>
          <span v-if="p.format || p.minutes" class="t-meta atomic prep-comp-fmt"><template v-if="p.format"><span data-notr>{{ p.format }}</span></template><template v-if="p.format && p.minutes"> · </template><template v-if="p.minutes">{{ $t('prep.plan.min', { n: p.minutes }, p.minutes) }}</template></span>
          <span v-if="p.status" class="tag prep-st" :class="[TAG[p.status], 'st-' + p.status]">{{ $t('prep.intel.status.' + p.status) }}</span>
        </button>
        <div v-if="open.has(p.key)" class="prep-comp-body">
          <div v-if="p.areas.length" class="prep-comp-row">
            <span class="t-meta prep-comp-k">{{ $t('prep.intel.areas') }}</span>
            <span class="prep-chips"><span v-for="(x, i) in p.areas" :key="i" class="meta small" data-notr>{{ x }}</span></span>
          </div>
          <div v-if="p.claimIds.length" class="prep-comp-row">
            <span class="t-meta prep-comp-k">{{ $t('prep.intel.cited') }}</span>
            <ul class="prep-cited">
              <li v-for="id in p.claimIds.filter((x) => claimOf(x))" :key="id">
                <button type="button" class="link-btn" aria-haspopup="dialog" @click="showEvidence(id)"><Trunc :text="nowSays(claimOf(id)).statement" data-notr /></button>
                <span class="t-meta atomic">{{ $t('prep.claimStatus.' + nowSays(claimOf(id)).status) }}</span>
              </li>
            </ul>
          </div>
          <div class="prep-comp-row">
            <span class="t-meta prep-comp-k">{{ $t('prep.intel.content') }}</span>
            <span v-if="!contentOf(p.key).length" class="t-secondary small">{{ $t('prep.intel.noContent') }}</span>
            <ul v-else class="prep-cited">
              <li v-for="x in contentOf(p.key)" :key="x.id">
                <button type="button" class="link-btn" @click="acts.openLearn(rootOf(x))"><Trunc :text="x.title" data-notr /></button>
                <button v-if="x.ctype === 'question_set'" type="button" class="ghost sm" @click="acts.startPractice(rootOf(x), 'learning')">{{ $t('prep.planx.practise') }}</button>
              </li>
            </ul>
          </div>
          <div class="actions">
            <button class="sm" :disabled="!search.ready || busy" @click="researchPart(p)"><Icon name="search" />{{ $t('prep.intel.researchPart') }}</button>
          </div>
        </div>
      </li>
    </ul>
  </div>

  <EvidenceDrawer v-if="drawer" :claims="d.claims" :sources="d.sources" :focus-claim="drawer.claim" @close="drawer = null" />
</template>
