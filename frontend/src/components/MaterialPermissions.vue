<script setup>
import { computed, ref } from 'vue'
import { api, ROOT } from '../api'
import FileButton from './FileButton.vue'
import { materials, channels, versioned } from '../materialForms'
import { listed } from '../i18n/format'
import { t } from '../i18n/catalog'
import { requestId, words } from '../onboarding'
import { toast, visibleKind, visibleChannel } from '../ui'

const props = defineProps({ row: { type: Object, required: true } })
const emit = defineEmits(['saved'])
const current = props.row
const channelsFor = ref([...(current.channels || [])])
const directions = ref((current.directions || []).join(', '))
const fields = ref({ ...(current.fields || {}) })
const capabilities = computed(() => ['can_send', 'can_read', 'can_edit', 'can_reference']
  .filter(k => props.row.capabilities?.[k]).map(k => t('materialPlan.' + k)))
const form = ref({ role: current.role, language: current.language || '', expires: current.expires || '',
  default: !!current.default, reviewed: !!current.reviewed })
const problem = ref('')
const saving = ref(false)
const versions = ref([])
const historyError = ref('')
const historyUrl = '/documents/' + current.id + '/versions'
async function history(ev) {
  if (!ev.target.open) return
  historyError.value = ''
  try { versions.value = await api.get(historyUrl) }
  catch (e) { historyError.value = e.message }
}
async function revoke(v) {
  saving.value = true
  historyError.value = ''
  try {
    await api.patch('/documents/' + current.id, versioned(current.revision, {
      state: 'revoked', version_id: v.version_id, permission_revision: v.permission_revision
    }))
    versions.value = await api.get(historyUrl)
    emit('saved')
  } catch (e) { historyError.value = e.status === 409 ? t('materialPlan.stale') : e.message }
  finally { saving.value = false }
}
async function replace(event) {
  const file = event.target.files[0]
  if (!file || saving.value) return
  event.target.value = ''
  saving.value = true
  try {
    const data = new FormData()
    for (const [key, value] of Object.entries({ kind: current.kind, request_id: requestId(), file,
      expected_revision: current.revision, replace_id: current.id, profile_init: 'off' })) data.append(key, value)
    await api.upload('/documents', data)
    emit('saved')
    toast(t('profile.saved'))
  } catch (e) { historyError.value = e.status === 409 ? t('materialPlan.stale') : e.message }
  finally { saving.value = false }
}
const editable = computed(() => props.row.ext === 'docx' && form.value.role === 'template' && props.row.kind !== 'cl_template')
const mapping = computed(() => (props.row.capabilities?.fields || []).filter(f => !f.locked))
async function apply() {
  saving.value = true
  try {
    const body = { ...form.value, directions: words(directions.value), channels: channelsFor.value }
    if (editable.value) body.fields = Object.fromEntries(Object.entries(fields.value).filter(([, v]) => v))
    await api.patch('/documents/' + current.id, versioned(current.revision, body))
    problem.value = ''
    emit('saved')
    toast(t('profile.saved'))
  } catch (e) { problem.value = e.status === 409 ? t('materialPlan.stale') : e.message }
  finally { saving.value = false }
}
</script>

