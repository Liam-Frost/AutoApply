import { readFileSync } from 'node:fs'
import { expect, it, vi } from 'vitest'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import * as Vue from 'vue'

const file = 'VerificationRecovery.vue'
const source = readFileSync(new URL('../src/components/' + file, import.meta.url), 'utf8')
const template = parse(source).descriptor.template.content
const compiled = compileTemplate({ source: template, filename: file, id: 'recovery', compilerOptions: { mode: 'function' } })
const render = new Function('Vue', compiled.code)(Vue)

for (const language of ['en', 'fr', 'zh']) {
  it('shows only permitted recovery commands in ' + language, async () => {
    const { recovery } = JSON.parse(readFileSync(new URL('../src/locales/' + language + '.json', import.meta.url)))
    const draw = (phase, can_continue = false) => {
      const app = createSSRApp({ render: () => h({ props: ['state', 'posting'], render }, {
        posting: 'https://example.test/jobs/1', state: { phase, can_continue, approved: true, next_backend: 'nodriver' }
      }) })
      app.config.globalProperties.$t = key => recovery[key.split('.')[1]]
      return renderToString(app)
    }
    const locked = await draw('unknown')
    expect(locked).not.toContain('<button')
    expect(locked).toContain(recovery.approved)
    // three states: a retry that waits can be cancelled, one that needs the applicant can be continued
    expect(await draw('retry')).toContain(recovery.pause)
    expect(await draw('needs_you', true)).toContain(recovery.continue)
    expect(await draw('needs_you')).not.toContain('<button')
    expect(await draw('needs_you')).not.toContain('href=')
  })
}

// Run the detail page's own setup with a controlled API and no browser timers.
function detail(api) {
  const filename = 'ApplicationDetail.vue'
  const source = readFileSync(new URL('../src/views/' + filename, import.meta.url), 'utf8')
  const { descriptor } = parse(source)
  const { content, imports } = compileScript(descriptor, { id: 'detail', genDefaultAs: 'Detail' })
  const services = {
    vue: { ...Vue, onMounted: () => {}, onBeforeUnmount: () => {} },
    'vue-router': { useRouter: () => ({}), useRoute: () => ({}) },
    '../api': { api },
  }
  const dependencies = Object.values(imports).map(item => services[item.source]?.[item.imported] || (() => null))
  const setup = content.slice(content.indexOf('const Detail ='))
  const view = new Function(...Object.keys(imports), setup + '\nreturn Detail')(...dependencies)
  return view.setup({ id: '5' }, { expose: () => {} })
}

it('refreshes a timed recovery in place, then reloads the record for a new generation', async () => {
  const api = { get: vi.fn() }
  let latest = { draft_id: 2, recovery: { generation: 3, can_continue: false, due: 'later' } }
  api.get.mockImplementation(async path => path === '/remote' ? [] : path === '/applications/5' ? latest : { answer: 'saved' })
  const page = detail(api)
  await page.load()
  const shown = page.a.value
  page.d.value.answer = 'editing'
  latest = { draft_id: 2, recovery: { generation: 3, can_continue: true, due: null } }
  await page.checkWindow()
  expect(shown.recovery).toEqual(latest.recovery)
  expect(page.a.value).toBe(shown)
  expect(page.d.value.answer).toBe('editing')
  expect(api.get.mock.calls.filter(([path]) => path === '/drafts/2')).toHaveLength(1)
  latest = { draft_id: 4, recovery: { generation: 4, can_continue: false } }
  await page.checkWindow()
  expect(page.a.value.draft_id).toBe(4)
  expect(page.d.value.answer).toBe('saved')
})

it('does not overlap slow polls or roll back a newer explicit reload', async () => {
  const current = { recovery: { generation: 2, due: 'now' } }
  const api = { get: vi.fn().mockResolvedValue(current) }
  const page = detail(api)
  await page.load()
  let finish
  api.get.mockResolvedValueOnce([]).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  const pending = page.checkWindow()
  await Promise.resolve()
  await page.checkWindow()
  expect(api.get).toHaveBeenCalledTimes(3)
  api.get.mockResolvedValueOnce({ recovery: { generation: 2, due: 'new' } })
  await page.load()
  finish({ recovery: { generation: 2, due: 'old' } })
  await pending
  expect(page.a.value.recovery.due).toBe('new')
})

it('keeps the new draft when a previous request finishes loading its draft last', async () => {
  let finish
  const slow = new Promise(resolve => { finish = resolve })
  const api = { get: vi.fn().mockResolvedValueOnce({ draft_id: 2 }).mockReturnValueOnce(slow)
    .mockResolvedValueOnce({ draft_id: 4 }).mockResolvedValueOnce({ id: 4 }) }
  const page = detail(api)
  const previous = page.load()
  await Promise.resolve()
  await page.load()
  finish({ id: 2 })
  await previous
  expect(page.a.value.draft_id).toBe(4)
  expect(page.d.value.id).toBe(4)
})
