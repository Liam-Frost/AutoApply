#!/usr/bin/env node
// Runs the acceptance commands a contract declares in its ```wf-verify block and prints the evidence.
// One line per criterion:   AC-1: npm test -- import.perf
//   node scripts/workflow/verify.mjs                     the single executing or reviewing iteration
//   node scripts/workflow/verify.mjs --iteration <id>    a specific iteration
//   node scripts/workflow/verify.mjs --smoke             the smoke commands from workflow.config.json
//   node scripts/workflow/verify.mjs --release           the release.verify commands, after a release or deployment
// Exit 0 = all passed, 1 = at least one failed, 2 = nothing to run.
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { findRoot, loadConfig, activeIterations, readIteration, WORK_PHASES } from './lib/core.mjs';

export function parseVerifyBlock(text) {
  const out = [];
  const re = /```wf-verify[^\n]*\n([\s\S]*?)```/g;
  let m;
  while ((m = re.exec(text || ''))) {
    for (const line of m[1].split(/\r?\n/)) {
      const t = line.trim();
      if (!t || t.startsWith('#')) continue;
      const kv = /^([A-Za-z][A-Za-z0-9._-]*)\s*:\s*(.+)$/.exec(t);
      if (kv) out.push({ id: kv[1], cmd: kv[2].trim() });
    }
  }
  return out;
}

const tail = (s, n) => String(s || '').trimEnd().split(/\r?\n/).slice(-n).join('\n');

export function runChecks(root, checks) {
  return checks.map((c) => {
    const started = Date.now();
    const r = spawnSync(c.cmd, { cwd: root, shell: true, windowsHide: true, encoding: 'utf8', timeout: 15 * 60_000, maxBuffer: 32 * 1024 * 1024 });
    const ok = r.status === 0 && !r.error;
    return { ...c, ok, code: r.status, seconds: ((Date.now() - started) / 1000).toFixed(1), output: tail(`${r.stdout || ''}${r.stderr || ''}${r.error ? `\n${r.error.message}` : ''}`, ok ? 5 : 25) };
  });
}

function codeBlock(text) {
  let fenceLength = 3;
  for (const match of text.matchAll(/`+/g)) fenceLength = Math.max(fenceLength, match[0].length + 1);
  const fence = '`'.repeat(fenceLength);
  return [fence, text, fence];
}

export function renderReport(title, results) {
  const lines = [`## Verification: ${title}`, '', '| Check | Result | Seconds |', '|---|---|---|'];
  for (const r of results) lines.push(`| ${r.id} | ${r.ok ? 'pass' : `FAIL (exit ${r.code})`} | ${r.seconds} |`);
  for (const r of results) {
    lines.push('', `### ${r.id}`, '', ...codeBlock(r.cmd));
    if (r.output) lines.push('', r.ok ? 'Last lines' : 'Failure output', '', ...codeBlock(r.output));
  }
  return lines.join('\n');
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const root = findRoot(process.cwd());
  let title;
  let checks;

  if (args.includes('--smoke')) {
    title = 'smoke';
    checks = (loadConfig(root).smoke || []).map((cmd, i) => ({ id: `SMOKE-${i + 1}`, cmd }));
  } else if (args.includes('--release')) {
    title = 'post-release checks';
    checks = (loadConfig(root).release?.verify || []).map((cmd, i) => ({ id: `RELEASE-${i + 1}`, cmd }));
  } else {
    const idx = args.indexOf('--iteration');
    let it;
    if (idx >= 0) it = readIteration(root, args[idx + 1]);
    else {
      const candidates = activeIterations(root).filter((i) => WORK_PHASES.includes(i.phase));
      if (candidates.length !== 1) {
        console.error(`Expected exactly one iteration in the executing, reviewing or delivering phase, found ${candidates.length}. Pass --iteration <id>.`);
        process.exit(2);
      }
      it = candidates[0];
    }
    if (!it.contract) {
      console.error(`${it.rel}/contract.md not found.`);
      process.exit(2);
    }
    title = it.id;
    checks = parseVerifyBlock(it.contract.text);
  }

  if (!checks.length) {
    console.error('Nothing to run: no commands declared.');
    process.exit(2);
  }
  const results = runChecks(root, checks);
  console.log(renderReport(title, results));
  process.exit(results.every((r) => r.ok) ? 0 : 1);
}
