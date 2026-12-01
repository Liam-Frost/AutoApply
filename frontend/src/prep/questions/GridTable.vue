<script setup>
// Figures in rows and columns given as plain arrays (a table's sample rows, an expected result, the reference tests):
// drawn by the program's DataTable, compact, scrolling inside its own box when it is wide.
import { computed } from 'vue'
import DataTable from '../../components/DataTable.vue'

const props = defineProps({ columns: { type: Array, required: true }, rows: { type: Array, default: () => [] }, label: { type: String, default: '' } })
const cols = computed(() => props.columns.map((c, i) => ({ id: 'c' + i, header: String(c), min: 72, flex: 1 })))
const data = computed(() => (props.rows || []).map((r, n) => Object.fromEntries([['_k', n], ...props.columns.map((c, i) => [
  'c' + i, Array.isArray(r) ? cell(r[i]) : cell(r && r[c])])])))
const cell = (v) => (v === null || v === undefined ? 'NULL' : typeof v === 'object' ? JSON.stringify(v) : String(v))
</script>

<template>
  <DataTable class="q-grid" :columns="cols" :rows="data" row-key="_k" density="compact" :label="label" data-notr />
</template>
