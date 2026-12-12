import { requestId } from './onboarding'
import { t as T } from './i18n/catalog'

// Capture the record that was displayed. Never fetch a replacement to complete the same action.
export const reviewed = (row) => ({
  expected_revision: row.revision ?? row.expected_revision,
  manifest_id: row.manifest_id,
  digest: row.digest,
})
export const reviewRequest = (row, fields = {}) => ({ ...fields, ...reviewed(row), request_id: requestId() })
export const reviewBatch = (action, rows) => ({
  action, request_id: requestId(),
  items: rows.map((row) => ({ application_id: row.application_id ?? row.id, draft_id: row.draft_id, ...reviewed(row) })),
})

export function reviewReason(code) {
  if (code === 'outcome_unknown' || code === 'sending') return T('deliveryReview.unknown')
  if (code === 'facts_changed' || code === 'profile_changed') return T('deliveryReview.factsChanged')
  if (code === 'consent_changed' || code === 'manual_only') return T('deliveryReview.consentChanged')
  if (code === 'unanswered') return T('application.answerFirst')
  if (code === 'revision_requested') return T('deliveryReview.prepareAgain')
  if (code === 'material_revoked' || code === 'material_missing' || code === 'material_changed' || code === 'unverified_attachment' || code === 'ambiguous_attachment') return T('deliveryReview.fileChanged')
  return T('deliveryReview.stale')
}

export async function reviewAction(action) {
  try {
    return await action()
  } catch (e) {
    if ([409, 428].includes(e.status) && /^[a-z_]+$/.test(e.message)) {
      e.reason = e.message
      e.message = reviewReason(e.reason)
    }
    throw e
  }
}
