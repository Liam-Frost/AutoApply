---
name: wf-decide
description: Research one technical decision and write a self-contained decision brief to a file, so the user can understand the options without the explanation filling the working session. Use for any tier C question, or whenever the user asks for a long explanation of a technical choice.
---

# Decide one thing

The explanation belongs in a file. The session that will later execute should carry the conclusion only, otherwise rejected options linger in context and leak into the implementation.

A brief written by the agent that will build the result tends to offer only different strengths of the same safeguard, priced in development time. So every brief has to price the option of adding nothing, and price every option in the product user's time as well.

## Steps

1. **Name the decision.** Give it an id `D-YYYYMMDD-short-name`. If no log entry exists yet, append one with `status: open` to the iteration's `decisions.md`, or to `docs/decisions/log.md` outside an iteration.

2. **Delegate the research** to the `wf-researcher` subagent. Give it the question, the product principles and the relevant hard constraints from `docs/governance/PROJECT_CONTRACT.md`, the owner's earlier rulings that bear on it (with their `why`), the relevant lines of the brief, and the output path `docs/decisions/briefs/<id>.md`. It starts from the template `docs/workflow/templates/decision-brief.md`. The brief must contain:
   - the option **"no new touchpoint: the agent decides at run time"**, described and costed as fairly as the others, with its real risk and not a worst case;
   - for every option, a **cost to the user** next to the development cost: extra stops, clicks, waits and to-do cards per week, estimated from real data where there is any (the real instance's records, logs, counts), and saying so where it is a guess;
   - for every option that adds a stop or a review, its own **risk**: what is missed or delayed while the work waits for a person;
   - under "what would change this recommendation", at least one thing that would make it **less** defensive.

3. **Do not paste the brief into the conversation.** Reply with its path and at most three lines: what the options are and which one the brief recommends. Leave the "Your first guess" section of the brief for the user to fill before they read further.

4. **Point to a side channel for follow-up questions**, in this order of preference:
   - a side question, for something one or two sentences will answer
   - a fork of this session, for back-and-forth
   - a fresh session told to read the brief, where neither exists

   If a follow-up uncovers something that changes the picture, add it to the brief file. That file is the only thing that travels back.

5. **Record the outcome** when the user decides. Update the log entry: `status: active`, `decided_by: human`, `reviewed: true`, `rejected:` with one clause per rejected option, `brief:` with the path. Ask the user for the reason in their own words and write it into `why:` exactly as given.
   - If what they give is only the option's letter or number, "as recommended" or the like, or is word for word the `why` of another decision, write `why: 负责人选了选项，未给理由` instead (the project's language; in English projects `owner chose the option; no reason given`). Tell the user you did, and that they can still add a reason.
   - A decision recorded that way cannot later be cited to justify a user touchpoint. A touchpoint needs the owner's own words approving it.

6. **If the decision is architectural**, also create an ADR from `docs/workflow/templates/ADR.md` and link it from the log entry.

7. Run `node scripts/workflow/build-index.mjs`.

## Rules

- Never fill in `why:` yourself, and never draft a reason for the owner to accept. The fixed "no reason given" text in step 5 is the only thing you write there.
- The brief compares consequences in this project, under its constraints and its product principles. Generic pros and cons are not enough.
- A tier B question does not need this skill. Decide it, log it, move on. A question whose answer would add a user touchpoint is never tier B.
