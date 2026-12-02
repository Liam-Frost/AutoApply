#!/usr/bin/env node
// Reports the decision tier of one or more paths. Hooks call the library directly; this CLI is for
// people, git hooks and debugging.
//   node scripts/workflow/guard-path.mjs src/db/schema.sql docs/governance/PROJECT_CONTRACT.md
import { findRoot } from './lib/core.mjs';
import { evaluateEdit } from './lib/guard.mjs';

const files = process.argv.slice(2);
if (!files.length) {
  console.error('usage: guard-path.mjs <path> [<path> ...]');
  process.exit(2);
}
const root = findRoot(process.cwd());
let asks = 0;
for (const file of files) {
  const r = evaluateEdit(root, file, { cwd: process.cwd() });
  if (r.decision === 'ask') {
    asks += 1;
    console.log(`ask   [tier ${r.tier}] ${r.target}\n      ${r.reason}`);
  } else {
    console.log(`allow          ${r.target}`);
  }
}
process.exit(asks ? 1 : 0);
