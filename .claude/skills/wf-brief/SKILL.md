---
name: wf-brief
description: Start a structural iteration by capturing the user's intent in an iteration brief. Use when a change touches a tier C path, crosses modules, or will outlast one session. Creates the iteration directory with brief.md and state.md.
---

# Start an iteration

The brief anchors intent. Its goals, non-goals and constraints must be the owner's own words, because an agent that fills gaps in a vague request produces something that looks finished around an idea that is not, and an agent that writes the constraints writes in the defences it would have added anyway.

## Steps

1. **Check the work-in-progress limit.** Run `node scripts/workflow/session-context.mjs --wip`. If it prints `WIP limit: EXCEEDED` (exit code 1), do not start. Show the user the list it prints and ask them to review those decisions; for each one, say in a line what it makes the product's user do, if anything. Then stop. There is no override: an iteration created while the limit is exceeded fails the document check.

2. **Create the iteration directory** `docs/iterations/YYYY-MM-DD-<topic>/` using today's date and a short kebab-case topic. Copy `brief.md` and `state.md` from `docs/workflow/templates/iteration/`. Set `phase: brief` in `state.md`, and `touchpoints_added: 0`, `touchpoints_removed: 0`.

3. **Get the intent in the user's words.** Two acceptable routes:
   - The user writes a rough draft, however short. Put it in as written.
   - You interview them: at most seven questions, starting with "what do you expect the outcome to look like?" so they state a hypothesis before hearing yours.

4. **Fill `brief.md`.**
   - **Goals, non-goals and constraints** hold the owner's statements, verbatim. Do not polish, merge or extend them. If the owner stated no constraint, the section says so; you do not supply one.
   - **Background and unknowns** you may write. Each unknown is listed, not resolved.
   - **Added by the agent** holds anything else you believe belongs in the brief beyond the owner's literal words. Each line must name the hard limit it rests on: a password or sign-in, a CAPTCHA, a personal fact in none of the user's materials, or consent to something irreversible the user has not given (the product principles in `docs/governance/PROJECT_CONTRACT.md`). A line that names none is deleted, not kept to be safe.

5. **Close the turn** by telling the user the brief is at the path, that it is theirs to edit and commit, and that the next step is `/wf-gap-scan`.

## Rules

- No implementation ideas in the brief. It defines the boundary of exploration.
- Never phrase a constraint for the owner. Lines such as "protect what the user has confirmed" or "do not widen the approval" are exactly the ones that later become stops for the product's user; they appear only if the owner wrote them.
- If the request is really Trivial or Local, say so and offer to just do it instead of opening an iteration.
