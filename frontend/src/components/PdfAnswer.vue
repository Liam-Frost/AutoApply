<script setup>
import { t as T } from '../i18n/catalog'
defineProps({ answer: { type: Object, required: true }, modelValue: String })
defineEmits(['update:modelValue'])
const labels = {
  'Confirm absent and continue': 'record.pdfConfirmAbsent',
  'Upload redacted copy': 'record.pdfUpload',
  'Skip attachment': 'record.pdfSkip',
  'Choose another document': 'record.pdfOther',
  'Keep region': 'record.pdfKeep',
  'Redact region': 'record.pdfRedact',
}
</script>

<template>
  <img v-if="answer.pdf.preview" :src="'data:image/png;base64,' + answer.pdf.preview" :alt="T('record.pdfPreview')" style="max-width: 100%" />
  <AaSelect :model-value="modelValue" @update:model-value="$emit('update:modelValue', $event)">
    <option disabled value="">{{ T('record.pdfChoose') }}</option>
    <option v-for="o in answer.options" :key="o" :value="o">{{ T(labels[o]) }}</option>
  </AaSelect>
</template>
