// What the preparation pages decide (src/prep.js): the one action of a row of the hub, the filters, how a claim's
// source was read, conflicting reports, the plan's minutes, the main action of a round's page, a round's date with
// its precision, and when the practice clock speaks.
import { describe, expect, it } from 'vitest'
import { byTopic, clockText, daysTo, evidenceOf, filterRows, localOf, mainAction, nextAction, nowSays, ownDebrief, planTotals, sayAt, stepParts, stepText, topicName, unknownText, whenOf, whyMatched, whyText } from '../src/prep.js'

describe('the hub', () => {
  it('offers one thing per row, by where it stands', () => {
    expect(nextAction({ session_id: null, prep_status: 'to_research' })).toBe('start')
    expect(nextAction({ session_id: 3, prep_status: 'to_research' })).toBe('research')
    expect(nextAction({ session_id: 3, prep_status: 'researching' })).toBe('continue')
    expect(nextAction({ session_id: 3, prep_status: 'in_progress' })).toBe('continue')
    expect(nextAction({ session_id: 3, prep_status: 'to_review' })).toBe('debrief')
    expect(nextAction({ session_id: 3, prep_status: 'archived' })).toBe('open')
  })
  it('filters by words, kind of round and status, in the order given', () => {
    const rows = [{ company: 'Acme Robotics', role: 'Data Analyst', stage: 'oa', prep_status: 'to_research' }, { company: 'Zeta', role: 'Engineer', stage: 'technical', prep_status: 'in_progress' }]
    expect(filterRows(rows, { q: 'acme' }).length).toBe(1)
    expect(filterRows(rows, { q: 'engineer' })[0].company).toBe('Zeta')
    expect(filterRows(rows, { stage: 'oa', status: 'in_progress' })).toEqual([])
    expect(filterRows(rows, {}).map((r) => r.company)).toEqual(['Acme Robotics', 'Zeta'])
  })
})

describe('a round’s date', () => {
  const now = new Date(2026, 10, 30, 12, 0)
  it('reads local wall-clock text, and a day without a time stays a day', () => {
    expect(localOf('2026-12-03T14:30').getHours()).toBe(14)
    expect(localOf('2026-12-03').getHours()).toBe(0)
    expect(localOf('')).toBe(null)
    expect(daysTo(localOf('2026-12-01T09:00'), now)).toBe(1)
    const day = whenOf('2026-12-03T00:00', true, now)
    expect(day.primary).not.toMatch(/\d\d:\d\d/)        // no hour made up
    expect(day.tip).not.toBe('')
    expect(whenOf('2026-12-03T14:30', false, now).primary).toMatch(/14:30/)
    expect(whenOf('2026-11-30T09:00', false, now).past).toBe(true)
    expect(whenOf('2026-11-30T00:00', true, now).past).toBe(false)      // a whole day is not past while it lasts
    expect(whenOf(null, false, now)).toBe(null)
  })
})

describe('what is known', () => {
  const src = (read) => ({ id: 1, read })
  it('says how a claim’s source was read', () => {
    expect(evidenceOf({ verified: true, source: src('ok'), quote: 'x' })).toBe('verified')
    expect(evidenceOf({ verified: false, source: src('search_only'), quote: 'x' })).toBe('search_only')
    expect(evidenceOf({ verified: false, source: src('blocked'), quote: 'x' })).toBe('unreadable')
    expect(evidenceOf({ verified: false, source: src('error'), quote: '' })).toBe('unreadable')
    expect(evidenceOf({ verified: false, source: src('ok'), quote: 'x' })).toBe('quote_missing')
    expect(evidenceOf({ verified: false, source: null, quote: '' })).toBe('none')
  })
  it('shows the correction over the original', () => {
    const c = { statement: 'Three questions', status: 'reported', correction: { statement: 'Two questions', status: 'confirmed', reason: 'the invitation' } }
    expect(nowSays(c)).toEqual({ statement: 'Two questions', status: 'confirmed' })
    expect(nowSays({ statement: 'a', status: 'inferred', correction: null })).toEqual({ statement: 'a', status: 'inferred' })
  })
  it('groups by topic and marks reports that differ', () => {
    const g = byTopic([
      { id: 1, topic: 'format', statement: 'HackerRank, 90 minutes', status: 'confirmed' },
      { id: 2, topic: 'questions', statement: 'Three SQL questions', status: 'reported' },
      { id: 3, topic: 'questions', statement: 'Two SQL and ten multiple choice', status: 'reported' },
      { id: 4, topic: 'format', statement: 'HackerRank, 90 minutes', status: 'reported' },
    ])
    expect(g.map((x) => x.topic)).toEqual(['format', 'questions'])
    expect(g[1].differ).toBe(true)
    expect(g[0].differ).toBe(false)      // the employer's word and one report do not make a conflict
  })
})

