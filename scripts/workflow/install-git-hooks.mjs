#!/usr/bin/env node
// Installs the workflow's two git hooks: commit-msg (commit convention) and pre-commit (document
// checks). An existing hook is never replaced; the script prints the line to add to it instead.
//
// Git keeps hooks in one directory per repository, shared by every worktree of that repository and
// by every branch. So each hook first checks that the workflow's script exists in the checkout it
// is running in, and does nothing when it does not. A branch or worktree without the workflow is
// therefore never blocked by these hooks.
//   node scripts/workflow/install-git-hooks.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { findRoot, git } from './lib/core.mjs';

export const HOOKS = {
  'commit-msg': { script: 'scripts/workflow/lint-commit.mjs', args: '"$1"' },
  'pre-commit': { script: 'scripts/workflow/lint-docs.mjs', args: '--quiet' },
};

/** The lines a hook needs. The guard makes it a no-op where the workflow is not installed. */
export const hookLines = (h) => [`[ -f ${h.script} ] || exit 0`, `node ${h.script} ${h.args}`];

export function hooksDir(root) {
  const rel = git(root, ['rev-parse', '--git-path', 'hooks']);
  return rel ? path.resolve(root, rel) : null;
}

/** How many worktrees share this repository's hooks. */
export function worktreeCount(root) {
  const out = git(root, ['worktree', 'list', '--porcelain']);
  return out ? out.split(/\r?\n/).filter((l) => l.startsWith('worktree ')).length : 1;
}

/** Which workflow hooks this repository has. `null` when the directory is not a git repository. */
export function hookStatus(root) {
  const dir = hooksDir(root);
  if (!dir) return null;
  const out = {};
  for (const [name, h] of Object.entries(HOOKS)) {
    const file = path.join(dir, name);
    out[name] = fs.existsSync(file) && fs.readFileSync(file, 'utf8').includes(h.script);
  }
  return out;
}

export function installGitHooks(root, { dry = false } = {}) {
  const dir = hooksDir(root);
  if (!dir) return ['skipped   git hooks (not a git repository)'];
  const log = [];
  for (const [name, h] of Object.entries(HOOKS)) {
    const file = path.join(dir, name);
    const lines = hookLines(h);
    if (fs.existsSync(file)) {
      const has = fs.readFileSync(file, 'utf8').includes(h.script);
      log.push(has ? `kept      ${name} hook (already installed)` : `kept      ${name} hook (yours; add these lines to it: ${lines.join(' ; ')})`);
      continue;
    }
    log.push(`created   ${name} hook`);
    if (dry) continue;
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(
      file,
      `#!/bin/sh\n# Installed by scripts/workflow/install-git-hooks.mjs\n# Does nothing in a checkout or on a branch that does not have the workflow.\n${lines.join('\n')}\n`,
      { mode: 0o755 },
    );
  }
  const n = worktreeCount(root);
  if (n > 1) {
    log.push(`note      this repository has ${n} worktrees and they share these hooks; a worktree or branch without scripts/workflow/ is skipped`);
  }
  return log;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  for (const l of installGitHooks(findRoot(process.cwd()))) console.log(l);
}
