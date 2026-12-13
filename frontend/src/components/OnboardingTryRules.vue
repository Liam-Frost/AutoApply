<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { groupValues, latestRequest, requestId } from '../onboarding'
import { temporary } from '../onboardingApi'
import { t } from '../i18n/catalog'
import Status from './Status.vue'

const props = defineProps({ groups: Array, rules: Object, legacy: Object })
const rows = ref([])
const examples = ref(t('onboardingFields.examples'))
const state = ref('')
const task = latestRequest()
const values = computed(() => ({ rules: props.rules, groups: groupValues(props.groups), examples: examples.value.split('\n').filter(line => line.trim()) }))
const name = key => props.groups.find(g => g.id === key)?.name || key
function cancel() { task.cancel(); state.value = ''; rows.value = [] }
watch(values, cancel, { deep: true, flush: 'sync' })
onUnmounted(cancel)
function check() {
  const input_id = requestId()
  const input = values.value
  state.value = 'pending'
  rows.value = []
  task.run(async signal => {
    const run = async (rules, groups) => {
      const d = await temporary('/sources/try-rules', { body: { rules, groups, input_id, examples: input.examples }, signal })
      if (d.input_id !== input_id || !Array.isArray(d.results) || !d.results.length || d.results.some(r => typeof r.kept !== 'boolean' || !Array.isArray(r.groups))) throw new Error()
      return d.results
    }
    const [now, before] = await Promise.all([run(input.rules, input.groups), props.legacy ? run(props.legacy, undefined) : []])
    return now.map((row, i) => ({ ...row, before: before[i]?.kept }))
  }, result => { rows.value = result; state.value = 'done' }, () => { state.value = 'failed' })
}
</script>

<template>
  <div class="field">
    <label class="f">
      <span>{{ $t('onboardingFields.sample') }}</span>
      <textarea v-model="examples" class="plain" rows="4"></textarea>
    </label>
    <button v-if="state === 'pending'" @click="cancel">{{ $t('onboardingFields.cancelTry') }}</button>
    <button v-else :disabled="!values.examples.length" @click="check">{{ $t('onboardingFields.try') }}</button>
    <span v-if="state === 'failed'" class="bad-text" role="alert">{{ $t('onboardingFields.tryFailed') }}</span>
    <div v-for="(row, i) in rows" :key="i" class="field">
      <Status :tone="row.kept ? 'ok' : ''" :label="row.kept ? $t('welcome.keep') : $t('welcome.discard')" />
      <b>{{ row.title }}</b> {{ row.location }}
      <span v-if="row.before != null" class="hint">{{ $t('onboardingFields.before', { decision: row.before ? $t('welcome.keep') : $t('welcome.discard') }) }}</span>
      <p v-if="row.common" class="hint">{{ row.why }}</p>
      <div v-for="group in row.groups" :key="group.id" class="t-secondary">
        {{ name(group.id) }} · {{ group.reason ? $t('onboardingFields.' + group.reason) : $t('onboardingFields.matched') }} {{ group.word }}
      </div>
    </div>
  </div>
</template>
