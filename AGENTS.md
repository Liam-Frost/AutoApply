# Rules for coding agents

These apply to any AI agent working in this repository (Claude Code, Codex, Copilot and the like). The project's own
rules for contributors are in [CONTRIBUTING.md](CONTRIBUTING.md); read it first.

## Release notes

- A change a user notices comes with a **change fragment** in the same pull request:
  `python scripts/release.py change --type <type> --scope <scope> --summary-en "..." [--summary-zh "..."] [--summary-fr "..."] [--details "..."]`.
  If your branch already has a pending fragment for the feature, update that file instead of adding another.
  No fragment for refactoring, tests, CI or contributor docs: say "No user-visible change" in the pull request.
- Then run `python scripts/release.py validate` and fix what it reports.
- **Never edit generated files**: `CHANGELOG.md` and `backend/autoapply/releases.json` are made by
  `release.py generate` / `prepare`. A released fragment (one named in `changes/releases/*.json`) is changed only
  together with `release.py correct <version> <id> --reason "..."`; version numbers only by `release.py prepare`.
- **Never create or push a git tag, never run `release.py publish --yes`, never create a GitHub release** without the
  owner's explicit word for that release. `prepare` only on the owner's request; `publish` without `--yes` (a dry run)
  is fine.

## Everything else

- Do not commit secrets or personal data (names, e-mail addresses, application records) - not in code, tests,
  screenshots or logs.
- Run `uv run pytest` (and `cd frontend && npm test` for the interface) before saying a change works, and say what you
  ran it against.
- The interface: `docs/component-guidelines.md` and `docs/ux-writing-glossary.md`; every text is an i18n key.
- Code comments and the details of a change fragment are written in English.

How fragments and releases work: [docs/release-workflow.md](docs/release-workflow.md) (how to),
[docs/release-architecture.md](docs/release-architecture.md) (design).

<!-- workflow:start -->
## Product principles

These rank with the hard constraints (`docs/governance/PROJECT_CONTRACT.md` section 0). A rule that makes the user do more, without a hard limit behind it, breaks them.

1. The agent understands, judges and writes; the program verifies facts and keeps a record. A check must not replace, restrict or take away the agent's work.
2. Only a hard limit interrupts the user: a password or sign-in; a human verification; a personal fact that is in none of their materials; consent to something irreversible they have not given.
3. When unsure, the agent chooses, records it, and it can be undone. A note beats a stop; undo beats confirm.
4. A user who dislikes a result tells the agent, and the agent remembers. No new setting to configure beforehand.
5. Resubmitting is fine. Only applications sent by e-mail need care about duplicates.
6. Defaults are the automatic ones. An upgrade never lowers the automation a user already has.
7. Done means a real output: a real model, real material, the final artefact, looked at by a person. Passing tests only show nothing regressed.

A **user touchpoint** is anything that makes the user act or learn: a stop, a question, a confirmation, an approval, a required setting, a per-item grant, a pending state, a new kind of card, a new status word. Adding one is tier C whatever files it touches: ask first, and name the hard limit. When you cannot tell whether something is a hard limit, treat it as not one and log the decision.

## Engineering workflow

This project runs on a file-driven workflow. State lives in the repository, not in chat. Where chat and files disagree, files win.

### Before you start

Run `node scripts/workflow/session-context.mjs` and read its output, unless a block titled "Workflow snapshot" is already in your context. It gives the product principles, the hard constraints, the active iteration, open decisions and warnings. If it shows `## Error: work-in-progress limit`, do not start an iteration; `node scripts/workflow/session-context.mjs --wip` lists what waits for the owner's review.

### Language

Write the workflow's documents and your replies in the language named by `language` in `docs/governance/workflow.config.json`. Keep machine-read keys (frontmatter keys, decision field names) in English. Commit messages, pull request text and the project's own published documents stay in the language the project already uses for them.

### Size the change first

| Level | When | What to do |
|---|---|---|
| Trivial | No behaviour change | Do it |
| Local | Local behaviour change, no tier C path, fits in one session | Say what you will change, do it, log tier B decisions in `docs/decisions/log.md` |
| Structural | Touches a tier C path, crosses modules, or will outlast one session | Run a full iteration, starting with `/wf-brief` |

