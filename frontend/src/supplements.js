export const kinds = ['resume', 'proof', 'history', 'portfolio', 'link', 'official', 'other']
export const levels = ['required', 'conditional', 'optional', 'unknown']

export const ready = item => !item.error && !item.building && !item.preview &&
  !!(item.choice || item.url || item.skip || item.level === 'optional')
export const canPrepare = sheet => !sheet.locked && !sheet.posting_changed &&
  ['waiting', 'check'].includes(sheet.phase) && !sheet.questions.length && sheet.items.every(ready)

// The agent writes these from the applicant's profile and résumé (a transcript, a proof or a reference letter: never).
export const canGenerate = item => ['history', 'portfolio', 'other'].includes(item.kind) &&
  (!item.formats.length || item.formats.includes('pdf'))
