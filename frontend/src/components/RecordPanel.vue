<script setup>
import { versioned } from '../materialForms'
import { t as T } from '../i18n/catalog'
// The record of an application (what was the draft page): every answer the agent gave, where it came from and how sure
// it was; the questions still open; the files that go with it; what the applicant wants changed. It lives on the
// application's page (ApplicationDetail), which has the buttons that decide about it (approve, send back).
import { computed, nextTick, ref } from 'vue'
import { api, ROOT } from '../api'
import { reviewAction, reviewReason, reviewRequest } from '../materialReview'
import CardHead from './CardHead.vue'
import PdfAnswer from './PdfAnswer.vue'
import Icon from './Icon.vue'
import IconButton from './IconButton.vue'
import PdfView from './PdfView.vue'
import SectionHead from './SectionHead.vue'
import Status from './Status.vue'
import Trunc from './Trunc.vue'
import { decisions, toDecide } from '../draftsum'
import { ask, run, toast } from '../ui'

function questionText(a) {
  const pdf = a.pdf
  if (!pdf) return a.label
  const fields = (items) => items.map((key) => T('record.pdfFields.' + key)).join(', ')
  if (pdf.page) return T('record.pdfReviewQuestion', { page: pdf.page, field: fields([pdf.field]) })
  if (a.options.includes('Confirm absent and continue')) {
    return T('record.pdfCheckOriginal', { file: pdf.file, fields: fields(pdf.missing) })
  }
  const parts = [pdf.image_allowed && !pdf.pages.length
    ? T('record.pdfUploadQuestion', { file: pdf.file, fields: fields(pdf.fields) })
    : T('record.pdfUnreviewable', { file: pdf.file })]
  if (!pdf.image_allowed) parts.push(T('record.pdfFormat'))
  if (pdf.pages.length) parts.push(T('record.pdfUnchecked', { pages: pdf.pages.join(', ') }))
  if (pdf.missing.length) parts.push(T('record.pdfMissing', { fields: fields(pdf.missing) }))
  return parts.join(' ')
}
const props = defineProps({ applicationId: Number, supplements: Boolean, d: { type: Object, required: true }, inputId: Number })
const emit = defineEmits(['update', 'reload'])
// the record's file shown in the page, by its version (pressed again, it closes)
const reading = ref(0)
const openFile = (m) => { reading.value = reading.value === m.version_id ? 0 : m.version_id }
const editing = ref(null)
const editingRecord = ref(null)
const editVal = ref('')
const typeOwn = ref(false)      // a choice that is not among the ones the record lists
const saveRule = ref('')
const remember = ref(false)
const comment = ref('')
const commentRecord = ref(null)

const pending = computed(() => props.d.review_status === 'pending')
// Anything in a record can be changed for as long as the application has not gone out - before approving and after.
// The server says when it cannot (an old version, already sent, a run in progress) and why.
const editable = computed(() => !props.d.locked)
const approvedOpen = computed(() => editable.value && props.d.review_status === 'approved')
const isFilled = (a) => a.value !== '' && a.value != null && !(Array.isArray(a.value) && !a.value.length)
const filled = computed(() => props.d.answers.filter(isFilled))
const blank = computed(() => props.d.answers.filter((a) => !isFilled(a) && !isUnresolved(a)))
const shown = computed(() => props.d.answers.filter((x) => isFilled(x) || isUnresolved(x) || x.dropped || editing.value === x.id))
const show = (a) => (a.type === 'file' ? String(a.value).split(/[\\/]/).pop() : Array.isArray(a.value) ? a.value.join(', ') : a.type === 'checkbox' ? (a.value ? T('record.ticked') : T('record.notTicked')) : a.value)
const isUnresolved = (a) => props.d.unresolved.some((u) => u.id === a.id)
const SURE = { high: ['record.sure.high', 'ok'], medium: ['record.sure.medium', 'warn'], low: ['record.sure.low', 'bad'] }

