import { describe, expect, it } from 'vitest'
import { t as T } from '../src/i18n/catalog'
import { activeRounds, eventInputs, mainRound, roundMatchesDates, roundMatchesTiming, roundState } from '../src/recruitment'

describe('recruitment progress', () => {
  it('selects the server-ranked round and leaves the alternatives available', () => {
    const rounds = [{ id: 5 }, { id: 12 }, { id: 10 }]
    const application = { recruitment: { rounds, active_round_ids: [5, 10], primary_round_id: 10 } }
    expect(mainRound(application)).toBe(rounds[2])
    expect(activeRounds(application)).toEqual([rounds[0], rounds[2]])
  })
  it('matches any dated event within the calendar day or next seven days, excluding cancelled events', () => {
    const today = '2028-02-28'
    const round = { events: [
      { start_at: '2028-02-28T10:00', status: 'cancelled' },
      { due_at: '2028-03-05T11:00', status: 'scheduled' },
    ] }
    expect(roundMatchesDates(round, 'today', today)).toBe(false)
    expect(roundMatchesDates(round, 'pastWeek', today)).toBe(true)
    expect(roundMatchesDates({ events: [round.events[0]] }, 'dateUnknown', today)).toBe(true)
    expect(roundMatchesDates({ events: [{ due_at: '2028-03-06T11:00', status: 'scheduled' }] }, 'pastWeek', today)).toBe(false)
  })
  it('shows a past meeting as unconfirmed, and completion with a separate outcome', () => {
    const unconfirmed = { execution_status: 'scheduled', temporal_status: 'past_scheduled_time', outcome: 'unknown' }
    const completed = { execution_status: 'completed', temporal_status: null, outcome: 'pending_feedback' }
    expect(roundMatchesTiming(unconfirmed, 'completion_unconfirmed')).toBe(true)
    expect(roundState(unconfirmed)).toBe(T('recruitment.time.past_scheduled_time') + ' · ' + T('recruitment.time.completion_unconfirmed'))
    expect(roundMatchesTiming(completed, 'completion_unconfirmed')).toBe(false)
    expect(roundState(completed)).toBe(T('recruitment.state.completed') + ' · ' + T('recruitment.outcome.pending_feedback'))
  })
})

describe('recruitment event editor', () => {
  it('loads the start and end from the original zone together', () => {
    const event = {
      start_at: '2026-11-10T03:30:00', end_at: '2026-11-10T04:30:00', timezone: 'America/Los_Angeles',
      input_start_at: '2026-11-09T11:30:00', input_end_at: '2026-11-09T12:30:00', input_timezone: 'America/Los_Angeles',
    }
    expect(eventInputs(event)).toEqual({ start: '2026-11-09T11:30', end: '2026-11-09T12:30', due: '', timezone: 'America/Los_Angeles' })
  })
  it('uses the application clock when no safe original input time is available', () => {
    const event = { due_at: '2026-11-10T03:30:00', timezone: 'America/Los_Angeles' }
    expect(eventInputs(event)).toEqual({ start: '', end: '', due: '2026-11-10T03:30', timezone: '' })
    expect(eventInputs(null)).toEqual({ start: '', end: '', due: '', timezone: '' })
  })
})
