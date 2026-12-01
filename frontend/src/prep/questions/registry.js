// The Question Renderer Registry (contract 5.2): which component draws a question of a type. Every renderer takes
// { question (public: no solution), modelValue (the answer, contract 1.3, or null), disabled, solution (null until it
// may be shown), score } and emits update:modelValue with the whole answer; each has a `feedback` slot where the page
// puts what was said about the answer (a score, an AI evaluation and its state), above the reference solution.
// What can be decided without a browser (isComplete, emptyResponse, ...) is in logic.js.
import ChoiceQuestion from './ChoiceQuestion.vue'
import CodingQuestion from './CodingQuestion.vue'
import OpenQuestion from './OpenQuestion.vue'
import RankingQuestion from './RankingQuestion.vue'
import SjtQuestion from './SjtQuestion.vue'
import SqlQuestion from './SqlQuestion.vue'
import VideoQuestion from './VideoQuestion.vue'
import { viewOf } from './logic'

export { emptyResponse, isComplete, isDeterministic, QTYPES } from './logic'

export const SingleChoice = ChoiceQuestion
export const MultipleChoice = ChoiceQuestion
export const SituationalJudgment = SjtQuestion
export const Ranking = RankingQuestion
export const Coding = CodingQuestion
export const Sql = SqlQuestion
export const OpenEnded = OpenQuestion
export const TimedResponse = VideoQuestion

const BY_VIEW = { single_choice: ChoiceQuestion, multiple_choice: ChoiceQuestion, sjt: SjtQuestion, ranking: RankingQuestion, coding: CodingQuestion, sql: SqlQuestion, video: VideoQuestion, open: OpenQuestion }

// The renderer of a question (an SJT that asks for an order is drawn as a ranking; an unknown type as an open question,
// so that it can still be answered). `payload` is needed only for that SJT.
export function rendererFor(qtype, payload = null) {
  return BY_VIEW[viewOf(qtype, payload || {})] || OpenQuestion
}
// Renderers that show the question's text themselves (in their own layout, or only once a clock starts); the page shows
// it for the others.
export const ownsPrompt = (qtype) => ['coding', 'sql', 'video'].includes(qtype)
// Renderers that want the whole width of the page.
export const isWide = (qtype) => ['coding', 'sql'].includes(qtype)
