---
name: wf-pr
description: Deliver an iteration through pull requests on GitHub. Opens the PR from the iteration's files, waits for the checks, fixes or re-runs what fails, handles code-scanning alerts and bot review comments, merges according to the project's policy, and confirms the default branch is healthy afterwards. Also resumes a delivery that is already under way. Use after wf-review.
---

# Deliver through pull requests

Needs the `gh` CLI, signed in. Read `delivery` in `docs/governance/workflow.config.json` first: `merge` is the project's merge policy, `max_reruns` and `max_fix_attempts` are the limits used below.

## Before opening anything

1. Run `node scripts/workflow/lint-docs.mjs`. Any error stops here: an open blocker in `review.md`, a contract without its touchpoint or real-output section, a review by the implementer's own model family.
2. Run `node scripts/workflow/verify.mjs`. It must pass.
3. If the iteration already has pull requests (`prs` in `state.md`), run `node scripts/workflow/delivery-status.mjs --refresh` and continue from where things stand instead of starting over.
4. Set `phase: delivering` in `state.md`.

## Open the pull request

- Follow the contract's PR plan. One pull request at a time, in the planned order.
- The title follows the commit convention (`commit` in the config), because a squash merge turns it into the commit subject and no local hook ever checks it. Check it before creating the pull request: `node scripts/workflow/lint-commit.mjs --title "<title>"`.
- **The body.** If the project has its own pull request template (`.github/pull_request_template.md` or similar), that template is the base: keep every section and every checkbox in it, since CI may depend on them, and add below it the sections it lacks from `docs/workflow/templates/pull-request.md`. If the project has none, use the workflow's template as it is.
- Fill the sections from the iteration's files: the verification report pasted as it is, every entry of `decisions.md` with the unreviewed ones marked, the user touchpoints added and removed with the net count, the contract's "Does not cover" lines, the review's must-read list.
- "What these checks do not cover" always says whether the real-output acceptance was done, on which scenarios and artefacts, and by whom (the owner, or which model). If it was not done, say so in the first line of that section; a pull request whose tests pass but whose real output nobody has looked at is not described as done.
- Write the title and body in the language the project's pull requests already use, which is not necessarily `language` in the config.
- Push the branch, create the pull request with `gh pr create`, and add its number to `prs` in `state.md`.

## Wait for the checks, then deal with each result

Wait with `gh pr checks <number> --watch --fail-fast`. If your tool can subscribe to pull request events or schedule a wake-up, prefer that to holding the session open.

For a failed check, read the log (`gh run view <run-id> --log-failed`) and classify it before touching anything:

| Kind | What to do |
|---|---|
| Caused by this change | Fix it, commit, push |
| Flaky | Re-run with `gh run rerun <run-id> --failed`, at most `max_reruns` times for the same job. Note it in `state.md` |
| Failing before this change | Do not fix it in this pull request. Report it |
| Infrastructure | Re-run once. If it fails again, report it |

You may push fix commits to a pull request branch you opened without asking. These are not fixes, and each is a tier C question:

- changing a test's assertion, or skipping or deleting a test
- disabling or loosening a check
- editing CI configuration
- dismissing or ignoring a scanning alert

## Scanning alerts and review comments

- **Code scanning** on the pull request: `gh api "repos/{owner}/{repo}/code-scanning/alerts?ref=refs/pull/<number>/merge&state=open"`.
- **Review comments**: `gh pr view <number> --json reviews,comments` and `gh api repos/{owner}/{repo}/pulls/<number>/comments`.

Give every item a disposition, by the same standard as the internal review: act on it only if it describes a failure that can really happen in this project. Do not apply a suggestion just because a tool made it, and do not add defensive code to quiet one.

- A real problem inside the touch list: fix it. If the only fix you see adds a user touchpoint (a stop, a confirmation, a pending state, a setting), it is a tier C question for the owner, not a fix you push.
- Not a problem here: say why. Reply directly to a bot's comment. For a comment written by a person, draft the reply and give it to the user to send.
- A false positive in scanning: propose dismissing it with the reason. Dismissing is tier C.

## Merge

Follow `delivery.merge`:

| Value | What you do |
|---|---|
| `manual` | Do not merge. Report that the pull request is ready and stop |
| `ask` | Ask the user. Merge only on a yes for this pull request |
| `auto` | Enable GitHub's own auto-merge with `gh pr merge <number> --auto --squash`. If the repository has no required checks, auto-merge would merge at once, so treat it as `ask` instead |
| `agent` | Merge it yourself with `gh pr merge <number> --squash --delete-branch` once you have checked, on the latest commit: every check passed, no open code-scanning alert, every review thread resolved. Say the three results in your report. Do not enable GitHub's auto-merge. Tier C and D changes are still asked first |

Never bypass branch protection and never force-push.

## After a merge

1. Find the run the merge triggered on the default branch (`gh run list --commit <merge-sha>`) and wait for it (`gh run watch <run-id> --exit-status`).
2. If it fails, treat it as urgent: report it at once and propose a fix or a revert. Do not start the next pull request on top of a broken default branch.
3. Continue with the next pull request in the plan, or, after the last one, say that the next step is `/wf-consolidate`.

## When to stay and when to leave

- **Several pull requests and `merge: auto` or `agent`**: stay in the session. Wait for each merge, confirm the default branch, rebase the next branch, carry on.
- **Anything else**: after opening the pull request and dealing with the first round of results, update `state.md` and end the turn. The session snapshot reports where things stand next time.

## Stop and ask the user when

- a tier C or tier D question comes up
- the same check still fails after `max_fix_attempts` fixes
- a failure predates this change
- a person's review comment needs an answer

## Rules

- Keep `state.md` current: pull request numbers, what is waiting, what was re-run and why.
- Fixes stay inside the contract's touch list. A file outside it triggers a question, as during execution.
- A green check proves what that check tests and nothing more. Do not describe the change as verified beyond the contract's criteria.
