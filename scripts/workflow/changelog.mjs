#!/usr/bin/env node
// Proposes the next version and the change notes from the commits since the last release tag.
// With Conventional Commits: feat bumps the minor version, fix and perf the patch version, and a
// breaking change ("!" or a "BREAKING CHANGE:" footer) the major version.
//   node scripts/workflow/changelog.mjs                  print the proposal
//   node scripts/workflow/changelog.mjs --version 2.0.0  use this version instead of the proposed one
//   node scripts/workflow/changelog.mjs --json           print the raw proposal
// The notes also list the tier C decisions made since the last release and what the acceptance
// checks of the included iterations do not cover.
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { findRoot, loadConfig } from './lib/core.mjs';
import { proposeRelease, renderChangelog } from './lib/release.mjs';

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const root = findRoot(process.cwd());
  const p = proposeRelease(root, loadConfig(root));
  const idx = args.indexOf('--version');
  const version = idx >= 0 ? args[idx + 1] : p.version;

  if (args.includes('--json')) {
    console.log(JSON.stringify({ ...p, version }, null, 2));
  } else {
    console.log(`Last release tag: ${p.tag || 'none'}`);
    console.log(`Commits since then: ${p.commits.length}`);
    if (idx >= 0) console.log(`Version: ${version} (given)`);
    else if (!p.derivable) {
      console.log(`Proposed version: none. A version cannot be derived here: ${p.reason}.`);
      console.log('Choose the version yourself or follow the project\'s own process, then pass it with --version.');
    } else {
      console.log(`Proposed version: ${version} (bump: ${p.bump})`);
      if (p.commits.some((c) => c.type === 'other')) {
        console.log('Note: some commits do not follow Conventional Commits and are listed under "Other changes".');
      }
    }
    const now = new Date();
    const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`; // local date, not UTC
    console.log(`\n${renderChangelog({ version, date: today, commits: p.commits, decisions: p.decisions, gaps: p.gaps })}`);
  }
}
