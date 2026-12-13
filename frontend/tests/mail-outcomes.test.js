import { expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import * as recruitment from '../src/recruitment'
import * as format from '../src/i18n/format'
import { reviewReason } from '../src/recruitment'
import { t } from '../src/i18n/catalog'

it('waits for confirmation and submits the displayed review revision without a round', async () => {
  const api = { get: vi.fn(), post: vi.fn() }
  const ask = vi.fn()
  const signal = { kind: 'outcome', scope: 'application', revision: 'current', can_reject: true, reason: 'ambiguous_application' }
  api.get.mockResolvedValueOnce([{ id: 12, subject: 'Outcome', signal }]).mockResolvedValue([])
  ask.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  api.post.mockResolvedValue({ signal: { disposition: 'applied' } })
  const changed = vi.fn()
  // Exercise the actual template and event bindings without depending on a browser DOM.
  const buttons = []
  const renderer = Vue.createRenderer({
    createElement: tag => ({ tag }), createText: () => ({}), createComment: () => ({}),
    insert: (el, parent) => { el.parent = parent }, remove: () => {},
    parentNode: el => el.parent, nextSibling: () => null,
    setElementText(el, text) { if (el.tag === 'button') buttons.push(Object.assign(el, { text })) },
    patchProp(el, key, old, value) { el[key] = value },
  })
  // Node tests have no Vue loader. Compile the real setup and template with local service doubles.
  const filename = 'RecruitmentPipeline.vue'
  const source = readFileSync(new URL('../src/views/' + filename, import.meta.url), 'utf8')
  const { descriptor } = parse(source)
  const { bindings, content, imports } = compileScript(descriptor, { id: 'pipeline', genDefaultAs: 'Pipeline' })
  const services = {
    vue: Vue, 'vue-router': { useRouter: () => ({}), useRoute: () => ({ query: {} }) },
    '../api': { api }, '../ui': { ask, run: action => action(), formErrors: {} },
    '../i18n/catalog': { t }, '../i18n/format': format, '../recruitment': recruitment,
  }
  const dependencies = Object.values(imports).map(item => item.source.endsWith('.vue')
    ? () => null : services[item.source][item.imported])
  const setup = content.slice(content.indexOf('const Pipeline ='))
  const RecruitmentPipeline = new Function(...Object.keys(imports), setup + '\nreturn Pipeline')(...dependencies)
  const { code } = compileTemplate({ source: descriptor.template.content, filename, id: 'pipeline',
    compilerOptions: { mode: 'function', bindingMetadata: bindings } })
  const render = new Function('Vue', code)(Vue)
  const app = renderer.createApp({ ...RecruitmentPipeline, render }, { application: { id: 5 }, onChanged: changed })
  app.config.globalProperties.$t = t
  for (const name of ['AaSelect', 'RouterLink']) app.component(name, () => null)
  app.mount({})
  try {
    await vi.waitFor(() => expect(buttons.some(b => b.text === t('recruitment.review.reject'))).toBe(true))
    const reject = buttons.find(b => b.text === t('recruitment.review.reject'))
    await reject.onClick()
    expect(ask).toHaveBeenCalledWith(t('recruitment.review.rejectAsk'), expect.objectContaining({ danger: true }))
    expect(api.post).not.toHaveBeenCalled()
    await reject.onClick()
    await Vue.nextTick()
    expect(api.post.mock.calls).toEqual([['/applications/5/recruitment-signals/12/resolve', { decision: 'reject', revision: 'current' }]])
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(changed).toHaveBeenCalledOnce()
  } finally {
    app.unmount()
  }
})

it.each([
  ['confirm_rejection', 'confirm'], ['unverified_quote', 'quote'], ['incomplete_quote', 'quote'],
  ['unclear_scope', 'scope'], ['other_decision', 'other'], ['decision_conflict', 'mixed'],
  ['ambiguous_application', 'application'], ['application_conflict', 'status'],
  ['newer_fact', 'newer'], ['before_submission', 'status'], ['already_rejected', 'status'],
])('explains %s without asking for a new round', (reason, key) => {
  const message = 'recruitment.review.' + key
  expect(reviewReason(reason)).toBe(t(message))
  expect(reviewReason(reason)).not.toBe(message)
  expect(reviewReason(reason)).not.toBe(reviewReason('unidentified_round'))
})