describe('the plan and the main action', () => {
  it('adds up the minutes against the budget', () => {
    expect(planTotals([{ minutes: 25, done: true }, { minutes: 40 }], 60)).toEqual({ planned: 65, done: 1, total: 2, over: 5 })
    expect(planTotals([], 60)).toEqual({ planned: 0, done: 0, total: 0, over: 0 })
  })
  it('names the one thing to do now', () => {
    const s = (st, plan = []) => ({ prep_status: st, plan, budget_minutes: 60 })
    expect(mainAction(s('to_research'), { ready: true })).toBe('research')
    expect(mainAction(s('to_research'), { ready: false })).toBe('plan')
    expect(mainAction(s('researching'), { ready: true })).toBe('')
    expect(mainAction(s('in_progress', [{ minutes: 10, done: false }]), { ready: true })).toBe('practise')
    expect(mainAction(s('in_progress', [{ minutes: 10, done: true }]), { ready: true })).toBe('')
    expect(mainAction(s('to_review'), { ready: true })).toBe('debrief')
    expect(mainAction(s('archived'), { ready: true })).toBe('')
  })
})

describe('experiences and practice', () => {
  // (the tests run in the interface's first language, Chinese)
  it('says why an earlier debrief is shown, as the server matched it', () => {
    expect(whyMatched({ why: ['company', 'stage'] })).toEqual(['同一家公司', '同类环节'])
    expect(whyMatched({ why: ['role_family'] })).toEqual(['同类岗位'])
    expect(whyMatched({})).toEqual([])
  })
  it('words the research steps by their code and keeps the detail', () => {
    expect(stepText('started: standard model')).toBe('已开始：标准，AI 自带的网络搜索')
    expect(stepText('invitation: 3')).toBe('从邀请中取得 3 条信息')
    expect(stepText('reading: 2/3 careers.acme.example')).toBe('正在读取第 2/3 个页面：careers.acme.example')
    expect(stepText('no_search: no_browser')).toBe('无法进行网络搜索：这台电脑上没有可用的浏览器')
    expect(stepText('blocked: bing showed a check page')).toContain('bing showed a check page')
    expect(stepText('fallback: brave')).toContain('Brave Search')
    expect(stepText('done')).toBe('完成')
    expect(stepText('started: quick none')).toBe('已开始：快速，无网络搜索')
    expect(topicName('what to do')).toBe('需要做什么')
    expect(topicName('Platform')).toBe('平台')
    expect(topicName('window functions')).toBe('window functions')
    expect(stepText('something new: 4')).toBe('something new: 4')
    expect(stepParts('model_done: 2 searches, 1 pages')).toEqual({ code: 'model_done', detail: '2 searches, 1 pages' })
  })
  it('words the program’s own notes among what is unknown, and leaves the model’s as they are', () => {
    const own = unknownText('Web search was not available for this research (brave_key_missing); what is known comes from the invitation only.')
    expect(own.own).toBe(true)
    expect(own.text).toContain('Brave Search 密钥')
    expect(unknownText('How the SQL question is scored')).toEqual({ text: 'How the SQL question is scored', own: false })
    expect(whyText('claude_cli_missing')).not.toBe('claude_cli_missing')
    expect(whyText('something_else')).toBe('something_else')
  })
  it('finds this round’s own debrief, the newest', () => {
    const e = [{ id: 1, session_id: 4, created_at: '2026-11-01T10:00:00' }, { id: 2, session_id: 4, created_at: '2026-11-02T10:00:00' }, { id: 3, session_id: 5 }]
    expect(ownDebrief(e, 4).id).toBe(2)
    expect(ownDebrief(e, 9)).toBe(null)
  })
  it('writes the clock and speaks only at its key moments', () => {
    expect(clockText(125)).toBe('2:05')
    expect(clockText(-3)).toBe('0:00')
    expect(sayAt(300, 300)).toBe('start')
    expect(sayAt(60, 300)).toBe('minute')
    expect(sayAt(60, 90)).toBe('')
    expect(sayAt(10, 300)).toBe('ten')
    expect(sayAt(0, 300)).toBe('end')
    expect(sayAt(37, 300)).toBe('')
  })
})
