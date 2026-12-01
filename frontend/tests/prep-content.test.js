// Preparation content as the study pages draw it (src/prep/content/*): which renderer a piece gets and when the safe
// fallback takes over, citation marks (numbers, unknown claims dropped, never markup from the text), the live context
// of a round, the state of a checklist and of a module's sections, and what an edit sends.
import { describe, expect, it } from 'vitest'
import { t } from '../src/i18n/catalog'
import { whenOf } from '../src/prep.js'
import { citedIds, citesOf, claimIndex, keepKnown, plainText, splitCites } from '../src/prep/content/cite.js'
import { contextOf } from '../src/prep/content/context.js'
import { artifactUrl, editBody, editModel, editorOf, isDirty, newBlock, tidyContent, usedIds, versionChain, versionPath } from '../src/prep/content/edit.js'
import { blockKey, ctypeOf, hostOf, looseText, rendererKey, safeUrl, SCHEMA_VERSION, sectionsOf } from '../src/prep/content/kinds.js'
import { htmlTree, inlineTree, mdTree, tableTree } from '../src/prep/content/mdtree.js'
import { checklistCounts, checklistItems, checklistState, groupsOf, neighbours, sectionAfter, startSection, studyState, withTick } from '../src/prep/content/progress.js'

const module_ = (content, extra = {}) => ({ id: 7, root: 5, ctype: 'knowledge_module', schema_version: 1, title: 'Window functions', content, ...extra })
// every node of a tree, depth first
const walk = (nodes, out = []) => { for (const n of nodes) { out.push(n); if (n && typeof n === 'object' && n.children) walk(n.children, out) } return out }

describe('the renderer of a piece', () => {
  it('draws each known type by its type, and an old Markdown piece as a document', () => {
    expect(rendererKey(module_({ sections: [] }))).toBe('knowledge_module')
    expect(rendererKey({ ctype: 'question_set', schema_version: 1, content: { question_keys: ['a'] } })).toBe('question_set')
    expect(rendererKey({ ctype: 'checklist', schema_version: 1, content: { items: [] } })).toBe('checklist')
    expect(rendererKey({ ctype: 'external_resource', schema_version: 1, content: { url: 'https://example.org' } })).toBe('external_resource')
    expect(rendererKey({ ctype: '', body: '# x' })).toBe('legacy_document')
    expect(rendererKey({ ctype: 'legacy_document', content: null })).toBe('legacy_document')
    expect(rendererKey({ body: 'no ctype at all' })).toBe('legacy_document')
    expect(ctypeOf({})).toBe('legacy_document')
  })
  it('falls back for an unknown type, a newer schema, and content that is missing or of the wrong shape', () => {
    expect(rendererKey({ ctype: 'flashcards', schema_version: 1, content: {} })).toBe('fallback')
    expect(rendererKey(module_({ sections: [] }, { schema_version: SCHEMA_VERSION + 1 }))).toBe('fallback')
    expect(rendererKey(module_(null))).toBe('fallback')
    expect(rendererKey(module_({ sections: 'oops' }))).toBe('fallback')
    expect(rendererKey({ ctype: 'checklist', schema_version: 1, content: { items: {} } })).toBe('fallback')
    expect(rendererKey({ ctype: 'question_set', schema_version: 1, content: [] })).toBe('fallback')
  })
  it('knows a block by what it needs, and anything else is unknown (its words still shown)', () => {
    expect(blockKey({ type: 'markdown', text: 'a' })).toBe('markdown')
    expect(blockKey({ type: 'code', language: 'sql', code: 'select 1' })).toBe('code')
    expect(blockKey({ type: 'context_ref', what: 'due' })).toBe('context_ref')
    expect(blockKey({ type: 'context_ref', what: 'weather' })).toBe('unknown')
    expect(blockKey({ type: 'markdown' })).toBe('unknown')
    expect(blockKey({ type: 'hologram', text: 'x' })).toBe('unknown')
    expect(blockKey(null)).toBe('unknown')
    expect(looseText({ type: 'hologram', title: 'T', text: 'body', items: ['a', { text: 'b' }] })).toBe('T\n\nbody\n\n- a\n\n- b')
  })
  it('lists the sections of a sectioned piece, none of the others', () => {
    expect(sectionsOf(module_({ sections: [{ id: 'a', title: 'One' }, { title: 'Two' }, 'junk'] }))).toEqual([{ id: 'a', title: 'One' }, { id: 's2', title: 'Two' }])
    expect(sectionsOf({ ctype: 'checklist', content: { items: [] } })).toEqual([])
  })
  it('makes a link only of a web address', () => {
    expect(safeUrl('https://example.org/a')).toBe('https://example.org/a')
    expect(safeUrl('javascript:alert(1)')).toBe('')
    expect(safeUrl('data:text/html,x')).toBe('')
    expect(hostOf('https://www.example.org/x')).toBe('example.org')
    expect(hostOf('ftp://x')).toBe('')
  })
})

