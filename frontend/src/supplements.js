export const kinds = ['proof', 'history', 'portfolio', 'link', 'official', 'other']
export const levels = ['required', 'conditional', 'optional', 'unknown']

export const ready = item => !item.error && !item.building && !item.preview &&
  !!(item.choice || item.url || item.skip || item.level === 'optional')
export const canPrepare = sheet => !sheet.locked && !sheet.posting_changed &&
  ['waiting', 'check'].includes(sheet.phase) && !sheet.questions.length && sheet.items.every(ready)

export const canGenerate = item => ['history', 'portfolio'].includes(item.kind) &&
  (!item.formats.length || item.formats.includes('pdf'))

export function draftText(history, selected) {
  return history.filter(x => selected.includes(x.id)).map(x => x.text.trim()).join('\n\n')
}


export const canCombine = item => item.kind === 'other' &&
  (!item.formats.length || item.formats.includes('pdf'))
