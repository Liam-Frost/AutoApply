<script setup>
// Beside a piece in the study view: its versions (each openable; an earlier one opens read-only) or its details - who
// made it, which version, when, in which language, what it rests on. This is where the technical facts of a piece go,
// not into its text.
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { lang, t as T } from '../../i18n/catalog'
import { api } from '../../api'
import { listed } from '../../i18n/format'
import SideDrawer from '../../components/SideDrawer.vue'
import { fmtTime } from '../../ui'
import { artifactUrl, versionChain, versionPath } from './edit'
import { ctypeOf } from './kinds'

const props = defineProps({
  artifact: { type: Object, required: true },       // the piece shown
  latest: { type: Object, default: null },          // the current version of its family (from the session's list)
  session: { type: Object, default: null },
  what: { type: String, default: 'details' },       // details | versions
  learnPath: { type: Function, required: true },
})
const emit = defineEmits(['close'])
const a = computed(() => props.artifact)
const by = (x) => (x.by === 'user' ? T('prep.mat.byYou') : T('prep.mat.byModel'))
// (a language by its name in the interface's language)
const langName = (code) => { try { return new Intl.DisplayNames([lang.value], { type: 'language' }).of(code) || code } catch (e) { return code } }
const component = computed(() => {
  const comps = (props.session && props.session.assessment && props.session.assessment.components) || []
  const c = comps.find((x) => x && x.key === a.value.component)
  return c ? c.name : a.value.component || ''
})
const basis = computed(() => a.value.basis || {})
const basisClaims = computed(() => (Array.isArray(basis.value.claims) ? basis.value.claims.length : 0))
const basisMaterials = computed(() => (Array.isArray(basis.value.materials) ? basis.value.materials.filter((x) => typeof x === 'string') : []))

// the versions: walked back from the current one (each read as that very version: GET /artifacts/{id}?exact=1 - without
// it any id of the family gives the current one)
const versions = ref(null)
const failed = ref('')
const exactly = async (id) => (await api.get(artifactUrl(id, { exact: true }))).artifact
onMounted(async () => {
  if (props.what !== 'versions') return
  try {
    const start = props.latest && props.latest.id !== a.value.id ? await exactly(props.latest.id) : a.value
    versions.value = await versionChain(start, exactly)
  } catch (e) { failed.value = e.message || T('common.failed') }
})
</script>

<template>
  <SideDrawer :wide="false" :title="what === 'versions' ? $t('prep.study.versions') : $t('prep.study.details')" :sub="a.title" @close="emit('close')">
    <template v-if="what === 'versions'">
      <p v-if="failed" class="callout bad" role="alert">{{ failed }}</p>
      <p v-else-if="!versions" class="t-secondary" role="status">{{ $t('common.loading') }}</p>
      <ol v-else class="pc-versions">
        <li v-for="v in versions" :key="v.id" :class="{ on: v.id === a.id }">
          <RouterLink :to="versionPath(learnPath, v)" :aria-current="v.id === a.id ? 'page' : undefined" @click="emit('close')">{{ $t('prep.study.versionN', { v: v.version }) }}</RouterLink>
          <span class="t-meta">{{ by(v) }} · {{ fmtTime(v.created_at) }}</span>
          <span v-if="v.current" class="tag info">{{ $t('prep.study.currentTag') }}</span>
          <span v-else-if="v.id === a.id" class="tag">{{ $t('prep.study.shownTag') }}</span>
        </li>
      </ol>
      <p class="t-meta">{{ $t('prep.study.versionsHint') }}</p>
    </template>
    <dl v-else class="pc-details">
      <div><dt>{{ $t('prep.study.d.type') }}</dt><dd>{{ $t('prep.content.ctype.' + ctypeOf(a)) }}</dd></div>
      <div><dt>{{ $t('prep.study.d.by') }}</dt><dd>{{ by(a) }}</dd></div>
      <div><dt>{{ $t('prep.study.d.version') }}</dt><dd class="num">{{ a.version }}<span v-if="!a.current" class="t-meta"> · {{ $t('prep.study.earlier') }}</span></dd></div>
      <div><dt>{{ $t('prep.study.d.created') }}</dt><dd>{{ fmtTime(a.created_at) }}</dd></div>
      <div v-if="a.language"><dt>{{ $t('prep.study.d.language') }}</dt><dd>{{ langName(a.language) }}</dd></div>
      <div v-if="component"><dt>{{ $t('prep.study.d.component') }}</dt><dd data-notr>{{ component }}</dd></div>
      <div v-if="a.minutes"><dt>{{ $t('prep.study.d.minutes') }}</dt><dd>{{ $t('prep.content.minutes', { n: a.minutes }, a.minutes) }}</dd></div>
      <div><dt>{{ $t('prep.study.d.shared') }}</dt><dd>{{ a.shared ? $t('prep.study.d.sharedYes') : $t('prep.study.d.sharedNo') }}</dd></div>
      <div v-if="basisClaims || basisMaterials.length"><dt>{{ $t('prep.study.d.basis') }}</dt>
        <dd>
          <span v-if="basisClaims">{{ $t('prep.study.d.basisClaims', { n: basisClaims }, basisClaims) }}</span>
          <span v-if="basisMaterials.length" class="t-meta" data-notr> · {{ listed(basisMaterials) }}</span>
        </dd>
      </div>
      <div v-if="a.schema_version"><dt>{{ $t('prep.study.d.schema') }}</dt><dd class="num">{{ a.schema_version }}</dd></div>
    </dl>
  </SideDrawer>
</template>
