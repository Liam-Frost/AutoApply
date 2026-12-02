// OpenCode adapter for the workflow. sync-adapters.mjs copies this file to .opencode/plugins/workflow.js.
// It holds no logic of its own: it calls the same libraries the other tools reach through hook.mjs.
//
// Written against the OpenCode V2 plugin documentation (ctx.session.hook, ctx.permission.hook).
// It has not been exercised inside a running OpenCode yet; treat the first run as a test.
import path from "node:path"
import { pathToFileURL } from "node:url"
import { Plugin } from "@opencode/plugin"

const SNAPSHOT_TTL_MS = 30_000

export default Plugin.define({
  id: "workflow",
  async setup(ctx) {
    const root = ctx.location.directory
    const lib = (name) => import(pathToFileURL(path.join(root, "scripts/workflow/lib", name)).href)
    const [{ buildSnapshot }, { evaluateEdit, evaluateCommand }, { appendLog }] = await Promise.all([
      lib("snapshot.mjs"),
      lib("guard.mjs"),
      lib("core.mjs"),
    ])

    // The snapshot rides along with every model request instead of being injected once, so it is
    // still there after compaction and it also carries the stale-state reminder that other tools
    // deliver from a stop hook.
    let cached = { at: 0, text: "" }
    let counted = false
    await ctx.session.hook("context", (event) => {
      try {
        if (Date.now() - cached.at > SNAPSHOT_TTL_MS) {
          cached = { at: Date.now(), text: buildSnapshot(root, { count: !counted }) }
          counted = true
        }
        event.system.push({ type: "text", text: cached.text })
      } catch {
        // Never break a model request because the snapshot failed.
      }
    })

    // Decision tiers. A configured deny is final and never reaches this hook; here an allow can be
    // escalated to a prompt.
    await ctx.permission.hook("evaluate", (event) => {
      try {
        let results = []
        if (event.action === "edit") {
          // This hook cannot see the new file content, so every edit to a freezable document asks.
          results = event.resources.map((r) => evaluateEdit(root, r, { cwd: root, blind: true }))
        } else if (event.action === "shell") {
          results = event.resources.map((r) => evaluateCommand(root, r))
        }
        const asks = results.filter((r) => r.decision === "ask")
        if (!asks.length) return
        for (const r of asks) appendLog(root, "guard-log.jsonl", { tool: "opencode", tier: r.tier, target: r.target, outcome: "asked" })
        event.effect = "ask"
        event.message = asks.map((r) => r.reason).join(" ")
      } catch {
        // Fail open, as the command hooks do.
      }
    })
  },
})
