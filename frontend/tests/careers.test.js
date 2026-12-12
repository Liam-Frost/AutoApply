import { afterAll, beforeAll, expect, it, vi } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

let server, component
beforeAll(async () => {
  vi.stubGlobal('document', { baseURI: 'https://example.test/' })
  vi.stubGlobal('fetch', async () => ({ ok: true, headers: new Headers(), json: async () => ({ items: [], next_cursor: null }) }))
  server = await createServer({ configFile: false, plugins: [vue()], server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  component = (await server.ssrLoadModule('/src/components/CareersSites.vue')).default
})
afterAll(async () => { await server?.close(); vi.unstubAllGlobals() })

async function render(sites) {
  const app = createSSRApp(component, { employer: { name: 'Demo', id: 'demo', enabled: true, revision: 'v1', sites } })
  app.component('AaSelect', (await server.ssrLoadModule('/src/components/Select.vue')).default)
  app.directive('tip', {})
  app.config.globalProperties.$t = key => key
  return renderToString(app)
}

it('keeps unverified candidates separate from active sources', async () => {
  const html = await render([{ id: 'a', target: 'https://demo.test/jobs', reason: 'confirm', active: false }])
  expect(html).toContain('careers.confirm')
  expect(html).toContain('careers.reject')
  expect(html).not.toContain('type="checkbox"')
  expect(html).toContain('disabled')
})

it('offers independent site controls, history and preview after confirmation', async () => {
  const html = await render(['a','b'].map(id => ({ id, target: id, reason: 'verified', enabled: true, active: true })))
  expect(html.match(/type="checkbox"/g)).toHaveLength(2)
  expect(html).toContain('careers.history')
  expect(html).toContain('careers.preview')
  expect(html).not.toContain('disabled')
})

// Run the SFC's actions through the same API client and confirmation dialog as the UI.
// Server rendering supplies Vue's injection context without a browser or a live backend.
async function exercise(path, props, act) {
  const { default: view } = await server.ssrLoadModule(path)
  const { routeLocationKey, routerKey } = await import('vue-router')
  let state
  const app = createSSRApp({
    setup(_, ctx) {
      state = view.setup(props, ctx)
      return () => null
    },
  })
  app.provide(routeLocationKey, { query: {} })
  app.provide(routerKey, { replace: vi.fn() })
  await renderToString(app)
  await act(state)
}

function apiCalls(reply) {
  const calls = []
  vi.stubGlobal('fetch', async (path, options) => {
    const request = { path, method: options.method, body: options.body && JSON.parse(options.body) }
    calls.push(request)
    const value = reply(request)
    return { ok: true, headers: new Headers(), json: async () => value }
  })
  return calls
}

it('adds a follow, opens it, and only clears it after the user accepts the warning', async () => {
  const ui = await server.ssrLoadModule('/src/ui.js')
  const { t } = await server.ssrLoadModule('/src/i18n/catalog.js')
  const form = { name: 'Demo', url: 'https://demo.test/jobs', priority: true }
  const entry = { ...form, id: 'demo', revision: 'v8', sites: [] }
  const calls = apiCalls(({ method }) => method === 'POST' ? entry : { employers: [entry] })
  await exercise('/src/components/EmployersPanel.vue', {}, async (panel) => {
    panel.form.value = { ...form }
    await panel.add()
    expect(calls[0]).toEqual({ path: '/api/employers', method: 'POST', body: form })
    expect(panel.current.value).toEqual(entry)
    expect(panel.form.value.url).toBe('')
    expect(ui.toasts.at(-1).text).toBe(t('careers.added', { name: 'Demo' }))
    const cancel = panel.remove(entry)
    expect(ui.dialog.text).toBe(t('careers.remove', { name: 'Demo' }))
    expect(ui.dialog.danger).toBe(true)
    ui.answer(false)
    await cancel
    expect(calls.some(r => r.method === 'DELETE')).toBe(false)
    const remove = panel.remove(entry)
    ui.answer(true)
    await remove
    expect(calls.filter(r => r.method === 'DELETE')).toEqual([
      { method: 'DELETE', path: '/api/employers/demo?revision=v8' },
    ])
  })
})

it('keeps confirmations, per-site switches, rediscovery and preview retries separate', async () => {
  const employer = { id: 'demo', revision: 'v2' }
  let offline = true
  const calls = apiCalls(({ method, path }) => {
    if (method === 'GET') return { items: [], next_cursor: null }
    if (path.endsWith('/previews') && offline) throw new Error('offline')
    return { status: 'queued' }
  })
  await exercise('/src/components/CareersSites.vue', { employer }, async (sites) => {
    await sites.change({ id: 'one' }, { decision: 'confirm' })
    await sites.change({ id: 'two' }, { enabled: false })
    await sites.change({ id: 'three' }, { decision: 'reject' })
    expect(calls.filter(c => c.method === 'PATCH').map(c => [c.path, c.body])).toEqual([
      ['/api/employers/demo/sites/one', { revision: 'v2', decision: 'confirm' }],
      ['/api/employers/demo/sites/two', { revision: 'v2', enabled: false }],
      ['/api/employers/demo/sites/three', { revision: 'v2', decision: 'reject' }],
    ])
    await sites.start('rediscover')
    expect(await sites.start('previews', 'one')).toBe(false)
    offline = false
    await sites.start('previews', 'one')
    await sites.start('previews', 'one')
    const posts = calls.filter(c => c.method === 'POST')
    expect(posts[0].path).toBe('/api/employers/demo/rediscover')
    expect(posts[1].path).toBe('/api/employers/demo/previews')
    expect(posts[1].body).toEqual({ revision: 'v2', site_id: 'one', request_id: expect.any(String) })
    expect(posts[2].body).toEqual(posts[1].body)
    expect(posts[3].body.request_id).not.toBe(posts[2].body.request_id)
  })
})

it('keeps the selected site when paging history and replaces the results on scope change', async () => {
  const calls = apiCalls(({ path }) => {
    if (path.endsWith('cursor=8')) return { items: [{ batch_id: 7 }], next_cursor: null }
    return { items: [{ batch_id: 8 }], next_cursor: 8 }
  })
  await exercise('/src/components/CareersSites.vue', { employer: { id: 'demo' } }, async (sites) => {
    sites.scope.value = 'two'
    await sites.history()
    await sites.history(true)
    expect(calls.at(-1).path).toBe('/api/employers/demo/previews?site_id=two&cursor=8')
    expect(sites.items.value.map(r => r.batch_id)).toEqual([8, 7])
    expect(sites.cursor.value).toBeNull()
    sites.scope.value = ''
    await sites.history()
    expect(calls.at(-1).path).toBe('/api/employers/demo/previews')
    expect(sites.items.value.map(r => r.batch_id)).toEqual([8])
  })
})

it('loads the preview notification and the same batch in local history', async () => {
  const summary = { id: 19, category: 'task_result', text: '#8 · 3 / 4' }
  const preview = { batch_id: 8, status: 'succeeded', results: [{ count: 4, matched: 3,
    samples: [{ title: 'Demo Intern', number: '1234', location: 'Demo City' }] }] }
  const calls = apiCalls(({ path }) => {
    if (path.startsWith('/api/notifications')) return [summary]
    if (path === '/api/employers/demo/previews') return { items: [preview], next_cursor: null }
    return []
  })
  await exercise('/src/views/RunsView.vue', {}, async (runs) => {
    await runs.read()
    expect(runs.notes.value).toEqual([summary])
  })
  await exercise('/src/components/CareersSites.vue', { employer: { id: 'demo' } }, async (sites) => {
    await sites.history()
    expect(sites.items.value).toEqual([preview])
    expect(calls.every(c => c.method === 'GET')).toBe(true)
  })
})

it('shows a failed read separately from a decline and a previous successful read', async () => {
  const html = await render([{
    id: 'one', target: 'https://demo.test/jobs', reason: 'verified', active: true, enabled: true,
    preview: { outcome: 'timeout', method: 'eightfold', last_success: '2026-12-11T01:00:00' },
  }, {
    id: 'two', target: 'https://demo.test/jobs-2', reason: 'verified', active: true, enabled: true,
    preview: { outcome: 'unmatched', method: 'oracle', count: 1, matched: 0, decline: true },
  }])
  expect(html).toContain('careers.timeout')
  expect(html).toContain('careers.lastSuccess')
  expect(html).toContain('careers.decline')
  expect(html).toContain('careers.unmatched')
  expect(html.match(/careers.counts/g)).toHaveLength(1)
  expect(html.match(/careers.previewSite/g)).toHaveLength(2)
})

it('keeps a pending job out of the ready list and sends only a pair decision or a recheck', async () => {
  const job = { id: 8, revision: 'r', group: 'todo', availability: 'pending', review_blocked: true,
    online: true, apply_url: 'https://demo.test/jobs/8', duplicates: [{ id: 5, source_label: 'Lever' }] }
  const calls = apiCalls(({ path }) => path === '/api/jobs' ? { jobs: [job] } : job)
  await exercise('/src/views/JobsView.vue', {}, async (view) => {
    await view.read()
    expect(view.groupCount('pending')).toBe(1)
    expect(view.groupCount('todo')).toBe(0)
    expect(view.canStart(job)).toBe(false)
    expect(view.menuOf(job).find(item => item.id === 'start').disabled).toBe(true)
    await view.show(job.id)
    expect(view.sel.value.duplicates).toEqual(job.duplicates)
    await view.recheck(job)
    await view.decide(job, { other_job_id: 7, pair_revision: 'p' }, 'different')
    expect(calls.filter(c => c.method === 'POST')).toEqual([
      { path: '/api/jobs/8/recheck', method: 'POST', body: { revision: 'r', request_id: expect.any(String) } },
      { path: '/api/jobs/8/duplicate-review', method: 'POST', body: { pair_revision: 'p', other_job_id: 7, decision: 'different' } },
    ])
  })
})
