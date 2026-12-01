<script setup>
// A worked example: the problem, the steps to the answer, the result.
import RichText from '../RichText.vue'
import { plainText } from '../cite'
import { BLOCK_PROPS } from './props'

defineProps(BLOCK_PROPS)
</script>

<template>
  <section class="pc-example">
    <div class="pc-label">{{ $t('prep.content.block.example') }}</div>
    <h4 v-if="block.title" class="pc-block-title" data-notr>{{ plainText(block.title) }}</h4>
    <RichText v-if="block.problem" :text="block.problem" :claims="claims" />
    <ol v-if="(block.steps || []).length" class="pc-example-steps">
      <li v-for="(s, i) in block.steps" :key="i"><RichText :text="String(s || '')" :claims="claims" inline /></li>
    </ol>
    <div v-if="block.result" class="pc-example-result">
      <span class="pc-label">{{ $t('prep.content.result') }}</span>
      <RichText :text="block.result" :claims="claims" />
    </div>
  </section>
</template>
