<script setup>
import { t as T } from '../i18n/catalog'
// The search form stays local until confirmation. File imports and service settings have independent controls.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import AiPanel from '../components/AiPanel.vue'
import OnboardingFields from '../components/OnboardingFields.vue'
import OnboardingTryRules from '../components/OnboardingTryRules.vue'
import OnboardingConsent from '../components/OnboardingConsent.vue'
import OnboardingPreview from '../components/OnboardingPreview.vue'
import { editableGroup, groupValues, words, recommendations, latestRequest, requestId, validGroups } from '../onboarding'
import { temporary } from '../onboardingApi'
import MaterialTexProject from '../components/MaterialTexProject.vue'
import { uploadKind } from '../materialForms'
import FileButton from '../components/FileButton.vue'
import Icon from '../components/Icon.vue'
import Status from '../components/Status.vue'
import Trunc from '../components/Trunc.vue'
import { useProfileInit } from '../profileInit'
import { loadPersona, toast } from '../ui'
import { listed } from '../i18n/format'

const router = useRouter()
// several things in one line, joined the way the language joins them (A, B and C)
const STEPS = [T('welcome.start'), T('welcome.connectAi'), T('welcome.yourSituation'), T('welcome.rSum'), T('welcome.whatJobsToLook'), T('welcome.whereToLook'), T('welcome.done'), T('welcome.tryOnce')]
const step = ref(0)
const wizard = ref(null)
watch(step, () => {
  const heading = wizard.value?.querySelector('.wiz-card h2')
  if (!heading) return
  heading.setAttribute('tabindex', '-1')
  heading.focus()
}, { flush: 'post' })
const meta = ref(null)
const p = ref({ stage: '', field: '', targets: [], countries: ['CA'], sponsorship: false, portal: '', strategy: 'volume' })
const projects = ref([])
const currentProject = ref('')
const project = computed(() => projects.value.find(d => String(d.id) === currentProject.value))
let projectRead = 0
async function loadProjects(preferred) {
  const seq = ++projectRead
  const docs = await api.get('/documents')
  if (seq !== projectRead) return
  projects.value = docs.filter(d => d.active && !d.job_id && d.capabilities?.project && ['source', 'resume_docx', 'resume_site'].includes(d.kind))
  currentProject.value = String(projects.value.find(d => String(d.id) === String(preferred))?.id || projects.value[0]?.id || '')
}

const s = ref({})   // llm settings for the AI panel
const sec = ref({ claude_oauth_token: '' })
const info = ref({ secrets: {} })
const aiOk = ref(null)
const busy = ref('')
const resume = ref({ uploaded: false, name: '' })
const retryFile = ref(null)
const { st: piSt, phase: piPhase, working: piWorking, load: piLoad, start: piStart } = useProfileInit()
const hasProfile = computed(() => (piSt.value ? !piSt.value.blank : !!(meta.value && meta.value.has_profile)))
const piTask = computed(() => (piSt.value && piSt.value.task) || {})
const COUNTRIES = [['CA', T('welcome.canada')], ['US', T('welcome.unitedStates')], ['GB', T('welcome.unitedKingdom')], ['AU', T('welcome.australia')], ['DE', T('welcome.germany')], ['SG', T('welcome.singapore')], ['CN', T('welcome.china')], ['HK', T('welcome.hongKongChina')]]

