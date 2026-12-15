import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'
import { createSSRApp, h } from 'vue'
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
afterEach(() => { vi.useRealTimers() })

// A RouterLink that renders its target, so that a link can be read off the HTML without a router.
const RouterLink = {
  props: { to: { type: [String, Object], default: '' }, custom: Boolean },
  setup(p, { slots }) {
    const href = () => (typeof p.to === 'string' ? p.to : (p.to.path || '') + (p.to.query?.open ? '?open=' + p.to.query.open : ''))
    return () => (p.custom ? slots.default?.({ href: href(), navigate: () => {} }) : h('a', { href: href() }, slots.default?.()))
  },
}
async function setupApp(app) {
  app.component('AaSelect', (await server.ssrLoadModule('/src/components/Select.vue')).default)
  app.component('RouterLink', RouterLink)
  app.directive('tip', {})
  app.config.globalProperties.$t = key => key
}

async function render(sites, more = {}) {
  const app = createSSRApp(component, { employer: { name: 'Demo', id: 'demo', enabled: true, revision: 'v1', sites }, ...more })
  await setupApp(app)
  return renderToString(app)
}

it('keeps unverified candidates separate from active sources', async () => {
  const html = await render([{ id: 'a', target: 'https://demo.test/jobs', reason: 'confirm', active: false }])
  expect(html).toContain('careers.confirm')
  expect(html).toContain('careers.reject')
  expect(html).not.toContain('role="switch"')
  expect(html).toContain('disabled')
})

it('offers independent site switches named by their site, history and preview after confirmation', async () => {
  const html = await render(['a', 'b'].map(id => ({ id, target: 'https://' + id + '.test/jobs', reason: 'verified', enabled: true, active: true })))
  expect(html.match(/role="switch"/g)).toHaveLength(2)
  expect(html).toContain('aria-label="careers.enabled · https://a.test/jobs"')
  expect(html).toContain('aria-label="careers.enabled · https://b.test/jobs"')
  expect(html).toContain('aria-label="careers.previewSite · https://b.test/jobs"')
  // the first site's switch also gates "Identify sites again", and says so
  expect(html.match(/careers.configuredGates/g)).toHaveLength(1)
  expect(html).toContain('aria-describedby="site-gates-a"')
  expect(html).toContain('careers.history')
  expect(html).toContain('careers.preview')
  expect(html).not.toContain('disabled')
})

it('does not offer a switch for a site that is retried on its own, and says a paused queue', async () => {
  const html = await render([
    { id: 'a', target: 'https://a.test/jobs', reason: 'configured', enabled: true, active: true },
    { id: 'b', target: 'https://b.test/jobs', reason: 'deferred', enabled: true, active: false },
  ], { paused: true })
  expect(html.match(/role="switch"/g)).toHaveLength(1)
  expect(html).toContain('careers.deferred')
  const queued = await render([{ id: 'a', target: 'https://a.test/jobs', reason: 'configured', enabled: true, active: true }], { paused: true })
  expect(queued).not.toContain('careers.queuePaused')
  const app = createSSRApp(component, { paused: true, employer: { name: 'Demo', id: 'demo', enabled: true, revision: 'v1',
    rediscover: { status: 'queued' }, sites: [{ id: 'a', target: 'x', reason: 'configured', enabled: true, active: true }] } })
  await setupApp(app)
  const said = await renderToString(app)
  expect(said).toContain('careers.queuePaused')
  expect(said).not.toContain('careers.queued')
})

it('holds every site control while an action on the employer is under way', async () => {
  const html = await render([{ id: 'a', target: 'https://a.test/jobs', reason: 'verified', enabled: true, active: true },
    { id: 'b', target: 'https://b.test/jobs', reason: 'confirm', active: false }], { busy: true })
  expect(html).toContain('aria-busy="true"')
  // switch, confirm, reject, preview this site, identify again, preview again: none can be pressed
  expect(html.match(/<button[^>]*disabled/g).length).toBeGreaterThanOrEqual(6)
})

