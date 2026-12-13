import { describe, expect, it } from 'vitest'
import { applicationNotices, calendarLink, eventDate, reviewLink, reviewReason } from '../src/recruitment'
import { t } from '../src/i18n/catalog'

describe('reviewing unconfirmed recruitment mail', () => {
  it('shows a booked interview as a calendar link and keeps unrelated requests', () => {
    const meeting = { id: 10, kind: 'interview', status: 'scheduled', start_at: '2032-04-02T00:30', end_at: '2032-04-02T01:00' }
    const result = applicationNotices({ cards: [{ id: 10 }, { id: 12 }], recruitment: {
      active_round_ids: [3], rounds: [{ id: 3, events: [meeting, { ...meeting, id: 11, status: 'cancelled' }] }],
    } })
    expect(result.cards).toEqual([{ id: 12 }])
    expect(result.meetings).toEqual([meeting])
    expect(eventDate(meeting)).toContain('30')
    expect(calendarLink(meeting)).toEqual({ path: '/calendar', query: { date: '2032-04-02', item: 'todo:10' } })
  })
  it('opens the queue from the list and the specific unresolved message from the mail tab', () => {
    const application = { id: 7 }
    expect(reviewLink(application)).toEqual({ path: '/applications/7', hash: '#pipeline', query: { review: 'first' } })
    expect(reviewLink(application, { id: 21, reason: 'manual_conflict' }).query).toEqual({ review: '21' })
  })

  it.each([
    ['manual_conflict', 'manual'], ['closed_round', 'closed'], ['ambiguous_schedule', 'session'],
    ['uncertain_chronology', 'order'], ['unidentified_round', 'round'], ['insufficient_evidence', 'evidence'],
    ['conflicting_identity', 'conflict'], ['unknown_round_type', 'round'],
  ])('explains %s in the interface language', (reason, label) => {
    const key = 'recruitment.review.' + label
    expect(reviewReason(reason)).toBe(t(key))
    expect(reviewReason(reason)).not.toBe(key)
  })
})
