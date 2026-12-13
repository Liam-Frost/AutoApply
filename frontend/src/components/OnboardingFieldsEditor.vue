<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { editableGroup, groupValues, requestId, validGroups, words } from '../onboarding'
import { applyPersona, persona, toast, schoolEnabled } from '../ui'
import { t } from '../i18n/catalog'
import OnboardingFields from './OnboardingFields.vue'
import OnboardingTryRules from './OnboardingTryRules.vue'

const meta = ref(null)
const emit = defineEmits(['saved'])
const groups = ref([])
const exclude = ref('')
const busy = ref(false)
const changed = ref(false)
async function school(event) {
  const portal = event.target.checked ? 'ubc' : ''
  event.target.checked = schoolEnabled()
  busy.value = true
  try {
    const result = await api.put('/persona', { persona: { portal }, expected_revision: meta.value.revision, request_id: requestId() })
    meta.value.revision = result.revision
    persona.features = result.features
    persona.data = { ...persona.data, portal: result.features.portal }
    toast(t('welcome.settingsSaved'))
  } catch {
    changed.value = true
    toast(t('onboarding.refresh'), 'bad')
  } finally { busy.value = false }
}
const sampleRules = computed(() => ({ ...meta.value?.rules, title_none: words(exclude.value) }))
const legacy = computed(() => meta.value?.legacy_group ? { ...meta.value.rules, title_none: meta.value.groups[0].title_none, title_role_any: meta.value.groups[0].title_role_any } : null)
async function load() {
  const data = await api.get('/persona')
  applyPersona(data)
  groups.value = data.groups.map(g => editableGroup(data.fields.find(f => f.key === g.field), g))
  exclude.value = data.rules.title_none.join(', ')
  meta.value = data
  changed.value = false
}
async function save() {
  busy.value = true
  try {
    await api.put('/persona', { groups: groupValues(groups.value), expected_revision: meta.value.revision, request_id: requestId(),
      settings: { 'intake.title_none': words(exclude.value) } })
    await load()
    emit('saved', { title_none: words(exclude.value), title_role_any: [] })
    toast(t('welcome.settingsSaved'))
  } catch (e) {
    changed.value = e.status === 409
    toast(t('onboarding.refresh'), 'bad')
  } finally { busy.value = false }
}
onMounted(() => load().catch(() => { changed.value = true }))
</script>

<template>
  <div class="card">
    <p v-if="changed" class="callout warn">{{ $t('onboarding.refresh') }} <button class="sm" @click="load">{{ $t('onboarding.reload') }}</button></p>
    <template v-if="meta">
      <details class="tech school-choice">
        <summary>{{ $t('discovery.schoolSettings') }}</summary>
        <label class="set-check"><input type="checkbox" :checked="schoolEnabled()" :disabled="busy || changed" @change="school" /> {{ $t('discovery.school') }}</label>
        <p class="hint">{{ $t('discovery.schoolSave') }}</p>
        <router-link v-if="schoolEnabled()" to="/jobs/sources">{{ $t('discovery.sourceLink') }}</router-link>
      </details>
      <p class="t-secondary">{{ $t('onboardingFields.union') }}</p>
      <p v-if="legacy" class="callout">{{ $t('onboardingFields.legacy') }}</p>
      <OnboardingFields v-model:groups="groups" :fields="meta.fields" select rules />
      <label class="f"><span>{{ $t('onboardingFields.global') }}</span><input v-model="exclude" /></label>
      <OnboardingTryRules v-if="validGroups(groups)" :groups="groups" :rules="sampleRules" :legacy="legacy" />
      <div class="row mt-3"><button class="primary" :disabled="!validGroups(groups) || busy || changed" @click="save">{{ $t('onboardingFields.save') }}</button></div>
    </template>
  </div>
</template>
