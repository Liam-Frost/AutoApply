<script setup>
// The pages the research found, each on its own: its title and address (opened in a new tab - the program never signs
// in anywhere), what kind of source it is, its date when the page gives one, how the program read it, and what it
// read. A page that could not be read is listed all the same, with its link for the applicant to open themselves.
import { nextTick, onMounted } from 'vue'
import Icon from '../../components/Icon.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import Status from '../../components/Status.vue'
import Trunc from '../../components/Trunc.vue'
import { fmtTime } from '../../ui'

const props = defineProps({ sources: { type: Array, required: true }, claims: { type: Array, default: () => [] }, focus: { type: Number, default: null } })
const emit = defineEmits(['close'])
const READ_TONE = { ok: 'ok', search_only: '', blocked: '', error: '' }
const hostOf = (u) => { try { return new URL(u).host } catch { return u } }
const usedBy = (id) => props.claims.filter((c) => c.source_id === id).length
onMounted(async () => {
  if (!props.focus) return
  await nextTick()
  const el = document.getElementById('src-' + props.focus)
  if (el) el.scrollIntoView({ block: 'start' })
})
</script>

<template>
  <SideDrawer :title="$t('prep.src.title')" :sub="$t('prep.src.sub', { n: sources.length }, sources.length)" @close="emit('close')">
    <ol class="prep-sources">
      <li v-for="x in sources" :id="'src-' + x.id" :key="x.id" class="prep-source" :class="{ focus: x.id === focus }">
        <div class="prep-source-head">
          <a v-if="x.url" :href="x.final_url || x.url" target="_blank" rel="noopener noreferrer" class="prep-source-title"><Trunc :text="x.title || hostOf(x.url)" /><Icon name="external" /></a>
          <!-- the invitation: the employer's mail, read by the program - it has no address to open -->
          <span v-else class="prep-source-title"><Trunc :text="x.title || $t('prep.src.invitation')" data-notr /></span>
          <span class="meta small">{{ $t('prep.srcKind.' + x.kind) }}</span>
        </div>
        <Trunc v-if="x.url" as="div" class="t-meta prep-url" :text="x.final_url || x.url" />
        <div v-else class="t-meta prep-url">{{ $t('prep.src.invitation') }}</div>
        <div class="prep-source-facts">
          <Status :tone="READ_TONE[x.read] || ''" :label="$t('prep.read.' + x.read)" :tip="x.read === 'blocked' ? $t('prep.read.blockedTip') : x.read === 'search_only' ? $t('prep.read.searchOnlyTip') : ''" />
          <span v-if="x.published" class="t-meta atomic">{{ $t('prep.src.published', { day: x.published }) }}</span>
          <span v-if="x.fetched_at" class="t-meta atomic">{{ $t('prep.src.fetched', { when: fmtTime(x.fetched_at) }) }}</span>
          <span v-if="usedBy(x.id)" class="t-meta atomic">{{ $t('prep.src.used', { n: usedBy(x.id) }, usedBy(x.id)) }}</span>
        </div>
        <div v-if="x.excerpt" class="prep-excerpt" data-notr tabindex="0" :aria-label="$t('prep.src.excerpt')">{{ x.excerpt }}</div>
        <p v-else class="t-meta">{{ x.read === 'ok' ? $t('prep.src.noText') : $t('prep.src.openYourself') }}</p>
      </li>
    </ol>
  </SideDrawer>
</template>