A full iteration is `/wf-brief`, `/wf-gap-scan`, `/wf-decide` per open question, `/wf-contract`, `/wf-execute` in a fresh session, `/wf-review`, `/wf-pr`, `/wf-consolidate`. Releases go through `/wf-release`.

### Decision tiers

| Tier | Meaning | What you do |
|---|---|---|
| A | Local, reversible, nobody would choose differently | Decide. No record |
| B | Reversible, but a future maintainer would care | Decide, then append a log entry with `decided_by: agent` and `reviewed: false` |
| C | Hard to undo or reaching beyond this iteration: public API, data model, new dependency, files outside the touch list, acceptance criteria | Ask first. Needs a decision brief. The user writes `why` |
| D | Governance documents, confirmed frozen documents, confirmation fields, destructive commands | Ask every time, naming the document and the exact change. Never pre-approved. Subagents may only propose |

The path-to-tier mapping is in `docs/governance/workflow.config.json` and hooks enforce it. A blocked edit is a question for the user, not an obstacle to route around.

Never write the `why` of a tier C decision on the user's behalf. Never settle an unknown silently: record it as `status: open`.

### Where things are

Read these on demand, not up front.

| File | Read it when |
|---|---|
| `docs/governance/PROJECT_CONTRACT.md` | A change might touch an invariant |
| `docs/spec/DESIGN_FREEZE.md` | Deciding whether something is in scope for the project |
| `docs/iterations/<id>/contract.md` | Executing. It is your only brief |
| `docs/iterations/<id>/state.md` | Resuming work |
| `docs/governance/DECISION_INDEX.md` | Looking for a past decision (generated file) |
| `docs/decisions/briefs/` | You need the reasoning behind a tier C decision |
| `docs/adr/` | Architecture-level decisions |
| `docs/workflow/templates/` | Creating any workflow document |

### Writing back

- During an iteration, update `state.md` at each milestone: progress, next step, blockers. If nothing needs recording, add a line `no-update: <reason>`.
- Append decisions to the iteration's `decisions.md`, or to `docs/decisions/log.md` outside an iteration. Logs are append-only: change a `status`, never rewrite an entry.
- Do not hand-edit `DECISION_INDEX.md`. Regenerate it with `node scripts/workflow/build-index.mjs`.
- Record only what the code cannot tell a reader: intent, constraints, reasons, in-flight state, pitfalls.

### Explanations

When the user asks you to explain a technical choice and the answer would run past a few paragraphs, write it into a decision brief with `/wf-decide` instead of into this session. Then suggest they follow up in a side question, a fork, or a fresh session that reads the brief. The context that executes should hold conclusions, not the debate.

### Delivery

- Commit messages follow `commit` in the config (Conventional Commits unless changed). Pull request titles use the same format.
- Merging follows `delivery.merge`; tagging, publishing and deploying follow `release.mode`. Read the value; do not assume one.
- Whoever merges a pull request deletes its branch right away, on GitHub and locally (`gh pr merge <number> --squash --delete-branch`). `gh` skips the remote branch when the local one cannot be deleted (for example because a worktree has it checked out), so check with `git ls-remote --heads origin <branch>` and, if it is still there, run `git push origin --delete <branch>`. Never delete `master`, `legacy-v0`, or the owner's local-only branches.
- A failing check is fixed in the code. Changing an assertion, skipping a test, loosening a check, editing CI configuration or dismissing a scanning alert is tier C.
- Act on a review finding or a tool's suggestion only when it describes a failure that can really happen here. Validate where data enters the system; do not add defence against what internal callers already rule out.
- A blocker cites an observed failure (a real run, real data, a log, a failing existing test). A fix that adds a user touchpoint needs the owner's own words, not just a test. Structural iterations are reviewed by a different model family from the one that implemented them.

### Reporting finished work

Evidence first (commands run and their output, and for user-visible work the real output a person looked at), then decisions and assumptions made, then what was not done or not verified, then the summary.
<!-- workflow:end -->
