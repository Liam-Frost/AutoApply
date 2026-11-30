<script setup>
import { t as T } from '../../i18n/catalog'
// One answer given in practice, with its feedback: per point, the words of the applicant's own answer it rests on and
// what to make of them ("not shown" where the answer does not cover the point), the summary, what the judgement cannot
// say; earlier evaluations kept below; "evaluate again"; and the applicant's own note on it.
import { computed, inject, onMounted, ref } from 'vue'
import { api } from '../../api'
import Icon from '../../components/Icon.vue'
import Trunc from '../../components/Trunc.vue'
import { clockText } from '../../prep'
import { fmtTime, run } from '../../ui'

const props = defineProps({ attempt: { type: Object, required: true }, artifact: { type: Object, default: null }, startOpen: Boolean })
const ctx = inject('prep')
const x = computed(() => props.attempt)
const open = ref(props.startOpen)
const box = ref(null)
onMounted(() => { if (props.startOpen && box.value) box.value.scrollIntoView({ block: 'start' }) })
const ev = computed(() => x.value.evaluation)
const earlier = computed(() => (x.value.evaluations || []).slice(0, -1).reverse())
const timeLine = computed(() => {
  const used = x.value.seconds_used, allowed = x.value.seconds_allowed
  if (used == null && allowed == null) return ''
  if (used != null && allowed != null) return T('prep.att.timeOf', { used: clockText(used), allowed: clockText(allowed) })
  return T('prep.att.time', { t: clockText(used ?? allowed) })
})
const evaluating = computed(() => (ctx.waits || []).some((w) => w.id === 'eval-' + x.value.id))
// (a video-style answer recorded elsewhere has no text: nothing for the AI to judge - practice.evaluate skips it)
const hasText = computed(() => !!String(x.value.answer || '').trim())
const RUBRICS = ['technical', 'behavioural', 'deep_dive', 'design_case', 'va']
async function again() {
  const n = (x.value.evaluations || []).length
  const r = await run(() => api.post(`/preparation/attempts/${x.value.id}/evaluate`), T('prep.att.evaluating'), null)
  if (r) ctx.expect('eval-' + x.value.id, T('prep.wait.evaluation'), (d) => (d.attempts || []).some((y) => y.id === x.value.id && (y.evaluations || []).length > n), r.task_id)
}
const note = ref('')
async function saveNote() {
  if ((await run(() => api.post(`/preparation/attempts/${x.value.id}/self`, { summary: note.value.trim() }), T('prep.att.noteSaved'), ctx.load)) !== false) note.value = ''
}
</script>

<template>
  <li ref="box" class="prep-attempt" :class="{ open }">
    <button type="button" class="prep-attempt-head" :aria-expanded="open" @click="open = !open">
      <Icon :name="open ? 'chevron' : 'chevron_right'" />
      <span class="grow prep-attempt-q">
        <Trunc class="t-primary" :text="x.question" data-notr />
        <span class="t-meta">{{ [$t('prep.mode.' + x.mode), timeLine, x.submitted_at ? fmtTime(x.submitted_at) : '', artifact ? artifact.title : ''].filter(Boolean).join(' · ') }}</span>
      </span>
      <span v-if="ev" class="meta small atomic">{{ ev.by === 'self' ? $t('prep.att.bySelf') : $t('prep.att.byModel') }}</span>
      <span v-else class="meta small atomic">{{ evaluating && hasText ? $t('prep.att.waiting') : $t('prep.att.noFeedback') }}</span>
    </button>
    <div v-if="open" class="prep-attempt-body">
      <div class="prep-answer-text" data-notr>{{ x.answer }}</div>
      <template v-if="ev">
        <p v-if="ev.summary" class="prep-summary" data-notr>{{ ev.summary }}</p>
        <ul v-if="(ev.items || []).length" class="prep-points">
          <li v-for="(it, i) in ev.items" :key="i">
            <div class="t-primary" data-notr>{{ it.point }}</div>
            <blockquote v-if="it.quote" class="prep-quote" data-notr>{{ it.quote }}</blockquote>
            <span v-else class="tag prep-st quiet">{{ $t('prep.att.notShown') }}</span>
            <div class="t-secondary" data-notr>{{ it.feedback }}</div>
          </li>
        </ul>
        <p v-if="ev.by !== 'self' && RUBRICS.includes(ev.rubric)" class="t-meta">{{ $t('prep.att.rubric', { rubric: $t('prep.rubric.' + ev.rubric) }) }}</p>
        <p class="t-meta">{{ ev.by === 'self' ? $t('prep.att.selfLimits') : ev.limits || $t('prep.att.modelLimits') }}</p>
      </template>
      <p v-else-if="!hasText" class="t-secondary">{{ $t('prep.att.recorded') }}</p>
      <p v-else class="t-secondary">{{ evaluating ? $t('prep.att.waitingLong') : $t('prep.att.noFeedbackLong') }}</p>
      <details v-if="earlier.length" class="tech"><summary>{{ $t('prep.att.earlier', { n: earlier.length }, earlier.length) }}</summary>
        <div v-for="(e, i) in earlier" :key="i" class="prep-earlier">
          <div class="t-meta">{{ e.by === 'self' ? $t('prep.att.bySelf') : $t('prep.att.byModel') }} · {{ fmtTime(e.at) }}</div>
          <p data-notr>{{ e.summary }}</p>
        </div>
      </details>
      <div v-if="hasText" class="actions prep-acts">
        <button class="sm" :disabled="evaluating" @click="again"><Icon name="refresh" />{{ $t('prep.att.again') }}</button>
      </div>
      <form class="prep-self" @submit.prevent="saveNote">
        <input v-model="note" class="grow" maxlength="2000" :placeholder="$t('prep.att.noteHint')" :aria-label="$t('prep.att.note')" />
        <button type="submit" class="sm" :disabled="!note.trim()">{{ $t('prep.att.saveNote') }}</button>
      </form>
    </div>
  </li>
</template>
