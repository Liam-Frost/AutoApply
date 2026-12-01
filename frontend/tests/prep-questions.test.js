// What a practice question decides (src/prep/questions/logic.js): when an answer can be sent, the "most / least" grid's
// rule, moving a ranking, the mock's clock from the server's deadline, the summary of a finished practice, and what of
// a draft is saved and sent.
import { describe, expect, it } from 'vitest'
import {
  atMoment, clockTone, crossed, draftsToSave, SAVE_AT, sendsBeforeFinish, sessionOf, showsAssist, emptyResponse, evalState, forSubmit, isComplete, langKey, moveItem, optionVerdict, positionsRight, same,
  secondsLeft, sjtPick, skewFromLeft, skewOf, starText, startingResponse, stateOf, summarise, switchLanguage, viewOf, wordCount,
} from '../src/prep/questions/logic.js'

const opts = { options: [{ id: 'a', text: 'A' }, { id: 'b', text: 'B' }, { id: 'c', text: 'C' }] }

describe('when an answer can be sent', () => {
  it('a choice needs one; several need as many as asked', () => {
    expect(isComplete('single_choice', { choice: '' }, opts)).toBe(false)
    expect(isComplete('single_choice', { choice: 'b' }, opts)).toBe(true)
    expect(isComplete('multiple_choice', { choices: [] }, opts)).toBe(false)
    expect(isComplete('multiple_choice', { choices: ['a'] }, opts)).toBe(true)
    expect(isComplete('multiple_choice', { choices: ['a'] }, { ...opts, min: 2 })).toBe(false)
    expect(isComplete('multiple_choice', { choices: ['a', 'b', 'c'] }, { ...opts, max: 2 })).toBe(false)
  })
  it('an SJT needs two different responses; asked for an order, every one once', () => {
    expect(isComplete('sjt', { most: 'a', least: '' }, opts)).toBe(false)
    expect(isComplete('sjt', { most: 'a', least: 'a' }, opts)).toBe(false)
    expect(isComplete('sjt', { most: 'a', least: 'c' }, opts)).toBe(true)
    const rank = { ...opts, ask: 'rank' }
    expect(isComplete('sjt', { order: ['a', 'b'] }, rank)).toBe(false)
    expect(isComplete('sjt', { order: ['c', 'a', 'b'] }, rank)).toBe(true)
    expect(isComplete('ranking', emptyResponse('ranking', opts), opts)).toBe(true)      // the given order is an answer too
  })
  it('code must be more than the starter; SQL and words must not be blank; a video answer may be given aloud', () => {
    const p = { languages: ['python'], starter: { python: 'def f():\n    pass' } }
    expect(isComplete('coding', emptyResponse('coding', p), p)).toBe(false)
    expect(isComplete('coding', { language: 'python', code: 'def f():\n    return 1' }, p)).toBe(true)
    expect(isComplete('sql', { query: '  ' })).toBe(false)
    expect(isComplete('sql', { query: 'SELECT 1' })).toBe(true)
    for (const t of ['tech_qa', 'behavioral', 'project_deep_dive', 'system_design', 'case', 'open', 'something_new']) {
      expect(isComplete(t, { text: ' ' })).toBe(false)
      expect(isComplete(t, { text: 'An answer' })).toBe(true)
    }
    expect(isComplete('video', { text: '', aloud: false })).toBe(false)
    expect(isComplete('video', { text: '', aloud: true })).toBe(true)
  })
  it('an empty answer of each type is the right shape', () => {
    expect(emptyResponse('single_choice')).toEqual({ choice: '' })
    expect(emptyResponse('multiple_choice')).toEqual({ choices: [] })
    expect(emptyResponse('sjt', opts)).toEqual({ most: '', least: '' })
    expect(emptyResponse('sjt', { ...opts, ask: 'rank' })).toEqual({ order: ['a', 'b', 'c'] })
    expect(emptyResponse('coding', { languages: ['java', 'python'], starter: { java: 'class S {}' } })).toEqual({ language: 'java', code: 'class S {}' })
    expect(emptyResponse('sql')).toEqual({ query: '' })
    expect(emptyResponse('case')).toEqual({ text: '' })
    expect(viewOf('sjt', { ask: 'rank' })).toBe('ranking')
    expect(viewOf('mystery')).toBe('open')
  })
})

