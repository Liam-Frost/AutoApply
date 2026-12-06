---
name: wf-adopt
description: Bring an existing project under the workflow. Reads the code and the documents already there, drafts a design freeze that describes the current state, and proposes where each existing document should go. Use right after the workflow is installed into a repository that already has code.
---

# Adopt an existing project

An existing project already has a design, decisions and documents. Adoption writes down what is true today so later sessions can rely on it. It does not redesign anything.

## Steps

1. **Survey.** Read the README, the existing `AGENTS.md` or `CLAUDE.md`, everything under `docs/`, the dependency manifests, the CI configuration and the top-level layout. Read the documents yourself, in full: the later steps cite sources line by line and look for contradictions, and a summary supports neither. Only when the documents run past roughly ten thousand lines, use the `wf-retriever` subagent to tell you which ones matter, and then read those in full yourself.

   Also find out **what the project ships**: packaging scripts, `.dockerignore`, `MANIFEST.in`, a `files` list in a package manifest, release workflows. Installing the workflow added files to the repository (`scripts/workflow/`, `docs/workflow/`, `.agents/` and the tool directories). If the project packages every tracked file, or builds an image from the repository root, those files would go out with the next release. Note what needs excluding and put it in the report. Do not edit the packaging yourself.

2. **Draft `docs/spec/DESIGN_FREEZE.md`** from the installed template, with `status: draft`, describing the project as it is now. End every line with its basis:
   - `[source: path/to/doc.md]` when an existing document says it
   - `[inferred from: path]` when you concluded it from code

3. **Fill the template's two adoption sections.**
   - "Inferred, please confirm": every statement you concluded from code. These are the lines most likely to be wrong. Go through them with the user one by one.
   - "Inconsistencies found": every place where two documents, or a document and the code, disagree. Record both sides and ask. Do not pick a winner.

4. **Write `docs/workflow/ADOPTION.md`**, a report with one row per existing document:

   | Existing document | What it holds | Proposal | Reason |
   |---|---|---|---|
   | `docs/notes/in-progress.md` | what is being worked on and what comes next | archive | the session snapshot now reports this |

   Proposals are `keep`, `merge into <file>` or `archive`. Archiving means moving the file to `docs/archive/`; the user does it, or tells you to. A move breaks the file's own relative links and every link that points to it, so list those with the proposal; they have to be fixed in the same change or the document check fails.

   A file is replaced by the generated snapshot only if all it records is where the work stands: the current phase, what is in progress, what is next. A file that other documents, CI or a pull request template refer to is kept, whatever it is called: a verification ledger, a changelog and a roadmap are not status notes. Search for references to a file before proposing to archive it.

5. **Migrate existing decision records** into `docs/decisions/log.md`.
   - **What counts**: an ADR, a decision log, or a passage that states a choice together with what it was chosen over.
   - **If the project keeps no such records**, do not mine its prose for decisions. Migrate at most the handful that a document states outright and that constrain future changes, and say in the report that they were taken from running text.
   - **Fields**: `decided_by: human`, `status: active`, and an extra line `migrated_from: <path>`, which must be a file that exists. Set `reviewed: false`: the decision is the owner's, but the wording of the entry is yours, and they have not seen it yet. Go through the migrated entries with the user and set `reviewed: true` on each as they confirm it.
   - **Date** of the id: the date the source gives; failing that, the date the decision took effect if the git history shows it (the commit or release that introduced it); failing that, today's.
   - **Tier**: C when the decision would be expensive to undo. That covers a data model, a public interface, a dependency, the release process, and the architecture itself, such as how the system is split into processes or which component owns what. Otherwise B.
   - **`rejected`**: only when the source names the alternatives.
   - **`why`**: the source's own words. A long reason may continue on indented lines under the field, with blank lines between paragraphs. If the source gives no reason, leave `why` empty and list the entry for the user; never invent one. The document check warns about such an entry and does not fail.
   - Run `node scripts/workflow/build-index.mjs` as soon as the entries are written. The document check fails until the index is regenerated.

