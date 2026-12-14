#!/usr/bin/env node
// Prints the cold-start snapshot. Run it at the start of any session, or paste its output into a
// chat tool that has no hooks.
//   node scripts/workflow/session-context.mjs            print the snapshot
//   node scripts/workflow/session-context.mjs --count    also count this as a new session
//   node scripts/workflow/session-context.mjs --consolidated   reset the consolidation counter
//   node scripts/workflow/session-context.mjs --wip      check the work-in-progress limit before a
//                                                        new iteration; exit 1 when it is exceeded
import { findRoot } from './lib/core.mjs';
import { buildSnapshot, markConsolidated, renderWip, wipStatus } from './lib/snapshot.mjs';

const args = process.argv.slice(2);
const root = findRoot(process.cwd());

if (args.includes('--consolidated')) {
  markConsolidated(root);
  console.log('Consolidation counter reset.');
} else if (args.includes('--wip')) {
  const wip = wipStatus(root);
  console.log(renderWip(wip).join('\n'));
  process.exit(wip.exceeded ? 1 : 0);
} else {
  console.log(buildSnapshot(root, { count: args.includes('--count') }));
}
