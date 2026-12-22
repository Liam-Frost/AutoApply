import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import * as Vue from 'vue'

const file = 'VerificationRecovery.vue'
const source = readFileSync(new URL('../src/components/' + file, import.meta.url), 'utf8')
const template = parse(source).descriptor.template.content
const compiled = compileTemplate({ source: template, filename: file, id: 'recovery', compilerOptions: { mode: 'function' } })
const render = new Function('Vue', compiled.code)(Vue)

for (const language of ['en', 'fr', 'zh']) {
  it('shows only permitted recovery commands in ' + language, async () => {
    const { recovery } = JSON.parse(readFileSync(new URL('../src/locales/' + language + '.json', import.meta.url)))
    const draw = (phase, can_continue = false) => {
      const app = createSSRApp({ render: () => h({ props: ['state', 'posting'], render }, {
        posting: 'https://example.test/jobs/1', state: { phase, can_continue, approved: true, next_backend: 'nodriver' }
      }) })
      app.config.globalProperties.$t = key => recovery[key.split('.')[1]]
      return renderToString(app)
    }
    const locked = await draw('unknown')
    expect(locked).not.toContain('<button')
    expect(locked).toContain(recovery.approved)
    // three states: a retry that waits can be cancelled, one that needs the applicant can be continued
    expect(await draw('retry')).toContain(recovery.pause)
    expect(await draw('needs_you', true)).toContain(recovery.continue)
    expect(await draw('needs_you')).not.toContain('<button')
    expect(await draw('needs_you')).not.toContain('href=')
  })
}
