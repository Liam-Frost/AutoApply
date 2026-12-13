---
name: wf-quiz
description: Quiz the user on a decision brief or a diff before they confirm or merge, to check that they understand what they are approving. Optional. Use when the user asks for it, or offer it before a high-stakes merge.
---

# Quiz before approving

Approving something you cannot explain is how understanding erodes without anyone noticing. This is a quick self-check, not an exam.

## Steps

1. **Pick the material**: a decision brief, a contract, or the diff of an iteration. Ask which if it is unclear.

2. **Write three questions** that someone who understands the material could answer in a sentence or two each:
   - one about **why**: the reason behind the main choice, or why an alternative was rejected
   - one about **consequence**: what breaks, or what must change, if a stated assumption turns out false; or, when the material adds or removes a user touchpoint, what the product's user now has to do that they did not before
   - one about a **specific spot**: a line, a default or an edge case picked from the material

   Do not ask about trivia, naming or anything answerable by skimming headings.

3. **Ask them one at a time** and wait for each answer. Do not show the answers in advance.

4. **Grade plainly.** For each answer say whether it is right, partly right or wrong, and give the correct answer with a pointer to where it is in the material.

5. **Close** with the score and, for anything missed, the part worth re-reading. If the user set a rule such as "merge only on a perfect score", hold them to it and say so.

## Rules

- Do not soften a wrong answer into a right one.
- Do not record quiz results in the repository unless the user asks.
