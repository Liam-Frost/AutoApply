---
name: wf-review
description: Review code. Inside an iteration it runs two layers with fresh-context subagents, a contract review and a code review, records findings with dispositions and tells the user what to read themselves. Outside an iteration it reviews any scope the user names (paths, a commit range, a pull request, the staged changes) at the depth they ask for. Use after wf-execute, or whenever the user asks for a code review.
---

# Review

Review costs tokens and, done carelessly, pushes code toward defending against things that cannot happen. So it is sized to the risk, limited in rounds, and held to one standard: a finding must describe a failure that can really occur in this project.

Settings are in `review` in `docs/governance/workflow.config.json`: `max_findings`, `max_rounds`, `depth`, `external`, `skip`.

## Pick the mode

- **Iteration review**: an iteration is in the `reviewing` phase, or the user ran this after `/wf-execute`. Both layers, written to the iteration's `review.md`.
- **On-demand review**: the user named a scope, or there is no active iteration. Code review layer only. Reply with the findings and write no file, unless the user asks to save it; then use `docs/reviews/<date>-<scope>.md` from `docs/workflow/templates/review-report.md`.

## Pick the depth

| Depth | What the reviewer reads | Default for |
|---|---|---|
| `quick` | The diff | On-demand reviews |
| `standard` | The diff and the code it directly calls or is called by | Structural iterations |
| `deep` | As standard, plus an independent second pass by a different model or tool | Iterations that touch a tier C path |

The user's stated depth wins. If `review.external` is true, drop the default one step, since pull requests get an outside review as well. Trivial and local changes are not reviewed unless the user asks.

Say which depth you chose and why before starting.

## Iteration review

1. **Inputs**: the path of `contract.md`, the diff (working tree plus commits since the contract was confirmed), `docs/governance/PROJECT_CONTRACT.md`. Leave out files matching `review.skip`.

2. **Contract review**: delegate to the `wf-reviewer` subagent. It must start with a fresh context, not inherit this conversation. It writes `review.md` from the template.

3. **Code review**: delegate to the `wf-code-reviewer` subagent, also with a fresh context, giving it the diff, the depth and `max_findings`. It appends its findings to the same `review.md`.

4. **For `deep`**: get the second pass from a different model. Either the review subagents are already configured with one (`review.model`), or ask the user to run `/wf-review` for this iteration in another tool. The review reads only files, so any tool can do it. Record who reviewed in the `reviewer` field; `state.md` holds the `executor`.

5. **Register undeclared decisions** the contract review found: append them to `decisions.md` with `decided_by: agent`, `reviewed: false`, `found_by: review`.

6. **Give every finding a disposition** in the `wf-findings` block:

   | Severity | What happens |
   |---|---|
   | `blocker` | Must be `fixed`, or `declined: <reason>`. A declined blocker goes to the user to settle |
   | `major` | The implementer decides: `fixed`, `declined: <reason>` or `deferred: <where>` |
   | `minor` | `listed`. Shown to the user, not acted on by default |

   The implementer may decline a finding that asks for defence against something the callers already rule out. Say why in the disposition.

7. **Fixes** are bound by the contract like the original work: inside the touch list, no edits to protected tests. A fix that adds a defensive branch needs a test showing the failure it prevents. If no such test can be written, the finding was not a blocker.

8. **Re-check** after fixes: only the diff of the fixes, only against the blocker findings, then `node scripts/workflow/verify.mjs`. At most `max_rounds` rounds of review and fixing; if blockers remain after that, stop and hand the list to the user.

9. **Present to the user**, in this order: the verdict; blockers and how each was settled; declined findings with reasons; unreviewed agent decisions, one line each; the must-read list. Then say the next step is `/wf-pr`.

10. **Mark decisions reviewed** only as the user accepts them: `reviewed: true`, or `status: superseded` with a replacement entry if they overturn one.

## On-demand review

1. Resolve the scope into a diff or a file list: paths as given, `git diff <range>` for a commit range, `gh pr diff <number>` for a pull request, `git diff --cached` for the staged changes, `git diff <base>...HEAD` for a branch.
2. Delegate to the `wf-code-reviewer` subagent with the scope, the depth and `max_findings`, and no output path unless the user asked to save.
3. Relay the findings as they are: severity, location, failure scenario, suggested fix.
4. Do not start fixing. What to change follows the usual sizing: a trivial fix can be done on request, anything touching a tier C path goes through an iteration.

## Rules

- Do not approve or merge on the user's behalf.
- A clean review is evidence only about what was examined. Report what was not.
- Do not re-review code that has not changed.
- If the user wants to test their own understanding before merging, offer `/wf-quiz`.
