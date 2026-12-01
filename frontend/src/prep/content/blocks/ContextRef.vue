<script setup>
// Something about the round as it stands now, read from the session when the page is drawn (context.js): its date
// ("Dec 3, 14:30 · in 2 days"), its format, one of its parts - with the claims it rests on. The content never says
// "tomorrow" itself; this does, and it stays right.
import { computed } from 'vue'
import Icon from '../../../components/Icon.vue'
import Cite from '../Cite.vue'
import { citesOf, claimIndex } from '../cite'
import { contextOf } from '../context'
import { BLOCK_PROPS } from './props'

const props = defineProps(BLOCK_PROPS)
const c = computed(() => contextOf(props.block, props.session))
const marks = computed(() => citesOf(c.value.claim_ids, claimIndex(props.claims)))
const STATUS = { reported: 'prep.claimStatus.reported', inferred: 'prep.claimStatus.inferred', conflict: 'prep.content.conflict' }
</script>

<template>
  <div class="pc-context" :class="{ unknown: !c.known }">
    <Icon :name="c.what === 'due' ? 'calendar' : 'info'" />
    <span class="pc-context-label">{{ c.label }}</span>
    <span class="pc-context-value" :class="c.tone ? 'tone-' + c.tone : ''" data-notr>{{ c.value }}</span>
    <span v-if="STATUS[c.status]" class="t-meta">{{ $t(STATUS[c.status]) }}</span>
    <Cite v-for="m in marks" :key="m.id" :n="m.n" :claim="m" />
  </div>
</template>
