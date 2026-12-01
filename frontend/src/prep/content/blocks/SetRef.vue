<script setup>
// A question set the text points to: its name, how many questions and how long, and the two ways to practise it
// (learning: one at a time, the solution after each answer; mock: like the round, solutions at the end).
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import Icon from '../../../components/Icon.vue'
import { plainText } from '../cite'
import { useStudy } from '../study'
import { BLOCK_PROPS } from './props'

const props = defineProps(BLOCK_PROPS)
const study = useStudy()
const row = computed(() => (study ? study.current(props.block.set_id) : null))
const detail = ref(null)
onMounted(async () => { if (study && row.value) detail.value = await study.setOf(props.block.set_id) })
const count = computed(() => {
  const a = detail.value && detail.value.artifact
  if (a && a.content && Array.isArray(a.content.question_keys)) return a.content.question_keys.length
  return detail.value && Array.isArray(detail.value.questions) ? detail.value.questions.length : null
})
const minutes = computed(() => (row.value && row.value.minutes) || null)
const go = (mode) => study.practise(props.block.set_id, { mode })
</script>

<template>
  <div class="pc-setref">
    <Icon name="clipboard" />
    <div class="pc-setref-main">
      <RouterLink v-if="row" v-tip.overflow class="cut t-primary" :to="study.learnPath(row.id)" data-notr>{{ plainText(row.title) }}</RouterLink>
      <span v-else class="t-meta">{{ $t('prep.content.setGone') }}</span>
      <span v-if="row && (count !== null || minutes)" class="t-meta">
        <template v-if="count !== null">{{ $t('prep.content.questions', { n: count }, count) }}</template>
        <template v-if="count !== null && minutes"> · </template>
        <template v-if="minutes">{{ $t('prep.content.minutes', { n: minutes }, minutes) }}</template>
      </span>
    </div>
    <div v-if="row" class="actions">
      <button type="button" class="sm" @click="go('learning')">{{ $t('prep.content.practise') }}</button>
      <button type="button" class="sm ghost" @click="go('mock')">{{ $t('prep.content.mock') }}</button>
    </div>
  </div>
</template>
