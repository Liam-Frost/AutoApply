<script setup>
// The blocks of a section, one after the other, each by its renderer (blocks/index.js).
import { blockRenderer } from './blocks/index'

defineProps({
  blocks: { type: Array, default: () => [] },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
  artifact: { type: Object, default: null },
})
</script>

<template>
  <div class="pc-blocks">
    <component :is="blockRenderer(b)" v-for="(b, i) in blocks" :key="(b && b.id) || 'i' + i" class="pc-block" :block="b && typeof b === 'object' ? b : { type: 'unknown' }" :claims="claims" :session="session" :artifact="artifact" />
  </div>
</template>