// Run the SFC's actions through the same API client and confirmation dialog as the UI.
// Server rendering supplies Vue's injection context without a browser or a live backend.
async function exercise(path, props, act, rootProps = {}) {
  const { default: view } = await server.ssrLoadModule(path)
  const { routeLocationKey, routerKey } = await import('vue-router')
  let state
  const app = createSSRApp({
    setup(_, ctx) {
      state = view.setup(props, ctx)
      return () => null
    },
  }, rootProps)
  app.provide(routeLocationKey, { query: {} })
  app.provide(routerKey, { replace: vi.fn(), push: vi.fn() })
  await renderToString(app)
  await act(state)
}

// Render a page's own template with its state set beforehand (what it would have read).
async function renderView(path, prep) {
  const { default: view } = await server.ssrLoadModule(path)
  const { routeLocationKey, routerKey } = await import('vue-router')
  let state
  const app = createSSRApp({ ...view, setup(p, ctx) { state = view.setup(p, ctx); prep(state); return state } })
  app.provide(routeLocationKey, { query: {}, path: '/jobs' })
  app.provide(routerKey, { replace: vi.fn(), push: vi.fn(), back: vi.fn() })
  app.config.globalProperties.$route = { query: {}, path: '/jobs' }
  await setupApp(app)
  const ctx = {}
  const html = await renderToString(app, ctx)
  return { html, teleported: Object.values(ctx.teleports || {}).join(''), state }
}

// `reply(request)`: the answer's JSON, or { status } for a refusal.
function apiCalls(reply) {
  const calls = []
  vi.stubGlobal('fetch', async (path, options) => {
    const request = { path, method: options.method, body: options.body && JSON.parse(options.body) }
    calls.push(request)
    const value = reply(request)
    if (value && value.status >= 400) {
      return { ok: false, status: value.status, statusText: 'refused', headers: new Headers(), json: async () => ({ detail: 'refused' }) }
    }
    return { ok: true, status: 200, headers: new Headers(), json: async () => value }
  })
  return calls
}

