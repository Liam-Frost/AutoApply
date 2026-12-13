<script setup>
import { ref } from 'vue'
import { editableGroup, editGroup } from '../onboarding'
import { listed } from '../i18n/format'

const props = defineProps({ fields: Array, groups: Array, select: Boolean, rules: Boolean, proposal: Object })
const emit = defineEmits(['update:groups'])
const old = ref({})
const selected = key => props.groups.find(g => g.field === key)
function toggle(field) {
  if (selected(field.key)) {
    old.value[field.key] = selected(field.key)
    emit('update:groups', props.groups.filter(g => g.field !== field.key))
  } else {
    emit('update:groups', [...props.groups, old.value[field.key] || editableGroup(field)])
  }
}
const edit = (g, key, text, origin) => editGroup(g, key, text, props.fields.find(f => f.key === g.field), origin)
const alternative = (g, key) => props.proposal?.groups.find(row => row.id === g.id)?.[key]
</script>

<template>
  <div v-if="select" class="field">
    <b>{{ $t('onboardingFields.choose') }}</b>
    <p class="hint">{{ $t('discovery.fields') }}</p>
    <div class="row">
      <label v-for="f in fields" :key="f.key" class="set-check">
        <input type="checkbox" :value="f.key" :checked="!!selected(f.key)" @change="toggle(f)" /> {{ f.name }}
      </label>
    </div>
  </div>
  <div v-for="g in groups" :key="g.id" class="field" :data-field="g.field">
    <b>{{ g.name }}</b>
    <label v-if="select" class="f">
      <span>{{ $t('welcome.jobsYouWant', { p0: g.field === 'other' ? $t('welcome.required') : $t('welcome.optionalMoreAccurateIf') }) }}</span>
      <input :value="g.targets" :placeholder="$t('welcome.separateWithCommasE')" @input="edit(g, 'targets', $event.target.value)" />
    </label>
    <details v-if="rules" open class="tech">
      <summary>{{ $t('onboardingFields.rules') }}</summary>
      <div v-for="key in ['title_role_any', 'title_none']" :key="key" class="field">
        <label class="f">
          <span>{{ key === 'title_role_any' ? $t('onboardingFields.include') : $t('onboardingFields.exclude') }}</span>
          <textarea class="plain" :data-rule="key" rows="2" :value="g[key]" @input="edit(g, key, $event.target.value)"></textarea>
        </label>
        <p v-if="alternative(g, key)" class="callout">
          {{ listed(alternative(g, key)) }}
          <button class="ghost sm" @click="edit(g, key, alternative(g, key).join(', '), 'ai')">{{ $t('onboardingFields.use') }}</button>
        </p>
      </div>
    </details>
  </div>
</template>