const groups = ref([])
const consent = ref(null)
const kinds = ref('')
const globalExclusions = ref('')
const searching = ref('')
const scoring = ref('')
const custom = ref({})
const catalog = ref([])
const selected = ref([])
const catalogState = ref('')
const showAll = ref(false)
const saved = ref(false)
const assignment = ref(null)
const scanRetry = ref(null)
const failure = ref('')
const proposal = ref(null)
const suggestState = ref('')
const aiTask = latestRequest()
const ready = computed(() => p.value.stage && validGroups(groups.value))
const shown = computed(() => recommendations(catalog.value, groups.value, p.value.countries))
const sources = computed(() => [...(meta.value.following || []), ...shown.value.filter(e => selected.value.includes(e.url)).map(e => e.name)])
const rules = computed(() => ({
  title_any: words(kinds.value), title_none: words(globalExclusions.value), countries: p.value.countries,
  title_role_any: [], max_age_days: meta.value?.rules.max_age_days,
}))
const legacy = computed(() => meta.value?.legacy_group ? {
  ...meta.value.rules, title_none: meta.value.groups[0].title_none, title_role_any: meta.value.groups[0].title_role_any,
} : null)
const stage = computed(() => meta.value?.stages.find(x => x.key === p.value.stage))
const persona = () => ({ ...p.value, field: groups.value[0].field, groups: groupValues(groups.value) })
function chooseStage(item) {
  p.value.stage = item.key
  if (!custom.value.kinds) kinds.value = item.kind_words.join(', ')
  if (!custom.value.exclusions) globalExclusions.value = item.exclude.join(', ')
}
async function refreshServices() {
  const d = await api.get('/settings')
  s.value = d.settings
  info.value = d
  const latest = await api.get('/persona')
  if (meta.value) meta.value.suggest_service = latest.suggest_service
}
async function load() {
  failure.value = ''
  try {
    const data = await api.get('/persona')
    p.value.portal = data.features.portal
    if (data.persona.stage || data.groups.length) p.value = { ...p.value, ...data.persona, countries: data.rules.countries }
    groups.value = data.groups.map(g => editableGroup(data.fields.find(f => f.key === g.field), g))
    kinds.value = data.rules.title_any.join(', ')
    globalExclusions.value = data.rules.title_none.join(', ')
    searching.value = data.search_terms.join(', ')
    custom.value = { kinds: !!(data.groups.length || kinds.value), exclusions: !!(data.groups.length || globalExclusions.value),
      search: !!(data.groups.length || searching.value) }
    scoring.value = data.scoring_md
    resume.value.uploaded = data.resume_uploaded
    meta.value = data
    piLoad().catch(() => {})
    if (data.resume_uploaded) loadProjects().catch(() => toast(T('onboarding.refresh'), 'bad'))
    const d = await api.get('/settings')
    s.value = d.settings
    info.value = d
  } catch { failure.value = T('onboarding.refresh') }
}
async function loadCatalog() {
  catalogState.value = 'loading'
  try {
    const d = await api.get('/employers/catalog')
    if (!Array.isArray(d.employers)) throw new Error()
    catalog.value = d.employers
    catalogState.value = 'ready'
  } catch { catalogState.value = 'failed' }
}
async function testAi() {
  busy.value = 'ai'; aiOk.value = null
  try { await api.put('/settings', { settings: { 'llm.model': s.value['llm.model'], 'llm.small_model': s.value['llm.small_model'], 'llm.effort': s.value['llm.effort'] } }); await api.post('/settings/llm-test'); aiOk.value = true } catch (e) { aiOk.value = e.message }
  busy.value = ''
}
function toggleCountry(c) { const cur = new Set(p.value.countries); cur.has(c) ? cur.delete(c) : cur.add(c); p.value.countries = [...cur] }
async function upload(ev) {
  if (ev?.target?.files?.[0]) {
    retryFile.value = { file: ev.target.files[0], request: requestId() }
    ev.target.value = ''
  }
  if (!retryFile.value || busy.value === 'up') return
  const f = retryFile.value.file
  busy.value = 'up'
  try {
    const fd = new FormData(); fd.append('kind', uploadKind(f.name)); fd.append('file', f)
    fd.append('profile_init', 'off')
    fd.append('request_id', retryFile.value.request)
    const result = await api.upload('/documents', fd)
    retryFile.value = null
    resume.value.readable = result.capabilities?.can_read
    resume.value.uploaded = true; resume.value.name = f.name
    await Promise.all([piLoad(), loadProjects(result.capabilities?.project ? result.id : currentProject.value)])
  } catch (e) { toast(e.message, 'bad') }
  busy.value = ''
}
async function makeProfile() {
  busy.value = 'profile'
  try { await piStart() } catch (e) { toast(e.message, 'bad') }
  busy.value = ''
}

