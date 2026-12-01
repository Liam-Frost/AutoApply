<script setup>
// The blocks that are lists: `steps` (numbered, each a title and its text), `pitfalls` (what goes wrong, set apart)
// and a static `checklist` (things to have ready, drawn as boxes to tick in one's head - the checklist that is ticked
// and saved is a piece of its own, ChecklistDoc).
import Icon from '../../../components/Icon.vue'
import RichText from '../RichText.vue'
import { BLOCK_PROPS } from './props'

defineProps(BLOCK_PROPS)
const text = (x) => (typeof x === 'string' ? x : x && typeof x === 'object' ? String(x.text || x.title || '') : '')
</script>

<template>
  <ol v-if="block.type === 'steps'" class="pc-steps">
    <li v-for="(s, i) in block.items" :key="i">
      <div v-if="s && s.title" class="pc-step-title"><RichText :text="String(s.title)" :claims="claims" inline /></div>
      <RichText v-if="s && s.text" :text="String(s.text)" :claims="claims" />
      <RichText v-else-if="typeof s === 'string'" :text="s" :claims="claims" />
    </li>
  </ol>
  <section v-else-if="block.type === 'pitfalls'" class="pc-pitfalls">
    <div class="pc-label"><Icon name="alert" />{{ $t('prep.content.block.pitfalls') }}</div>
    <ul>
      <li v-for="(s, i) in block.items" :key="i"><RichText :text="text(s)" :claims="claims" inline /></li>
    </ul>
  </section>
  <ul v-else class="pc-checks">
    <li v-for="(s, i) in block.items" :key="i"><span class="pc-box" aria-hidden="true"></span><RichText :text="text(s)" :claims="claims" inline /></li>
  </ul>
</template>
