---
name: wf-contract
description: Draft the implementation contract that freezes an iteration's scope, touch list, constraints, user touchpoints and acceptance criteria, including acceptance on a real output. Use when the gap scan's blocking questions are answered. The contract becomes the only input to execution.
---

# Draft the contract

The contract turns discussion into a boundary that can be executed and audited. Whoever executes will read this file and nothing else, so everything needed must be in it or referenced from it.

## Steps

1. **Check readiness.** Read `brief.md`, `gap-scan.md` and the iteration's `decisions.md`. If a tier C entry that blocks the route is still `open`, stop and name it.

2. **Write `contract.md`** from `docs/workflow/templates/iteration/contract.md`, with `status: draft`:
   - **Frontmatter**: `summary` in one sentence; `touch`, the globs execution may edit; `preapproved`, tier C paths this iteration is allowed to change, each backed by an active decision; `protected_tests`, the tests that define done.
   - **Scope**: executable items in priority order.
   - **Non-goals**: what will not be done, including tempting adjacent work.
   - **Hard constraints**: quote the relevant product principles and invariants from `PROJECT_CONTRACT.md`.
   - **Decisions relied on**: ids from the decision log.
   - **Explicit assumptions**: the gap scan's assumptions and anything else you had to assume. The default for anything not settled is that the agent in the product judges at run time and records it.
   - **Open questions**: carried over unresolved. Say what execution must do when it hits one: stop and ask.
   - **PR plan**: one pull request unless the scope is large or risky. For several, list them in merge order with the scope items each carries and what it depends on. A common split is a minimal working path first, then edge cases, then clean-up.

3. **User touchpoints** (mandatory section). A user touchpoint is anything that makes the product's user act or learn something: a stop, a question, a confirmation, an approval, a required setting, a per-item grant, a pending or needs-review state, a new kind of to-do card, a new status word. List every touchpoint this iteration adds or removes in the `wf-touchpoints` block, one row each: `+` or `-`, what it is, the hard limit it rests on (`sign-in`, `captcha`, `missing-fact`, `irreversible-consent`), and the owner's own words approving it, quoted. A removed one needs neither. An added one without a hard limit, or without the owner's words, does not go in the contract: take it out of the scope. State the net count. A decision recorded as "no reason given" is not the owner's words.

4. **Real-output acceptance** (mandatory section). For every user-visible capability the iteration builds or changes:
   - the real scenario, named by its id in the owner's case set (kept on the owner's machine, never committed);
   - the real model that will run it;
   - the artefact that will be shown to a person: the letter, the résumé, the filled record, a screenshot;
   - who looks at it: the owner, or a reviewer from another model family who judges whether the user would be satisfied, was asked anything unnecessary, or got less done than before.

   Passing tests are not acceptance. The charter's rule that tests call no real AI service and open no real site governs the automated suite only; this acceptance runs outside it, on purpose. If the iteration has no user-visible capability, the section says so in one line.

5. **Write acceptance criteria before any code exists.** For each one:
   - `Verify`: the command that checks it.
   - `Proves`: what a passing run establishes.
   - `Does not cover`: what a passing run leaves unchecked. If you cannot say what a check misses, mark the criterion "needs human review" instead.
   - Put every command in the `wf-verify` block as `AC-n: <command>`.

6. **Set `phase: contracted`** in `state.md` and present the contract for review. Point out the touchpoints, the assumptions and the "does not cover" lines specifically; these are where the user's attention pays off.

7. **Confirmation is the user's.** Changing `status` to `confirmed` is tier D. Ask explicitly and name the file. After that the contract is frozen.

## Rules

- Introduce no assumption silently. If it is not in the brief, the gap scan or a decision, it goes under Explicit assumptions.
- Never replace a step that needs understanding, selection or writing with a rule, a template or copying. If the scope reads that way, rewrite it so the model does the work and a check verifies it.
- Keep the touch list tight. A file outside it will trigger a question during execution, which is the intended behaviour.
- Criteria must be testable. "Looks correct" is not a criterion; "the owner read the letter and would send it" is, because it names who looked at which artefact.