describe('the most / least effective grid', () => {
  it('one response cannot be both: choosing it in one column clears the other', () => {
    let r = sjtPick({ most: '', least: '' }, 'a', 'most')
    expect(r).toEqual({ most: 'a', least: '' })
    r = sjtPick(r, 'b', 'least')
    expect(r).toEqual({ most: 'a', least: 'b' })
    r = sjtPick(r, 'a', 'least')
    expect(r).toEqual({ most: '', least: 'a' })
    r = sjtPick(r, 'a', 'most')
    expect(r).toEqual({ most: 'a', least: '' })
  })
})

describe('a ranking', () => {
  it('moves one item and leaves the old order alone; the ends hold', () => {
    const o = ['a', 'b', 'c', 'd']
    expect(moveItem(o, 0, 2)).toEqual(['b', 'c', 'a', 'd'])
    expect(moveItem(o, 3, 0)).toEqual(['d', 'a', 'b', 'c'])
    expect(moveItem(o, 1, -5)).toEqual(['b', 'a', 'c', 'd'])
    expect(moveItem(o, 1, 99)).toEqual(['a', 'c', 'd', 'b'])
    expect(moveItem(o, 7, 0)).toEqual(o)
    expect(o).toEqual(['a', 'b', 'c', 'd'])
  })
  it('counts the positions that match the reference', () => {
    expect(positionsRight(['a', 'b', 'c'], ['a', 'c', 'b'])).toBe(1)
    expect(positionsRight(['a', 'b', 'c'], ['a', 'b', 'c'])).toBe(3)
  })
})

describe('options after the solution', () => {
  it('says right, wrong and missed', () => {
    expect(optionVerdict('single_choice', 'a', { correct: 'a' }, { choice: 'a' })).toBe('right')
    expect(optionVerdict('single_choice', 'b', { correct: 'a' }, { choice: 'b' })).toBe('wrong')
    expect(optionVerdict('single_choice', 'a', { correct: 'a' }, { choice: 'b' })).toBe('missed')
    expect(optionVerdict('multiple_choice', 'c', { correct: ['a', 'c'] }, { choices: ['a'] })).toBe('missed')
    expect(optionVerdict('single_choice', 'a', null, { choice: 'a' })).toBe('')
  })
})

describe('the mock clock', () => {
  const deadline = '2026-12-01T10:30:00'      // UTC, as the server writes it
  const at = Date.UTC(2026, 11, 1, 10, 0, 0)
  it('counts from the deadline, never below nought; no deadline, no clock', () => {
    expect(secondsLeft(deadline, at)).toBe(1800)
    expect(secondsLeft(deadline, at + 1799500)).toBe(1)
    expect(secondsLeft(deadline, at + 3600000)).toBe(0)
    expect(secondsLeft(null, at)).toBe(null)
  })
  it('corrects for a browser clock that is off the server’s', () => {
    const skew = skewOf('2026-12-01T10:00:00', at - 120000)      // this browser is two minutes behind
    expect(skew).toBe(120000)
    expect(secondsLeft(deadline, at - 120000, skew)).toBe(1800)
    expect(skewOf(undefined, at)).toBe(0)
    // (from the seconds the server said were left: it read 1800 s left while this browser said two minutes earlier)
    expect(skewFromLeft('2026-12-01T10:30:00+00:00', 1800, at - 120000)).toBe(120000)
    expect(skewFromLeft(null, 10, at)).toBe(0)
  })
  it('warns at five minutes and at one, once each, and says when time is up', () => {
    expect(clockTone(301)).toBe('')
    expect(clockTone(300)).toBe('warn')
    expect(clockTone(60)).toBe('bad')
    expect(crossed(301, 300)).toBe(300)
    expect(crossed(300, 299)).toBe(null)
    expect(crossed(61, 58)).toBe(60)
    expect(crossed(400, 0)).toBe(0)       // (a page that slept past both still finishes)
    expect(crossed(null, 200)).toBe(null)
  })
})