// What needs a decision, before the table of everything (draftsum.js); each line leads to its row.
const onlyPdfReview = computed(() => props.d.unresolved.length > 0 && props.d.unresolved.every((row) => row.pdf))
const toLook = computed(() => pending.value ? decisions({
  ...props.d,
  unresolved: props.d.unresolved.map((row) => row.pdf ? { ...row, label: questionText(row) } : row),
}) : [])
const lit = ref('')
const lineOf = (g) => (g.items.length ? g.items.map((i) => i.label).join('; ') : T('record.seeTheWholeFlow'))
async function goTo(id, where) {
  await nextTick()
  const el = document.getElementById(id ? 'ans-' + id : 'draft-' + where)
  if (!el) return
  el.scrollIntoView({ block: 'center', behavior: 'smooth' })
  el.setAttribute('tabindex', '-1')
  el.focus({ preventScroll: true })
  lit.value = id || where
  setTimeout(() => { if (lit.value === (id || where)) lit.value = '' }, 2200)
}

// The résumé of this application: one rewritten for the posting (when there is one and the applicant has not chosen
// the one they uploaded), or the one they uploaded. The agent's next run on the application uses what is chosen here.
const CHANGE = { reorder_bullets: 'record.change.reorderBullets', reorder_entries: 'record.change.reorderEntries', skills: 'record.change.skills', drop: 'record.change.drop', rewrite: 'record.change.rewrite', rewrite_rejected: 'record.change.rewriteRejected' }
const tailorNote = ref('')
const written = computed(() => (props.d.tailor ? props.d.tailor.written : null))
const usesWritten = computed(() => !!written.value && props.d.tailor.use === 'tailored')
const useResume = (which) => run(() => reviewAction(() => api.post(`/drafts/${props.d.id}/resume`, reviewRequest(props.d, { which }))), which === 'base' ? T('record.usesBase') : T('record.usesTailored'), () => emit('reload'))
async function tailorNow() {
  try {
    await api.post(`/jobs/${props.d.job.id}/tailor`, versioned(props.d.job.material_revision, { instructions: tailorNote.value, input_id: props.inputId }))
    toast(T('record.tailorStarted'))
    tailorNote.value = ''
    const before = written.value ? written.value.name : ''
    let n = 0
    const timer = setInterval(() => { emit('reload'); if (++n > 60 || (written.value && written.value.name !== before)) clearInterval(timer) }, 5000)
  } catch (e) { toast(e.message, 'bad') }
}

async function dropQuestion(a) {
  const record = props.d
  if (!(await ask(T('record.dropAsk', { q: a.label }), { ok: T('record.dropOk'), danger: false }))) return
  const query = new URLSearchParams(reviewRequest(record))
  try { emit('update', await reviewAction(() => api.del(`/drafts/${record.id}/answers/${encodeURIComponent(a.id)}?${query}`))); editing.value = null } catch (e) { toast(e.message, 'bad') }
}
// An answer belongs to this application. "Also from now on" writes it to the profile: offered ticked for a question
// the agent said is about the applicant in general, unticked for one about this job.
// (a question the agent asked with a suggestion of its own opens with that suggestion in the box: taken with one press, or changed)
const takeSuggestion = (a) => { startEdit(a); return commitEdit(a) }
function startEdit(a) {
  typeOwn.value = false
  editing.value = a.id
  editingRecord.value = props.d
  editVal.value = Array.isArray(a.value) ? a.value.join(' || ') : a.value === true ? 'true' : a.value === false ? 'false' : (a.value === '' || a.value == null) && a.suggested ? a.suggested : a.value
  saveRule.value = ''
  remember.value = isUnresolved(a) && a.about === 'applicant'
}
async function commitEdit(a) {
  let v = editVal.value
  if (a.type === 'checkbox') v = String(v).toLowerCase() === 'true'
  if (a.type === 'multiselect') v = String(v).split('||').map((x) => x.trim()).filter(Boolean)
  try {
    const record = editingRecord.value
    emit('update', await reviewAction(() => api.patch(`/drafts/${record.id}/answers/${encodeURIComponent(a.id)}`, reviewRequest(record, { value: v, save_rule: remember.value ? saveRule.value : '', remember: remember.value }))))
    if (remember.value) toast(T('record.savedToProfile'))
    else if (record.review_status === 'approved') toast(T('deliveryReview.savedPending'))
    editing.value = null
  } catch (e) { toast(e.message, 'bad') }
}
async function sendComment() {
  const record = commentRecord.value || props.d
  const fields = { comment: comment.value, input_id: props.inputId }
  if (await run(() => reviewAction(() => api.post(`/drafts/${record.id}/comment`, reviewRequest(record, fields))), T('record.commentSent'), () => emit('reload'), { name: 'comment' })) {
    if (comment.value === fields.comment) comment.value = ''
    commentRecord.value = null
  }
}
const workAgain = () => run(() => reviewAction(() => api.post(`/drafts/${props.d.id}/reanswer`, reviewRequest(props.d, { input_id: props.inputId }))), T('record.workAgainStarted'), () => emit('reload'), { name: 'reanswer' })
</script>

