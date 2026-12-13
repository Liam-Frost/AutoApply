import { addDays, at, dayKey, iso, parseDay } from './calendar'
import { clockOf, dateOf, dateTimeOf } from './i18n/format'
import { t as T } from './i18n/catalog'

export const ROUND_TYPES = [
  'online_assessment', 'video_assessment', 'recruiter_screening', 'technical_interview',
  'behavioral_interview', 'hiring_manager_interview', 'system_design_interview', 'case_interview',
  'panel_interview', 'portfolio_review', 'final_interview', 'team_matching', 'background_check',
  'reference_check', 'offer_discussion', 'interview', 'other',
]
export const ROUND_STATES = ['unknown', 'invited', 'awaiting_scheduling', 'scheduled', 'pending', 'in_progress', 'completed', 'cancelled', 'missed']
export const ROUND_OUTCOMES = ['unknown', 'pending_feedback', 'passed', 'failed', 'not_applicable']
export const ROUND_TIMES = ['upcoming', 'due_soon', 'overdue', 'past_scheduled_time', 'completion_unconfirmed']

// Calendar times are on the applicant's wall clock. Only use the original zone with the matching input times.
export function eventInputs(event) {
  const original = event?.input_start_at || event?.input_due_at
  const input = (value) => value?.replace(' ', 'T').slice(0, 16) || ''
  return {
    start: input(original ? event.input_start_at : event?.start_at),
    end: input(original ? event.input_end_at : event?.end_at),
    due: input(original ? event.input_due_at : event?.due_at),
    timezone: original ? event.input_timezone || '' : '',
  }
}

export function roundMatchesDates(round, range, today = iso(new Date())) {
  const dates = round.events.filter((event) => !['cancelled', 'dismissed', 'superseded'].includes(event.status))
    .map((event) => (event.start_at || event.due_at || '').slice(0, 10)).filter(Boolean)
  if (range === 'dateUnknown') return !dates.length
  if (range === 'overdue') return round.temporal_status === 'overdue'
  if (range === 'today') return dates.includes(today)
  const nextWeek = iso(addDays(parseDay(today), 7))
  return dates.some((day) => day >= today && day < nextWeek)
}

export const activeRounds = (application) => {
  const recruitment = application.recruitment
  if (!recruitment) return []
  const ids = new Set(recruitment.active_round_ids)
  return recruitment.rounds.filter((r) => ids.has(r.id))
}
export const mainRound = (application) => application.recruitment?.rounds.find((r) => r.id === application.recruitment.primary_round_id)
export const roundName = (round) => [
  T('recruitment.type.' + round.type),
  round.round_number ? T('recruitment.number', { n: round.round_number }) : '',
  round.name,
].filter(Boolean).join(' · ')
export const roundMatchesTiming = (round, timing) => round.temporal_status === timing
  || (timing === 'completion_unconfirmed' && ['overdue', 'past_scheduled_time'].includes(round.temporal_status))
export const deadlineStatus = (deadline) => deadline?.status === 'conflict' ? T('recruitment.state.deadline_conflict')
  : deadline?.status === 'candidate' ? T('recruitment.state.deadline_candidate') : ''
export function roundState(round) {
  const labels = []
  const unconfirmed = roundMatchesTiming(round, 'completion_unconfirmed')
  if (round.assessment_availability === 'expired') labels.push(T('recruitment.state.expired'))
  else if (!unconfirmed) labels.push(T('recruitment.state.' + round.execution_status))
  const deadline = deadlineStatus(round.deadline)
  if (deadline) labels.push(deadline)
  if (round.temporal_status) labels.push(T('recruitment.time.' + round.temporal_status))
  if (unconfirmed && round.temporal_status !== 'completion_unconfirmed') labels.push(T('recruitment.time.completion_unconfirmed'))
  if (!['unknown', 'not_applicable'].includes(round.outcome)) labels.push(T('recruitment.outcome.' + round.outcome))
  return labels.join(' · ')
}
export const actionName = (action) => action ? T('recruitment.action.' + action.type) : ''
export const nextAction = (application) => application.recruitment?.actions[0]
export function applicationNotices(application) {
  // Scheduled follow-ups still own their alarms, but no longer ask the user to book a slot.
  const meetings = activeRounds(application).flatMap(round => round.events || [])
    .filter(event => event.kind === 'interview' && event.start_at && event.status === 'scheduled')
    .sort((a, b) => a.start_at.localeCompare(b.start_at))
  const ids = new Set(meetings.map(event => event.id))
  return { meetings, cards: application.cards.filter(card => !ids.has(card.id)) }
}
export function eventDate(event) {
  const start = at({ start: event.start_at || event.due_at })
  if (!Number.isFinite(start.getTime())) return ''
  if (event.all_day) return T('calendar.allDayOn', { day: dateOf(start) })
  const end = at({ start: event.end_at })
  return end > start && end.toDateString() === start.toDateString()
    ? T('time.dayAt', { day: dateOf(start), time: T('calendar.clockRange', { from: clockOf(start), to: clockOf(end) }) })
    : dateTimeOf(start)
}
export const calendarLink = (event) => ({ path: '/calendar', query: { date: dayKey({ start: event.start_at || event.due_at }), item: 'todo:' + event.id } })
export const reviewLink = (application, review = null) => ({
  path: '/applications/' + application.id, hash: '#pipeline',
  query: { review: review ? String(review.id) : 'first' },
})
export function reviewReason(reason) {
  switch (reason) {
    case 'confirm_rejection': return T('recruitment.review.confirm')
    case 'unverified_quote':
    case 'incomplete_quote': return T('recruitment.review.quote')
    case 'unclear_scope': return T('recruitment.review.scope')
    case 'other_decision': return T('recruitment.review.other')
    case 'decision_conflict': return T('recruitment.review.mixed')
    case 'ambiguous_application': return T('recruitment.review.application')
    case 'before_submission':
    case 'application_conflict':
    case 'already_rejected': return T('recruitment.review.status')
    case 'newer_fact': return T('recruitment.review.newer')
    case 'manual_conflict': return T('recruitment.review.manual')
    case 'closed_round': return T('recruitment.review.closed')
    case 'uncertain_chronology': return T('recruitment.review.order')
    case 'ambiguous_schedule':
    case 'unidentified_schedule': return T('recruitment.review.session')
    case 'insufficient_evidence':
    case 'unknown_cancellation_scope': return T('recruitment.review.evidence')
    case 'conflicting_identity':
    case 'conflicting_state': return T('recruitment.review.conflict')
    default: return T('recruitment.review.round')
  }
}
export const pipelineLink = (application, action = null) => ({
  path: '/applications/' + application.id, hash: '#pipeline',
  query: action?.round_id ? { round: String(action.round_id) } : {},
})
export const roundVisual = (round) => {
  if (['video_assessment', 'online_assessment'].includes(round.type)) return 'ev-assessment'
  if (round.type === 'offer_discussion') return 'ev-offer'
  if (round.type.includes('interview') || ['recruiter_screening', 'portfolio_review'].includes(round.type)) return 'ev-interview'
  return ''
}
