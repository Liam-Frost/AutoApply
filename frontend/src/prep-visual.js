import { num } from './i18n/format'
import { activityOf, planItems, practicesOf, rootOf } from './prep'

export function progressRatio(done, total) {
  return total > 0 ? Math.max(0, Math.min(1, done / total)) : null
}

export const formatPercent = (ratio) => num(ratio, { style: 'percent', maximumFractionDigits: 1 })

export function resourceProgress(artifact, progress) {
  if (!artifact) return null
  const root = String(rootOf(artifact))
  const checklist = artifact.ctype === 'checklist'
  const record = checklist ? progress?.checklists?.[root] : progress?.study?.[root]
  const keys = checklist ? artifact.checklist_item_keys : artifact.section_keys
  const marks = new Set((checklist ? record?.checked : record?.sections) || [])
  const ids = Array.isArray(keys) ? new Set([...keys, ...(checklist ? (record?.extra || []).map((item) => item.id) : [])]) : null
  const total = ids?.size ?? null
  const done = ids ? [...ids].filter((id) => marks.has(id)).length : marks.size
  return { done, total, complete: !!record?.done, ratio: progressRatio(done, total) }
}

export function practiceMode(artifact, plan) {
  const activities = planItems(plan).map(activityOf).filter((a) => Number(a.root) === Number(rootOf(artifact)))
  if (activities.some((a) => ['timed', 'mock'].includes(a.type))) return 'mock'
  if (activities.some((a) => a.type === 'practice')) return 'learning'
  return Number(artifact.timed_minutes) > 0 ? 'mock' : 'learning'
}

export function preferredPractice(practices, root, mode) {
  const attempts = practicesOf(practices, root).filter((p) => p.mode === mode)
  return attempts.find((p) => p.state === 'active') || attempts.find((p) => p.state === 'finished') || null
}