describe('citations', () => {
  const claims = [{ id: 41, n: 1, statement: 'The test has 3 parts' }, { id: 9, n: 2, statement: 'It lasts 60 minutes' }]
  it('numbers the claims as the server did, and gives the rest the next numbers', () => {
    const ix = claimIndex([...claims, { id: 3 }, { id: 4, n: 0 }])
    expect([...ix.values()].map((c) => [c.id, c.n])).toEqual([[41, 1], [9, 2], [3, 3], [4, 4]])
    expect(claimIndex(null).size).toBe(0)
  })
  it('splits a text into words and marks, dropping a token of a claim it was not given', () => {
    const ix = claimIndex(claims)
    const parts = splitCites('Three parts{{claim:41}} in an hour {{ claim : 9 }}, maybe{{claim:999}}.', ix)
    expect(parts.map((p) => (p.cite ? '[' + p.cite.n + ']' : p.text))).toEqual(['Three parts', '[1]', ' in an hour ', '[2]', ', maybe.'])
    expect(splitCites('', ix)).toEqual([])
  })
  it('takes tokens out of a title, keeps only known ones for an editor, and lists what is cited', () => {
    expect(plainText('Format {{claim:41}} of the test {{claim:2}}.')).toBe('Format of the test.')
    expect(keepKnown('a{{claim:41}} b{{claim:5}}', claimIndex(claims))).toBe('a{{claim:41}} b')
    expect(citedIds(['x {{claim:9}} y {{claim:41}}', '{{claim:9}}'])).toEqual([9, 41])
    expect(citesOf([9, 77, 41], claimIndex(claims)).map((c) => c.n)).toEqual([1, 2])
  })
  it('draws Markdown as a tree with its marks - and nothing of the text becomes markup', () => {
    const ix = claimIndex(claims)
    const tree = mdTree('**Bold** claim{{claim:41}} and <script>alert(1)</script>{{claim:12}}', ix)
    const all = walk(tree)
    expect(all.filter((n) => n && n.cite).map((n) => n.cite.n)).toEqual([1])
    expect(all.some((n) => n && n.tag === 'strong')).toBe(true)
    expect(all.some((n) => n && n.tag === 'script')).toBe(false)
    expect(all.filter((n) => typeof n === 'string').join('')).toContain('<script>alert(1)</script>')
  })
  it('keeps only safe links, opened apart, and moves a mark out of a link', () => {
    const ix = claimIndex(claims)
    const a = walk(mdTree('[docs](https://example.org/x){{claim:9}} and https://example.org/y{{claim:41}}', ix)).filter((n) => n && n.tag === 'a')
    expect(a.map((n) => n.attrs.href)).toEqual(['https://example.org/x', 'https://example.org/y'])
    expect(a.every((n) => n.attrs.rel.includes('noopener') && n.attrs.target === '_blank')).toBe(true)
    expect(a.every((n) => !n.children.some((c) => c && c.cite))).toBe(true)
    expect(walk(htmlTree('<a href="javascript:alert(1)">x</a><img src=x onerror=y><p onclick="z">t</p>')).map((n) => (typeof n === 'string' ? n : n.tag + JSON.stringify(n.attrs)))).toEqual(['span{}', 'x', '<img src=x onerror=y>', 'p{}', 't'])      // (what is not a tag of md.js stays text: Vue writes it as text)
  })
  it('puts headings under the section title, and a line without its paragraph', () => {
    expect(mdTree('# Title', null, { shift: 1 })[0].tag).toBe('h4')
    expect(mdTree('# Title')[0].tag).toBe('h3')
    expect(inlineTree('a *b*', null).map((n) => (typeof n === 'string' ? n : n.tag))).toEqual(['a ', 'em'])
  })
  it('makes a table block of cells with their marks, padding short rows', () => {
    const t = tableTree(['A', 'B'], [['1{{claim:9}}'], ['x', 'y', 'z']], claimIndex(claims))[0]
    expect(t.tag).toBe('table')
    const [head, body] = t.children
    expect(head.children[0].children.length).toBe(3)
    expect(body.children[0].children.length).toBe(3)
    expect(walk(body.children).some((n) => n && n.cite && n.cite.n === 2)).toBe(true)
  })
})