describe('the result', () => {
  const questions = [
    { id: 1, qtype: 'single_choice', payload: opts }, { id: 2, qtype: 'sjt', payload: opts }, { id: 3, qtype: 'ranking', payload: opts },
    { id: 4, qtype: 'behavioral', payload: {} }, { id: 5, qtype: 'coding', payload: {} },
  ]
  const attempts = {
    1: { id: 11, score: { points: 1, max: 1, correct: true } },
    2: { id: 12, score: { points: 1, max: 2, correct: false } },
    4: { id: 14, evaluation: { by: 'model', summary: 'ok' } },
    5: { id: 15, evaluating_task: 9 },
  }
  const practice = { started_at: '2026-12-01T10:00:00', finished_at: '2026-12-01T10:12:30', result: null }
  it('scores only the questions with a fixed answer and lists the others apart', () => {
    const s = summarise(practice, questions, attempts)
    expect(s.answered).toBe(4)
    expect(s.total).toBe(5)
    expect(s.points).toBe(2)
    expect(s.maxPoints).toBe(1 + 2 + 3)          // the unanswered ranking counts what it was worth
    expect(s.scored).toBe(3)
    expect(s.wrong).toEqual([2])
    expect(s.seconds).toBe(750)
    expect(s.reviewed.map((x) => [x.q.id, x.state])).toEqual([[4, 'done'], [5, 'waiting']])
  })
  it('takes the server’s figures where it gives them', () => {
    const s = summarise({ ...practice, result: { answered: 4, total: 5, points: 3, max_points: 6, scored: 3, seconds: 700, wrong: ['2', 3], weak: ['SQL'] } }, questions, attempts)
    expect([s.points, s.maxPoints, s.seconds, s.wrong, s.weak]).toEqual([3, 6, 700, [2, 3], ['SQL']])
  })
  it('knows where an evaluation stands', () => {
    expect(evalState(null)).toBe('none')
    expect(evalState({ evaluation: { by: 'self' } })).toBe('none')
    expect(evalState({ evaluation_error: 'quota' })).toBe('failed')
  })
})

