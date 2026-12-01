<script setup>
// A piece written before content was typed: its Markdown, and its answers kept apart - hidden until asked for (asking
// is recorded: POST /artifacts/{id}/reveal), so that the applicant can try first.
import { nextTick, ref } from 'vue'
import { api } from '../../../api'
import Icon from '../../../components/Icon.vue'
import { fmtTime, run } from '../../../ui'
import RichText from '../RichText.vue'

// (a page hands every renderer the same props - a section, questions, progress: what one does not take is not put on its element)
defineOptions({ inheritAttrs: false })
const props = defineProps({
  artifact: { type: Object, required: true },
  content: { type: Object, default: null },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
})
const emit = defineEmits(['answers'])
const answers = ref(null)
const head = ref(null)
async function reveal() {
  const r = await run(() => api.post(`/preparation/artifacts/${props.artifact.id}/reveal`), '', null)
  if (r === false) return
  answers.value = r.answers || ''
  emit('answers', answers.value)      // (the editor edits them where they were seen)
  await nextTick()
  if (head.value) head.value.focus()
}
defineExpose({ reveal, answers })
</script>

<template>
  <div class="pc-doc">
    <RichText :text="artifact.body || ''" :claims="claims" :shift="0" />
    <section v-if="artifact.has_answers" class="prep-answers pc-answers">
      <h3 ref="head" tabindex="-1">{{ $t('prep.art.answers') }}</h3>
      <template v-if="answers === null">
        <p class="t-secondary">{{ artifact.revealed_at ? $t('prep.art.answersSeen', { when: fmtTime(artifact.revealed_at) }) : $t('prep.art.answersHidden') }}</p>
        <button type="button" @click="reveal"><Icon name="eye" />{{ $t('prep.art.showAnswers') }}</button>
      </template>
      <RichText v-else-if="answers" :text="answers" :claims="claims" :shift="0" />
      <p v-else class="t-secondary">{{ $t('prep.art.noAnswers') }}</p>
    </section>
  </div>
</template>
