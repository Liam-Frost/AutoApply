// What the content's pieces need from the page they are drawn on (StudyView, the quick preview, the workspace): the
// session (its date, its assessment, its other pieces), and starting a practice of a question set - so that a block
// deep in a module ("try this question") does the same as the study view's own button. Given with provideStudy(),
// taken with useStudy() (null outside such a page: the block then shows its words without the action).
import { inject, provide } from 'vue'
import { api } from '../../api'
import { run } from '../../ui'

const KEY = Symbol('prep-study')

// ctx: { sessionId, session(): the session json (or null), artifacts(): its pieces (list rows, with `root`), router }
export function makeStudy(ctx) {
  const sets = new Map()       // root -> Promise of GET /artifacts/{current id} of that set
  // The current version of a family from the session's list (a piece links others by their first version's id).
  const current = (root) => (ctx.artifacts() || []).find((a) => Number(a.root ?? a.id) === Number(root) && a.current !== false) || null
  // A question set's public questions (cached for the page's life; a set's questions follow their keys).
  function setOf(root) {
    const row = current(root)
    if (!row) return Promise.resolve(null)
    if (!sets.has(row.id)) sets.set(row.id, api.get(`/preparation/artifacts/${row.id}?session_id=${ctx.sessionId}`).catch(() => null))
    return sets.get(row.id)
  }
  // The question of a key, looked for in the sets the piece links: { question, root } or null.
  async function questionOf(key, roots) {
    for (const r of roots || []) {
      const d = await setOf(r)
      const q = d && (d.questions || []).find((x) => x.key === key)
      if (q) return { question: q, root: r }
    }
    return null
  }
  // Start (or carry on) a practice of a set and open it. body: { mode, question_ids?, fresh? }.
  async function practise(root, body) {
    const r = await run(() => api.post(`/preparation/sets/${root}/practice`, { ...body, session_id: Number(ctx.sessionId) }), '', null)
    if (!r) return false
    const id = r.id ?? (r.practice && r.practice.id)
    if (id != null) ctx.router.push(`/preparation/sessions/${ctx.sessionId}/practice/${id}`)
    return r
  }
  const learnPath = (id) => `/preparation/sessions/${ctx.sessionId}/learn/${id}`
  return { ...ctx, current, setOf, questionOf, practise, learnPath }
}

export const provideStudy = (s) => provide(KEY, s)
export const useStudy = () => inject(KEY, null)
