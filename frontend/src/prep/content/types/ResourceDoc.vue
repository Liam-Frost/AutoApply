<script setup>
// A piece that is a page elsewhere (an article, a video, the employer's own preparation page): the link, what it is,
// and why it is worth the time.
import { computed } from 'vue'
import ResourceBlock from '../blocks/ResourceBlock.vue'

// (a page hands every renderer the same props - a section, questions, progress: what one does not take is not put on its element)
defineOptions({ inheritAttrs: false })
const props = defineProps({
  artifact: { type: Object, required: true },
  content: { type: Object, required: true },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
})
const KINDS = ['article', 'video', 'course', 'practice', 'official', 'book', 'tool']
const block = computed(() => ({ type: 'resource', url: props.content.url, title: props.content.title || props.artifact.title, note: props.content.note }))
</script>

<template>
  <div class="pc-doc">
    <span v-if="KINDS.includes(content.kind)" class="meta small">{{ $t('prep.content.resKind.' + content.kind) }}</span>
    <ResourceBlock :block="block" :claims="claims" :session="session" :artifact="artifact" />
  </div>
</template>
