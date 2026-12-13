import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

let server, PdfAnswer, RecordPanel, i18n
beforeAll(async () => {
  vi.stubGlobal('document', { baseURI: 'http://localhost/' })
  server = await createServer({ configFile: false, plugins: [vue()], server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  PdfAnswer = (await server.ssrLoadModule('/src/components/PdfAnswer.vue')).default
  RecordPanel = (await server.ssrLoadModule('/src/components/RecordPanel.vue')).default
  const catalog = await server.ssrLoadModule('/src/i18n/catalog.js')
  i18n = catalog.i18n
})
afterAll(async () => {
  await server?.close()
  vi.unstubAllGlobals()
})

async function render(preview, options) {
  const app = createSSRApp(PdfAnswer, { answer: { pdf: { preview }, options }, modelValue: '' })
  app.component('AaSelect', { setup(_, { slots }) { return () => h('select', {}, slots.default()) } })
  return renderToString(app)
}

describe('PDF attachment choices', () => {
  it('offers the scoped upload and skip values', async () => {
    const html = await render('', ['Upload redacted copy', 'Skip attachment'])
    expect(html).toContain('value="Upload redacted copy"')
    expect(html).toContain('value="Skip attachment"')
    expect(html).not.toContain('<img')
  })
  it('shows the local crop alongside region review choices', async () => {
    const html = await render('cG5n', ['Redact region', 'Choose another document'])
    expect(html).toContain('data:image/png;base64,cG5n')
    expect(html).toContain('value="Redact region"')
  })
})

describe('PDF review in the application record', () => {
  async function renderRecord(options, missing) {
    const answer = {
      id: 'q1', label: 'Provide a copy?', type: 'select', value: '', source: 'unresolved', options,
      pdf: { file: 'transcript.pdf', fields: ['attendance_years', 'birthdate'], missing, pages: [], image_allowed: true },
    }
    const d = { answers: [answer], unresolved: [answer], notes_display: [], materials: [], review_status: 'pending' }
    const app = createSSRApp(RecordPanel, { d })
    app.use(i18n)
    app.directive('tip', {})
    app.component('AaSelect', { setup(_, { slots }) { return () => h('select', {}, slots.default()) } })
    app.component('RouterLink', { setup(_, { slots }) { return () => h('a', slots.default()) } })
    return renderToString(app)
  }

  it('asks to check only the unlocated fields throughout the record', async () => {
    const html = await renderRecord(['Confirm absent and continue', 'Choose another document', 'Skip attachment'], ['birthdate'])
    expect(html.match(/请核对原件 transcript\.pdf 中是否有这些未定位的字段：出生日期。/g)).toHaveLength(3)
    expect(html).toContain('PDF 附件待复核')
    expect(html).not.toContain('是否提供已遮盖')
    expect(html).not.toContain('Provide a copy?')
  })

  it('asks whether to provide a copy once all requested fields are located', async () => {
    const html = await renderRecord(['Upload redacted copy', 'Skip attachment'], [])
    expect(html).toContain('是否提供已遮盖下列字段的 transcript.pdf')
    expect(html).not.toContain('请核对原件')
  })
})
