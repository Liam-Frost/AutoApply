// Form values are kept as typed, including empty fields. Suggestions are separate until explicitly accepted.
export const requestId = () => Array.from(crypto.getRandomValues(new Uint32Array(4))).map(n => n.toString(16).padStart(8, '0')).join('')
export const words = text => [...new Set(text.split(/[,\uFF0C\n]/).map(w => w.trim()).filter(Boolean))]
const joined = list => (list || []).join(', ')

export function editableGroup(field, saved) {
  return {
    id: field.key, field: field.key, name: field.name,
    targets: joined(saved?.targets),
    title_role_any: joined(saved?.title_role_any ?? field.roles),
    title_none: joined(saved?.title_none ?? field.not),
    origins: { title_role_any: 'template', title_none: 'template', ...saved?.origins },
  }
}

export function editGroup(group, key, text, field, origin = 'user') {
  group[key] = text
  group.origins[key] = words(text).length ? origin : 'empty'
  if (key === 'targets' && group.origins.title_role_any === 'template') {
    const targets = words(text.toLowerCase())
    group.title_role_any = joined([...new Set([...targets, ...targets.flatMap(t => t.split(/\s+/).filter(w => w.length > 3)), ...field.roles])])
  }
}

export const groupValues = groups => groups.map(g => ({
  field: g.field, id: g.id, targets: words(g.targets), title_role_any: words(g.title_role_any),
  title_none: words(g.title_none), origins: { ...g.origins },
}))
export const validGroups = groups => groups.length > 0 && groups.every(g => g.field !== 'other' || words(g.targets).length > 0)

export function recommendations(catalog, groups, countries) {
  return catalog.map(e => {
    const matched = groups.filter(g => e.fields.includes(g.field))
    const region = !countries.length || countries.some(c => e.regions.includes(c))
    return { ...e, matched, fit: (matched.length ? 2 : 0) + Number(region) }
  }).sort((a, b) => b.fit - a.fit || a.name.localeCompare(b.name))
}

export function latestRequest(timeout = 30000) {
  let active
  const cancel = () => { active?.abort(); active = undefined }
  async function run(fn, accept, fail) {
    cancel()
    const current = new AbortController()
    active = current
    const timer = setTimeout(() => {
      if (current !== active) return
      active = undefined
      current.abort()
      fail(current.signal.reason)
    }, timeout)
    try {
      const reply = await fn(current.signal)
      if (current === active) accept(reply)
    } catch (error) {
      if (current === active) fail(error)
    } finally {
      clearTimeout(timer)
      if (current === active) active = undefined
    }
  }
  return { run, cancel }
}
