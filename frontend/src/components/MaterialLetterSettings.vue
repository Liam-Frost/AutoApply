<script setup>
import { computed } from 'vue'
import { invalidPair, letterMatches } from '../materialForms'

const props = defineProps({ form: { type: Object, required: true }, preview: Object, saved: Object })
const kinds = ['bold_terms', 'links', 'replace']
const fields = ['name', 'contact', 'major', 'portfolio', 'direction', 'regions', 'language', 'pages', 'writing']
const key = kind => 'cover_letter.' + kind
const prefs = key('preferences')
const copy = value => JSON.parse(JSON.stringify(value))
const rows = kind => Array.isArray(props.form[key(kind)]) ? props.form[key(kind)] : []
const stale = computed(() => rows('replace').some(p => p?.template && p.template !== props.preview?.template))
const matches = (kind, item) => letterMatches(props.preview?.fields, kind, item)
const savedChoice = field => props.preview?.saved?.[field] || { state: 'unset' }
const choice = field => props.form[prefs]?.[field] || savedChoice(field)
const suggestions = field => (props.preview?.suggestions?.[field] || []).filter(row =>
  !savedChoice(field).dismissed?.includes(row.proof) && row.proof !== choice(field).proof)
function change(field, row) {
  props.form[prefs] = { ...props.form[prefs], [field]: copy(row) }
  if (kinds.includes(field)) props.form[key(field)] = copy(row.value || [])
  if (field === 'pages') props.form['tailor.target_pages'] = Number(row.value || 0)
}
function edit(field, value) {
  change(field, { state: value.trim() ? 'manual' : 'empty', value })
}
function adopt(field, proposal) {
  const list = kinds.includes(field)
  if (list && rows(field).length) { set(field, [...rows(field), copy(proposal.value)]); return }
  change(field, { ...proposal, state: 'accepted', value: list ? [proposal.value] : proposal.value })
}
function decline(field, proposal) {
  change(field, { state: 'decline', proof: proposal.proof, value: savedChoice(field).value || '' })
}
function previous(field) { change(field, { ...props.preview.previous[field], restore: true }) }
function set(kind, list) { change(kind, { state: list.length ? 'manual' : 'empty', value: list }) }
function add(kind, pair) {
  const empty = kind === 'bold_terms' ? '' : kind === 'links' ? { text: '', url: '' } : { find: '', with: '' }
  set(kind, [...rows(kind), pair ? { ...pair } : empty])
}
function restore(field) {
  const form = { ...props.form[prefs] }
  const original = props.saved?.[prefs]?.[field]
  if (original) form[field] = copy(original)
  else delete form[field]
  props.form[prefs] = form
  if (kinds.includes(field)) props.form[key(field)] = copy(props.saved?.[key(field)] || [])
  if (field === 'pages') props.form['tailor.target_pages'] = props.saved?.['tailor.target_pages'] || 0
}
</script>

