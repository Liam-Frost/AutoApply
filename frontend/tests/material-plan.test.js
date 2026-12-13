import { describe, expect, it } from 'vitest'
import { invalidPair, letterMatches, planBody, selectedFacts, versioned } from '../src/materialForms'

describe('posting-specific materials', () => {
  it('sends the seen revisions and ties one-time permission to this application only', () => {
    const snapshot = { revision: 'old', items: [
      { key: 'a', revision: 1, source_revision: 'source A', bullets: ['private'] },
      { key: 'b', revision: 2, source_revision: 'source B' },
      { key: 'c' },
    ] }
    const body = selectedFacts(snapshot, { a: 'once', b: 'lock' }, 46)
    expect(body.expected_revision).toBe('old')
    expect(body.items).toEqual([
      { key: 'a', revision: 1, source_revision: 'source A', scope: 'once', application_id: 46 },
      { key: 'b', revision: 2, source_revision: 'source B', scope: 'lock' },
    ])
    expect(versioned('seen', { expected_revision: 'wrong' }).expected_revision).toBe('seen')
  })
  it('does not turn a per-job pin into a global default or carry choices to direct mode', () => {
    const job = { material_revision: 'job-4', directions: { selected_id: 'finance' } }
    const form = { method: 'compose', version: '41', channel: 'mail', pages: '2', capacity: 3, choices: { p: 'locked', q: 'excluded' } }
    const body = planBody(job, form)
    expect(body).toMatchObject({ method: 'compose', version_id: 41, channel: 'mail', locked: ['p'], excluded: ['q'],
      pages: 2, direction: 'finance', expected_revision: 'job-4' })
    const direct = planBody(job, { ...form, method: 'direct' })
    expect(direct).not.toHaveProperty('locked')
    expect(direct).not.toHaveProperty('default')
    expect(direct.request_id).not.toEqual(body.request_id)
  })
  it('previews literal positions, scoped replacements and optional settings', () => {
    const paragraphs = { 3: 'Old Old', 12: 'API API Old', 18: 'API API' }
    expect(letterMatches(paragraphs, 'bold_terms', 'API').map(m => m.line)).toEqual([12, 18])
    expect(letterMatches(paragraphs, 'replace', { find: 'Old', with: 'New' }).map(m => m.after)).toEqual(['New New', 'New New'])
    expect(letterMatches(paragraphs, 'links', { text: 'API' })).toHaveLength(4)
    expect(letterMatches(paragraphs, 'links', { text: '' })).toEqual([])
    expect(invalidPair('links', 'broken separator')).toBe(true)
    expect(invalidPair('links', { text: 'API', url: 'javascript:alert(1)' })).toBe(true)
    expect(invalidPair('links', { text: 'API', url: 'https://docs.example' })).toBe(false)
  })
  it('keeps a request for complete work history independent of résumé length and selection mode', () => {
    for (const method of ['direct', 'compose', 'adjust']) {
      const job = { material_revision: 'current' }
      const form = { method, pages: 1, capacity: 1, choices: {} }
      expect(planBody(job, form)).not.toHaveProperty('complete_history')
      expect(planBody(job, { ...form, completeHistory: true })).toMatchObject({ method, complete_history: true })
    }
  })
})