<template>
  <div v-if="supplements" class="callout rec-block">
    <RouterLink class="btn" :to="'/applications/' + applicationId + '#materials'">{{ $t('supplement.title') }}</RouterLink>
    {{ $t('supplement.noSend') }}
  </div>
  <div v-else-if="!d.locked && d.reasons?.length && !d.unresolved.length" class="callout warn rec-block">
    <span>{{ reviewReason(d.reasons[0]) }}</span>
    <button class="sm ghost" @click="$emit('reload')">{{ $t('deliveryReview.reload') }}</button>
  </div>
  <div v-if="d.unresolved.length" class="callout bad rec-block">
    <div class="t-primary">{{ onlyPdfReview ? $t('record.pdfPendingReview') : $t('supplement.counts', { questions: d.unresolved.filter(u => !u.pdf).length, pdf: d.unresolved.filter(u => u.pdf).length }) }}</div>
    <div class="t-secondary">{{ $t(onlyPdfReview ? 'record.pdfReviewHow' : 'record.questionsForYouHow') }}</div>
    <ul><li v-for="u in d.unresolved" :key="u.id">{{ questionText(u) }}
      <RouterLink v-if="applicationId && editable && !u.pdf" class="btn sm ghost"
        :to="{ path: '/applications/' + applicationId, query: { question: u.id }, hash: '#materials' }">{{ $t('supplement.convert') }}</RouterLink>
    </li></ul>
    <div v-if="editable && !supplements" class="rec-line"><button @click="workAgain">{{ $t('record.workAgain') }}</button>
      <span class="t-meta">{{ $t(onlyPdfReview ? 'record.pdfRetryWhen' : 'record.workAgainWhen') }}</span></div>
  </div>

  <div v-if="toLook.length" class="card look" :aria-label="$t('record.lookFirst')">
    <CardHead :title="$t('record.lookFirst')" :note="toDecide(toLook) ? $t('record.toDecide', { n: toDecide(toLook) }, toDecide(toLook)) : $t('record.nothingToDecide')" />
    <div v-for="g in toLook" :key="g.key" class="look-group">
      <span class="tag" :class="g.tone">{{ g.label }}</span>
      <button v-if="g.to" class="look-item" @click="goTo('', g.to)">{{ lineOf(g) }}</button>
      <template v-else>
        <button v-for="i in g.items" :key="i.id" class="look-item" @click="goTo(i.id)">{{ i.label }}<span v-if="i.note" class="muted">{{ $t('record.lookNote', { note: i.note }) }}</span></button>
      </template>
    </div>
  </div>

  <div v-if="d.notes_display.length" class="callout rec-block">
    <div class="t-primary">{{ $t('record.agentSummary') }}</div>
    <ul><li v-for="(n, i) in d.notes_display" :key="i">{{ n }}</li></ul>
  </div>

  <SectionHead :title="$t('record.answers', { n: filled.length }, filled.length)"><span class="meta">{{ $t('record.version', { n: d.version }) }} · {{ d.review_label }}</span></SectionHead>
  <div class="table-wrap rec-table">
    <table>
      <thead><tr><th class="rec-q">{{ $t('record.question') }}</th><th>{{ $t('record.answer') }}</th><th class="rec-basis">{{ $t('record.basis') }}</th><th class="rec-sure">{{ $t('record.sure.title') }}</th><th class="rec-act"></th></tr></thead>
      <tbody>
        <tr v-for="a in shown" :id="'ans-' + a.id" :key="a.id" :class="{ lit: lit === a.id }">
          <td>
            {{ questionText(a) }}<span v-if="a.required" class="rec-req"> *</span>
            <span v-if="isUnresolved(a) && a.about === 'job'" class="meta small"> · {{ $t('record.onlyThisJob') }}</span>
          </td>
          <td>
            <template v-if="editing === a.id">
              <PdfAnswer v-if="a.pdf" v-model="editVal" :answer="a" />
              <template v-else-if="a.options && a.options.length && a.type !== 'multiselect' && !a.searchable && !typeOwn">
                <AaSelect v-model="editVal"><option v-for="o in a.options" :key="o">{{ o }}</option></AaSelect>
                <div><button class="ghost sm" @click="typeOwn = true">{{ $t('record.notInList') }}</button></div>
              </template>
              <template v-else-if="a.options && a.options.length && a.type !== 'multiselect'">
                <input v-model="editVal" :list="'opts-' + a.page + '-' + a.label.length" />
                <datalist :id="'opts-' + a.page + '-' + a.label.length"><option v-for="o in a.options" :key="o" :value="o"></option></datalist>
                <div class="t-meta">{{ $t('record.optionsHint') }}</div>
              </template>
              <AaSelect v-else-if="a.type === 'checkbox'" v-model="editVal"><option value="true">{{ $t('record.tick') }}</option><option value="false">{{ $t('record.dontTick') }}</option></AaSelect>
              <textarea v-else v-model="editVal" rows="3"></textarea>
              <div v-if="a.type === 'multiselect'" class="t-meta">{{ $t('record.multiHint', { options: a.options.join(' / ') }) }}</div>
              <label v-if="!a.pdf || a.pdf.scope" class="rec-remember"><input v-model="remember" type="checkbox" /> {{ a.pdf ? $t('record.pdfRemember') : $t('record.remember') }}</label>
              <input v-if="remember && !a.pdf" v-model="saveRule" :placeholder="$t('record.rulePlaceholder')" />
              <div class="actions rec-line"><button class="primary" @click="commitEdit(a)">{{ $t('record.save') }}</button><button @click="editing = null">{{ $t('record.cancel') }}</button>
                <button v-if="isUnresolved(a) && a.source === 'unresolved'" v-tip="$t('record.notMineHow')" class="ghost" @click="dropQuestion(a)">{{ $t('record.notMine') }}</button></div>
            </template>
            <template v-else>
              <span v-if="isUnresolved(a)" class="tag bad">{{ $t('record.noAnswerYet') }}</span>
              <template v-if="isUnresolved(a) && a.suggested">
                <span class="t-secondary rec-suggest">{{ $t('record.suggested', { v: a.suggested }) }}</span>
                <button v-if="editable" class="sm" @click="takeSuggestion(a)">{{ $t('record.takeSuggestion') }}</button>
              </template>
              <Status v-else-if="a.dropped" :label="$t('record.dropped')" />
              <pre v-else class="rec-answer">{{ show(a) }}</pre>
            </template>
          </td>
          <td class="t-meta rec-basis">{{ a.basis_display }}</td>
          <td><Status v-if="SURE[a.confidence]" :tone="SURE[a.confidence][1]" :label="$t(SURE[a.confidence][0])" /></td>
          <td class="rec-act"><IconButton v-if="editable && a.type !== 'file' && editing !== a.id" icon="edit" :label="$t('record.change.button')" @click="startEdit(a)" /></td>
        </tr>
      </tbody>
    </table>
  </div>
  <details v-if="blank.length" class="rec-blank">
    <summary class="t-secondary">{{ $t('record.blankOptional', { n: blank.length }, blank.length) }}</summary>
    <ul><li v-for="b in blank" :key="b.id">{{ b.label }} <button v-if="editable && b.type !== 'file'" class="sm ghost" @click="startEdit(b)">{{ $t('record.fillIn') }}</button></li></ul>
  </details>

  <div class="cols">
    <div>
      <h3 id="draft-materials" :class="{ lit: lit === 'materials' }">{{ $t('record.files') }}</h3>
      <div class="panel">
        <div v-for="m in d.materials" :key="m.slot" class="file-line rec-file">
          <span class="meta">{{ m.slot_label || m.label || m.slot }}</span>
          <template v-if="m.document_id && m.version_id">
            <button class="sm ghost rec-name" :aria-expanded="reading === m.version_id" @click="openFile(m)"><Trunc data-notr :text="m.name" /></button>
            <a :href="`api/documents/${m.document_id}/versions/${m.version_id}/file`" :download="m.name" class="rec-down" :aria-label="$t('files.page.download')"><Icon name="download" /></a>
          </template>
          <Trunc v-else data-notr :text="m.name" />
          <Status v-if="m.overwritten" tone="warn" :label="$t('record.overwritten')" :tip="$t('record.overwrittenHow')" />
        </div>
        <template v-for="m in d.materials" :key="'view-' + m.slot">
          <PdfView v-if="m.version_id && reading === m.version_id" :key="m.version_id" class="rec-view" :src="`${ROOT}/api/documents/${m.document_id}/bytes?version_id=${m.version_id}`" />
        </template>
        <div v-if="!d.materials.length" class="muted">{{ $t('record.noFiles') }}</div>
        <div v-if="written" class="tailor">
          <div><b>{{ usesWritten ? $t('record.usesWritten') : $t('record.hasWritten') }}</b><span v-if="written.focus">: {{ written.focus }}</span></div>
          <div v-if="written.keywords && written.keywords.length" class="rec-words"><span v-for="k in written.keywords" :key="k" class="tag">{{ k }}</span></div>
          <details v-if="written.changes && written.changes.length" class="tech">
            <summary>{{ $t('record.changesFromBase', { n: written.changes.length }, written.changes.length) }}</summary>
            <div v-for="(c, i) in written.changes" :key="i" class="chg">
              <div><span class="tag" :class="c.type === 'rewrite_rejected' ? 'warn' : c.type === 'rewrite' || c.type === 'drop' ? 'info' : ''">{{ CHANGE[c.type] ? $t(CHANGE[c.type]) : c.type }}</span> <span class="muted small">{{ c.where }}</span></div>
              <ol v-if="Array.isArray(c.after)"><li v-for="x in c.after" :key="x">{{ x }}</li></ol>
              <template v-else>
                <div v-if="c.before" class="small"><span class="muted">{{ $t('record.before') }}</span>{{ c.before }}</div>
                <div v-if="c.after" class="small"><span class="muted">{{ c.type === 'rewrite_rejected' ? $t('record.droppedRewrite') : $t('record.now') }}</span>{{ c.after }}</div>
              </template>
            </div>
          </details>
          <div v-if="editable" class="rec-line">
            <button v-if="usesWritten" class="sm" @click="useResume('base')">{{ $t('record.useBase') }}</button>
            <button v-else class="sm" @click="useResume('tailored')">{{ $t('record.useTailored') }}</button>
          </div>
        </div>
        <div v-if="editable && d.tailor && d.tailor.mode !== 'off'" class="tailor">
          <template v-if="d.tailor.available">
            <div class="t-meta rec-hint">{{ written ? $t('record.tailorAgainHint') : $t('record.tailorHint') }}</div>
            <div class="form-line rec-tailor"><input v-model="tailorNote" class="grow" :aria-label="written ? $t('record.tailorAgainHint') : $t('record.tailorHint')" :placeholder="$t('record.tailorPlaceholder')" /><button @click="tailorNow">{{ written ? $t('record.tailorAgain') : $t('record.tailor') }}</button></div>
          </template>
          <div v-else class="t-meta">{{ $t('record.tailorNeedsWord') }} <router-link to="/files">{{ $t('record.openFiles') }}</router-link></div>
        </div>
      </div>
    </div>
    <div>
      <h3 id="draft-after" :class="{ lit: lit === 'after' }">{{ $t('record.afterApproval') }}</h3>
      <div class="panel">
        <p class="rec-after">{{ d.policy === 'hand_over' ? $t('record.afterHandOver') : $t('record.afterSubmit') }}</p>
        <p class="t-secondary rec-after-link"><router-link to="/settings/automation/submit">{{ $t('record.whoSubmits') }}</router-link></p>
      </div>
    </div>
  </div>

  <div v-if="d.locked && ['pending', 'approved'].includes(d.review_status)" class="callout rec-block"><span class="t-secondary">{{ d.locked }}</span></div>

  <template v-if="pending || approvedOpen">
    <h3>{{ $t('record.wantChanges') }}</h3>
    <div class="panel">
      <textarea v-model="comment" class="note-text" :aria-label="$t('record.wantChanges')" :placeholder="$t('record.wantChangesPlaceholder')" @input="commentRecord = $event.target.value ? commentRecord || d : null"></textarea>
      <div class="rec-line"><button :disabled="!comment.trim()" @click="sendComment">{{ $t('record.changeIt') }}</button></div>
      <div v-for="(c, i) in d.comments || []" :key="i" class="t-meta rec-said">{{ $t('record.youSaid', { text: c.comment }) }}<template v-if="c.result"> → {{ c.result }}</template></div>
    </div>
  </template>
</template>
