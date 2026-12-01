<script setup>
// "Try this question": a question of a linked set, named in a line, and a button that starts a learning practice of
// that question alone. The question is looked for in the sets the piece links (by its key: a set follows each
// question's newest version); its solution is never here - the practice shows it after an answer.
import { computed, onMounted, ref } from 'vue'
import Icon from '../../../components/Icon.vue'
import { plainText } from '../cite'
import { useStudy } from '../study'
import { BLOCK_PROPS } from './props'

const props = defineProps(BLOCK_PROPS)
const study = useStudy()
const found = ref(undefined)      // undefined: looking; null: not found; { question, root }
const roots = computed(() => {
  const a = props.artifact || {}
  const c = a.content || {}
  return [...(Array.isArray(c.set_ids) ? c.set_ids : []), ...(a.ctype === 'question_set' ? [a.root ?? a.id] : [])]
})
onMounted(async () => { found.value = study ? await study.questionOf(props.block.key, roots.value) : null })
// (its title; a question without one is named by the first line of its prompt - cut by the line, not by counting)
const title = computed(() => (found.value ? plainText(found.value.question.title) || plainText(String(found.value.question.prompt || '').split('\n')[0]) : ''))
const start = () => study.practise(found.value.root, { mode: 'learning', question_ids: [found.value.question.id], fresh: true })
</script>

<template>
  <div class="pc-qref">
    <Icon name="play" />
    <span class="pc-qref-text">
      <span class="pc-label">{{ $t('prep.content.tryQuestion') }}</span>
      <span v-if="found === undefined" class="t-meta">{{ $t('common.loading') }}</span>
      <span v-else-if="found" v-tip.overflow class="cut" data-notr>{{ title || $t('prep.content.aQuestion') }}</span>
      <span v-else class="t-meta">{{ $t('prep.content.questionGone') }}</span>
    </span>
    <button v-if="found" type="button" class="sm" @click="start">{{ $t('prep.content.tryIt') }}</button>
  </div>
</template>
