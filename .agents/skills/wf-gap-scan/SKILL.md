---
name: wf-gap-scan
description: Blind-spot pass on an iteration brief before anything is frozen. Surfaces missing information, conflicts, assumptions the agent refuses to make, and the questions the user must answer, each tagged with its decision tier. Use after wf-brief and before wf-contract.
---

# Gap scan

This runs once, before the contract, so that gaps are closed by the user instead of being filled in silently during execution.

## Steps

1. **Read** the iteration's `brief.md`, the hard constraints in `docs/governance/PROJECT_CONTRACT.md`, and the code the brief will plausibly touch. This step is read-only on code. Set `phase: scanning` in `state.md`.

2. **Write `gap-scan.md`** from `docs/workflow/templates/iteration/gap-scan.md` with these sections:
   - **Missing information**: only what would change the implementation route.
   - **Conflicts and trade-offs**: between goals, between a goal and a constraint, between the brief and the code as it is.
   - **Refused assumptions**: things you could guess and will not.
   - **Questions for the user**: one line each, tagged `[B]` or `[C]`, and for tier C whether a decision brief is worth writing.
   - **Risk notes**: where bugs, duplication or conflicts are likely.

3. **Register tier C questions.** For each one, append an entry to the iteration's `decisions.md` with `tier: C`, `status: open`, `decided_by: human`, `reviewed: false`.

4. **Hand over.** List the questions in your reply, most consequential first. Set `phase: deciding`. Say that tier C questions go through `/wf-decide` and that `/wf-contract` comes once nothing blocking is open.

## Rules

- Do not propose an implementation. The scan describes what is unknown, not how to build.
- Do not answer your own questions, even when the answer looks obvious.
- If the scan shows the goal should be split, say so and let the user decide whether to narrow the brief.
