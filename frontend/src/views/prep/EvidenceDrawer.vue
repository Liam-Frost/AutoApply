<script setup>
import { t as T } from '../../i18n/catalog'
// Everything the research found, beside the page: every claim by topic - how sure it is, whether its quote was found
// on its page, the quote, its source, when it was said and what it applies to, reports that differ side by side, and
// the applicant's correction over the original (which stays readable) - and every page it read (its address, opened in
// a new tab; how it was read; what it read). A page that could not be read is listed all the same.
//
// "Unknown" and "unverified" are said in plain words and quiet colours: they are the common outcome, not an error.
import { inject, nextTick, onMounted, ref } from 'vue'
import { api } from '../../api'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import Status from '../../components/Status.vue'
import Trunc from '../../components/Trunc.vue'
import { byTopic, CLAIM_STATUSES, evidenceOf, nowSays, topicName } from '../../prep'
import { fmtTime, run } from '../../ui'

const props = defineProps({
  claims: { type: Array, required: true },
  sources: { type: Array, required: true },
  focusClaim: { type: Number, default: null },
  focusSource: { type: Number, default: null },
})
const emit = defineEmits(['close'])
const ctx = inject('prep')
const view = ref(props.focusSource && !props.focusClaim ? 'sources' : 'claims')
const topics = () => byTopic(props.claims)

async function reveal(id) {
  await nextTick()
  const el = document.getElementById(id)
  if (el) { el.scrollIntoView({ block: 'start' }); el.focus({ preventScroll: true }) }
}
onMounted(() => {
  if (props.focusClaim) reveal('ev-claim-' + props.focusClaim)
  else if (props.focusSource) reveal('ev-src-' + props.focusSource)
})
async function toSource(id) { view.value = 'sources'; focused.value = id; await reveal('ev-src-' + id) }
const focused = ref(props.focusSource)

// --- claims ------------------------------------------------------------------------------------------------------------------
const TAG = { confirmed: 'info', reported: '', inferred: '', unknown: 'quiet' }
const EVIDENCE = { verified: 'prep.ev.verified', search_only: 'prep.ev.searchOnly', unreadable: 'prep.ev.unreadable', quote_missing: 'prep.ev.quoteMissing', user_provided: 'prep.read.user_provided' }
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
const READ_TONE = { ok: 'ok', search_only: '', blocked: '', error: '' }
const hostOf = (u) => { try { return new URL(u).host } catch { return u } }
const usedBy = (id) => props.claims.filter((c) => c.source_id === id).length
</script>

<template>
  <SideDrawer :title="$t('prep.intel.evidence')" :sub="$t('prep.intel.evidenceSub', { claims: claims.length, sources: sources.length })" @close="emit('close')">
    <div class="seg prep-ev-seg" role="group" :aria-label="$t('prep.intel.evidence')">
      <button type="button" :class="{ on: view === 'claims' }" :aria-pressed="view === 'claims'" @click="view = 'claims'">{{ $t('prep.intel.claimsN', { n: claims.length }, claims.length) }}</button>
      <button type="button" :class="{ on: view === 'sources' }" :aria-pressed="view === 'sources'" @click="view = 'sources'">{{ $t('prep.known.sources', { n: sources.length }, sources.length) }}</button>
    </div>

    <template v-if="view === 'claims'">
      <p v-if="!claims.length" class="t-secondary">{{ $t('prep.intel.noClaims') }}</p>
      <section v-for="g in topics()" :key="g.topic" class="prep-topic">
        <div class="prep-topic-head">
          <h4 class="prep-topic-name">{{ topicName(g.topic) }}</h4>
          <span v-if="g.differ" class="meta small">{{ $t('prep.known.differ') }}</span>
        </div>
        <div class="prep-claims" :class="{ side: g.differ }">
          <div v-for="c in g.claims" :id="'ev-claim-' + c.id" :key="c.id" class="prep-claim" :class="{ focus: c.id === focusClaim }" tabindex="-1">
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
              <button v-if="c.source" type="button" class="link-btn prep-src" @click="toSource(c.source.id)"><Trunc :text="c.source.title || c.source.url" /></button>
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
      </section>
    </template>

    <template v-else>
      <p v-if="!sources.length" class="t-secondary">{{ $t('prep.intel.noSources') }}</p>
      <ol v-else class="prep-sources">
        <li v-for="x in sources" :id="'ev-src-' + x.id" :key="x.id" class="prep-source" :class="{ focus: x.id === focused }" tabindex="-1">
          <div class="prep-source-head">
            <a v-if="x.url" :href="x.final_url || x.url" target="_blank" rel="noopener noreferrer" class="prep-source-title"><Trunc :text="x.title || hostOf(x.url)" /><Icon name="external" /></a>
            <!-- the invitation: the employer's mail, read by the program - it has no address to open -->
            <span v-else class="prep-source-title"><Trunc :text="x.title || $t('prep.src.invitation')" data-notr /></span>
            <span class="meta small">{{ $t('prep.srcKind.' + x.kind) }}</span>
          </div>
          <Trunc v-if="x.url" as="div" class="t-meta prep-url" :text="x.final_url || x.url" />
          <div v-else class="t-meta prep-url">{{ $t('prep.src.invitation') }}</div>
          <div class="prep-source-facts">
            <Status :tone="READ_TONE[x.read] || ''" :label="$t('prep.read.' + x.read)" :tip="x.read === 'blocked' ? $t('prep.read.blockedTip') : x.read === 'search_only' ? $t('prep.read.searchOnlyTip') : ''" />
            <Status v-if="x.access?.state && !['retrieved', 'provided', 'restricted', 'failed'].includes(x.access.state)" :tone="x.access.state === 'awaiting_human' ? 'warn' : ''" :label="$t('prep.access.state.' + x.access.state)" />
            <span v-if="x.published" class="t-meta atomic">{{ $t('prep.src.published', { day: x.published }) }}</span>
            <span v-if="x.fetched_at" class="t-meta atomic">{{ $t('prep.src.fetched', { when: fmtTime(x.fetched_at) }) }}</span>
            <span v-if="usedBy(x.id)" class="t-meta atomic">{{ $t('prep.src.used', { n: usedBy(x.id) }, usedBy(x.id)) }}</span>
          </div>
          <p v-if="x.access?.snippet && x.read === 'blocked' && x.access.snippet === x.excerpt" class="t-meta">{{ $t('prep.access.snippet') }}</p>
          <div v-if="x.excerpt" class="prep-excerpt" data-notr tabindex="0" :aria-label="$t('prep.src.excerpt')">{{ x.excerpt }}</div>
          <p v-else class="t-meta">{{ x.read === 'ok' ? $t('prep.src.noText') : $t('prep.src.openYourself') }}</p>
          <details v-if="x.access?.snippet && x.access.snippet !== x.excerpt" class="tech">
            <summary>{{ $t('prep.access.snippet') }}</summary>
            <p class="prep-excerpt" data-notr>{{ x.access.snippet }}</p>
          </details>
          <details v-if="x.read === 'ok' && x.access?.provided_excerpt" class="tech">
            <summary>{{ $t('prep.read.user_provided') }}</summary>
            <p class="prep-excerpt" data-notr>{{ x.access.provided_excerpt }}</p>
          </details>
        </li>
      </ol>
    </template>
  </SideDrawer>
</template>
