import { readFileSync } from 'node:fs'
import { expect, it, vi } from 'vitest'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import * as Vue from 'vue'

const filename = 'VerificationRecovery.vue'
const source = readFileSync(new URL('../src/components/' + filename, import.meta.url), 'utf8')
const template = parse(source).descriptor.template.content
const { code } = compileTemplate({ source: template, filename, id: 'delay', compilerOptions: { mode: 'function' } })
const render = new Function('Vue', code)(Vue)

it('asks only for a reminder when the user presses the delayed reminder button', () => {
  const emit = vi.fn()
  const root = render({ state: { phase: 'paused', reminder_minutes: 17, can_continue: true },
    $t: key => key, $emit: emit }, [])
  const actions = root.children.find(child => child.props?.class === 'actions')
  const reminder = actions.children.find(child => child.children === 'recovery.remind')
  reminder.props.onClick()
  expect(emit.mock.calls).toEqual([['command', 'remind']])
})

for (const language of ['zh', 'en', 'fr']) {
  it('uses the configured verification reminder interval in ' + language, async () => {
    const { recovery } = JSON.parse(readFileSync(new URL('../src/locales/' + language + '.json', import.meta.url)))
    const state = { phase: 'paused', reminder_minutes: 17 }
    const app = Vue.createSSRApp({ props: ['state', 'posting'], render }, { state })
    app.config.globalProperties.$t = (key, args) => recovery[key.split('.')[1]].replace('{minutes}', args?.minutes)
    const html = await renderToString(app)
    expect(html).toContain('17')
    expect(html).not.toContain('{minutes}')
  })
}
