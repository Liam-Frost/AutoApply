<script setup>
// A page elsewhere to read or watch: its name and site, opened in a new tab (noopener), and why it is worth it. A link
// that is not a web address is not made a link.
import { computed } from 'vue'
import Icon from '../../../components/Icon.vue'
import RichText from '../RichText.vue'
import { plainText } from '../cite'
import { hostOf, safeUrl } from '../kinds'
import { BLOCK_PROPS } from './props'

const props = defineProps(BLOCK_PROPS)
const url = computed(() => safeUrl(props.block.url))
const host = computed(() => hostOf(props.block.url))
const name = computed(() => plainText(props.block.title) || host.value)
</script>

<template>
  <div class="pc-resource">
    <a v-if="url" class="pc-resource-link" :href="url" target="_blank" rel="noopener noreferrer">
      <Icon name="external" />
      <span class="pc-resource-main">
        <span v-tip.overflow class="cut t-primary" data-notr>{{ name }}</span>
        <span v-if="host && host !== name" class="cut t-meta" data-notr>{{ host }}</span>
      </span>
    </a>
    <span v-else class="pc-resource-link off"><Icon name="link" /><span class="t-primary" data-notr>{{ name || $t('prep.content.noLink') }}</span></span>
    <RichText v-if="block.note" class="pc-resource-note" :text="block.note" :claims="claims" />
  </div>
</template>
