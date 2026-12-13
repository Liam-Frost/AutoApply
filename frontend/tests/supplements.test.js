import { expect, test } from 'vitest'
import { canGenerate, canPrepare } from '../src/supplements'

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

test('the agent writes requested documents and never one only an issuer can produce', () => {
  for (const kind of ['proof', 'official', 'link']) expect(canGenerate({ kind, formats: [] })).toBe(false)
  expect(canGenerate({ kind: 'history', formats: ['pdf'] })).toBe(true)
  expect(canGenerate({ kind: 'portfolio', formats: [] })).toBe(true)
  expect(canGenerate({ kind: 'history', formats: ['docx'] })).toBe(false)
})


test('a statement or another requested document is written by the agent too', () => {
  expect(canGenerate({ kind: 'other', formats: [] })).toBe(true)
})