describe('the round, live', () => {
  const now = new Date(2026, 10, 30, 12, 0)
  it('says the round’s date from the session, never from the text', () => {
    const s = { due_at: '2026-12-02T14:30', date_only: false }
    const w = whenOf(s.due_at, s.date_only, now)
    const c = contextOf({ type: 'context_ref', what: 'due' }, s, now)
    expect(c.value).toBe(t('prep.content.ctx.dueValue', { when: w.primary, rel: w.secondary }))
    expect(c.known).toBe(true)
    expect(contextOf({ what: 'due' }, { due_at: null }, now).value).toBe(t('prep.content.ctx.noDate'))
  })
  it('says the format and a part from the assessment, with the claims they rest on', () => {
    const session = { assessment: { overview: [{ field: 'format', value: 'Online test, 3 parts', status: 'reported', claim_ids: [41] }],
      components: [{ key: 'numerical', name: 'Numerical reasoning', format: 'Multiple choice', minutes: 18, status: 'confirmed', claim_ids: [9] }] } }
    const f = contextOf({ what: 'format' }, session)
    expect([f.value, f.status, f.claim_ids]).toEqual(['Online test, 3 parts', 'reported', [41]])
    const c = contextOf({ what: 'component', component: 'numerical' }, session)
    expect(c.label).toBe('Numerical reasoning')
    expect(c.value).toBe('Multiple choice · ' + t('prep.content.minutes', { n: 18 }, 18))
    expect(contextOf({ what: 'component', component: 'gone' }, session).known).toBe(false)
    expect(contextOf({ what: 'format' }, {}).value).toBe(t('prep.content.ctx.notKnown'))
  })
})

describe('a checklist', () => {
  const content = { items: [{ id: 'a', text: 'ID ready', required: true, claim_ids: [1] }, { id: 'b', text: 'Quiet room', required: true, group: 'Room' }, { id: 'c', text: 'Water', required: false, group: 'Room' }] }
  it('reads its progress whichever way the server gives it', () => {
    const own = { checked: ['a'], extra: [{ id: 'x1', text: 'Charger' }], done: false, history: [{ at: '2026-11-30T10:00', done: true }] }
    expect(checklistState(own)).toEqual({ checked: ['a'], extra: [{ id: 'x1', text: 'Charger' }], done: false, history: [{ at: '2026-11-30T10:00', done: true }] })
    expect(checklistState({ checklists: { 5: own } }, 5).checked).toEqual(['a'])
    expect(checklistState(null)).toEqual({ checked: [], extra: [], done: false, history: [] })
  })
  it('lists its items and the applicant’s own, grouped, and counts the required ones', () => {
    let st = checklistState({ checked: ['a'], extra: [{ id: 'x1', text: 'Charger' }] })
    let items = checklistItems(content, st)
    expect(items.map((i) => [i.id, i.checked, i.own])).toEqual([['a', true, false], ['b', false, false], ['c', false, false], ['x1', false, true]])
    expect(groupsOf(items).map((g) => [g.group, g.own, g.items.length])).toEqual([['', false, 1], ['Room', false, 2], ['', true, 1]])
    expect(checklistCounts(items)).toEqual({ total: 4, done: 1, required: 2, requiredDone: 1, complete: false })
    st = withTick(st, 'b', true)
    items = checklistItems(content, st)
    expect(checklistCounts(items).complete).toBe(true)
    expect(checklistCounts(checklistItems(content, withTick(st, 'a', false))).complete).toBe(false)
  })
  it('without required items is complete when every item is ticked, and never when it is empty', () => {
    const c = { items: [{ id: 'p', text: 'p' }, { id: 'q', text: 'q' }] }
    expect(checklistCounts(checklistItems(c, { checked: ['p'] })).complete).toBe(false)
    expect(checklistCounts(checklistItems(c, { checked: ['p', 'q'] })).complete).toBe(true)
    expect(checklistCounts([]).complete).toBe(false)
  })
})

describe('a module’s sections', () => {
  const sections = [{ id: 's1', title: 'A' }, { id: 's2', title: 'B' }, { id: 's3', title: 'C' }]
  it('opens the one asked for, else the first not done', () => {
    expect(startSection(sections, 's3', [])).toBe('s3')
    expect(startSection(sections, 'nope', ['s1'])).toBe('s2')
    expect(startSection(sections, '', ['s1', 's2', 's3'])).toBe('s1')
    expect(startSection([], '', [])).toBe('')
  })
  it('goes back and forth', () => {
    expect(neighbours(sections, 's2')).toEqual({ prev: sections[0], next: sections[2] })
    expect(neighbours(sections, 's1').prev).toBe(null)
    expect(neighbours(sections, 's3').next).toBe(null)
  })
  it('reads the study record as given', () => {
    expect(studyState({ sections: ['s1', 2], done: true, at: 'x' })).toEqual({ sections: ['s1', '2'], done: true, at: 'x' })
    expect(studyState({ study: { 5: { sections: ['s2'] } } }, 5).sections).toEqual(['s2'])
    expect(studyState(null)).toEqual({ sections: [], done: false, at: null })
  })
})