6. **Propose the governance content.** Put the proposals in the report first. `PROJECT_CONTRACT.md` and `workflow.config.json` are tier D: the user's answers to the report settle what goes in, and you still ask at the moment you write to each file, saying what you are about to write.
   - **Hard constraints**, drawn from what the code and documents already enforce. Propose permanent non-goals only where a document states them. Leave the stability checkboxes for the user to tick.
   - **Tier C paths.** State the cost first: a change that touches a tier C path becomes a structural change, with a full iteration and a deep review. So propose narrow paths that define something (schemas, migrations, dependency manifests, published interface definitions, CI configuration), and not a hub file that most changes pass through. Then measure, and let the user choose with the numbers in view:
     - For each candidate, count the recent commits that touched it: `git rev-list --count --since="3 months ago" HEAD -- <path>`, against the total from `git rev-list --count --since="3 months ago" HEAD`.
     - Also count the commits that touched at least one path of the whole proposed set. If that is more than about a quarter of recent commits, the set is too wide: most work would turn into full iterations. Narrow it.
     - Read the numbers before presenting them. A generated file, a hand-edited changelog and a dependency manifest that a bot bumps all look busier than the decisions they hold. Say so where it applies.
   - **`smoke` commands** the project already uses to check itself.
   - **Commit convention.** Read the last fifty commit subjects (`git log -50 --format=%s`). If most already follow Conventional Commits, keep the default. If the project has another consistent style, show the user a few examples and ask which to use from now on: switch to Conventional Commits, or keep theirs by setting `commit.convention` to `custom` with a matching `commit.pattern`, or `none`. If their subjects run long, raise `commit.max_subject` to fit. History is never rewritten. If the repository squash-merges, say that the commit on the main line takes the pull request's title, so the title is what needs checking (see `docs/workflow/templates/ci-example.yml`).
   - **Merge policy.** Ask once what `delivery.merge` should be: `manual`, `ask`, `auto` or `agent`. Do not pick for them.
   - **Release process.** Look for release workflows, scripts, tags and documents. Do not replace an existing process. Record its steps in `release.commands`, in order and in the project's own terms, including steps a person performs; record runnable post-release checks in `release.verify`. If the project decides its own version numbers and change notes, set `release.versioning` to `project`. Ask what `release.mode` should be, and point out any existing project rule it would contradict.
   - **Pull request template.** If the project has its own, it stays. Note any section or checkbox that CI depends on, so `/wf-pr` keeps it.
   - **Language.** `language` covers the workflow's documents and your replies. Commit messages, pull request text and the project's published documents keep the language the project already uses; the workflow block in `AGENTS.md` already says this. Propose a sentence for the project part of `AGENTS.md` only if it needs to name the languages or settle a case the rule leaves open.
   - **Whether the workflow's documents are committed.** They are meant to be: the snapshot, other tools and a fresh clone all depend on them. If the repository is public, say so, and let the user decide knowing that decision logs and briefs become public with it.

7. **Confirm and finish.** Marking the freeze `status: confirmed` is tier D: ask, naming the document. Then run `node scripts/workflow/build-index.mjs` and `node scripts/workflow/lint-docs.mjs`.

8. **Optional acknowledgement.** If the user has not already been asked in this session, ask once whether they would like a line at the end of the project's README saying it is developed with this workflow:

   ```markdown
   This project is developed with [Vibe Coding Workflow](https://github.com/Liam-Frost/Vibe_Coding_Workflow).
   ```

   Add it only on a yes: one line appended at the end, written in the README's own language, with nothing else in the README changed. If the README exists in several languages, add the line to each in its language. On a no, drop it and do not ask again.

## Rules

- Never delete, move or rewrite a document that was already in the project. `ADOPTION.md` proposes; the user decides and carries it out or tells you to. The acknowledgement line in step 8 is the one exception, and only with the user's yes.
- Keep the project's existing `AGENTS.md` content. The workflow block sits between its own markers.
- Where a project rule and a workflow default pull in different directions, the project rule stands until the user says otherwise. Record the conflict in the report.
- Collect everything that needs the user's answer into one numbered list at the end of the report, and present that list instead of asking piecemeal. The list decides what to write. It does not replace the question you ask each time you write to a tier D file.
