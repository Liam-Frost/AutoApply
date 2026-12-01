<script setup>
// A block of Markdown (`markdown`), or the one thing to remember of a part (`takeaway`, set apart with its word).
import Icon from '../../../components/Icon.vue'
import RichText from '../RichText.vue'
import { BLOCK_PROPS } from './props'

defineProps(BLOCK_PROPS)
</script>

<template>
  <aside v-if="block.type === 'takeaway'" class="pc-takeaway">
    <Icon name="star" />
    <div class="pc-takeaway-body">
      <div class="pc-label">{{ $t('prep.content.block.takeaway') }}</div>
      <RichText :text="block.text" :claims="claims" />
    </div>
  </aside>
  <RichText v-else :text="block.text" :claims="claims" />
</template>
