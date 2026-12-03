---
name: wf-bootstrap
description: Start a brand-new project under the workflow. Interviews the user, drafts the design freeze, and generates a right-sized initial document pack. Use when docs/spec/DESIGN_FREEZE.md is missing and the project has no code yet. For a project that already has code, use wf-adopt.
---

# Bootstrap a new project

The goal of bootstrap is not features. It is three things a later session can rely on: a frozen design boundary, hard constraints, and a definition of done.

## Steps

1. **Check the starting point.** If `docs/spec/DESIGN_FREEZE.md` exists and is confirmed, stop and say the project is already bootstrapped. If the repository already has substantial code, suggest `/wf-adopt` instead.

2. **Interview the user.** Cover goals, non-goals, architectural direction, key constraints, main risks and known unknowns. Ask at most five questions per round. Ask what they already believe the answer is before offering yours. Write no files during this step.

3. **Draft the design freeze** when the user says the picture is clear enough. Fill in `docs/spec/DESIGN_FREEZE.md`, which the installer placed there as a template with `status: draft`. Anything the user did not state goes under Known Unknowns, never into Goals or Constraints. Delete the two sections the template marks as only for adopted projects.

4. **Wait for confirmation.** Marking the freeze `status: confirmed` is a tier D action. Ask explicitly, name the document, and make the edit only after the user agrees.

5. **Generate the initial document pack** from the confirmed freeze. Size it to the project:

   | Document | When |
   |---|---|
   | `docs/governance/PROJECT_CONTRACT.md` | Always. Fill invariants and forbidden actions |
   | Project section of `AGENTS.md` (above the workflow block) | Always. Three lines: what the project is, who it is for, its current stage |
   | Tier C paths in `docs/governance/workflow.config.json` | Always. Propose globs for data models, public APIs, dependency manifests |
   | `docs/spec/REQUIREMENTS.md`, `docs/spec/ACCEPTANCE_TESTS.md` | When the project has more than a handful of requirements |
   | `smoke` commands in the config | As soon as there is something to run |
   | `delivery.merge` and `release.mode` in the config | Always. Ask the user once what each should be; do not pick for them |

   The commit convention defaults to Conventional Commits. Mention it, and that `node scripts/workflow/install-git-hooks.mjs` enforces it in this clone.

   Tag every statement with the freeze section it comes from, for example `(DESIGN_FREEZE §5)`. Collect anything you cannot trace under a heading "New assumptions" at the end of that document, for the user to accept or strike.

6. **Finish.** Run `node scripts/workflow/build-index.mjs` and `node scripts/workflow/lint-docs.mjs`. Tell the user to review the pack as one diff.

7. **Optional acknowledgement.** If the user has not already been asked in this session, ask once whether they would like a line at the end of the project's README saying it is developed with this workflow:

   ```markdown
   This project is developed with [Vibe Coding Workflow](https://github.com/Liam-Frost/Vibe_Coding_Workflow).
   ```

   Add it only on a yes: one line appended at the end, written in the README's own language. On a no, drop it and do not ask again.

## Rules

- `PROJECT_CONTRACT.md` and `workflow.config.json` are tier D. Present the proposed content and ask before each edit.
- Do not start an iteration from this skill. When the pack is accepted, say that the next step is `/wf-brief`.
