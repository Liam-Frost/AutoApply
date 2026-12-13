---
name: wf-gap-scan
description: Blind-spot pass on an iteration brief before anything is frozen. Surfaces missing information, conflicts, the assumptions the agent will make, and at most three questions the owner must answer, each tagged with its decision tier. Use after wf-brief and before wf-contract.
---

# Gap scan

This runs once, before the contract, so that real gaps are seen before execution. Most gaps are closed by the agent's own judgement, stated in the open; only the few that cannot be undone or that touch a hard limit go to the owner.

## Steps

1. **Read** the iteration's `brief.md`, the product principles and hard constraints in `docs/governance/PROJECT_CONTRACT.md`, the owner's rulings that bear on the brief (decisions with `decided_by: human` and their `why`), and the code the brief will plausibly touch. This step is read-only on code. Set `phase: scanning` in `state.md`.

2. **Write `gap-scan.md`** from `docs/workflow/templates/iteration/gap-scan.md` with these sections:
   - **Missing information**: only what would change the implementation route.
   - **Conflicts and trade-offs**: between goals, between a goal and a constraint, between the brief and the code as it is.
   - **Assumptions I will make**: each question you can answer yourself, with your answer. The default answer is that the agent in the product judges at run time and records what it chose. Each line is stated plainly so the owner can strike it.
   - **Questions for the owner**: at most three, one line each, tagged `[B]` or `[C]`, and for tier C whether a decision brief is worth writing. A question belongs here only if a wrong answer would be irreversible or it touches a hard limit (password or sign-in, CAPTCHA, a personal fact in none of the user's materials, consent to something irreversible). Everything else is an assumption above.
   - **Risk notes**: where bugs, duplication or conflicts are likely.

3. **Register tier C questions.** For each one, append an entry to the iteration's `decisions.md` with `tier: C`, `status: open`, `decided_by: human`, `reviewed: false`.

4. **Hand over.** List the questions in your reply, most consequential first, then the assumptions in one line each. Set `phase: deciding`. Say that tier C questions go through `/wf-decide` and that `/wf-contract` comes once nothing blocking is open.

## Rules

- Do not propose an implementation. The scan describes what is unknown, not how to build.
- Answer your own questions and record the answer as an assumption, unless a wrong answer would be irreversible or touches a hard limit.
- An uncertainty is never turned into a run-time review, pending or confirmation state for the product's user. If the scan cannot settle it, the agent in the product settles it at run time and records the choice.
- If the scan shows the goal should be split, say so and let the owner decide whether to narrow the brief.
