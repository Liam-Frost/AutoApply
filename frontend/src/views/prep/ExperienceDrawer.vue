<script setup>
import { t as T } from '../../i18n/catalog'
// One of the applicant's debriefs, whole: the four parts apart - what happened, how it felt, what the employer said,
// advice for next time - and the topics; whether it is given to later rounds ("reuse for later rounds", which takes
// effect at once); editing the parts; deleting it.
import { computed, ref } from 'vue'
import { api } from '../../api'
import FormError from '../../components/FormError.vue'
import Icon from '../../components/Icon.vue'
import Menu from '../../components/Menu.vue'
import SideDrawer from '../../components/SideDrawer.vue'
import ToggleSwitch from '../../components/ToggleSwitch.vue'
import { mayLeave, useUnsaved } from '../../dirty'
import { listed, stampDay } from '../../i18n/format'
import { ask, run } from '../../ui'

const props = defineProps({ exp: { type: Object, required: true }, note: { type: String, default: '' } })
const emit = defineEmits(['close', 'changed', 'deleted'])
const PARTS = ['facts', 'feelings', 'employer_said', 'advice']
const e = computed(() => props.exp)
const editing = ref(null)        // { facts, feelings, employer_said, advice, topics } while editing
const startEdit = () => { editing.value = { ...Object.fromEntries(PARTS.map((k) => [k, e.value[k] || ''])), topics: (e.value.topics || []).join(', ') } }
const topicsOf = (s) => String(s || '').split(/[,，\n]/).map((x) => x.trim()).filter(Boolean)
const dirty = () => !!editing.value && (PARTS.some((k) => (editing.value[k] || '') !== (e.value[k] || '')) || topicsOf(editing.value.topics).join('|') !== (e.value.topics || []).join('|'))
async function save() {
  const body = { ...Object.fromEntries(PARTS.map((k) => [k, editing.value[k]])), topics: topicsOf(editing.value.topics) }
  const r = await run(() => api.patch('/preparation/experiences/' + e.value.id, body), T('prep.exp.saved'), null, { form: 'prep-exp' })
  if (r === false) return false
  editing.value = null
  emit('changed', r)
  return true
}
useUnsaved({ id: 'prep-exp-' + e.value.id, label: T('prep.exp.title'), dirty, save, discard: () => { editing.value = null } })
const close = async () => { if (await mayLeave(['prep-exp-' + e.value.id])) emit('close') }

const setReuse = (on) => run(() => api.patch('/preparation/experiences/' + e.value.id, { reusable: on }), on ? T('prep.exp.reuseOn') : T('prep.exp.reuseOff')).then((r) => { if (r && r !== true) emit('changed', r) })
async function remove() {
  if (!(await ask(T('prep.exp.deleteAsk', { company: e.value.company || '—' }), { danger: true }))) return
  if ((await run(() => api.del('/preparation/experiences/' + e.value.id), T('prep.exp.deleted'))) !== false) emit('deleted', e.value.id)
}
const sub = computed(() => [e.value.company, e.value.stage ? T('prep.stage.' + e.value.stage) : '', e.value.confirmed_at ? T('prep.exp.confirmedOn', { day: stampDay(e.value.confirmed_at) }) : ''].filter(Boolean).join(' · '))
</script>

<template>
  <SideDrawer :title="$t('prep.exp.title')" :sub="sub" @close="close">
    <p v-if="note" class="hint">{{ note }}</p>
    <div class="prep-exp-reuse">
      <ToggleSwitch :model-value="!!e.reusable" :label="$t('prep.exp.reuse')" :disabled="!e.confirmed" @update:model-value="setReuse" />
      <span class="hint">{{ e.confirmed ? $t('prep.exp.reuseHint') : $t('prep.exp.notConfirmed') }}</span>
    </div>
    <template v-if="!editing">
      <section v-for="k in PARTS" :key="k" class="prep-part">
        <h4>{{ $t('prep.part.' + k) }}</h4>
        <p v-if="e[k]" class="prep-prose" data-notr>{{ e[k] }}</p>
        <p v-else class="none">—</p>
      </section>
      <section class="prep-part">
        <h4>{{ $t('prep.exp.topics') }}</h4>
        <p v-if="(e.topics || []).length" data-notr>{{ listed(e.topics) }}</p>
        <p v-else class="none">—</p>
      </section>
      <p v-if="e.session_id" class="prep-part"><router-link :to="'/preparation/sessions/' + e.session_id + '/review'" @click="close">{{ $t('prep.exp.openSession') }}</router-link></p>
    </template>
    <form v-else class="fields" @submit.prevent="save">
      <label v-for="k in PARTS" :key="k" class="f all">{{ $t('prep.part.' + k) }}<textarea v-model="editing[k]" class="prose" rows="4" maxlength="8000"></textarea></label>
      <label class="f all">{{ $t('prep.exp.topics') }}<input v-model="editing.topics" :placeholder="$t('prep.exp.topicsHint')" /></label>
      <FormError name="prep-exp" class="f all" />
    </form>
    <template #footer>
      <template v-if="editing">
        <button type="button" class="ghost" @click="editing = null">{{ $t('common.cancel') }}</button>
        <span class="grow"></span>
        <button type="button" class="primary" @click="save">{{ $t('common.save') }}</button>
      </template>
      <template v-else>
        <Menu :label="$t('prep.exp.menu')" :items="[{ id: 'delete', label: $t('prep.exp.delete'), icon: 'trash', danger: true }]" placement="top" align="start" @pick="remove" />
        <span class="grow"></span>
        <button type="button" @click="startEdit"><Icon name="edit" />{{ $t('prep.exp.edit') }}</button>
      </template>
    </template>
  </SideDrawer>
</template>
