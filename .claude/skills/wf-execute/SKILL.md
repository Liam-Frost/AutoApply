---
name: wf-execute
description: Implement an iteration from its confirmed contract. Best run in a fresh session so that planning discussion and rejected options are not in context. Reads the contract as its only brief, stays inside the touch list, logs decisions as it goes, and ends with verification evidence and a real output.
---

# Execute a contract

## Before starting

- `contract.md` must have `status: confirmed`. If it does not, stop.
- Read `contract.md` and the product principles and hard constraints in `docs/governance/PROJECT_CONTRACT.md`. Read other documents only if the contract references them. Do not read `gap-scan.md` or decision briefs otherwise: they contain options that were turned down.
- If this session already holds the planning discussion, tell the user that a fresh session is cleaner and let them choose.
- Set `phase: executing` in `state.md`, and set `executor` to the tool and model you are running as, for example `claude-code / opus`. The review compares its model family with the reviewer's.

## While working

- Do the scope items in the contract's order. Do nothing listed under Non-goals.
- Stay inside the touch list. If the work needs a file outside it, that is a tier C question: stop and ask. Do not find another way to make the change.
- **The agent does the work.** Never replace a step that needs understanding, selection or writing with a rule, a template or copying, even to make it safer or easier to test. The program verifies and records what the agent produced; it does not take the work away.
- **When unsure at design time**, let the agent in the product decide at run time and record what it chose, undoably. Do not add a state, a stop or a setting to hold the question for the user.
- **Tier B decisions**: when you choose something a maintainer would care about (a default, an error-handling policy, an internal structure), append it to the iteration's `decisions.md` with `decided_by: agent`, `reviewed: false`, at the time you make it.
- **Any decision that adds a user touchpoint is tier C**, whatever files it touches: a stop, a question, a confirmation, an approval, a required setting, a per-item grant, a pending or needs-review state, a new kind of to-do card, a new status word. Unless the contract's touchpoint list already holds it with the owner's words, stop and ask.
- **Tier C decisions and open questions**: stop, state the options, and wait. Use `/wf-decide` if the user needs a brief. Never pick one to keep moving.
- **Protected tests** define the regression bar. If one fails, fix the code. If you believe the test itself is wrong, say so and ask; do not edit it.
- Update `state.md` at each milestone: what is done, what is next, what is blocking, and the line "touchpoints added / removed this session" with the frontmatter counts `touchpoints_added` and `touchpoints_removed` kept current. A later session resumes from this file alone.
- Commit messages follow the project's convention (`commit` in the config; Conventional Commits unless changed).
- Trust what internal callers guarantee and validate where data enters the system. Do not add checks, fallbacks or options for cases the contract does not call for.

## Finishing

1. Run `node scripts/workflow/verify.mjs`. Fix failures and re-run until it passes or you are blocked.
2. Run the contract's real-output acceptance: the named scenarios, the real model, and the artefacts saved where the person who looks at them can open them. Do not commit the scenarios or the artefacts if they hold personal data. Record in `state.md` what was run and where the artefacts are.
3. Set `phase: reviewing` in `state.md`.
4. Report in this order:
   1. **Evidence**: the verification report, with commands and output, and the real-output artefacts with what each shows.
   2. **Decisions and assumptions**: every entry you added to `decisions.md`, plus anything you assumed.
   3. **Touchpoints**: added and removed, with the net count.
   4. **Not done, not verified**: scope items left, criteria marked "needs human review", real outputs nobody has looked at yet, anything the checks do not cover that worries you.
   5. **Summary**: last, and short.
5. Say that the next step is `/wf-review`.

## Rules

- The contract is frozen. Do not edit it; put evidence and notes in `state.md` and the report.
- A hook that asks or denies is the workflow working. Relay the question to the user.
- Do not claim done on "it looks right" or on passing tests. Done means the verify commands pass and a person (or a reviewer from another model family, if the contract names one) has looked at the real output.