describe('drafts', () => {
  const qs = [{ id: 7, qtype: 'single_choice', payload: opts }, { id: 8, qtype: 'case', payload: {} }, { id: 9, qtype: 'sql', payload: {} }]
  it('saves every answer by the question’s id as text, as a copy; one back to nothing as null (the server drops it)', () => {
    const responses = { 7: { choice: 'a' }, 8: { text: '' }, 9: { query: 'SELECT 1' } }
    const d = draftsToSave(responses, qs)
    expect(d).toEqual({ 7: { choice: 'a' }, 8: null, 9: { query: 'SELECT 1' } })
    expect(Object.keys(d)).toEqual(['7', '8', '9'])
    responses[7].choice = 'b'
    expect(d['7'].choice).toBe('a')
  })
  it('a question starts from its draft, else its last answer, else empty', () => {
    expect(startingResponse(qs[0], { 7: { choice: 'c' } }, { response: { choice: 'a' } })).toEqual({ choice: 'c' })
    expect(startingResponse(qs[0], {}, { response: { choice: 'a' } })).toEqual({ choice: 'a' })
    expect(startingResponse(qs[1], {}, null)).toEqual({ text: '' })
  })
  it('sends the answer as the server takes it: the code of other languages stays in the draft', () => {
    const p = { languages: ['python', 'java'], starter: { python: '# py', java: '// java' } }
    let r = { language: 'python', code: 'print(1)' }
    r = switchLanguage(r, 'java', p)
    expect(r).toEqual({ language: 'java', code: '// java', codes: { python: 'print(1)' } })
    r = switchLanguage({ ...r, code: 'class A {}' }, 'python', p)
    expect(r.code).toBe('print(1)')
    expect(r.codes.java).toBe('class A {}')
    expect(forSubmit('coding', r)).toEqual({ language: 'python', code: 'print(1)' })
    expect(forSubmit('behavioral', { text: 'x', star: { s: '', t: '', a: '', r: '' } })).toEqual({ text: 'x' })
    expect(forSubmit('behavioral', { text: 'x', star: { s: 'S', t: '', a: '', r: '' } }).star.s).toBe('S')
  })
  it('compares answers whatever the order of their keys', () => {
    expect(same({ most: 'a', least: 'b' }, { least: 'b', most: 'a' })).toBe(true)
    expect(same({ order: ['a', 'b'] }, { order: ['b', 'a'] })).toBe(false)
  })
  it('counts words, a CJK character as one', () => {
    expect(wordCount('I fixed the report, then checked it.')).toBe(7)
    expect(wordCount('我修复了报表')).toBe(6)
    expect(wordCount('用 SQL 查询')).toBe(4)
    expect(wordCount('  ')).toBe(0)
  })
  it('composes a STAR answer from its parts, empty parts left out', () => {
    expect(starText({ s: 'At X', t: '', a: 'I did Y', r: '' }, { s: 'Situation', t: 'Task', a: 'Action', r: 'Result' })).toBe('Situation: At X\n\nAction: I did Y')
  })
})

describe('the navigator', () => {
  const q = { id: 1, qtype: 'single_choice', payload: opts }
  it('says correct or wrong only where it may be shown', () => {
    const attempt = { score: { correct: false } }
    expect(stateOf(q, { response: { choice: 'a' }, attempt, reveal: true })).toBe('wrong')
    expect(stateOf(q, { response: { choice: 'a' }, attempt, reveal: false })).toBe('answered')
    expect(stateOf(q, { response: { choice: 'a' }, attempt: null })).toBe('draft')
    expect(stateOf(q, { response: { choice: '' }, attempt: null })).toBe('unanswered')
  })
  it('finds the editor’s language for the names questions use', () => {
    expect(['Python 3', 'java', 'JS', 'C++', 'cpp', 'PostgreSQL', 'go'].map(langKey)).toEqual(['python', 'java', 'javascript', 'cpp', 'cpp', 'sql', ''])
  })
})

describe('the end of a mock and what it shows before it', () => {
  it('saves the drafts a few seconds before the end and at nought only finishes (an answer after the deadline is refused)', () => {
    expect(crossed(12, 9)).toBe(SAVE_AT)
    expect(atMoment(crossed(12, 9))).toBe('save')
    expect(atMoment(crossed(1, 0))).toBe('finish')
    expect(atMoment(crossed(61, 60))).toBe('warn')
    expect(sendsBeforeFinish(true)).toBe(false)
    expect(sendsBeforeFinish(false)).toBe(true)
  })
  it('shows no help in a mock until it is finished', () => {
    expect(showsAssist({ mode: 'mock', state: 'active' })).toBe(false)
    expect(showsAssist({ mode: 'mock', state: 'finished' })).toBe(true)
    expect(showsAssist({ mode: 'learning', state: 'active' })).toBe(true)
  })
  it("belongs to the practice's own session, also for a shared set of another one", () => {
    expect(sessionOf({ session_id: 7 }, { session_id: 3 }, '9')).toBe('7')
    expect(sessionOf({}, { session_id: 3 }, '9')).toBe('3')
    expect(sessionOf(null, null, '9')).toBe('9')
  })
})
