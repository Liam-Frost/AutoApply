<script setup>
// A piece made of sections - a knowledge module, an interview guide, a company brief. The study view shows one
// section at a time (`sectionId`); the quick preview shows them all. Before the first section: a module's
// prerequisites, a guide's summary of the round's format (each row with its status and the claims it rests on).
import { computed } from 'vue'
import Blocks from '../Blocks.vue'
import Cite from '../Cite.vue'
import RichText from '../RichText.vue'
import { citesOf, claimIndex, plainText } from '../cite'

// (a page hands every renderer the same props - a section, questions, progress: what one does not take is not put on its element)
defineOptions({ inheritAttrs: false })
const props = defineProps({
  artifact: { type: Object, required: true },
  content: { type: Object, required: true },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
  sectionId: { type: String, default: null },      // null: every section
})
const sections = computed(() => (props.content.sections || []).filter((s) => s && typeof s === 'object').map((s, i) => ({ ...s, id: String(s.id ?? 's' + (i + 1)) })))
const shown = computed(() => (props.sectionId === null ? sections.value : sections.value.filter((s) => s.id === props.sectionId)))
const first = computed(() => props.sectionId === null || (sections.value[0] && sections.value[0].id === props.sectionId))
const index = computed(() => claimIndex(props.claims))
const format = computed(() => (props.artifact.ctype === 'interview_guide' && Array.isArray(props.content.format) ? props.content.format.filter((r) => r && typeof r === 'object') : []))
const prereq = computed(() => (props.artifact.ctype === 'knowledge_module' && Array.isArray(props.content.prerequisites) ? props.content.prerequisites.filter((x) => typeof x === 'string' && x.trim()) : []))
const STATUS = { confirmed: 'prep.claimStatus.confirmed', reported: 'prep.claimStatus.reported', inferred: 'prep.claimStatus.inferred', unknown: 'prep.claimStatus.unknown', conflict: 'prep.content.conflict' }
const TAG = { confirmed: 'info', unknown: 'quiet', conflict: 'warn' }
</script>

<template>
  <div class="pc-doc">
    <section v-if="first && format.length" class="pc-format" :aria-label="$t('prep.content.guideFormat')">
      <div class="pc-label">{{ $t('prep.content.guideFormat') }}</div>
      <dl>
        <div v-for="(r, i) in format" :key="i" class="pc-format-row">
          <dt data-notr>{{ plainText(r.label) }}</dt>
          <dd>
            <RichText :text="String(r.value || '')" :claims="claims" inline />
            <span v-if="STATUS[r.status]" class="tag prep-st" :class="TAG[r.status] || ''">{{ $t(STATUS[r.status]) }}</span>
            <Cite v-for="m in citesOf(r.claim_ids, index)" :key="m.id" :n="m.n" :claim="m" />
          </dd>
        </div>
      </dl>
    </section>
    <section v-if="first && prereq.length" class="pc-prereq">
      <div class="pc-label">{{ $t('prep.content.prerequisites') }}</div>
      <ul><li v-for="(p, i) in prereq" :key="i"><RichText :text="p" :claims="claims" inline /></li></ul>
    </section>
    <section v-for="s in shown" :key="s.id" class="pc-section" :data-section="s.id">
      <h3 class="pc-section-title" tabindex="-1" data-notr>{{ plainText(s.title) || $t('prep.content.untitled') }}</h3>
      <Blocks :blocks="Array.isArray(s.blocks) ? s.blocks : []" :claims="claims" :session="session" :artifact="artifact" />
    </section>
    <p v-if="!sections.length" class="t-secondary">{{ $t('prep.content.empty') }}</p>
  </div>
</template>
