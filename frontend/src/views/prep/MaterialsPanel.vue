<script setup>
import { t as T } from '../../i18n/catalog'
// The Materials & practice tab: the pieces of material (each opens on its own, in a wide drawer: ?artifact=), a new
// piece of a kind with an objective, practice (from a piece or freely; text, timed or video-style) and the answers
// given with their feedback (?attempt= opens one).
import { computed, inject, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api'
import CardHead from '../../components/CardHead.vue'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Menu from '../../components/Menu.vue'
import Popover from '../../components/Popover.vue'
import Trunc from '../../components/Trunc.vue'
import ArtifactDrawer from './ArtifactDrawer.vue'
import AttemptItem from './AttemptItem.vue'
import PracticeBox from './PracticeBox.vue'
import { ARTIFACT_KINDS } from '../../prep'
import { ask, run } from '../../ui'

const ctx = inject('prep')
const route = useRoute()
const router = useRouter()
const d = computed(() => ctx.data)
const arts = computed(() => d.value.artifacts || [])

// --- the opened piece (in the address) ----------------------------------------------------------------------------------------
const openId = computed(() => String(route.query.artifact || ''))
// (a piece written again is a new version: the address of the one before leads to it)
const opened = computed(() => {
  if (!openId.value) return null
  return arts.value.find((a) => String(a.id) === openId.value) || arts.value.find((a) => String(a.replaces_id) === openId.value) || null
})
const setQuery = (k, v) => { const q = { ...route.query }; if (v) q[k] = String(v); else delete q[k]; router.replace({ query: q }) }
const open = (a) => router.push({ query: { ...route.query, artifact: String(a.id) } })
const close = () => setQuery('artifact', '')
watch(opened, (a) => { if (a && String(a.id) !== openId.value) setQuery('artifact', a.id) })

// --- a new piece ------------------------------------------------------------------------------------------------------------
const kind = ref('questions')
const objective = ref('')
async function make(closePop) {
  const before = new Set(arts.value.map((a) => a.id))
  const r = await run(() => api.post(`/preparation/sessions/${ctx.id}/artifacts`, { kind: kind.value, objective: objective.value.trim() }), T('prep.mat.queued'), null, { form: 'prep-new-mat' })
  if (!r) return
  closePop()
  objective.value = ''
  ctx.expect('art-' + kind.value, T('prep.wait.material', { kind: T('prep.kind.' + kind.value) }), (x) => x.artifacts.some((a) => !before.has(a.id)), r.task_id)
}

function menuOf() {
  return [
    { id: 'practise', label: T('prep.mat.practise'), icon: 'play' },
    { id: 'regenerate', label: T('prep.mat.regenerate'), icon: 'refresh' },
    { divider: true },
    { id: 'delete', label: T('prep.mat.delete'), icon: 'trash', danger: true },
  ]
}
async function regenerate(a) {
  if (!(await ask(T('prep.mat.regenerateAsk', { title: a.title }), { ok: T('prep.mat.regenerate') }))) return
  const r = await run(() => api.post(`/preparation/artifacts/${a.id}/regenerate`), T('prep.mat.regenerating'), null)
  if (r) ctx.expect('regen-' + a.id, T('prep.wait.regenerate', { title: a.title }), (x) => x.artifacts.some((y) => y.replaces_id === a.id), r.task_id)
}
async function remove(a) {
  if (!(await ask(T('prep.mat.deleteAsk', { title: a.title }), { danger: true }))) return
  if ((await run(() => api.del('/preparation/artifacts/' + a.id), T('prep.mat.deleted'), ctx.load)) !== false && opened.value && opened.value.id === a.id) close()
}
const practiceFrom = ref(null)       // the piece practice starts from (null: freely)
const practiceBox = ref(null)
async function practise(a) {
  practiceFrom.value = a || null
  close()
  await nextTick()
  const el = document.getElementById('prep-practice')
  if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' })
  if (practiceBox.value) practiceBox.value.focus()
}
function onPick(a, id) {
  if (id === 'practise') return practise(a)
  if (id === 'regenerate') return regenerate(a)
  if (id === 'delete') return remove(a)
}
const byText = (a) => (a.by === 'user' ? T('prep.mat.byYou') : T('prep.mat.byModel'))

// --- answers given ----------------------------------------------------------------------------------------------------------
const attempts = computed(() => d.value.attempts || [])
const openAttempt = computed(() => String(route.query.attempt || ''))
</script>

<template>
  <div class="card">
    <CardHead :title="$t('prep.mat.title')" :note="arts.length ? String(arts.length) : ''">
      <Popover :label="$t('prep.mat.new')" align="end" :width="360">
        <template #trigger="{ toggle, attrs }"><button class="sm" v-bind="attrs" @click="toggle"><Icon name="plus" />{{ $t('prep.mat.new') }}</button></template>
        <template #default="{ close: closePop }">
          <form class="prep-pop-form" @submit.prevent="make(closePop)">
            <label class="field"><span>{{ $t('prep.mat.kind') }}</span>
              <AaSelect v-model="kind" data-first><option v-for="k in ARTIFACT_KINDS" :key="k" :value="k">{{ $t('prep.kind.' + k) }}</option></AaSelect></label>
            <label class="field"><span>{{ $t('prep.mat.objective') }}</span>
              <textarea v-model="objective" class="prose" rows="3" maxlength="2000" :placeholder="$t('prep.mat.objectiveHint')"></textarea></label>
            <FormError name="prep-new-mat" />
            <div class="actions form-acts"><span class="grow"></span><button type="submit" class="primary sm">{{ $t('prep.mat.write') }}</button></div>
          </form>
        </template>
      </Popover>
    </CardHead>
    <p v-if="!arts.length" class="t-secondary prep-empty-line">{{ $t('prep.mat.none') }}</p>
    <div v-else class="rows prep-arts">
      <div v-for="a in arts" :key="a.id" class="r">
        <span class="lead"><span class="meta small">{{ $t('prep.kind.' + a.kind) }}</span></span>
        <div class="entity">
          <div class="entity-1"><RouterLink v-slot="{ href, navigate }" :to="{ query: { ...$route.query, artifact: String(a.id) } }" custom>
            <Trunc as="a" class="t-primary entity-link" :href="href" :text="a.title || $t('prep.kind.' + a.kind)" @click="navigate" /></RouterLink></div>
          <Trunc as="div" class="t-secondary entity-2" :text="$t(a.has_answers ? 'prep.mat.metaAnswers' : 'prep.mat.meta', { v: a.version, by: byText(a) })" />
        </div>
        <div class="end">
          <button class="ghost sm" @click="open(a)">{{ $t('prep.mat.open') }}</button>
          <Menu :label="$t('prep.mat.menu', { title: a.title })" :items="menuOf(a)" @pick="(id) => onPick(a, id)" />
        </div>
      </div>
    </div>
  </div>

  <div id="prep-practice" class="card">
    <CardHead :title="$t('prep.practice.title')" :help="$t('prep.practice.help')" />
    <PracticeBox ref="practiceBox" :key="practiceFrom ? practiceFrom.id : 'free'" :artifact="practiceFrom" @clear="practiceFrom = null" />
  </div>

  <div class="card">
    <CardHead :title="$t('prep.att.title')" :note="attempts.length ? String(attempts.length) : ''" />
    <p v-if="!attempts.length" class="t-secondary prep-empty-line">{{ $t('prep.att.none') }}</p>
    <ol v-else class="prep-attempts">
      <AttemptItem v-for="x in attempts" :key="x.id" :attempt="x" :artifact="arts.find((a) => a.id === x.artifact_id) || null" :start-open="openAttempt === String(x.id)" />
    </ol>
  </div>

  <ArtifactDrawer v-if="opened" :key="opened.id" :artifact="opened" @close="close" @practise="practise(opened)" @regenerate="regenerate(opened)" @delete="remove(opened)" />
</template>
