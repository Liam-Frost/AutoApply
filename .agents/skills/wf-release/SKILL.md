---
name: wf-release
description: Cut a release or run a deployment with a readiness check before it, a rollback plan written in advance, verification after it, and a record of what happened. Proposes the version and change notes from the commits since the last tag. Use when the user wants to release, tag a version, publish or deploy.
---

# Release

The workflow does not choose how this project releases. It decides what is checked first, who gives the go-ahead, what is verified afterwards, and what is written down. The project's own commands are in `release` in `docs/governance/workflow.config.json`:

- `mode`: `manual` (you prepare, the user executes), `ask` (you execute after an explicit yes), `auto` (you execute once readiness passes)
- `versioning`: `conventional` (the version and notes are derived from Conventional Commits) or `project` (the project decides its own version and writes its own change notes)
- `commands`: the project's release steps, in order and in its own words. They are instructions for you, not a script: some may be steps a person performs, and you stop at those. `{version}` and `{tag}` stand for the values of this release. Empty means: tag, then create a GitHub release
- `verify`: commands to run after the release or deployment, with `node scripts/workflow/verify.mjs --release`

If a project rule (in `AGENTS.md` or the project contract) is stricter than `mode`, the project rule wins. For example, a rule that only the owner pushes tags means you prepare everything and stop before the tag, whatever `mode` says.

## Steps

1. **Readiness.** Run `node scripts/workflow/release-check.mjs` and show the table. It checks a clean tree, no iteration mid-flight, no open blocker findings, no unreviewed agent decisions, passing CI on the default branch, no serious security alerts, and the smoke commands.
   A blocking failure stops the release. The user may accept a specific failure and proceed, but only they can, and you record who accepted what and why. Never accept one yourself.

2. **Version and notes.** What happens here depends on `versioning`.
   - **`conventional`**: run `node scripts/workflow/changelog.mjs`. It proposes the version from the commits since the last tag and drafts the change notes, including the tier C decisions made since then and what the acceptance checks do not cover. A major version bump needs the user's confirmation, in any mode. Before 1.0.0, the script never proposes 1.0.0; that step is the user's to call.
   - **`project`**, or the script reports that it cannot derive a version: do not propose one from commits. Follow the project's own process for the version and the change notes, or ask the user for the version. You can still run `node scripts/workflow/changelog.mjs --version <version>` to list the commits, the decisions and the known gaps as raw material.
   - Either way, tidy the notes for readers, and for each breaking change write how to migrate.

3. **Rollback plan, before anything is executed.** Write down how to roll back, what would trigger it, and whether the user pre-authorizes you to roll back on your own if verification fails. Ask; do not assume.

4. **Create the release record** at `docs/releases/<version>.md` from `docs/workflow/templates/release.md`, with the readiness table, the notes, the included iterations and the rollback plan.

5. **Execute, according to `mode`.**
   - `manual`: hand the user the exact commands and stop.
   - `ask`: show what will run and wait for a yes for this release.
   - `auto`: proceed only if no blocking check failed and the bump is not major.

   With no `commands` configured: create and push the tag, then `gh release create <tag> --notes-file <notes>`. Otherwise run the project's commands as configured.

6. **Verify.** Wait for the release or deployment workflow to finish (`gh run watch <run-id> --exit-status`), then run `node scripts/workflow/verify.mjs --release`. Paste the results into the record.

7. **If verification fails**, follow the rollback plan: on your own only if it was pre-authorized, otherwise ask. Then record the outcome as `rolled-back` and say what follow-up work is needed.

8. **Close the record**: set `outcome`, fill in Execution, Verification and Outcome. From here the record is history and is only appended to.

## Hotfix

An urgent fix may skip the brief and the gap scan and go through as a local change. It may not skip a blocker finding or the readiness check. Afterwards, append a decision entry saying what was skipped and why.

## Rules

- Tagging, publishing, deploying and rolling back are governed by `release.mode`. In `ask`, a yes covers one release, not the next.
- Do not edit the version or the notes to make a readiness failure disappear.
- If the project already has a release process (a workflow, a script, a document), use it through `release.commands` instead of inventing a parallel one.
