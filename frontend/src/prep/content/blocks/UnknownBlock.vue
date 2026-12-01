<script setup>
// A block this version of the page does not know (a newer program wrote it, or it is incomplete): the words it holds,
// as plain Markdown, rather than nothing - and nothing else of it.
import { computed } from 'vue'
import RichText from '../RichText.vue'
import { looseText } from '../kinds'
import { BLOCK_PROPS } from './props'

const props = defineProps(BLOCK_PROPS)
const text = computed(() => looseText(props.block))
</script>

<template>
  <div class="pc-unknown">
    <RichText v-if="text" :text="text" :claims="claims" />
    <p v-else class="t-meta">{{ $t('prep.content.blockUnknown') }}</p>
  </div>
</template>
