import { expect, test } from 'vitest'
import { canGenerate, canPrepare, draftText } from '../src/supplements'

test('approval of the individual document precedes handoff', () => {
  const waiting = { phase: 'waiting', questions: [] }
  const chosen = { level: 'required', choice: { version_id: 1 } }
  expect(canPrepare({ ...waiting, items: [chosen] })).toBe(true)
  for (const item of [{ preview: {} }, { building: 23 }, { error: 'stale' }]) {
    expect(canPrepare({ ...waiting, items: [{ ...chosen, ...item }] })).toBe(false)
  }
  expect(canPrepare({ ...waiting, items: [chosen], questions: [{ pdf: {} }] })).toBe(false)
  expect(canPrepare({ ...waiting, items: [{ level: 'unknown' }] })).toBe(false)
  expect(canPrepare({ ...waiting, items: [{ skip: true, level: 'conditional' }] })).toBe(true)
})

test('drafts use selected facts only and certificates have no generator', () => {
  for (const kind of ['proof', 'official', 'link']) expect(canGenerate({ kind })).toBe(false)
  expect(canGenerate({ kind: 'history', formats: ['pdf'] })).toBe(true)
  expect(draftText([{ id: 2, text: 'Keep' }, { id: 1, text: 'Omit' }], [2])).toBe('Keep')
})


test('unclassified requests do not accept an authored document', () => {
  expect(canGenerate({ kind: 'other', formats: [] })).toBe(false)
})
