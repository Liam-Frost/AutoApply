#!/usr/bin/env node
// Prints delivery status from GitHub: default-branch CI, the active iteration's pull requests,
// and open code-scanning, dependency and secret-scanning alerts. Needs the gh CLI, signed in.
//   node scripts/workflow/delivery-status.mjs             use the cache; fetch only if there is none
//   node scripts/workflow/delivery-status.mjs --refresh   fetch now and update the cache
//   node scripts/workflow/delivery-status.mjs --json      print the raw status object
// The session snapshot reads the same cache and refreshes it in the background when it is stale.
import { findRoot, loadConfig } from './lib/core.mjs';
import { fetchStatus, readCachedStatus, writeCachedStatus, renderDelivery } from './lib/delivery.mjs';

const args = process.argv.slice(2);
const root = findRoot(process.cwd());

let status = args.includes('--refresh') ? null : readCachedStatus(root);
if (!status) {
  status = fetchStatus(root);
  writeCachedStatus(root, status);
}

if (!args.includes('--quiet')) {
  if (args.includes('--json')) console.log(JSON.stringify(status, null, 2));
  else if (!status.available) console.log('Delivery status unavailable: gh is not installed, not signed in, or this is not a GitHub repository.');
  else {
    const { lines, warnings } = renderDelivery(status, loadConfig(root));
    console.log(lines.join('\n'));
    if (warnings.length) console.log(`\nWarnings:\n${warnings.map((w) => `- ${w}`).join('\n')}`);
  }
}