<template>
  <div class="usage">
    <div class="t-primary">{{ $t('materialPlan.role.' + row.role) }} · {{ row.version_id }}</div>
    <p v-if="capabilities.length" class="t-secondary">{{ listed(capabilities) }}</p>
    <template v-if="!row.capabilities.project">
      <p v-for="why in row.capabilities.reasons" :key="why" class="hint">{{ $t('materialPlan.reason.' + why) }}</p>
    </template>
    <p v-if="!row.job_id && visibleKind(row.kind) && row.ext === 'docx' && row.kind !== 'cl_template' && (editable || row.capabilities.reasons?.includes('empty') || row.capabilities.reasons?.includes('placeholder'))" class="hint">{{ $t('discovery.blank') }}</p>
    <details v-if="!row.job_id && visibleKind(row.kind)">
      <summary class="t-primary">{{ $t('materialPlan.permissions') }}</summary>
      <div class="fields">
        <label class="f">{{ $t('materialPlan.roleLabel') }}
          <AaSelect v-model="form.role" :aria-label="$t('materialPlan.roleLabel')">
            <option v-for="role in materials" :key="role" :value="role">{{ $t('materialPlan.role.' + role) }}</option>
          </AaSelect>
        </label>
        <label class="f">{{ $t('materialPlan.language') }}<input v-model.trim="form.language" /></label>
        <label class="f">{{ $t('materialPlan.directions') }}<input v-model="directions" /></label>
        <label class="f">{{ $t('materialPlan.expires') }}<input type="date" v-model="form.expires" /></label>
      </div>
      <div class="hint">{{ $t(channelsFor.some(c => !visibleChannel(c)) ? 'discovery.restricted' : 'materialPlan.anyChannel') }}</div>
      <div class="actions">
        <label v-for="c in channels.filter(visibleChannel)" :key="c"><input type="checkbox" :value="c" v-model="channelsFor" /> {{ $t('materialPlan.channels.' + c) }}</label>
      </div>
      <label><input type="checkbox" v-model="form.default" /> {{ $t('materialPlan.default') }}</label>
      <label v-if="form.role === 'reviewed'"><input type="checkbox" v-model="form.reviewed" /> {{ $t('materialPlan.reviewed') }}</label>
      <details v-if="editable">
        <summary>{{ $t('materialPlan.map') }}</summary>
        <p class="hint">{{ $t(mapping.length ? 'materialPlan.mappingHelp' : 'discovery.noArea') }}</p>
        <div class="fields">
          <label v-for="field in mapping" :key="field.key" class="f">
            {{ field.key }} · {{ field.label || $t('materialPlan.blank') }}
            <AaSelect small v-model="fields[field.key]" :aria-label="field.key" :placeholder="field.field || $t('materialPlan.unchanged')">
              <option value="">{{ $t('materialPlan.unchanged') }}</option>
              <option v-for="k in ['name', 'contact', 'projects']" :key="k" :value="k">{{ $t('materialPlan.field.' + k) }}</option>
            </AaSelect>
          </label>
        </div>
      </details>
      <p v-if="problem" class="callout warn" role="alert">{{ problem }}</p>
      <div class="actions form-acts"><button class="sm" type="button" :disabled="saving" @click="apply">{{ $t('profile.save') }}</button></div>
    </details>
    <details @toggle="history">
      <summary class="t-primary">{{ $t('materialPlan.versions') }}</summary>
      <div v-for="v in versions" :key="v.version_id" class="actions">
        <a v-if="v.evidence_state === 'verified'" :href="ROOT + '/api' + historyUrl + '/' + v.version_id + '/file'" download>
          {{ $t('files.page.version', { p0: v.revision }) }} · {{ v.format }}
        </a>
        <span v-else>{{ $t('materialPlan.reason.' + v.evidence_state) }}</span>
        <span class="hint">{{ $t('materialPlan.state.' + v.state) }} · {{ v.sha256.slice(0, 12) }}</span>
        <button v-if="v.version_id !== row.version_id && v.state === 'active'" type="button" class="sm" :disabled="saving" @click="revoke(v)">{{ $t('materialPlan.revokeVersion') }}</button>
      </div>
      <template v-if="!row.job_id && visibleKind(row.kind)">
        <p class="hint">{{ $t('materialPlan.replaceHelp') }}</p>
        <FileButton class="sm" :disabled="saving" @change="replace">{{ $t('materialPlan.replace') }}</FileButton>
      </template>
      <p v-if="historyError" role="alert" class="callout warn">{{ historyError }}</p>
    </details>
  </div>
</template>

<style scoped>
.usage { margin-block: var(--s2); overflow-wrap: anywhere; }
.usage .fields { grid-template-columns: repeat(auto-fit, minmax(min(11rem, 100%), 1fr)); margin-block: var(--s2); }
.usage .actions { flex-wrap: wrap; margin-block: var(--s2); }
.usage details > label { display: block; }
</style>
