---
name: wf-review
description: Review code. Inside an iteration it runs two layers with fresh-context subagents from a different model family than the implementer, a contract review and a code review, records findings with dispositions and tells the user what to read themselves. Outside an iteration it reviews any scope the user names (paths, a commit range, a pull request, the staged changes) at the depth they ask for. Use after wf-execute, or whenever the user asks for a code review.
---

# Review

Review costs tokens and, done carelessly, pushes code toward defending against things that cannot happen, and pushes work from the agent onto the product's user. So it is sized to the risk, limited in rounds, and held to two standards: a finding must describe a failure that can really occur in this project, and a review looks as hard for work handed to the user as for defects.

Settings are in `review` in `docs/governance/workflow.config.json`: `max_findings`, `max_rounds`, `depth`, `external`, `skip`.

## Pick the mode

- **Iteration review**: an iteration is in the `reviewing` phase, or the user ran this after `/wf-execute`. Both layers, written to the iteration's `review.md`.
- **On-demand review**: the user named a scope, or there is no active iteration. Code review layer only. Reply with the findings and write no file, unless the user asks to save it; then use `docs/reviews/<date>-<scope>.md` from `docs/workflow/templates/review-report.md`.

## Pick the depth

| Depth | What the reviewer reads | Default for |
|---|---|---|
| `quick` | The diff | On-demand reviews |
| `standard` | The diff and the code it directly calls or is called by | Structural iterations |
| `deep` | As standard, plus an independent second pass by a third model or tool | Iterations that touch a tier C path |

The user's stated depth wins. If `review.external` is true, drop the default one step, since pull requests get an outside review as well. Trivial and local changes are not reviewed unless the user asks.

Say which depth you chose and why before starting.

## Who reviews

An iteration review must come from a **different model family** than the implementation (`executor` in `state.md`): an OpenAI model's work is reviewed by an Anthropic or Google model, and so on. A review by the same family, whatever the tool or the model size, does not count as a review, and the document check fails on it for iterations created from 2026-12-14. If this tool cannot run another family (neither `review.model` nor the tool itself offers one), say so and ask the user to run `/wf-review` for this iteration in another tool. The review reads only files, so any tool can do it. Record who reviewed in the `reviewer` field as `<tool> / <model>`.

## Iteration review

1. **Inputs**: the path of `contract.md`, the diff (working tree plus commits since the contract was confirmed), `docs/governance/PROJECT_CONTRACT.md` with its product principles as well as its invariants and prohibitions, and the owner's rulings that bear on the change (decisions with `decided_by: human` and their `why`, quoted). Leave out files matching `review.skip`. Never hand a reviewer only the restrictive rules.

2. **Contract review**: delegate to the `wf-reviewer` subagent. It must start with a fresh context, not inherit this conversation. It writes `review.md` from the template.

3. **Code review**: delegate to the `wf-code-reviewer` subagent, also with a fresh context, giving it the diff, the depth, `max_findings`, and the same principles and rulings. It appends its findings to the same `review.md`.

4. **Fixed checks**, answered in `review.md` in every iteration review, whatever else was found:
   - Does this change take work away from the agent, or hand it to the user?
   - Does any feature presented as intelligent (generating, choosing, writing, judging) fail to call the model?
   - What did the user have to do before this change, and what after? Count the stops, questions, settings and cards.
   - Was the contract's real-output acceptance done, by whom, and on which artefacts?

5. **For `deep`**: get the second pass from yet another model or tool, the same way as above.

6. **Register undeclared decisions** the contract review found: append them to `decisions.md` with `decided_by: agent`, `reviewed: false`, `found_by: review`. An undeclared decision that adds a user touchpoint is tier C and is listed for the owner as such.

7. **Give every finding a disposition** in the `wf-findings` block:

   | Severity | When | What happens |
   |---|---|---|
   | `blocker` | Only for a failure that was **observed**: a real run, real data, a log, or an existing test that fails. The finding cites it | Must be `fixed`, or `declined: <reason>`. A declined blocker goes to the user to settle |
   | `major` | A real defect on a less common path, or a scenario constructed from reading the code or reproduced only with synthetic data. The finding says which | The implementer decides: `fixed`, `declined: <reason>` or `deferred: <where>` |
   | `minor` | Worth knowing | `listed`. Shown to the user, not acted on by default |

   The implementer may decline a finding that asks for defence against something the callers already rule out, or against a duplicate submission the product's principles accept. Say why in the disposition.

8. **Fixes** are bound by the contract like the original work: inside the touch list, no edits to protected tests.
   - A fix that adds a user touchpoint (a stop, a pending or review state, a confirmation, a required setting, a per-item grant, a card) needs the owner's approval in their own words, recorded in `decisions.md` as tier C. A test that shows the failure is not enough.
   - A fix that adds a defensive branch needs a test showing the failure it prevents.
   - Prefer fixes that let the agent do the right thing, or that make the result undoable, over fixes that stop and ask.

9. **Re-check** after fixes: only the diff of the fixes, only against the blocker findings, then `node scripts/workflow/verify.mjs`. At most `max_rounds` rounds of review and fixing; if blockers remain after that, stop and hand the list to the user.

10. **Present to the user**, in this order: the verdict; the answers to the fixed checks, including the user's actions before and after; blockers and how each was settled; declined findings with reasons; unreviewed agent decisions, one line each, marking any that add a touchpoint; the must-read list. Then say the next step is `/wf-pr`.

11. **Mark decisions reviewed** only as the user accepts them: `reviewed: true`, or `status: superseded` with a replacement entry if they overturn one.

## On-demand review

1. Resolve the scope into a diff or a file list: paths as given, `git diff <range>` for a commit range, `gh pr diff <number>` for a pull request, `git diff --cached` for the staged changes, `git diff <base>...HEAD` for a branch.
2. Delegate to the `wf-code-reviewer` subagent with the scope, the depth, `max_findings`, the product principles, and no output path unless the user asked to save.
3. Relay the findings as they are: severity, location, failure scenario and whether it was observed or constructed, suggested fix. Add the answers to the fixed checks above where the scope allows.
4. Do not start fixing. What to change follows the usual sizing: a trivial fix can be done on request, anything touching a tier C path or adding a user touchpoint goes through an iteration.

## Rules

- Do not approve or merge on the user's behalf.
- A clean review is evidence only about what was examined. Report what was not.
- Do not re-review code that has not changed.
- If the user wants to test their own understanding before merging, offer `/wf-quiz`.
