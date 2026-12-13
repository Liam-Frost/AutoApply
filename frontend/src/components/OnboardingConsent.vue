<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { requestId } from '../onboarding'
import { listed } from '../i18n/format'
import { t } from '../i18n/catalog'
import { toast } from '../ui'

const props = defineProps({ wizard: Boolean, disabled: Boolean })
const actions = computed(() => ({
  ...(props.wizard ? { scan: ['off', 'once'] } : {}),
  schedule: ['off', 'on'], prepare: ['off', 'on'], web: ['approve', 'auto', 'hand_over'], mail: ['review', 'auto'],
}))
const current = ref(null)
const pending = ref({})
const companies = ref([])
const failed = ref(false)
const saving = ref(false)
const scanRevision = ref(null)
const label = (k, value) => t('onboarding.choice.' + (value === 'auto' ? k + 'Auto' : value))
async function load() {
  failed.value = false
  try {
    const [d, settings] = await Promise.all([api.get('/consents'), api.get('/settings')])
    current.value = d.actions
    companies.value = settings.settings['policy.manual_companies'] || []
    pending.value = {}
    scanRevision.value = null
  } catch { failed.value = true }
}
function pick(k, value) {
  pending.value[k] = { choice: value, expected_revision: current.value[k].revision, request_id: requestId() }
  if (k === 'scan') scanRevision.value = null
}
async function save(only) {
  if (!current.value || failed.value) throw new Error(t('onboarding.refresh'))
  saving.value = true
  try {
    for (const k of (only ? [only] : Object.keys(actions.value))) {
      const choice = pending.value[k]
      if (!choice) continue
      const updated = await api.put('/consents/' + k, choice)
      current.value[k] = updated.actions[k]
      if (k === 'scan' && choice.choice === 'once') scanRevision.value = updated.actions.scan.revision
      delete pending.value[k]
    }
    if (only) toast(t('welcome.settingsSaved'))
    return scanRevision.value
  } catch (error) {
    if (error.status === 409) failed.value = true
    if (!only) throw error
    toast(t('onboarding.refresh'), 'bad')
  } finally { saving.value = false }
}
defineExpose({ save })
onMounted(load)
</script>

<template>
  <div class="card">
    <h3>{{ $t('onboarding.permissions') }}</h3>
    <p class="t-secondary">{{ $t('onboarding.permissionsHelp') }}</p>
    <p v-if="companies.length" class="callout">{{ $t('onboarding.companies', { names: listed(companies) }) }}</p>
    <p v-if="failed" class="callout warn" role="alert">{{ $t('onboarding.refresh') }} <button class="sm" @click="load">{{ $t('welcome.tryAgain') }}</button></p>
    <template v-if="current">
      <div v-for="(options, key) in actions" :key="key" class="field">
        <b>{{ $t('onboarding.action.' + key) }}</b>
        <p v-if="key === 'prepare'" class="hint">{{ $t('onboarding.uploadRisk') }}</p>
        <p v-if="key === 'mail'" class="hint">{{ $t('onboarding.mailRisk') }}</p>
        <div class="row">
          <label v-for="value in options" :key="value">
            <input type="radio" :name="'onboarding-' + key" :value="value" :disabled="failed || saving || disabled"
              :checked="(pending[key]?.choice ?? (key === 'scan' ? 'off' : current[key].choice)) === value"
              @change="pick(key, value)" /> {{ label(key, value) }}
          </label>
          <button v-if="!wizard && pending[key]" class="sm" :disabled="saving || failed" @click="save(key)">{{ $t('onboarding.confirm') }}</button>
        </div>
        <div v-if="key !== 'scan'" class="hint">
          {{ $t('onboarding.current', { choice: label(key, current[key].choice), origin: $t('onboarding.origin.' + current[key].origin) }) }}
          <span v-if="current[key].paused">{{ $t('onboarding.paused') }}</span>
        </div>
      </div>
    </template>
  </div>
</template>
