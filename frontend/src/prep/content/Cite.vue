<script setup>
// A citation in content: a small numbered mark [n] after the words that rest on a claim, and behind it (a press, Enter)
// the claim as the research found it - what it says, how sure it is, whether the quote was found in its source, for
// whom and when it was said, and the source to open. Never the claim's id. Props stay as they are: other pages use it.
//
//   <Cite :n="3" :claim="claim" />      claim: { statement, status, verified, scope, said_on, source: {title, url, final_url}, correction? }
import { computed } from 'vue'
import { t as T } from '../../i18n/catalog'
import Icon from '../../components/Icon.vue'
import Popover from '../../components/Popover.vue'
import { evidenceOf, nowSays } from '../../prep'
import { hostOf, safeUrl } from './kinds'

const props = defineProps({ n: { type: Number, required: true }, claim: { type: Object, required: true } })
const says = computed(() => nowSays(props.claim))
const TAG = { confirmed: 'info', reported: '', inferred: '', unknown: 'quiet', conflict: 'warn' }
const statusText = computed(() => (says.value.status === 'conflict' ? T('prep.content.conflict') : ['confirmed', 'reported', 'inferred', 'unknown'].includes(says.value.status) ? T('prep.claimStatus.' + says.value.status) : ''))
const EVIDENCE = { verified: 'prep.ev.verified', search_only: 'prep.ev.searchOnly', unreadable: 'prep.ev.unreadable', quote_missing: 'prep.ev.quoteMissing' }
const evidence = computed(() => EVIDENCE[evidenceOf(props.claim)] || '')
const src = computed(() => props.claim.source || null)
const url = computed(() => (src.value ? safeUrl(src.value.final_url || src.value.url) : ''))
const srcName = computed(() => (src.value ? String(src.value.title || '').trim() || hostOf(url.value) : ''))
</script>

<template>
  <Popover class="pc-cite" :label="$t('prep.content.cite.title', { n })" :width="340" placement="bottom" align="center">
    <template #trigger="{ toggle, attrs }">
      <sup class="pc-cite-sup"><button type="button" class="pc-cite-btn" v-bind="attrs" :aria-label="$t('prep.content.cite.name', { n })" @click="toggle">{{ n }}</button></sup>
    </template>
    <div class="pc-cite-box">
      <div class="pc-cite-head">
        <span class="t-meta num">{{ $t('prep.content.cite.title', { n }) }}</span>
        <span v-if="statusText" class="tag prep-st" :class="TAG[says.status] || ''">{{ statusText }}</span>
      </div>
      <p class="pc-cite-text" data-notr>{{ says.statement }}</p>
      <dl class="pc-cite-facts">
        <template v-if="evidence"><dt>{{ $t('prep.content.cite.evidence') }}</dt><dd>{{ $t(evidence) }}</dd></template>
        <template v-if="claim.scope"><dt>{{ $t('prep.content.cite.scope') }}</dt><dd data-notr>{{ claim.scope }}</dd></template>
        <template v-if="claim.said_on"><dt>{{ $t('prep.content.cite.saidOn') }}</dt><dd data-notr>{{ claim.said_on }}</dd></template>
      </dl>
      <a v-if="url" class="pc-cite-src" :href="url" target="_blank" rel="noopener noreferrer"><Icon name="external" /><span class="cut" data-notr>{{ srcName }}</span></a>
      <p v-else-if="srcName" class="t-meta" data-notr>{{ srcName }}</p>
      <p v-else class="t-meta">{{ $t('prep.content.cite.noSource') }}</p>
    </div>
  </Popover>
</template>
