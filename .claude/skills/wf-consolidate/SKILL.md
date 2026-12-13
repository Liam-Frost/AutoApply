---
name: wf-consolidate
description: Offline clean-up of the project's engineering memory at the end of an iteration. Merges duplicate or contradictory decisions, checks documents against the code, finds unlogged decisions, archives finished iterations and brings always-loaded documents back under budget. Produces a diff for the user to review. Use when an iteration is done or when the snapshot says consolidation is due.
---

# Consolidate

Writes made during work are incremental and local, so over time the documents repeat and contradict each other even when every update was made on time. This pass looks at the whole, in a fresh context, with no task pressure.

Do not run it while another session is executing in the same checkout.

## Steps

1. **Delegate to the `wf-consolidator` subagent** with a fresh context. Give it the range to cover: the git history since the last consolidation, the finished iteration directories, the decision logs and the on-demand documents.

2. It does six things:
   1. **Decisions**: find duplicate or contradictory entries. Mark the losing one `status: superseded` and append a line `superseded_by: <id>`. Never rewrite an entry's text.
   2. **Facts**: compare factual statements in the documents with the code. List each mismatch with file and line. Fix present-state documents; for history documents, only report.
   3. **Unlogged decisions**: scan diffs and commit messages since the last pass for choices that are not in any log. Append them with `decided_by: agent` (or `human` for manual commits), `reviewed: false`, `found_by: consolidate`.
   4. **Housekeeping**: set `phase: done` on finished iterations and move them to `docs/iterations/archive/`. Trim `AGENTS.md` back under its line budget by moving detail into on-demand documents. Regenerate the index.
   5. **Lessons**: when the same correction shows up twice, propose where to make it permanent: a rule in `AGENTS.md`, a hook check, or a test. Propose only. Look in particular at review findings of the same kind across two iterations, and at checks that `state.md` records as re-run for flakiness. A lesson is never "add a stop for the user": if the fix you would propose is a new user touchpoint, propose instead what would let the agent get it right, and leave the touchpoint to the owner.
   6. **Touchpoints**: total the `touchpoints_added` and `touchpoints_removed` of the iterations covered, and list every unreviewed agent decision with the user touchpoint it created, if any (a stop, a pending state, a confirmation, a setting, a card). Present that list to the owner as the review queue, and propose removing rules and checks that add work for the user without resting on a hard limit (product principles in `docs/governance/PROJECT_CONTRACT.md`). Removing is as much a lesson as adding.

3. **Write permissions by document type**:

   | Document | Allowed |
   |---|---|
   | Present-state: `state.md`, the index section of `AGENTS.md`, generated files | Edit directly |
   | History: decision logs, ADRs | Append, and change `status` fields. No rewriting |
   | `PROJECT_CONTRACT.md`, confirmed frozen documents | Nothing. Put proposals in the report |

4. **Finish**: run `node scripts/workflow/build-index.mjs`, `node scripts/workflow/lint-docs.mjs` and `node scripts/workflow/session-context.mjs --consolidated`.

5. **Report**, then stop. List what changed, the mismatches found, the touchpoint totals, the decisions waiting for review with the touchpoint each created, and the proposals. Leave everything uncommitted: the output of this skill is a diff the user reviews.

## Rules

- Nothing is rewritten silently. Every change is visible in the diff.
- Do not summarize a summary. When a document is shortened, link to the source it was drawn from.
- A subagent cannot make tier D changes. Proposals for governance documents go in the report.