function stopSuggestion() {
  aiTask.cancel()
  suggestState.value = ''
  proposal.value = null
}
onUnmounted(stopSuggestion)
function suggest() {
  stopSuggestion()
  const input_id = requestId()
  const service = meta.value.suggest_service
  const body = { persona: persona(), rules: rules.value, input_id, service }
  suggestState.value = 'pending'
  aiTask.run(signal => temporary('/persona/suggest', { body, signal }), data => {
    if (data.input_id !== input_id || !Array.isArray(data.groups) || !data.scoring_md?.trim() ||
      groups.value.some(g => !data.groups.some(v => v.id === g.id && Array.isArray(v.title_none) && Array.isArray(v.title_role_any) && v.title_role_any.length))) throw new Error()
    proposal.value = data
    suggestState.value = 'ready'
  }, () => { suggestState.value = 'failed' })
}
function go(n) {
  if (step.value === 4) stopSuggestion()
  if (n === 4 && !custom.value.search) {
    const targets = groups.value.flatMap(g => words(g.targets).length ? words(g.targets) : words(g.title_role_any).slice(0, 2))
    searching.value = (words(kinds.value).length ? words(kinds.value).slice(0, 2) : [...new Set(targets)]).join(', ')
  }
  if (n === 5 && !catalogState.value) loadCatalog()
  if (n === 6) assignment.value = null
  step.value = n
}
async function retryScan() {
  busy.value = 'done'
  try {
    const result = await api.post('/persona/apply', scanRetry.value)
    if (result.scan_started) {
      scanRetry.value = null
      toast(T('welcome.settingsSavedScanningPostings'))
    }
  } catch { /* the retry button remains available */ }
  finally { busy.value = '' }
}
async function finish() {
  if (busy.value) return
  busy.value = 'done'
  failure.value = ''
  try {
    if (!saved.value) {
      assignment.value ||= { persona: persona(), expected_revision: meta.value.revision, request_id: requestId(), scan: false,
        settings: { 'intake.title_any': words(kinds.value), 'intake.title_none': words(globalExclusions.value), 'sources.search_terms': words(searching.value) },
        sources: [...selected.value], scoring_md: scoring.value }
      await api.post('/persona/apply', assignment.value)
      saved.value = true
      await loadPersona()
    }
    const scan_revision = await consent.value.save()
    if (scan_revision != null) {
      scanRetry.value = { scan_revision, scan: true, scan_only: true, request_id: requestId() }
      await retryScan()
    } else toast(T('welcome.settingsSaved'))
    step.value = 7
  } catch {
    failure.value = T(saved.value ? 'onboarding.savedPartial' : 'onboarding.refresh')
  } finally { busy.value = '' }
}
async function skip() { await api.post('/persona/skip'); await loadPersona(); router.push('/home') }
onMounted(load)
</script>

