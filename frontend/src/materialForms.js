// A TeX project is an editable input. The file itself is never a submission.
export function uploadKind(name, purpose = '') {
  if ((!purpose && /\.docx$/i.test(name)) || ((!purpose || purpose === 'resume_site') && /\.(?:tex|zip)$/i.test(name))) return 'resume_docx'
  return purpose || 'resume_site'
}

import { requestId } from './onboarding'

export const materials = ['finished', 'source', 'template', 'example', 'scan', 'reviewed']
export const channels = ['web', 'portal', 'mail']
export const methods = ['direct', 'adjust', 'compose']
export const versioned = (revision, body = {}) => ({ ...body, expected_revision: revision, request_id: requestId() })
export const selectedFacts = (snapshot, choices, applicationId) => versioned(snapshot.revision, {
  items: snapshot.items.filter(row => choices[row.key]).map(({ key, source_revision, revision }) => ({
    key, source_revision, revision, scope: choices[key], ...(choices[key] === 'once' ? { application_id: applicationId } : {}),
  })),
})

export function planBody(job, form, applicationId) {
  const options = { method: form.method, direction: job.directions?.selected_id || '', channel: form.channel, language: form.language }
  if (form.version) options.version_id = Number(form.version)
  if (form.completeHistory) options.complete_history = true
  if (form.method !== 'direct') Object.assign(options, { pages: Number(form.pages), instructions: form.instructions })
  if (applicationId) options.application_id = applicationId
  if (form.method === 'compose') {
    options.capacity = Number(form.capacity)
    for (const flag of ['locked', 'excluded']) options[flag] = Object.keys(form.choices).filter(key => form.choices[key] === flag)
  }
  return versioned(job.material_revision, options)
}

export function letterMatches(fields, kind, item) {
  const needle = kind === 'bold_terms' ? item : item?.[kind === 'links' ? 'text' : 'find']
  if (typeof needle !== 'string' || !needle.trim()) return []
  const matches = []
  for (const line of kind === 'replace' ? [2, 3, 20] : [12, 14, 16, 18]) {
    const text = fields?.[line] || ''
    let at = text.indexOf(needle)
    while (at >= 0) {
      matches.push({ line, at, before: text, after: kind === 'replace' ? text.replaceAll(needle, () => item.with || '') : text })
      if (kind === 'bold_terms') break
      at = text.indexOf(needle, at + needle.length)
    }
  }
  return matches
}

export function invalidPair(kind, row) {
  if (kind === 'bold_terms') return typeof row !== 'string' || !row.trim()
  if (kind === 'replace') return !row?.find?.trim() || !row?.with?.trim()
  if (!row?.text?.trim() || !row?.url || /\s/.test(row.url)) return true
  try {
    const url = new URL(row.url)
    return url.protocol === 'mailto:' ? !/^[^@?#]+@[^@?#]+$/.test(url.pathname) : !['https:', 'http:'].includes(url.protocol) || !!url.username
  } catch { return true }
}
