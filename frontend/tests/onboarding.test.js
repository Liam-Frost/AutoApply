import { describe, expect, it, vi } from 'vitest'
import { editableGroup, editGroup, groupValues, latestRequest, recommendations, validGroups, words } from '../src/onboarding'

const field = { key: 'software', name: 'Software', roles: ['developer'], not: ['finance'] }

describe('editable search rules', () => {
  it('starts from actual values, even a deliberate empty value', () => {
    const g = editableGroup(field, { title_role_any: [], title_none: [] })
    expect(groupValues([g])[0]).toMatchObject({ id: 'software', title_role_any: [], title_none: [] })
    expect(words('one,  two，three\none')).toEqual(['one', 'two', 'three'])
  })
  it('fills defaults only while role words belong to the template', () => {
    const g = editableGroup(field)
    editGroup(g, 'targets', 'Security engineer', field)
    expect(words(g.title_role_any)).toEqual(['security engineer', 'security', 'engineer', 'developer'])
    editGroup(g, 'title_role_any', '', field)
    editGroup(g, 'targets', 'Other', field)
    expect(g.title_role_any).toBe('')
    expect(g.origins.title_role_any).toBe('empty')
    editGroup(g, 'title_none', 'sales', field)
    expect(groupValues([g])[0].title_none).toEqual(['sales'])
    expect(validGroups([])).toBe(false)
    expect(validGroups([g, { field: 'other', targets: ' , ' }])).toBe(false)
  })
  it('uses all selected fields and current regions, showing a shared source once', () => {
    const both = { name: 'A', fields: ['software', 'business'], regions: ['CA'] }
    const one = { name: 'B', fields: ['software'], regions: ['US'] }
    const chosen = [{ field: 'software' }, { field: 'business' }]
    expect(recommendations([one, both], chosen, ['CA']).map(e => e.matched)).toEqual([chosen, [chosen[0]]])
    expect(recommendations([one, both], [chosen[0]], ['US'])[0].name).toBe('B')
  })
  it('discards responses to superseded requests, even if cancellation is ignored', async () => {
    let finish
    const saved = vi.fn()
    const failures = vi.fn()
    const loader = latestRequest()
    const first = loader.run(() => new Promise(resolve => { finish = resolve }), saved, failures)
    await loader.run(async () => 'new', saved, failures)
    finish('old')
    await first
    expect(saved.mock.calls).toEqual([['new']])
    expect(failures).not.toHaveBeenCalled()
  })
  it('times out one request without cancelling a separate test', async () => {
    vi.useFakeTimers()
    try {
      const failed = vi.fn()
      const accepted = vi.fn()
      const slow = latestRequest().run(signal => new Promise((resolve, reject) => signal.addEventListener('abort', reject)), accepted, failed)
      await latestRequest().run(async () => 'ok', accepted, failed)
      await vi.advanceTimersByTimeAsync(30000)
      await slow
      expect(accepted.mock.calls).toEqual([['ok']])
      expect(failed).toHaveBeenCalledOnce()
    } finally { vi.useRealTimers() }
  })
})
