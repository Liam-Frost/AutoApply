<script setup>
import { t as T } from '../../i18n/catalog'
// A new preparation: for a round of an application the program knows (its interview or assessment on the calendar is
// used when it has one - the same session the calendar's "Start preparing" opens), or for a round typed in by hand
// (an employer the program has no record of). Interviews and assessments on the calendar are already rows of the hub.
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api'
import FormError from '../../components/FormError.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import { STAGES } from '../../prep'
import { run } from '../../ui'

const props = defineProps({ applicationId: { type: Number, default: null } })
const emit = defineEmits(['close', 'made'])
const how = ref('application')
const apps = ref(null)
const appsFailed = ref('')
const pick = ref(props.applicationId ? String(props.applicationId) : '')
const stage = ref('screen')
const hand = ref({ company: '', role: '', stage: 'screen', day: '', time: '' })

onMounted(async () => {
  try {
    const all = (await api.get('/applications')).applications || []
    // (the ones that went out come first: a round follows an application that was sent)
    apps.value = all.filter((a) => !a.archived).sort((a, b) => Number(!!b.submitted_at) - Number(!!a.submitted_at) || String(a.company).localeCompare(String(b.company)))
    if (!apps.value.length) how.value = 'manual'
  } catch (e) { appsFailed.value = e.message; how.value = 'manual' }
})
const appName = (a) => T('prep.new.appOption', { company: a.company || '—', title: a.title || '—' })
const ready = computed(() => (how.value === 'application' ? !!pick.value && !!stage.value : !!(hand.value.company.trim() || hand.value.role.trim())))

async function create() {
  const body = how.value === 'application'
    ? { application_id: Number(pick.value), stage: stage.value }
    : { manual: { company: hand.value.company.trim(), role: hand.value.role.trim(), stage: hand.value.stage, ...(hand.value.day ? { due_at: hand.value.day + (hand.value.time ? 'T' + hand.value.time : '') } : {}) } }
  const s = await run(() => api.post('/preparation/sessions', body), T('prep.new.made'), null, { form: 'prep-new' })
  if (s && s.id) emit('made', s)
}
</script>

<template>
  <SideDrawer :title="$t('prep.new.title')" :wide="false" @close="emit('close')">
    <div class="seg prep-how" role="group" :aria-label="$t('prep.new.how')">
      <button type="button" :class="{ on: how === 'application' }" :aria-pressed="how === 'application'" :disabled="apps !== null && !apps.length" @click="how = 'application'">{{ $t('prep.new.fromApplication') }}</button>
      <button type="button" :class="{ on: how === 'manual' }" :aria-pressed="how === 'manual'" @click="how = 'manual'">{{ $t('prep.new.byHand') }}</button>
    </div>
    <p v-if="appsFailed" class="hint">{{ $t('prep.new.appsFailed', { error: appsFailed }) }}</p>

    <form class="prep-form" @submit.prevent="create">
      <div v-if="how === 'application'" class="fields">
        <label class="f all">{{ $t('prep.new.application') }}
          <AaSelect v-model="pick" :placeholder="apps === null ? $t('common.loading') : $t('prep.new.pickApplication')" :disabled="apps === null">
            <option v-for="a in apps || []" :key="a.id" :value="String(a.id)">{{ appName(a) }}</option>
          </AaSelect>
        </label>
        <label class="f all">{{ $t('prep.new.stage') }}
          <AaSelect v-model="stage"><option v-for="s in STAGES" :key="s" :value="s">{{ $t('prep.stage.' + s) }}</option></AaSelect>
        </label>
        <p class="hint f all">{{ $t('prep.new.calendarUsed') }}</p>
      </div>
      <div v-else class="fields">
        <label class="f span2">{{ $t('prep.new.company') }}<input v-model="hand.company" maxlength="200" autocomplete="off" /></label>
        <label class="f span2">{{ $t('prep.new.role') }}<input v-model="hand.role" maxlength="200" autocomplete="off" /></label>
        <label class="f span2">{{ $t('prep.new.stage') }}
          <AaSelect v-model="hand.stage"><option v-for="s in STAGES" :key="s" :value="s">{{ $t('prep.stage.' + s) }}</option></AaSelect>
        </label>
        <label class="f">{{ $t('prep.new.day') }}<input v-model="hand.day" type="date" /></label>
        <label class="f">{{ $t('prep.new.time') }}<input v-model="hand.time" type="time" :disabled="!hand.day" /></label>
        <p class="hint f all">{{ $t('prep.new.dayHint') }}</p>
      </div>
      <FormError name="prep-new" />
    </form>
    <template #footer>
      <button type="button" class="ghost" @click="emit('close')">{{ $t('common.cancel') }}</button>
      <span class="grow"></span>
      <button type="button" class="primary" :disabled="!ready" @click="create">{{ $t('prep.new.create') }}</button>
    </template>
  </SideDrawer>
</template>
