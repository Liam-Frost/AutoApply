---
name: wf-brief
description: Start a structural iteration by capturing the user's intent in an iteration brief. Use when a change touches a tier C path, crosses modules, or will outlast one session. Creates the iteration directory with brief.md and state.md.
---

# Start an iteration

The brief anchors intent. Its goals and non-goals must be the user's own, because an agent that fills gaps in a vague request produces something that looks finished around an idea that is not.

## Steps

1. **Check the work-in-progress limit.** Read the workflow snapshot. If it warns that unreviewed agent decisions exceed the limit, do not start. Tell the user what is waiting for their review and stop, unless they explicitly override.

2. **Create the iteration directory** `docs/iterations/YYYY-MM-DD-<topic>/` using today's date and a short kebab-case topic. Copy `brief.md` and `state.md` from `docs/workflow/templates/iteration/`. Set `phase: brief` in `state.md`.

3. **Get the intent in the user's words.** Two acceptable routes:
   - The user writes a rough draft, however short. Put it in as written.
   - You interview them: at most seven questions, starting with "what do you expect the outcome to look like?" so they state a hypothesis before hearing yours.

4. **Fill `brief.md`.** Copy the user's statements into Frozen Goals and Non-Goals verbatim. Do not polish, merge or extend them. Your own contributions go only into Background, Known Constraints and Unknowns, and each unknown is listed, not resolved.

5. **Close the turn** by telling the user the brief is at the path, that it is theirs to edit and commit, and that the next step is `/wf-gap-scan`.

## Rules

- No implementation ideas in the brief. It defines the boundary of exploration.
- If the request is really Trivial or Local, say so and offer to just do it instead of opening an iteration.
