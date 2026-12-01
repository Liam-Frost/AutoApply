<script setup>
// A small table of facts set out in rows and columns (a comparison, a reference) - figures to read, not a list of
// records to work through (that would be a DataTable). Each cell is one line of Markdown with its marks; the table
// scrolls sideways inside itself when it is wider than the column.
import { computed } from 'vue'
import RichText from '../RichText.vue'
import { claimIndex } from '../cite'
import { tableTree } from '../mdtree'
import { BLOCK_PROPS } from './props'

const props = defineProps(BLOCK_PROPS)
const nodes = computed(() => tableTree(props.block.columns, props.block.rows, claimIndex(props.claims)))
</script>

<template>
  <figure class="pc-tablefig">
    <figcaption v-if="block.caption" class="pc-caption"><RichText :text="block.caption" :claims="claims" inline /></figcaption>
    <RichText :nodes="nodes" :claims="claims" />
  </figure>
</template>
