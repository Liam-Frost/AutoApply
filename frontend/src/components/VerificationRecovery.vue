<script setup>
defineProps({ state: { type: Object, required: true }, posting: String })
defineEmits(['command'])
</script>

<template>
  <section class="card" role="status">
    <strong>{{ state.message }}</strong>
    <p class="meta">
      {{ state.approved ? $t('recovery.approved') : $t('recovery.unapproved') }}
      <span v-if="state.backend"> · {{ $t('recovery.backend', { name: state.backend }) }}</span>
      <span v-if="state.next_backend"> · {{ $t('recovery.later', { name: state.next_backend }) }}</span>
      <span v-if="!state.deadline_known"> · {{ $t('recovery.unknown') }}</span>
    </p>
    <p v-if="state.due">{{ $t('recovery.next', { time: new Date(state.due).toLocaleString() }) }}</p>
    <div class="actions">
      <button v-if="state.can_continue" class="primary" @click="$emit('command', 'continue')">{{ $t('recovery.continue') }}</button>
      <button v-if="['network','cooldown','reminder','resume'].includes(state.phase)" @click="$emit('command', 'pause')">{{ $t('recovery.pause') }}</button>
      <button v-if="['paused','blocked','unavailable','ready'].includes(state.phase)" @click="$emit('command', 'remind')">{{ $t('recovery.remind') }}</button>
      <a v-if="posting && state.phase === 'blocked'" class="btn ghost" :href="posting" target="_blank" rel="noopener">{{ $t('recovery.help') }}</a>
    </div>
  </section>
</template>
