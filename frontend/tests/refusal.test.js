// What the server refused is said in words: a refusal code never reaches the screen.
import { describe, expect, it } from 'vitest'
import { refusal } from '../src/ui.js'
import { t } from '../src/i18n/catalog'
import en from '../src/locales/en.json'

describe('refusal', () => {
  it('turns every code of the table into its sentence', () => {
    for (const code of Object.keys(en.refusal)) {
      const said = refusal(code)
      expect(said).toBe(t('refusal.' + code))
      expect(said).not.toMatch(/^[a-z0-9_]+$/)
    }
  })
  it('never shows a code it has no sentence for, and leaves sentences and single words as they came', () => {
    expect(refusal('some_new_code')).toBe(t('common.failed'))
    expect(refusal('The draft is not approved')).toBe('The draft is not approved')
    expect(refusal('refused')).toBe('refused')
  })
})