<template>
  <div v-if="meta" ref="wizard" class="wiz">
    <ol class="wiz-steps">
      <li v-for="(l, i) in STEPS" :key="l" :aria-current="i === step ? 'step' : null" :class="{ on: i === step, done: i < step }"><span>{{ i < step ? '✓' : i + 1 }}</span>{{ l }}</li>
    </ol>

    <div v-if="step === 0" class="card wiz-card">
      <h2>{{ $t('welcome.welcomeToAutoapply') }}</h2>
      <p>{{ $t('welcome.itFindsPostingsScores') }}</p>
      <ul class="wiz-list">
        <li><Icon name="check" /><span><b>{{ $t('welcome.wontMakeAnythingUp') }}</b>{{ $t('welcome.anythingAboutYouIn') }}</span></li>
        <li><Icon name="check" /><span><b>{{ $t('onboarding.permissions') }}</b>{{ $t('onboarding.permissionsHelp') }}</span></li>
        <li><Icon name="check" /><span><b>{{ $t('welcome.yourDataStaysOn') }}</b>{{ $t('welcome.yourRSumPasswords') }}</span></li>
        <li><Icon name="check" /><span><b>{{ $t('welcome.itDoesntGetAround') }}</b>{{ $t('welcome.ifASiteShows') }}</span></li>
      </ul>
      <div class="actions wiz-acts"><button class="ghost" @click="skip">{{ $t('welcome.skipForNowAnd') }}</button><button class="primary" @click="go(1)">{{ $t('welcome.getStarted') }}</button></div>
    </div>

    <div v-else-if="step === 1">
      <!-- (a step begins as every step does: its title and one paragraph in a .wiz-card) -->
      <div class="card wiz-card"><h2>{{ $t('welcome.connectAi') }}</h2><p class="muted wiz-lead">{{ $t('onboarding.aiOptional') }}</p></div>
      <AiPanel :s="s" :sec="sec" :secrets="info.secrets" guide @changed="refreshServices" />
      <div class="card">
        <div class="row"><button :disabled="busy === 'ai'" @click="testAi"><Icon name="refresh" />{{ busy === 'ai' ? $t('welcome.testing') : $t('welcome.testIt') }}</button>
          <Status v-if="aiOk === true" tone="ok" :label="$t('welcome.usable')" /><span v-else-if="aiOk" class="small bad-text">{{ aiOk }}</span></div>
      </div>
      <div class="row"><button @click="go(0)">{{ $t('welcome.back') }}</button><button class="primary" @click="go(2)"><Trunc :text="aiOk === true ? $t('welcome.next') : $t('welcome.nextYouCanConnect')" /></button></div>
    </div>

    <div v-else-if="step === 2" class="card wiz-card">
      <h2>{{ $t('welcome.yourSituation') }}</h2>
      <p class="muted">{{ $t('welcome.theseDecideWhatPostings') }}</p>
      <div class="field"><label>{{ $t('welcome.whereAreYouIn') }}</label>
        <div class="wiz-opts"><button v-for="x in meta.stages" :key="x.key" :class="{ on: p.stage === x.key }" :aria-pressed="p.stage === x.key" @click="chooseStage(x)"><Trunc :text="x.name" /></button></div></div>
      <OnboardingFields v-model:groups="groups" :fields="meta.fields" select />
      <div class="field"><label>{{ $t('welcome.countriesOrRegionsYou') }}</label>
        <div class="row"><label v-for="[c, n] in COUNTRIES" :key="c" class="nowrap"><input type="checkbox" :checked="p.countries.includes(c)" @change="toggleCountry(c)" /> {{ n }}</label></div>
        <div class="hint">{{ $t('welcome.leaveAllUnselectedFor') }}</div></div>
      <div class="field"><label><input v-model="p.sponsorship" type="checkbox" /> {{ $t('welcome.iNeedEmployerVisa') }}</label></div>
      <div class="field">
        <label class="set-check"><input v-model="p.portal" name="school-ubc" type="checkbox" true-value="ubc" false-value="" /> {{ $t('discovery.school') }}</label>
        <p class="hint">{{ $t('discovery.schoolHint') }}</p>
      </div>
      <div class="field">
        <b>{{ $t('welcome.howDoYouPrefer') }}</b>
        <div class="row">
          <label><input v-model="p.strategy" type="radio" value="volume" /> {{ $t('welcome.applyBroadly') }}</label>
          <label><input v-model="p.strategy" type="radio" value="targeted" /> {{ $t('welcome.targeted') }}</label>
        </div>
        <p class="hint">{{ $t('onboarding.permissionsHelp') }}</p>
      </div>
      <div class="row"><button @click="go(1)">{{ $t('welcome.back') }}</button><button class="primary" :disabled="!ready" @click="go(3)">{{ $t('welcome.next') }}</button></div>
    </div>

    <div v-else-if="step === 3" class="card wiz-card">
      <h2>{{ $t('welcome.uploadRSum') }}</h2>
      <p class="muted">{{ $t('onboarding.upload') }}</p>
      <div class="row">
        <FileButton :class="{ primary: !resume.uploaded }" accept=".pdf,.docx,.tex,.zip" :disabled="busy === 'up'" @change="upload"><Icon name="inbox" />{{ busy === 'up' ? $t('welcome.uploading') : resume.uploaded ? $t('welcome.uploadAnother') : $t('welcome.chooseRSumFile') }}</FileButton>
        <button v-if="retryFile && busy !== 'up'" @click="upload()">{{ $t('welcome.tryAgain') }}</button>
        <Status v-else-if="resume.uploaded" tone="ok" :label="$t('welcome.uploadedOk')" />
      </div>
      <p v-if="resume.name" class="hint">{{ resume.name }}</p>
      <p v-if="resume.readable === false && !project" class="callout warn">{{ $t('onboarding.previewFailed') }}</p>
      <div v-if="projects.length" class="mt-2">
        <p class="hint">{{ $t('discovery.projectProfile') }}</p>
        <AaSelect v-if="projects.length > 1" v-model="currentProject" :aria-label="$t('materialPlan.file')">
          <option v-for="d in projects" :key="d.id" :value="String(d.id)">{{ d.name }}</option>
        </AaSelect>
        <MaterialTexProject v-if="project" :key="project.id + '/' + project.revision" :row="project" @saved="loadProjects(currentProject)" />
      </div>
      <div v-if="resume.uploaded || hasProfile" class="mt-4">
        <p v-if="piWorking" class="callout"><Icon name="clock" /><span>{{ $t('welcome.theAiIsReading') }}</span></p>
        <template v-else>
          <p v-if="piPhase === 'failed'" class="callout warn"><Icon name="alert" /><span>{{ $t('welcome.yourProfileWasNot', { p0: piTask.error }) }}</span></p>
          <p v-else-if="piPhase === 'proposal'" class="callout"><Icon name="check" /><span>{{ $t('welcome.aNewVersionWas') }}</span></p>
          <p v-else-if="hasProfile && piSt && piSt.todos" class="callout"><Icon name="check" /><span>{{ $t('welcome.yourProfileHasBeen', { p0: piSt.todos }) }}</span></p>
          <p v-else-if="hasProfile" class="callout"><Icon name="check" /><span>{{ $t('welcome.yourProfileHasBeen2') }}</span></p>
          <button v-if="piSt?.documents?.length" :class="{ primary: !hasProfile }" :disabled="busy === 'profile'" @click="makeProfile"><Icon name="edit" /><Trunc :text="piPhase === 'failed' ? $t('welcome.tryAgain') : hasProfile ? $t('welcome.writeANewVersion') : $t('welcome.generateProfile')" /></button>
        </template>
      </div>
      <p class="hint mt-3">{{ $t('onboarding.letter') }}</p>
      <div class="row mt-2"><button @click="go(2)">{{ $t('welcome.back') }}</button><button class="primary" @click="go(4)">{{ resume.uploaded || hasProfile ? $t('welcome.next') : $t('welcome.skipNext') }}</button></div>
    </div>


    <div v-else-if="step === 4" class="card wiz-card">
      <h2>{{ $t('welcome.whatJobsToLook') }}</h2>
      <p class="t-secondary">{{ $t('onboardingFields.union') }}</p>
      <p v-if="meta.suggest_service" class="hint">{{ $t('discovery.continue') }}</p>
      <p v-if="legacy" class="callout">{{ $t('onboardingFields.legacy') }}</p>
      <div class="field">
        <label for="onb-kinds">{{ $t('welcome.titleMustIncludeOne') }}</label>
        <input id="onb-kinds" v-model="kinds" @input="custom.kinds = true" />
      </div>
      <div class="field">
        <label for="onb-exclude">{{ $t('onboardingFields.global') }}</label>
        <input id="onb-exclude" v-model="globalExclusions" @input="custom.exclusions = true" />
      </div>
      <OnboardingFields :fields="meta.fields" :groups="groups" :proposal="proposal" rules />
      <details class="tech">
        <summary>{{ $t('welcome.scoringRulesWhatThe') }}</summary>
        <textarea v-model="scoring" rows="10" :aria-label="$t('welcome.scoringRulesWhatThe')"></textarea>
        <template v-if="proposal">
          <p class="prose">{{ proposal.scoring_md }}</p>
          <button class="ghost sm" @click="scoring = proposal.scoring_md">{{ $t('onboardingFields.use') }}</button>
        </template>
      </details>
      <div v-if="meta.suggest_service" class="field">
        <p class="hint">{{ $t('onboardingFields.service', { model: meta.suggest_service.model, endpoint: meta.suggest_service.endpoint }) }}</p>
        <button v-if="suggestState === 'pending'" @click="stopSuggestion">{{ $t('onboardingFields.cancelSuggestion') }}</button>
        <button v-else @click="suggest">{{ $t('onboardingFields.suggest') }}</button>
        <p v-if="suggestState === 'failed'" role="alert" class="bad-text">{{ $t('onboardingFields.aiFailed') }}</p>
        <p v-if="proposal" role="status" class="hint">{{ $t('onboardingFields.compare') }}</p>
      </div>
      <p v-else class="hint">{{ $t('onboarding.localOnly') }}</p>
      <OnboardingTryRules :groups="groups" :rules="rules" :legacy="legacy" />
      <div class="row mt-3"><button @click="go(3)">{{ $t('welcome.back') }}</button><button class="primary" @click="go(5)">{{ $t('welcome.next') }}</button></div>
    </div>

    <div v-else-if="step === 5" class="card wiz-card">
      <h2>{{ $t('welcome.whereToLook') }}</h2>
      <p class="hint">{{ $t('onboardingFields.sources') }}</p>
      <div class="field">
        <label for="onb-search">{{ $t('onboardingFields.search') }}</label>
        <input id="onb-search" v-model="searching" @input="custom.search = true" />
      </div>
      <p v-if="catalogState === 'failed'" class="callout warn">{{ $t('onboardingFields.sourceFailed') }} <button class="sm" @click="loadCatalog">{{ $t('welcome.tryAgain') }}</button></p>
      <div v-for="e in (showAll ? shown : shown.filter(e => e.matched.length || selected.includes(e.url)).slice(0, 12))" :key="e.url" class="mt-3">
        <label><input v-model="selected" type="checkbox" :value="e.url" /> {{ e.name }}</label>
        <div class="t-meta">{{ listed([...e.matched.map(g => g.name), ...e.regions]) }}</div>
      </div>
      <button v-if="shown.length" class="sm ghost" @click="showAll = !showAll">{{ showAll ? $t('settings.employers.collapse') : $t('settings.employers.all', { p0: shown.length }) }}</button>
      <p v-if="p.portal === 'ubc'" class="hint">{{ $t('discovery.portalNext') }}</p>

      <div class="row mt-3"><button @click="go(4)">{{ $t('welcome.back') }}</button><button class="primary" @click="go(6)">{{ $t('welcome.next') }}</button></div>
    </div>

    <div v-else-if="step === 7">
      <div v-if="scanRetry" class="callout warn">{{ $t('onboarding.scanFailed') }} <button :disabled="!!busy" @click="retryScan">{{ $t('welcome.tryAgain') }}</button></div>
      <OnboardingPreview @close="router.push('/home')" />
    </div>

    <div v-else class="card wiz-card">
      <h2>{{ $t('onboarding.check') }}</h2>
      <div class="facts wiz-facts">
        <div><div class="k">{{ $t('welcome.stage') }}</div><div class="v">{{ stage?.name }}</div></div>
        <div><div class="k">{{ $t('welcome.approach') }}</div><div class="v">{{ p.strategy === 'targeted' ? $t('welcome.targeted') : $t('welcome.applyBroadly') }}</div></div>
        <div><div class="k">{{ $t('welcome.field') }}</div><div class="v">{{ listed(groups.map(g => g.name)) }}</div></div>
        <div><div class="k">{{ $t('welcome.region') }}</div><div class="v">{{ p.countries.length ? listed(p.countries) : $t('welcome.any') }}</div></div>
        <div><div class="k">{{ $t('welcome.jobSource') }}</div><div class="v">{{ sources.length ? listed(sources) : $t('welcome.noneChosenAddLater') }}</div></div>
        <div><div class="k">{{ $t('onboardingFields.search') }}</div><div class="v">{{ searching || '—' }}</div></div>
      </div>
      <details class="tech"><summary>{{ $t('onboardingFields.rules') }}</summary>
        <p>{{ $t('welcome.titleMustIncludeOne') }} · {{ kinds || '—' }}</p>
        <p>{{ $t('onboardingFields.global') }} · {{ globalExclusions || '—' }}</p>
        <div v-for="g in groups" :key="g.id">
          <b>{{ g.name }}</b> {{ g.targets }}
          <p>{{ $t('onboardingFields.include') }} · {{ g.title_role_any || '—' }}</p>
          <p>{{ $t('onboardingFields.exclude') }} · {{ g.title_none || '—' }}</p>
        </div>
      </details>
      <OnboardingConsent ref="consent" wizard :disabled="!!busy" />
      <p v-if="failure" class="callout warn" role="alert">{{ failure }}</p>
      <div class="row mt-3">
        <button v-if="!saved" :disabled="!!busy" @click="go(5)">{{ $t('welcome.back') }}</button>
        <button v-else :disabled="!!busy" @click="go(7)">{{ $t('onboarding.skipConsent') }}</button>
        <button class="primary" :disabled="!!busy" @click="finish">{{ $t('onboarding.confirm') }}</button>
      </div>
    </div>
  </div>
  <p v-else-if="failure" class="callout warn">{{ failure }} <button @click="load">{{ $t('welcome.tryAgain') }}</button></p>
</template>

<style scoped>
.wiz { overflow-wrap: anywhere; }
.wiz-card h2[tabindex="-1"]:focus-visible { outline: 2px solid var(--primary); }
.wiz .row, .wiz .wiz-acts { flex-wrap: wrap; }
.wiz .wiz-opts { min-width: 0; }
.wiz .wiz-opts button, .wiz .row > button, .wiz .mt-4 > button { max-width: 100%; }
.wiz :deep(.quota-warn > span), .wiz :deep(.quota-warn > label) { white-space: normal; min-width: 0; }
@media (max-width: 520px) {
  .wiz .wiz-card { padding: var(--s4); }
}
.wiz .wiz-facts { grid-template-columns: repeat(auto-fit, minmax(min(100%, 15rem), 1fr)); }
</style>
