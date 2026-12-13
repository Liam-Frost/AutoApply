<script setup>
import { ref, watch } from 'vue'
import { api } from '../api'
import { selectedFacts } from '../materialForms'
import { t } from '../i18n/catalog'
import { toast } from '../ui'

// Everything the applicant saved is used; a choice here only takes an item out ("exclude") or puts it back.
const props = defineProps({ snapshot: Object, applicationId: Number })
const emit = defineEmits(['saved'])
const choices = ref({})
const busy = ref(false)
const notice = ref('')
const scopes = ['', 'exclude', 'revoke']
const state = row => row.excluded || row.scope === 'exclude' ? 'exclude' : 'used'
watch(() => props.snapshot?.revision, () => { choices.value = {} })
async function save() {
  busy.value = true
  notice.value = ''
  try {
    const fresh = await api.post('/profile/facts/review', selectedFacts(props.snapshot, choices.value, props.applicationId))
    emit('saved', fresh)
    choices.value = {}
    toast(t('profile.saved'))
  } catch (e) { notice.value = e.status === 409 ? t('materialPlan.stale') : e.message }
  finally { busy.value = false }
}
</script>

<template>
  <details class="card" v-if="snapshot">
    <summary class="card-title">{{ $t('materialPlan.facts') }}</summary>
    <p class="hint">{{ $t('materialPlan.factHelp') }}</p>
    <p v-if="!snapshot.items.length" class="hint">{{ $t('materialPlan.addFacts') }}</p>
    <div v-for="(row, i) in snapshot.items" :key="i" class="fact">
      <details>
        <summary>{{ row.title || row.bullets[0] }}</summary>
        <div class="t-meta">{{ $t('materialPlan.source.' + row.source_kind) }} · {{ row.source_ref }}</div>
        <ul><li v-for="(bullet, n) in row.bullets" :key="n">{{ bullet }}</li></ul>
      </details>
      <span class="t-meta">{{ $t('materialPlan.scope.' + state(row)) }}</span>
      <p v-if="row.conflict || row.ambiguous || row.missing" class="hint">{{ $t('materialPlan.conflict') }}</p>
      <AaSelect small v-model="choices[row.key]" :aria-label="$t('materialPlan.facts')" :placeholder="$t('materialPlan.unchanged')">
        <option v-for="scope in scopes" :key="scope" :value="scope" :disabled="!!scope && scope !== 'revoke' && (row.ambiguous || row.missing)">
          {{ scope ? $t('materialPlan.scope.' + scope) : $t('materialPlan.unchanged') }}
        </option>
      </AaSelect>
    </div>
    <p v-if="notice" role="alert" class="callout warn">{{ notice }}</p>
    <div v-if="snapshot.items.length" class="actions form-acts">
      <button type="button" class="sm" :disabled="busy || !Object.values(choices).some(Boolean)" @click="save">{{ $t('profile.save') }}</button>
    </div>
  </details>
</template>

<style scoped>
.fact { display: grid; gap: .5rem; margin-block: .8rem; overflow-wrap: anywhere; }
</style>
