<script setup>
// A term and what it means.
import RichText from '../RichText.vue'
import { BLOCK_PROPS } from './props'

defineProps(BLOCK_PROPS)
</script>

<template>
  <dl class="pc-def">
    <dt><RichText :text="block.term || ''" :claims="claims" inline /></dt>
    <dd><RichText :text="block.text || ''" :claims="claims" /></dd>
  </dl>
</template>
