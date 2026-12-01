<script setup>
// A question set, before it is practised: what it is for, how many questions of which kinds, how long, the modules
// that teach what it asks - and the two ways in. Never a question's solution, and not the questions themselves: they
// are met in the practice, where trying comes before seeing.
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { t as T } from '../../../i18n/catalog'
import Icon from '../../../components/Icon.vue'
import { listed } from '../../../i18n/format'
import { fmtTime } from '../../../ui'
import RichText from '../RichText.vue'
import { plainText } from '../cite'
import { useStudy } from '../study'

// (a page hands every renderer the same props - a section, questions, progress: what one does not take is not put on its element)
defineOptions({ inheritAttrs: false })
const props = defineProps({
  artifact: { type: Object, required: true },
  content: { type: Object, required: true },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
  questions: { type: Array, default: () => [] },      // public questions (GET /artifacts/{id}); no solutions
})
const study = useStudy()
const root = computed(() => props.artifact.root ?? props.artifact.id)
const count = computed(() => (Array.isArray(props.content.question_keys) ? props.content.question_keys.length : props.questions.length))
const QTYPES = ['single_choice', 'multiple_choice', 'sjt', 'ranking', 'coding', 'sql', 'tech_qa', 'behavioral', 'project_deep_dive', 'system_design', 'case', 'open', 'video']
// the kinds, most frequent first: "8 single choice, 2 coding"
const kinds = computed(() => {
  const n = new Map()
  for (const q of props.questions) n.set(q.qtype, (n.get(q.qtype) || 0) + 1)
  return listed([...n.entries()].sort((a, b) => b[1] - a[1]).map(([k, c]) => T('prep.content.kindCount', { n: c, kind: QTYPES.includes(k) ? T('prep.content.qtype.' + k) : T('prep.content.qtype.other') }, c)))
})
const config = computed(() => props.content.config || {})
const minutes = computed(() => {
  if (Number(config.value.minutes) > 0) return Number(config.value.minutes)
  const sum = props.questions.reduce((m, q) => m + (Number(q.minutes) || 0), 0)
  return sum || Number(props.artifact.minutes) || null
})
const modules = computed(() => (study && Array.isArray(props.content.module_ids) ? props.content.module_ids.map((r) => study.current(r)).filter(Boolean) : []))
const earlier = computed(() => ((props.session && props.session.practices) || []).filter((p) => Number(p.set_id) === Number(root.value)).sort((a, b) => String(b.started_at || '').localeCompare(String(a.started_at || ''))))
const last = computed(() => earlier.value.find((p) => p.state === 'finished') || null)
const active = (mode) => earlier.value.find((p) => p.state === 'active' && p.mode === mode)
const go = (mode) => study && study.practise(root.value, { mode })
</script>

<template>
  <div class="pc-set">
    <RichText v-if="content.intro" :text="content.intro" :claims="claims" />
    <dl class="pc-facts">
      <div><dt>{{ $t('prep.content.set.count') }}</dt><dd class="num">{{ count }}</dd></div>
      <div v-if="kinds"><dt>{{ $t('prep.content.set.kinds') }}</dt><dd>{{ kinds }}</dd></div>
      <div v-if="minutes"><dt>{{ $t('prep.content.set.time') }}</dt><dd>{{ $t('prep.content.minutes', { n: minutes }, minutes) }}</dd></div>
      <div v-if="config.allow_back === false"><dt>{{ $t('prep.content.set.back') }}</dt><dd>{{ $t('prep.content.set.noBack') }}</dd></div>
      <div v-if="last && last.result"><dt>{{ $t('prep.content.set.last') }}</dt><dd>{{ $t('prep.content.set.lastResult', { points: last.result.points ?? 0, max: last.result.max_points ?? 0, when: fmtTime(last.finished_at) }) }}</dd></div>
    </dl>
    <div v-if="study" class="pc-set-ways">
      <div class="pc-way">
        <button type="button" class="primary" :disabled="!count" @click="go('learning')"><Icon name="play" />{{ active('learning') ? $t('prep.content.continueLearning') : $t('prep.content.practise') }}</button>
        <p class="t-meta">{{ $t('prep.content.set.learningHow') }}</p>
      </div>
      <div class="pc-way">
        <button type="button" :disabled="!count" @click="go('mock')"><Icon name="clock" />{{ active('mock') ? $t('prep.content.continueMock') : $t('prep.content.mock') }}</button>
        <p class="t-meta">{{ $t('prep.content.set.mockHow') }}</p>
      </div>
    </div>
    <section v-if="modules.length" class="pc-set-modules">
      <div class="pc-label">{{ $t('prep.content.set.modules') }}</div>
      <ul>
        <li v-for="m in modules" :key="m.id"><RouterLink v-tip.overflow class="cut" :to="study.learnPath(m.id)" data-notr>{{ plainText(m.title) }}</RouterLink></li>
      </ul>
    </section>
  </div>
</template>
