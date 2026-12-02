---
name: wf-contract
description: Draft the implementation contract that freezes an iteration's scope, touch list, constraints and acceptance criteria. Use when the gap scan's blocking questions are answered. The contract becomes the only input to execution.
---

# Draft the contract

The contract turns discussion into a boundary that can be executed and audited. Whoever executes will read this file and nothing else, so everything needed must be in it or referenced from it.

## Steps

1. **Check readiness.** Read `brief.md`, `gap-scan.md` and the iteration's `decisions.md`. If a tier C entry that blocks the route is still `open`, stop and name it.

2. **Write `contract.md`** from `docs/workflow/templates/iteration/contract.md`, with `status: draft`:
   - **Frontmatter**: `summary` in one sentence; `touch`, the globs execution may edit; `preapproved`, tier C paths this iteration is allowed to change, each backed by an active decision; `protected_tests`, the tests that define done.
   - **Scope**: executable items in priority order.
   - **Non-goals**: what will not be done, including tempting adjacent work.
   - **Hard constraints**: quote the relevant invariants from `PROJECT_CONTRACT.md`.
   - **Decisions relied on**: ids from the decision log.
   - **Explicit assumptions**: anything you had to assume, marked as needing confirmation.
   - **Open questions**: carried over unresolved. Say what execution must do when it hits one: stop and ask.
   - **PR plan**: one pull request unless the scope is large or risky. For several, list them in merge order with the scope items each carries and what it depends on. A common split is a minimal working path first, then edge cases, then clean-up.

3. **Write acceptance criteria before any code exists.** For each one:
   - `Verify`: the command that checks it.
   - `Proves`: what a passing run establishes.
   - `Does not cover`: what a passing run leaves unchecked. If you cannot say what a check misses, mark the criterion "needs human review" instead.
   - Put every command in the `wf-verify` block as `AC-n: <command>`.

4. **Set `phase: contracted`** in `state.md` and present the contract for review. Point out the assumptions and the "does not cover" lines specifically; these are where the user's attention pays off.

5. **Confirmation is the user's.** Changing `status` to `confirmed` is tier D. Ask explicitly and name the file. After that the contract is frozen.

## Rules

- Introduce no assumption silently. If it is not in the brief, the gap scan or a decision, it goes under Explicit assumptions.
- Keep the touch list tight. A file outside it will trigger a question during execution, which is the intended behaviour.
- Criteria must be testable. "Looks correct" is not a criterion.
