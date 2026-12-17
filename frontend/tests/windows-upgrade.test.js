import { expect, it } from 'vitest'
import { updateState } from '../src/updatestate.js'

it('offers an in-app retry if a runtime check fails', () => {
  for (const error of ['windows-installer-required', 'runtime-invalid']) {
    const s = updateState({ current: '2.2.0', latest: '2.3.0', newer: true, kind: 'managed', status: 'failed', error })
    expect(s.actions.find(a => a.id === 'retry')?.does).toBe('prepare')
  }
})

it('keeps the exact overnight window while ready', () => {
  const window = { from: '23:59', to: '00:00' }
  const s = updateState({ current: '2.2.0', latest: '2.3.0', newer: true, kind: 'managed', status: 'ready',
    staged: '2.3.0', staged_release: { name: '2.3.0', version: '2.3.0' }, mode: 'auto', window })
  expect(s.id).toBe('ready')
  expect(s.policy.window).toEqual(window)
})
