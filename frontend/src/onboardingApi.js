import { ROOT, auth } from './api'
import { lang } from './i18n/catalog'

// These short-lived calls need a signal, a page-only session for previews and keepalive for pagehide.
export async function temporary(path, { body, signal, session, remove = false }) {
  const headers = { 'X-Lang': lang.value, 'Content-Type': 'application/json' }
  if (session) headers['X-Preview-Session'] = session
  const response = await fetch(ROOT + '/api' + path, {
    method: remove ? 'DELETE' : 'POST', headers, signal, body: body && JSON.stringify(body), keepalive: remove, cache: 'no-store',
  })
  if (response.status === 401) auth.onLogin()
  if (!response.ok) throw Object.assign(new Error((await response.json()).detail), { status: response.status })
  return response.json()
}
