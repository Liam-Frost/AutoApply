<script setup>
import { t as T } from '../../i18n/catalog'
// The "Preparation" block of an application's page: its rounds (each the same session the calendar and the hub open),
// their date and where the preparation stands, and "Prepare for a round" - a round of this application by its kind (its
// interview or assessment on the calendar is used when there is one).
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api'
import Icon from '../../components/Icon.vue'
import Popover from '../../components/Popover.vue'
import SectionHead from '../../components/SectionHead.vue'
import Status from '../../components/Status.vue'
import Trunc from '../../components/Trunc.vue'
import { STAGES, stageFamily, statusTone, whenOf } from '../../prep'
import { run } from '../../ui'

const props = defineProps({ applicationId: { type: Number, required: true }, offer: Boolean, hasRounds: Boolean })
const router = useRouter()
const sessions = ref(null)
const failed = ref('')
async function load() {
  try { sessions.value = (await api.get('/preparation/applications/' + props.applicationId)).sessions || []; failed.value = '' } catch (e) { failed.value = e.message }
}
onMounted(load)
const stage = ref('screen')
async function start(close) {
  const s = await run(() => api.post('/preparation/sessions', { application_id: props.applicationId, stage: stage.value }), '', null)
  if (s && s.id) { close(); router.push('/preparation/sessions/' + s.id) }
}
const dateOf = (s) => { const w = whenOf(s.due_at, s.date_only); return w ? w.primary : T('prep.when.none') }
</script>

<template>
  <div v-if="failed || (sessions && (sessions.length || offer || hasRounds))" class="card">
    <SectionHead :title="$t('prep.app.title')" :count="sessions && sessions.length ? sessions.length : null">
      <RouterLink v-if="hasRounds && sessions && !sessions.length" :to="{ path: '/applications/' + applicationId, hash: '#pipeline' }" class="btn sm ghost">{{ $t('recruitment.pipeline') }}</RouterLink>
      <Popover v-else-if="offer" :label="$t('prep.app.prepare')" align="end" :width="320">
        <template #trigger="{ toggle, attrs }"><button class="sm" v-bind="attrs" @click="toggle"><Icon name="plus" />{{ $t('prep.app.prepare') }}</button></template>
        <template #default="{ close }">
          <form class="prep-pop-form" @submit.prevent="start(close)">
            <label class="field"><span>{{ $t('prep.new.stage') }}</span>
              <AaSelect v-model="stage" data-first><option v-for="x in STAGES" :key="x" :value="x">{{ $t('prep.stage.' + x) }}</option></AaSelect></label>
            <p class="hint">{{ $t('prep.new.calendarUsed') }}</p>
            <div class="actions form-acts"><span class="grow"></span><button type="submit" class="primary sm">{{ $t('prep.app.start') }}</button></div>
          </form>
        </template>
      </Popover>
    </SectionHead>
    <p v-if="failed" class="t-secondary">{{ $t('prep.app.failed', { error: failed }) }}</p>
    <p v-else-if="!sessions.length" class="t-secondary prep-empty-line">{{ $t('prep.app.none') }}</p>
    <div v-else class="rows tight">
      <div v-for="s in sessions" :key="s.id" class="r">
        <span class="lead"><Trunc class="tag ev-tag" :class="stageFamily(s.stage)" :text="$t('prep.stage.' + s.stage)" /></span>
        <span class="t-secondary num atomic">{{ dateOf(s) }}</span>
        <Status :tone="statusTone(s.prep_status)" :label="$t('prep.status.' + s.prep_status)" />
        <div class="end"><router-link :to="'/preparation/sessions/' + s.id" class="btn ghost sm">{{ $t('prep.act.open') }}</router-link></div>
      </div>
    </div>
  </div>
</template>
