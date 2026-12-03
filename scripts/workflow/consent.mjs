#!/usr/bin/env node
// One-shot consent tokens, for tools whose hooks cannot prompt the user themselves.
// Record consent only after the user has agreed in the conversation. Each token covers one target,
// is consumed by the next attempt, and expires after a few minutes. Every grant is logged.
//   node scripts/workflow/consent.mjs grant <path-or-cmd:command> --note "what the user agreed to"
//   node scripts/workflow/consent.mjs list
//   node scripts/workflow/consent.mjs clear
import { findRoot, readLocal, writeLocal, appendLog, relPath } from './lib/core.mjs';
import { grantConsent, listConsents } from './lib/guard.mjs';

const [action, ...rest] = process.argv.slice(2);
const root = findRoot(process.cwd());

if (action === 'grant') {
  const noteIdx = rest.indexOf('--note');
  const note = noteIdx >= 0 ? rest[noteIdx + 1] || '' : '';
  const raw = rest.filter((_, i) => noteIdx < 0 || (i !== noteIdx && i !== noteIdx + 1))[0];
  if (!raw || !note) {
    console.error('usage: consent.mjs grant <path-or-cmd:command> --note "what the user agreed to"');
    process.exit(2);
  }
  const target = raw.startsWith('cmd:') ? raw : relPath(root, raw, process.cwd()) || raw;
  grantConsent(root, target, note);
  appendLog(root, 'guard-log.jsonl', { event: 'consent-granted', target, note });
  console.log(`Consent recorded for ${target}. It covers the next attempt only.`);
} else if (action === 'list') {
  const live = listConsents(root);
  console.log(live.length ? live.map((c) => `${c.target} — ${c.note}`).join('\n') : 'No live consent tokens.');
} else if (action === 'clear') {
  writeLocal(root, { ...readLocal(root), consents: [] });
  console.log('Consent tokens cleared.');
} else {
  console.error('usage: consent.mjs grant|list|clear');
  process.exit(2);
}
