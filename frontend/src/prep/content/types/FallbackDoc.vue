<script setup>
// A piece this page cannot draw as its type - a type it does not know, a newer schema, content that is missing or not
// of the expected shape. What can be read safely is shown (sections and their blocks, a list of items, an
// introduction, the Markdown of an old piece) with a word that it is shown in part; nothing of it is run or made
// markup.
import { computed } from 'vue'
import Icon from '../../../components/Icon.vue'
import Blocks from '../Blocks.vue'
import RichText from '../RichText.vue'
import { plainText } from '../cite'
import { looseText, SCHEMA_VERSION } from '../kinds'

// (a page hands every renderer the same props - a section, questions, progress: what one does not take is not put on its element)
defineOptions({ inheritAttrs: false })
const props = defineProps({
  artifact: { type: Object, required: true },
  content: { type: [Object, Array], default: null },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
})
const c = computed(() => (props.content && typeof props.content === 'object' && !Array.isArray(props.content) ? props.content : {}))
const sections = computed(() => (Array.isArray(c.value.sections) ? c.value.sections.filter((s) => s && typeof s === 'object') : []))
const items = computed(() => (Array.isArray(c.value.items) ? c.value.items.map((x) => (typeof x === 'string' ? x : looseText(x))).filter(Boolean) : []))
const intro = computed(() => [c.value.intro, c.value.note, c.value.summary].find((x) => typeof x === 'string' && x.trim()) || '')
const newer = computed(() => (Number(props.artifact.schema_version) || 0) > SCHEMA_VERSION)
const nothing = computed(() => !sections.value.length && !items.value.length && !intro.value && !props.artifact.body)
</script>

<template>
  <div class="pc-doc">
    <div class="callout warn pc-fallback-note" role="note"><Icon name="info" /><span>{{ newer ? $t('prep.content.newer') : $t('prep.content.partly') }}</span></div>
    <RichText v-if="intro" :text="intro" :claims="claims" />
    <section v-for="(s, i) in sections" :key="s.id || i" class="pc-section">
      <h3 class="pc-section-title" data-notr>{{ plainText(s.title) || $t('prep.content.untitled') }}</h3>
      <Blocks :blocks="Array.isArray(s.blocks) ? s.blocks : []" :claims="claims" :session="session" :artifact="artifact" />
    </section>
    <ul v-if="items.length" class="pc-fallback-items"><li v-for="(x, i) in items" :key="i"><RichText :text="x" :claims="claims" inline /></li></ul>
    <RichText v-if="!sections.length && artifact.body" :text="artifact.body" :claims="claims" :shift="0" />
    <p v-if="nothing" class="t-secondary">{{ $t('prep.content.empty') }}</p>
  </div>
</template>