describe('editing', () => {
  const a = module_({ sections: [{ id: 's1', title: 'One', blocks: [{ id: 'b1', type: 'markdown', text: 'Hi' }, { id: 'b2', type: 'pitfalls', items: ['x'] }] }], set_ids: [] }, { summary: 'S', objectives: ['Know A'] })
  it('edits each block in the form of its kind, the rest as data', () => {
    expect(['markdown', 'definition', 'pitfalls', 'steps', 'example', 'question_ref', 'table', 'hologram'].map((type) => editorOf({ type }))).toEqual(['text', 'fields', 'list', 'steps', 'example', 'fixed', 'json', 'json'])
  })
  it('sends nothing when nothing changed, and only what changed', () => {
    const m = editModel(a)
    expect(editBody(a, m)).toEqual({})
    expect(isDirty(a, m)).toBe(false)
    m.title = '  Window functions, part 1 '
    m.objectives = ['Know A', '', 'Know B']
    m.content.sections[0].blocks[1].items.push('   ')
    expect(editBody(a, m)).toEqual({ title: 'Window functions, part 1', objectives: ['Know A', 'Know B'] })
    m.content.sections[0].blocks[0].text = 'Hello'
    expect(editBody(a, m).content.sections[0].blocks.map((b) => b.text || b.items)).toEqual(['Hello', ['x']])
    expect(a.content.sections[0].blocks[0].text).toBe('Hi')
  })
  it('edits an old Markdown piece by its text and answers', () => {
    const old = { id: 3, ctype: 'legacy_document', title: 'Brief', body: 'text', has_answers: true }
    const m = editModel(old, null)
    m.body = 'new'
    expect(editBody(old, m)).toEqual({ body: 'new' })
    const r = editModel(old, 'ans')
    r.answers = 'better'
    expect(editBody(old, r)).toEqual({ answers: 'better' })
  })
  it('gives a new block an id not used yet, and drops empty items', () => {
    const used = usedIds(a.content)
    expect(newBlock('steps', used).id).toBe('b3')
    expect(newBlock('markdown', used)).toEqual({ id: 'b4', type: 'markdown', text: '' })
    expect(tidyContent('checklist', { items: [{ id: 'a', text: ' ' }, { id: 'b', text: 'ok' }] }).items.map((i) => i.id)).toEqual(['b'])
  })
  it('walks the versions back from the current one', async () => {
    const rows = { 3: { id: 3, replaces_id: 2, version: 3 }, 2: { id: 2, replaces_id: 1, version: 2 }, 1: { id: 1, replaces_id: null, version: 1 } }
    expect((await versionChain(rows[3], async (id) => rows[id])).map((v) => v.version)).toEqual([3, 2, 1])
    expect((await versionChain(rows[3], async () => { throw new Error('gone') })).length).toBe(1)
  })
})

describe('an earlier version and the next section', () => {
  it('reads a version exactly only when asked; a link from the hub or the plan gives the current one', () => {
    expect(artifactUrl(5)).toBe('/preparation/artifacts/5')
    expect(artifactUrl(5, { sessionId: '2' })).toBe('/preparation/artifacts/5?session_id=2')
    expect(artifactUrl(5, { sessionId: '2', exact: true })).toBe('/preparation/artifacts/5?session_id=2&exact=1')
    const path = (id) => '/preparation/sessions/2/learn/' + id
    expect(versionPath(path, { id: 1, current: false })).toBe('/preparation/sessions/2/learn/1?exact=1')
    expect(versionPath(path, { id: 3, current: true })).toBe('/preparation/sessions/2/learn/3')
  })
  it('goes on to the section after the one done, read before the done is applied', () => {
    const sections = [{ id: 's1' }, { id: 's2' }, { id: 's3' }]
    expect(sectionAfter(sections, '', [])).toBe('s2')
    // (afterwards the open section of an address without one is s2, and its next s3 - one too far)
    expect(neighbours(sections, startSection(sections, '', ['s1'])).next.id).toBe('s3')
    expect(sectionAfter(sections, 's2', [])).toBe('s3')
    expect(sectionAfter(sections, 's3', [])).toBe(null)
  })
})
