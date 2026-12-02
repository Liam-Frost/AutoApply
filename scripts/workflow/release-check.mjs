#!/usr/bin/env node
// Release readiness: a deterministic checklist run before any release or deployment.
//   node scripts/workflow/release-check.mjs               run every check, querying GitHub afresh
//   node scripts/workflow/release-check.mjs --offline     skip GitHub (CI and alerts become unknown)
//   node scripts/workflow/release-check.mjs --skip-smoke  do not run the smoke commands
// Exit 0 when no blocking check fails, 1 otherwise. A failed check can be accepted by the project
// owner, but that is their call to make explicitly; this script only reports.
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { findRoot, loadConfig } from './lib/core.mjs';
import { fetchStatus, writeCachedStatus } from './lib/delivery.mjs';
import { releaseReadiness } from './lib/release.mjs';
import { runChecks } from './verify.mjs';

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const root = findRoot(process.cwd());
  const cfg = loadConfig(root);

  let status = null;
  if (!args.includes('--offline')) {
    status = fetchStatus(root);
    writeCachedStatus(root, status);
  }
  const commands = cfg.smoke || [];
  const smoke = !args.includes('--skip-smoke') && commands.length ? runChecks(root, commands.map((cmd, i) => ({ id: `SMOKE-${i + 1}`, cmd }))) : null;

  const results = releaseReadiness(root, cfg, { status, smoke });
  console.log('## Release readiness\n');
  console.log('| Check | Result | Detail |');
  console.log('|---|---|---|');
  for (const r of results) console.log(`| ${r.id} | ${r.ok ? 'ok' : r.blocking ? 'BLOCKING' : 'not checked'} | ${r.detail} |`);
  const blocking = results.filter((r) => !r.ok && r.blocking);
  console.log(blocking.length ? `\n${blocking.length} blocking check(s) failed.` : '\nReady: no blocking check failed.');
  process.exit(blocking.length ? 1 : 0);
}
