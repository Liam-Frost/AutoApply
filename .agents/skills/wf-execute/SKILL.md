---
name: wf-execute
description: Implement an iteration from its confirmed contract. Best run in a fresh session so that planning discussion and rejected options are not in context. Reads the contract as its only brief, stays inside the touch list, logs decisions as it goes, and ends with verification evidence.
---

# Execute a contract

## Before starting

- `contract.md` must have `status: confirmed`. If it does not, stop.
- Read `contract.md` and the hard constraints in `docs/governance/PROJECT_CONTRACT.md`. Read other documents only if the contract references them. Do not read `gap-scan.md` or decision briefs otherwise: they contain options that were turned down.
- If this session already holds the planning discussion, tell the user that a fresh session is cleaner and let them choose.
- Set `phase: executing` in `state.md`, and set `executor` to the tool and model you are running as, for example `claude-code / opus`. The review compares it with the reviewer.

## While working

- Do the scope items in the contract's order. Do nothing listed under Non-goals.
- Stay inside the touch list. If the work needs a file outside it, that is a tier C question: stop and ask. Do not find another way to make the change.
- **Tier B decisions**: when you choose something a maintainer would care about (a default, an error-handling policy, an internal structure), append it to the iteration's `decisions.md` with `decided_by: agent`, `reviewed: false`, at the time you make it.
- **Tier C decisions and open questions**: stop, state the options, and wait. Use `/wf-decide` if the user needs a brief. Never pick one to keep moving.
- **Protected tests** define done. If one fails, fix the code. If you believe the test itself is wrong, say so and ask; do not edit it.
- Update `state.md` at each milestone: what is done, what is next, what is blocking. A later session resumes from this file alone.
- Commit messages follow the project's convention (`commit` in the config; Conventional Commits unless changed).
- Trust what internal callers guarantee and validate where data enters the system. Do not add checks, fallbacks or options for cases the contract does not call for.

## Finishing

1. Run `node scripts/workflow/verify.mjs`. Fix failures and re-run until it passes or you are blocked.
2. Set `phase: reviewing` in `state.md`.
3. Report in this order:
   1. **Evidence**: the verification report, with commands and output.
   2. **Decisions and assumptions**: every entry you added to `decisions.md`, plus anything you assumed.
   3. **Not done, not verified**: scope items left, criteria marked "needs human review", anything the checks do not cover that worries you.
   4. **Summary**: last, and short.
4. Say that the next step is `/wf-review`.

## Rules

- The contract is frozen. Do not edit it; put evidence and notes in `state.md` and the report.
- A hook that asks or denies is the workflow working. Relay the question to the user.
- Do not claim done on "it looks right". Done means the verify commands pass.
