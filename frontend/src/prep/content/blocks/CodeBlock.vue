<script setup>
// Code to read: monospace, kept as written (it scrolls sideways rather than wrapping), with a button that copies it.
// It is text and nothing else - never run, never made into markup.
import { t as T } from '../../../i18n/catalog'
import IconButton from '../../../components/IconButton.vue'
import { toast } from '../../../ui'
import RichText from '../RichText.vue'
import { BLOCK_PROPS } from './props'

const props = defineProps(BLOCK_PROPS)
async function copy() {
  try { await navigator.clipboard.writeText(String(props.block.code || '')); toast(T('prep.content.copied')) } catch (e) { toast(T('prep.content.copyFailed'), 'bad') }
}
</script>

<template>
  <figure class="pc-code">
    <div class="pc-code-head">
      <span class="t-meta" data-notr>{{ block.language || $t('prep.content.block.code') }}</span>
      <span class="grow"></span>
      <IconButton icon="copy" size="sm" :label="$t('prep.content.copyCode')" @click="copy" />
    </div>
    <pre class="pc-code-pre" tabindex="0" :aria-label="$t('prep.content.codeName', { lang: block.language || $t('prep.content.block.code') })"><code data-notr>{{ block.code }}</code></pre>
    <figcaption v-if="block.caption" class="pc-caption"><RichText :text="block.caption" :claims="claims" inline /></figcaption>
  </figure>
</template>
