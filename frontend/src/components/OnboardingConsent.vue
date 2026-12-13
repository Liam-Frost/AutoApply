<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { requestId } from '../onboarding'
import { listed } from '../i18n/format'
import { t } from '../i18n/catalog'
import { refusal, toast } from '../ui'

// The automation the program has (server: consents.py). The defaults are the automatic ones and are shown as already
// chosen; a click on another choice saves it at once - there is nothing to confirm. In the wizard the one-time scan
// is the only choice kept for the end: finishing starts it when it is chosen (the scheduled scan runs anyway).
const props = defineProps({ wizard: Boolean, disabled: Boolean })
const actions = computed(() => ({
  ...(props.wizard ? { scan: ['off', 'once'] } : {}),
  schedule: ['on', 'off'], prepare: ['on', 'off'], web: ['auto', 'approve', 'hand_over'], mail: ['review', 'auto'],
}))
const current = ref(null)
const scan = ref('off')
const companies = ref([])
const failed = ref(false)
const saving = ref('')
const label = (k, value) => t('onboarding.choice.' + (value === 'auto' ? k + 'Auto' : value))
async function load() {
  failed.value = false
  try {
    const [d, settings] = await Promise.all([api.get('/consents'), api.get('/settings')])
    current.value = d.actions
    companies.value = settings.settings['policy.manual_companies'] || []
  } catch { failed.value = true }
}
async function put(k, choice) {
  const updated = await api.put('/consents/' + k, { choice, expected_revision: current.value[k].revision, request_id: requestId() })
  current.value = updated.actions
  return updated.actions[k]
}
// one click, saved at once
async function pick(k, value) {
  if (k === 'scan') { scan.value = value; return }
  if (!current.value || current.value[k].choice === value) return
  saving.value = k
  try {
    await put(k, value)
    toast(t('welcome.settingsSaved'))
  } catch (error) {
    toast(refusal(error.message) || t('onboarding.refresh'), 'bad')
    await load()
  } finally { saving.value = '' }
}
// The wizard's end: the one-time scan, when it is chosen. Returns its revision (null: no scan).
async function save() {
  if (!props.wizard || scan.value !== 'once') return null
  if (!current.value) throw new Error(t('onboarding.refresh'))
  return (await put('scan', 'once')).revision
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
            <input type="radio" :name="'onboarding-' + key" :value="value" :disabled="failed || !!saving || disabled"
              :checked="(key === 'scan' ? scan : current[key].choice) === value"
              @change="pick(key, value)" /> {{ label(key, value) }}
          </label>
        </div>
      </div>
    </template>
  </div>
</template>
