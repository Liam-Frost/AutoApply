<script setup>
// A stored secret (a token, a key, a password) is never shown, and a field left blank means "keep what is stored": so
// this button is the way to remove one. It removes at once (it is not part of the page's own "Save").
import { api } from '../api'
import { t as T } from '../i18n/catalog'
import { ask, toast } from '../ui'

const props = defineProps({ name: { type: String, required: true }, saved: Boolean })
const emit = defineEmits(['cleared'])
async function clear() {
  if (!(await ask(T('settings.secret.clearAsk'), { ok: T('settings.secret.clear'), danger: true }))) return
  try {
    await api.put('/settings', { settings: {}, secrets: { [props.name]: '' } })
    toast(T('settings.secret.cleared'))
    emit('cleared')
  } catch (e) { toast(e.message, 'bad') }
}
</script>

<template>
  <button v-if="saved" type="button" class="sm ghost" :data-clear="name" @click="clear">{{ $t('settings.secret.clear') }}</button>
</template>
