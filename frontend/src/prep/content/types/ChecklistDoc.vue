<script setup>
// A checklist to work through before the round: tick what is ready (saved at once), add an item of one's own and take
// it away again; required items say so only where some are optional; an item that rests on what the research found
// shows its marks. Done when every required item is ticked (every item, when none is required) - the server decides
// and keeps when it was done and undone. Native checkboxes and buttons: the keyboard works as everywhere.
//
// Emits `progress` with the server's answer (the piece's progress), or `reload` when the answer does not carry it.
import { computed, nextTick, ref, watch } from 'vue'
import { t as T } from '../../../i18n/catalog'
import { api } from '../../../api'
import FormError from '../../../components/FormError.vue'
import IconButton from '../../../components/IconButton.vue'
import Popover from '../../../components/Popover.vue'
import Status from '../../../components/Status.vue'
import { fmtTime, run } from '../../../ui'
import Cite from '../Cite.vue'
import RichText from '../RichText.vue'
import { citesOf, claimIndex, plainText } from '../cite'
import { checklistCounts, checklistItems, checklistState, groupsOf, withTick } from '../progress'

// (a page hands every renderer the same props - a section, questions, progress: what one does not take is not put on its element)
defineOptions({ inheritAttrs: false })
const props = defineProps({
  artifact: { type: Object, required: true },
  content: { type: Object, required: true },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
  progress: { type: Object, default: null },
  readonly: Boolean,          // an earlier version: shown as it stands, not ticked
})
const emit = defineEmits(['progress', 'reload'])
const root = computed(() => props.artifact.root ?? props.artifact.id)
// (the session the work is recorded for: a shared piece linked by another session's plan counts there)
const sid = () => (props.session && props.session.id ? { session_id: Number(props.session.id) } : {})
const state = ref(checklistState(props.progress, root.value))
watch(() => props.progress, (p) => { state.value = checklistState(p, root.value) }, { deep: true })
const items = computed(() => checklistItems(props.content, state.value))
const groups = computed(() => groupsOf(items.value))
const counts = computed(() => checklistCounts(items.value))
const someOptional = computed(() => items.value.some((i) => i.required) && items.value.some((i) => !i.required && !i.own))
const index = computed(() => claimIndex(props.claims))
const done = computed(() => state.value.done || counts.value.complete)
const history = computed(() => [...state.value.history].reverse())

// (the server's answer is the piece's progress - or the session's, or the artifact page: whichever it is, it is handed
// up; without one the page reads the piece again)
function settle(r) {
  if (r && typeof r === 'object' && (r.progress || 'checked' in r || 'checklists' in r || 'checklist' in r)) emit('progress', r.progress || r)
  else emit('reload')
}
async function tick(it, on) {
  const before = state.value
  state.value = withTick(before, it.id, on)
  const r = await run(() => api.post(`/preparation/artifacts/${props.artifact.id}/checklist`, { item_id: it.id, checked: on, ...sid() }), '', null, { el: null })
  if (r === false) { state.value = before; return }
  settle(r)
}
const text = ref('')
const field = ref(null)
async function add() {
  const v = text.value.trim()
  if (!v) return
  const r = await run(() => api.post(`/preparation/artifacts/${props.artifact.id}/checklist`, { add: v, ...sid() }), '', null, { form: 'pc-cl-add' })
  if (r === false) return
  text.value = ''
  settle(r)
}
async function remove(it) {
  const r = await run(() => api.post(`/preparation/artifacts/${props.artifact.id}/checklist`, { remove: it.id, ...sid() }), T('prep.content.cl.removed'), null)
  if (r === false) return
  settle(r)
  // (the focus does not fall to the page's start: it goes to the field for a new item)
  await nextTick()
  if (field.value) field.value.focus()
}
</script>

<template>
  <div class="pc-checklist">
    <div class="pc-cl-state">
      <Status :tone="done ? 'ok' : ''" :label="done ? $t('prep.content.cl.done') : counts.required ? $t('prep.content.cl.requiredLeft', { n: counts.required - counts.requiredDone }, counts.required - counts.requiredDone) : $t('prep.content.cl.left', { n: counts.total - counts.done }, counts.total - counts.done)" />
      <span class="t-meta num">{{ $t('prep.content.cl.count', { done: counts.done, total: counts.total }) }}</span>
      <Popover v-if="history.length" :label="$t('prep.content.cl.history')" :width="280">
        <template #trigger="{ toggle, attrs }"><button type="button" class="ghost sm" v-bind="attrs" @click="toggle">{{ $t('prep.content.cl.history') }}</button></template>
        <ul class="pc-cl-history">
          <li v-for="(h, i) in history" :key="i"><span>{{ h.done ? $t('prep.content.cl.wasDone') : $t('prep.content.cl.wasOpened') }}</span><span class="t-meta">{{ fmtTime(h.at) }}</span></li>
        </ul>
      </Popover>
    </div>
    <section v-for="(g, gi) in groups" :key="gi" class="pc-cl-group">
      <h4 v-if="g.own || g.group" class="pc-cl-group-name" data-notr>{{ g.own ? $t('prep.content.cl.yours') : plainText(g.group) }}</h4>
      <ul class="pc-cl-items">
        <li v-for="it in g.items" :key="it.id" class="pc-cl-item" :class="{ on: it.checked }">
          <label class="pc-cl-label">
            <input type="checkbox" :checked="it.checked" :disabled="readonly" @change="tick(it, $event.target.checked)" />
            <span class="pc-cl-text"><RichText :text="it.text" :claims="claims" inline /><Cite v-for="m in citesOf(it.claim_ids, index)" :key="m.id" :n="m.n" :claim="m" /><span v-if="someOptional && !it.required && !it.own" class="t-meta pc-cl-opt">{{ $t('prep.content.cl.optional') }}</span></span>
          </label>
          <IconButton v-if="it.own && !readonly" icon="trash" size="sm" :label="$t('prep.content.cl.remove', { text: plainText(it.text) })" @click="remove(it)" />
        </li>
      </ul>
    </section>
    <p v-if="!items.length" class="t-secondary">{{ $t('prep.content.cl.none') }}</p>
    <form v-if="!readonly" class="pc-cl-add" @submit.prevent="add">
      <input ref="field" v-model="text" maxlength="300" :aria-label="$t('prep.content.cl.addLabel')" :placeholder="$t('prep.content.cl.addHint')" />
      <button type="submit" :disabled="!text.trim()">{{ $t('prep.content.cl.add') }}</button>
      <FormError name="pc-cl-add" class="pc-cl-err" />
    </form>
  </div>
</template>