it('adds a follow, opens it, reads the catalog again, and only clears it after the user accepts the warning', async () => {
  const ui = await server.ssrLoadModule('/src/ui.js')
  const { t } = await server.ssrLoadModule('/src/i18n/catalog.js')
  const form = { name: 'Demo', url: 'https://demo.test/jobs', priority: true }
  const entry = { ...form, id: 'demo', revision: 'v8', sites: [] }
  const calls = apiCalls(({ method, path }) => method === 'POST' ? entry
    : path === '/api/employers/catalog' ? { field: '', employers: [] } : { employers: [entry] })
  await exercise('/src/components/EmployersPanel.vue', {}, async (panel) => {
    panel.form.value = { ...form }
    await panel.add()
    expect(calls[0]).toEqual({ path: '/api/employers', method: 'POST', body: form })
    expect(calls.slice(1).map(c => c.path).sort()).toEqual(['/api/employers', '/api/employers/catalog'])
    expect(panel.current.value).toEqual(entry)
    expect(panel.form.value.url).toBe('')
    expect(ui.toasts.at(-1).text).toBe(t('careers.added', { name: 'Demo' }))
    const cancel = panel.remove(entry)
    expect(ui.dialog.text).toBe(t('careers.remove', { name: 'Demo' }))
    expect(ui.dialog.danger).toBe(true)
    ui.answer(false)
    await cancel
    expect(calls.some(r => r.method === 'DELETE')).toBe(false)
    const before = calls.length
    const remove = panel.remove(entry)
    ui.answer(true)
    await remove
    expect(calls.filter(r => r.method === 'DELETE')).toEqual([
      { method: 'DELETE', path: '/api/employers/demo?revision=v8' },
    ])
    // the employer can be added in one press again: the catalog is read after the removal
    expect(calls.slice(before).map(c => c.path)).toContain('/api/employers/catalog')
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

it('sends one site action at a time; a refused switch goes back and the panel is read again and usable', async () => {
  const employer = { id: 'demo', revision: 'v2' }
  const site = { id: 'one', enabled: true }
  const calls = apiCalls(({ method }) => (method === 'GET' ? { items: [], next_cursor: null } : { status: 409 }))
  const refresh = vi.fn()
  await exercise('/src/components/CareersSites.vue', { employer }, async (sites) => {
    const first = sites.change(site, { enabled: false })
    // while it is sent, the switch shows what was asked and everything else is held
    expect(sites.shown(site)).toBe(false)
    expect(sites.locked.value).toBe(true)
    expect(await sites.change({ id: 'two' }, { decision: 'confirm' })).toBe(false)
    expect(await sites.start('rediscover')).toBe(false)
    expect(await first).toBe(false)
    expect(calls.filter(c => c.method !== 'GET')).toHaveLength(1)
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(sites.shown(site)).toBe(true)
    expect(sites.locked.value).toBe(false)
  }, { onRefresh: refresh })
})

it('holds an employer while its action is under way, then reads the list again after a refusal', async () => {
  const entry = { id: 'demo', name: 'Demo', revision: 'v1', enabled: true, priority: false, sites: [] }
  const calls = apiCalls(({ method, path }) => (method === 'PATCH' ? { status: 409 } : path === '/api/employers' ? { employers: [entry] } : { employers: [] }))
  await exercise('/src/components/EmployersPanel.vue', {}, async (panel) => {
    await panel.load()
    const row = panel.rows.value[0]
    const off = panel.patch(row, { enabled: false })
    expect(panel.shownOn(row)).toBe(false)
    expect(panel.busy.value.has('demo')).toBe(true)
    expect(await panel.patch(row, { priority: true })).toBe(false)
    // the sites panel's actions go through the same lock
    expect(await panel.lock(row, () => Promise.resolve({}))).toBe(false)
    expect(await off).toBe(false)
    expect(calls.filter(c => c.method === 'PATCH')).toHaveLength(1)
    expect(calls.at(-1)).toEqual({ path: '/api/employers', method: 'GET', body: undefined })
    expect(panel.busy.value.size).toBe(0)
    expect(panel.shownOn(panel.rows.value[0])).toBe(true)
  })
})

it('polls the employers only while something is under way, slower while the queue is paused, and never the catalog', async () => {
  let rows = [{ id: 'demo', name: 'Demo', revision: 'v1', enabled: true, sites: [], preview: { status: 'queued' } }]
  let paused = true
  const calls = apiCalls(({ path }) => (path === '/api/overview' ? { paused } : path === '/api/employers' ? { employers: rows } : { field: '', employers: [] }))
  await exercise('/src/components/EmployersPanel.vue', {}, async (panel) => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const reads = () => calls.filter(c => c.path === '/api/employers').length
    await panel.load()
    expect(panel.paused.value).toBe(true)
    expect(reads()).toBe(1)
    await vi.advanceTimersByTimeAsync(2600)
    expect(reads()).toBe(1)
    await vi.advanceTimersByTimeAsync(12500)
    expect(reads()).toBe(2)
    paused = false
    await vi.advanceTimersByTimeAsync(15100)
    expect(reads()).toBe(3)
    expect(panel.paused.value).toBe(false)
    await vi.advanceTimersByTimeAsync(2600)
    expect(reads()).toBe(4)
    rows = [{ ...rows[0], preview: { status: 'succeeded' } }]
    await vi.advanceTimersByTimeAsync(2600)
    expect(reads()).toBe(5)
    const overview = calls.filter(c => c.path === '/api/overview').length
    await vi.advanceTimersByTimeAsync(60000)
    expect(reads()).toBe(5)
    expect(calls.filter(c => c.path === '/api/overview')).toHaveLength(overview)
    expect(calls.some(c => c.path === '/api/employers/catalog')).toBe(false)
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
  expect(html.match(/>careers.previewSite</g)).toHaveLength(2)
})

it('says when a source that only reads partially was last read', async () => {
  await exercise('/src/views/SourcesView.vue', {}, async (view) => {
    const partial = view.lastOf({ ok_at: null, read_at: '2026-12-12T10:00:00', partial: true, error: '' })
    expect(partial.primary).not.toBe('')
    expect(partial.tone).toBe('')
    const never = view.lastOf({ ok_at: null, read_at: null, error: '' })
    expect(never.primary).toBe('')
    expect(never.tone).toBe('muted')
  })
})

// --- postings: needs verification, possible duplicates and a paused source are hints ---------------------------------
const posting = (more) => ({ id: 1, revision: 'r1', group: 'todo', availability: 'open', pending: false, reason: null,
  possible_duplicate_count: 0, online: true, apply_url: 'https://demo.test/jobs/1', company: 'Demo', title: 'Intern', app: null, ...more })

it('lets every posting with a link be started, and only hints at verification, duplicates and a paused source', async () => {
  const ordinary = posting({ id: 1 })
  const pending = posting({ id: 2, pending: true, reason: 'unavailable' })
  const possible = posting({ id: 3, possible_duplicate_count: 1 })
  const paused = posting({ id: 4, source_paused: true })
  const target = posting({ id: 5, pending: true, reason: 'target' })
  const jobs = [ordinary, pending, possible, paused, target]
  const calls = apiCalls(({ path }) => (path === '/api/jobs' ? { jobs, counts: { todo: 5 }, pending: 2 } : {}))
  await exercise('/src/views/JobsView.vue', {}, async (view) => {
    await view.read()
    expect(view.GROUPS).not.toContain('pending')
    expect(view.groupCount('todo')).toBe(5)
    expect(view.pendingTotal.value).toBe(2)
    for (const j of jobs) {
      expect(view.canStart(j)).toBe(true)
      expect(view.menuOf(j).find(item => item.id === 'start')).toBeUndefined()      // the row's own button
      expect(view.menuOf(j, true).find(item => item.id === 'start')).toBeUndefined()
    }
    expect(view.hintsOf(ordinary)).toEqual([])
    expect(view.hintsOf(pending).map(x => x.id)).toEqual(['pending'])
    expect(view.hintsOf(pending)[0].tip).toBe(view.T('careers.why.unavailable'))
    expect(view.hintsOf(target)[0].tip).toBe(view.T('careers.why.target'))
    expect(view.hintsOf(possible).map(x => x.id)).toEqual(['possible'])
    expect(view.hintsOf(paused).map(x => x.id)).toEqual(['paused'])
    // the filter narrows the tab that is open to the postings that need verification; they stay in it
    expect(view.rows.value).toHaveLength(5)
    view.f.pend = true
    expect(view.rows.value.map(j => j.id).sort()).toEqual([2, 5])
    await view.start(pending)
    expect(calls.filter(c => c.method === 'POST').map(c => c.path)).toEqual(['/api/jobs/2/draft'])
  })
  // what the row shows: the hint beside the name and the Start button in its column
  const { html } = await renderView('/src/views/JobsView.vue', (s) => { s.jobs.value = jobs; s.pendingTotal.value = 2; s.st.at = Date.now() })
  expect(html).toContain('data-hint="pending"')
  expect(html).toContain('data-hint="possible"')
  expect(html).toContain('data-hint="paused"')
  expect(html.match(/>postings.do.start</g).length).toBeGreaterThanOrEqual(1 + jobs.length)      // + the measuring copy
  expect(html).toContain('careers.pendingFilter')
})

it('keeps a posting that needs verification and has an application in its real tab', async () => {
  const applied = posting({ id: 6, group: 'started', pending: true, reason: 'conflict', app: { id: 40, stage: 'submitted', stage_label: 'Applied' } })
  apiCalls(({ path }) => (path === '/api/jobs' ? { jobs: [applied], counts: { submitted: 1 }, pending: 1 } : {}))
  await exercise('/src/views/JobsView.vue', {}, async (view) => {
    await view.read()
    expect(view.groupCount('started')).toBe(1)
    expect(view.groupCount('todo')).toBe(0)
    view.pickGroup('started')
    expect(view.rows.value.map(j => j.id)).toEqual([6])
    expect(view.hintsOf(applied).map(x => x.id)).toEqual(['pending'])
  })
})

it('shows where a posting was checked, its possible duplicates and the clear action in its drawer', async () => {
  const detail = posting({ id: 8, source: 'greenhouse', source_label: 'Greenhouse board', pending: true, reason: 'conflict',
    duplicates: [{ id: 5, source_label: 'Lever board', title: 'Intern', online: true }],
    career_evidence: { at: '2026-12-12T10:00:00', sites: { 'greenhouse:8': 'open', 'lever:5': 'closed', 'ashby:99': 'unknown' }, rechecks: 2 },
    recheck: { task_id: 3, status: 'held' },
    possible_duplicates: [
      { other_job_id: 7, company: 'Demo', title: 'Intern II', decision: 'possible', pair_revision: 'p', application_id: null, other_application_id: 41 },
      { other_job_id: 9, company: 'Demo', title: 'Intern III', decision: 'same', pair_revision: null, application_id: 40, other_application_id: 42 },
    ] })
  await exercise('/src/views/JobsView.vue', {}, async (view) => {
    expect(view.evidenceOf(detail)).toEqual([
      { key: 'greenhouse:8', label: 'Greenhouse board', state: 'open' },
      { key: 'lever:5', label: 'Lever board', state: 'closed' },
      { key: 'ashby:99', label: 'ashby', state: 'unknown' },
    ])
    expect(view.pairLink(detail.possible_duplicates[0])).toEqual({ path: '/jobs', query: { open: '7' } })
    expect(view.pairApplied(detail.possible_duplicates[0])).toBe('other')
    expect(view.pairApplied(detail.possible_duplicates[1])).toBe('both')
    for (const s of ['held', 'cancelled', 'waiting_human', 'failed', 'succeeded', 'superseded', 'queued', 'running']) {
      expect(view.recheckText(s)).toBe(view.T('careers.recheckState.' + s))
      expect(view.recheckText(s)).not.toContain('careers.')
    }
  })
  const { teleported } = await renderView('/src/views/JobsView.vue', (s) => { s.jobs.value = [detail]; s.sel.value = detail; s.st.at = Date.now() })
  expect(teleported).toContain('Greenhouse board · careers.open')
  expect(teleported).toContain('Lever board · careers.closed')
  expect(teleported).not.toContain('greenhouse:8')
  expect(teleported).toContain('href="/jobs?open=7"')
  expect(teleported).toContain('href="/jobs?open=9"')
  expect(teleported).toContain('careers.applied.other')
  expect(teleported).toContain('careers.applied.both')
  expect(teleported).toContain('careers.decidedSame')
  expect(teleported.match(/>careers.same</g)).toHaveLength(1)      // only the undecided pair can be decided
  expect(teleported).toContain('careers.why.conflict')
  expect(teleported).toContain('careers.clearNote')
  const { t } = await server.ssrLoadModule('/src/i18n/catalog.js')
  expect(teleported).toContain(t('careers.recheckState.held'))
  expect(teleported).toContain('careers.rechecks')
  // Start is offered in the drawer too, not held back by the hint
  expect(teleported).toMatch(/<button class="primary"(?![^>]*disabled)[^>]*>.*?postings.do.start/)
})

it('sends a pair decision, a recheck and a clear, and reads the posting again when one is refused as stale', async () => {
  const job = posting({ id: 8, revision: 'r', pending: true, reason: 'unavailable' })
  let stale = false
  const calls = apiCalls(({ path, method }) => {
    if (path === '/api/jobs') return { jobs: [job], counts: { todo: 1 }, pending: 1 }
    if (method === 'POST' && stale) return { status: 409 }
    if (path.endsWith('/clear-pending')) return { revision: 'r2' }
    return job
  })
  const ui = await server.ssrLoadModule('/src/ui.js')
  await exercise('/src/views/JobsView.vue', {}, async (view) => {
    await view.read()
    await view.show(job.id)
    await view.recheck(job)
    await view.decide(job, { other_job_id: 7, pair_revision: 'p' }, 'different')
    await view.clearPending(job)
    expect(calls.filter(c => c.method === 'POST')).toEqual([
      { path: '/api/jobs/8/recheck', method: 'POST', body: { revision: 'r', request_id: expect.any(String) } },
      { path: '/api/jobs/8/duplicate-review', method: 'POST', body: { pair_revision: 'p', other_job_id: 7, decision: 'different' } },
      { path: '/api/jobs/8/clear-pending', method: 'POST', body: { revision: 'r' } },
    ])
    stale = true
    const before = calls.length
    expect(await view.clearPending(job)).toBe(false)
    expect(ui.toasts.at(-1).text).toBe(view.T('careers.stale'))
    expect(calls.slice(before).filter(c => c.method === 'GET').map(c => c.path)).toEqual(['/api/jobs', '/api/jobs/8'])
  })
})
