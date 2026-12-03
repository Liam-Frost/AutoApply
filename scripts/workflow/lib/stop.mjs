// End-of-turn check: has code changed since the iteration's state.md was last written?
// It looks only at files, never at the conversation, so it behaves the same under every tool.
import fs from 'node:fs';
import path from 'node:path';
import { loadConfig, activeIterations, changedFiles, matchAny, WORK_PHASES } from './core.mjs';

const TOLERANCE_MS = 2000;

export function evaluateStop(root, opts = {}) {
  const cfg = opts.config || loadConfig(root);
  const iterations = activeIterations(root).filter((i) => WORK_PHASES.includes(i.phase));
  if (!iterations.length) return { stale: false };

  let newest = 0;
  const files = [];
  for (const c of changedFiles(root)) {
    if (c.code.includes('D') || matchAny(c.path, cfg.code_ignore)) continue;
    try {
      const m = fs.statSync(path.join(root, c.path)).mtimeMs;
      files.push(c.path);
      if (m > newest) newest = m;
    } catch {
      // A path that vanished between `git status` and now is not evidence of anything.
    }
  }
  if (!files.length) return { stale: false };

  const iteration = iterations.find((i) => newest > (i.state?.mtimeMs || 0) + TOLERANCE_MS);
  if (!iteration) return { stale: false };

  const sample = files.slice(0, 3).join(', ') + (files.length > 3 ? `, and ${files.length - 3} more` : '');
  const message =
    `Code changed after ${iteration.rel}/state.md was last updated (${sample}). ` +
    `Update state.md with progress and the next step, append any tier B or C decisions to ${iteration.rel}/decisions.md, ` +
    `or add a line "no-update: <reason>" to state.md if nothing needs recording.`;
  return { stale: true, iteration, files, message };
}