<template>
  <section v-if="preview" class="letter-options">
    <p class="t-primary">{{ $t('materialPlan.layout.' + preview.layout) }}</p>
    <p v-if="preview.review || stale" class="callout warn">{{ $t('materialPlan.templateChanged') }}</p>
    <p v-if="fields.some(field => suggestions(field).length)" class="hint">{{ $t('discovery.prefill') }}</p>
    <details class="letter-prefs">
      <summary class="t-primary">{{ $t('letterPrefill.title') }}</summary>
      <p class="hint">{{ $t('letterPrefill.help') }}</p>
      <div v-for="field in fields" :key="field" :data-pref="field" class="pref">
        <label class="f">{{ $t('letterPrefill.field.' + field) }}
          <input :value="choice(field).value || ''" :type="field === 'pages' ? 'number' : field === 'portfolio' ? 'url' : 'text'"
                 min="0" max="5" maxlength="500" @input="edit(field, $event.target.value)" />
        </label>
        <p class="hint">{{ $t('letterPrefill.scope.' + (field === 'pages' ? 'resume' : ['name', 'contact', 'portfolio'].includes(field) ? 'sender' : 'writing')) }}</p>
        <p class="t-secondary">{{ $t('letterPrefill.saved') }} · {{ $t('letterPrefill.state.' + savedChoice(field).state) }}
          <span v-if="savedChoice(field).source"> · {{ $t('letterPrefill.source.' + savedChoice(field).source) }}</span>
          <span v-if="savedChoice(field).value"> · {{ savedChoice(field).value }}</span>
        </p>
        <div v-for="proposal in suggestions(field)" :key="proposal.proof" class="proposal">
          <span>{{ $t('letterPrefill.source.' + proposal.source) }} · {{ proposal.excerpt }}</span>
          <p v-if="proposal.value !== proposal.excerpt" class="t-secondary">{{ proposal.value }}</p>
          <div class="actions">
            <button type="button" class="sm adopt" @click="adopt(field, proposal)">{{ $t('letterPrefill.use') }}</button>
            <button type="button" class="sm ghost decline" :disabled="JSON.stringify(choice(field)) !== JSON.stringify(savedChoice(field))"
                    @click="decline(field, proposal)">{{ $t('letterPrefill.decline') }}</button>
          </div>
        </div>
        <div class="actions form-acts">
          <button type="button" class="sm ghost empty" @click="edit(field, '')">{{ $t('letterPrefill.blank') }}</button>
          <button type="button" class="sm ghost" @click="restore(field)">{{ $t('materialPlan.restore') }}</button>
          <button v-if="preview.previous?.[field]" type="button" class="sm ghost previous" @click="previous(field)">
            {{ $t('letterPrefill.previous') }} · {{ preview.previous[field].value || $t('letterPrefill.state.' + preview.previous[field].state) }}
          </button>
        </div>
      </div>
    </details>
    <template v-if="preview.layout === 'word'">
      <p class="hint">{{ $t('materialPlan.optional') }}</p>
      <details v-for="kind in kinds" :key="kind">
        <summary class="t-primary">{{ $t('materialPlan.option.' + kind) }}</summary>
        <p v-if="suggestions(kind).length" class="hint">{{ $t('discovery.prefill') }}</p>
        <p class="hint">{{ $t('materialPlan.optionHelp.' + kind) }}</p>
        <p v-if="!Array.isArray(form[key(kind)])" class="callout warn">{{ $t('materialPlan.invalid') }}</p>
        <div v-for="(item, i) in rows(kind)" :key="i" class="option">
          <div class="fields" @input="set(kind, rows(kind))">
            <label v-if="kind === 'bold_terms'" class="f">{{ $t('materialPlan.text') }}<input v-model="form[key(kind)][i]" /></label>
            <template v-else-if="item && typeof item === 'object'">
              <label class="f">{{ $t('materialPlan.text') }}<input v-model="item[kind === 'links' ? 'text' : 'find']" /></label>
              <label class="f">{{ kind === 'links' ? $t('materialPlan.url') : $t('materialPlan.newText') }}<input v-model="item[kind === 'links' ? 'url' : 'with']" /></label>
            </template>
          </div>
          <p v-if="invalidPair(kind, item)" class="callout warn">{{ $t('materialPlan.invalid') }}</p>
          <template v-else-if="kind !== 'replace' || !stale">
            <p class="hint">{{ $t('materialPlan.hits', { n: matches(kind, item).length }) }}</p>
            <div v-for="m in matches(kind, item)" :key="m.line + '/' + m.at" class="t-secondary">
              {{ $t('materialPlan.position', { line: m.line, at: m.at + 1 }) }} · {{ m.before }}
              <div v-if="kind === 'replace'">{{ m.after }}</div>
            </div>
          </template>
          <button type="button" class="ghost sm" @click="set(kind, rows(kind).filter((_, n) => n !== i))">{{ $t('materialPlan.remove') }}</button>
        </div>
        <p class="t-secondary">{{ $t('letterPrefill.saved') }} · {{ $t('letterPrefill.state.' + savedChoice(kind).state) }}</p>
        <div v-for="proposal in suggestions(kind)" :key="proposal.proof" class="proposal">
          <p>{{ $t('letterPrefill.source.' + proposal.source) }} · {{ proposal.excerpt }}</p>
          <p v-if="kind === 'links'">{{ proposal.value.text }} → {{ proposal.value.url }}</p>
          <p v-if="kind === 'replace'">{{ proposal.value.find }} → {{ proposal.value.with }}</p>
          <p class="hint">{{ $t('materialPlan.hits', { n: matches(kind, proposal.value).length }) }}
            <span v-if="!matches(kind, proposal.value).length"> · {{ $t('letterPrefill.noMatch') }}</span>
          </p>
          <button type="button" class="sm" @click="adopt(kind, proposal)">{{ $t('letterPrefill.use') }}</button>
        </div>
        <div class="actions form-acts">
          <button type="button" class="sm" @click="add(kind)">{{ $t('materialPlan.add') }}</button>
          <button type="button" class="ghost sm" @click="set(kind, [])">{{ $t('materialPlan.clear') }}</button>
          <button type="button" class="ghost sm" @click="restore(kind)">{{ $t('materialPlan.restore') }}</button>
          <button v-if="preview.previous?.[kind]" type="button" class="ghost sm" @click="previous(kind)">{{ $t('letterPrefill.previous') }}</button>
        </div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.letter-options { min-width: 0; overflow-wrap: anywhere; }
.letter-options details, .option { margin-block: var(--s3); }
.letter-options .actions { flex-wrap: wrap; }
.letter-options .fields { grid-template-columns: repeat(auto-fit, minmax(min(12rem, 100%), 1fr)); }
.letter-options .pref { margin-block: var(--s4); padding-block-end: var(--s3); border-bottom: 1px solid var(--line); }
.letter-options .proposal { padding-inline-start: var(--s3); margin-block: var(--s2); border-inline-start: 2px solid var(--accent); }
.letter-options .pref input { max-width: 100%; }
</style>
