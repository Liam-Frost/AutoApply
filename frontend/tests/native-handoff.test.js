import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { parse } from '@vue/compiler-sfc'

const view = name => parse(readFileSync(new URL('../src/views/' + name + '.vue', import.meta.url), 'utf8')).descriptor

it('keeps native refresh read-only and separate from form navigation', () => {
  const remote = view('RemoteView')
  const native = remote.template.content.split("<section v-else-if=\"win?.mode === 'native'\"")[1].split('</section>')[0]
  expect(native).toContain('@click="refreshWindow(true)"')
  expect(native).not.toContain('nav(')
  const refresh = remote.scriptSetup.content.split('async function refreshWindow')[1].split('async function nativeCommand')[0]
  expect(refresh).toContain("api.get('/remote/' + props.id)")
  expect(refresh).not.toMatch(/reload|api\.post|nativeCommand|nav\(/)
  expect(view('ApplicationDetail').template.content).toContain("'/remote/' + verification.id")
  expect(view('TodosView').scriptSetup.content).toContain("'/remote/' + p.window")
})
