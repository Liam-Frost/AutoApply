// Shared helpers for the workflow scripts. Zero dependencies, Node 18+.
// Everything here reads plain files so that hooks, git hooks and CI share one implementation.
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

export const CONFIG_REL = 'docs/governance/workflow.config.json';
export const PHASES = ['brief', 'scanning', 'deciding', 'contracted', 'executing', 'reviewing', 'delivering', 'done'];
// Phases in which code is being changed under a confirmed contract, so its touch list applies.
export const WORK_PHASES = ['executing', 'reviewing', 'delivering'];

export const DEFAULT_CONFIG = {
  language: 'en',
  adapters: ['claude', 'codex'],
  tiers: {
    // Tier D: every change needs explicit consent, every time.
    D: [
      'docs/governance/PROJECT_CONTRACT.md',
      'docs/governance/workflow.config.json',
      'scripts/workflow/**',
      '.claude/settings.json',
      '.codex/hooks.json',
      '.agents/hooks.json',
      '.opencode/plugins/workflow.js',
    ],
    // Tier C: ask first unless the active contract pre-approves the path.
    // CI configuration is here by default so that a failing check cannot be "fixed" by editing the check.
    C: ['.github/workflows/**'],
  },
  // Documents that become tier D once their frontmatter says `status: confirmed`.
  freezable: ['docs/spec/DESIGN_FREEZE.md', 'docs/iterations/*/contract.md'],
  destructive_commands: [
    'git\\s+push\\b[^|;&]*(--force|\\s-f\\b)',
    'git\\s+reset\\b[^|;&]*--hard',
    'git\\s+clean\\b[^|;&]*\\s-[a-zA-Z]*f',
    'git\\s+branch\\b[^|;&]*\\s-D\\b',
  ],
  budgets: { agents_md_lines: 150, session_context_lines: 60, doc_lines: 300 },
  wip: { max_unreviewed_decisions: 10 },
  consolidate: { every_sessions: 5 },
  strictness: { check_stop: 'remind' }, // off | remind | block
  consent_minutes: 15,
  // Paths that never count as "code changed" for the stale-state check.
  code_ignore: [
    'docs/**', '.workflow/**', '.agents/**', '.claude/**', '.codex/**', '.opencode/**',
    'scripts/workflow/**', 'AGENTS.md', 'CLAUDE.md', 'README*.md', '.gitignore', '.gitattributes',
  ],
  smoke: [],
  commit: {
    convention: 'conventional', // conventional | custom | none
    pattern: '', // subject regex, used when convention is "custom"
    max_subject: 72,
    // Subjects matching one of these may exceed max_subject. Dependency bots write long titles and
    // nobody edits them, so a length check on them only breaks their pull requests.
    long_subject_ok: ['^(chore|build)\\(deps[^)]*\\)!?: '],
    types: ['feat', 'fix', 'docs', 'refactor', 'perf', 'test', 'build', 'ci', 'chore', 'revert'],
  },
  delivery: {
    github: true, // query GitHub through the gh CLI for the session snapshot
    merge: 'manual', // manual: the agent never merges | ask: asks each time | auto: GitHub native auto-merge
    max_reruns: 2, // re-runs of the same failed job before it counts as a real failure
    max_fix_attempts: 2, // fixes for the same failing check before the agent stops and reports
    status_ttl_minutes: 60,
    alert_threshold: 'high', // warn (and block a release) at this severity or above
  },
  review: {
    max_findings: 10,
    max_rounds: 2,
    depth: { structural: 'standard', tier_c: 'deep' }, // quick | standard | deep
    external: false, // true when PRs already get an external AI review; lowers the internal depth one step
    model: {}, // per tool, e.g. { "claude": "opus", "codex": "gpt-5.5" }
    skip: ['**/*.lock', '**/package-lock.json', '**/pnpm-lock.yaml', '**/yarn.lock', '**/dist/**', '**/build/**', '**/*.min.*', '**/*.snap'],
  },
  release: {
    mode: 'ask', // manual: the agent only prepares | ask: asks each time | auto: runs once readiness passes
    tag_prefix: 'v',
    require_ci: true,
    // conventional: derive the version and notes from Conventional Commits.
    // project: the project has its own versioning and change notes; the workflow does not propose a version.
    versioning: 'conventional',
    // Steps for the agent to follow, in order, in the project's own words. They may include steps a
    // person performs. Use {version} and {tag} as placeholders. Empty means "tag, then create a GitHub release".
    commands: [],
    verify: [], // commands run after a release or deployment: node scripts/workflow/verify.mjs --release
  },
};

export const SEVERITIES = ['low', 'medium', 'high', 'critical'];

export const toPosix = (p) => String(p).replace(/\\/g, '/');

/** Find the project root: nearest ancestor holding the workflow config, else git root, else the scripts' own repo. */
export function findRoot(start) {
  let dir = path.resolve(start || process.cwd());
  let gitRoot = null;
  for (;;) {
    if (fs.existsSync(path.join(dir, CONFIG_REL))) return dir;
    if (!gitRoot && fs.existsSync(path.join(dir, '.git'))) gitRoot = dir;
    const up = path.dirname(dir);
    if (up === dir) break;
    dir = up;
  }
  if (gitRoot) return gitRoot;
  // lib/ -> workflow/ -> scripts/ -> root
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
}

export function loadConfig(root) {
  let user = {};
  try {
    user = JSON.parse(fs.readFileSync(path.join(root, CONFIG_REL), 'utf8'));
  } catch {
    // Missing or malformed config falls back to defaults; lint-docs reports the malformed case.
  }
  const cfg = { ...DEFAULT_CONFIG, ...user };
  for (const key of ['tiers', 'budgets', 'wip', 'consolidate', 'strictness', 'commit', 'delivery', 'review', 'release']) {
    cfg[key] = { ...DEFAULT_CONFIG[key], ...(user[key] || {}) };
  }
  cfg.review.depth = { ...DEFAULT_CONFIG.review.depth, ...(user.review?.depth || {}) };
  return cfg;
}

// ---------- frontmatter ----------

const unquote = (v) =>
  v.length > 1 && ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) ? v.slice(1, -1) : v;

function scalar(raw) {
  let v = String(raw).trim();
  if (v.startsWith('#')) return ''; // a key whose whole value is a comment is empty
  // A trailing comment starts at two or more spaces followed by "#", the way the templates align
  // theirs. A single space before "#" is content, so a value such as "see issue #12" survives.
  const hash = v.search(/\s{2,}#/);
  if (hash >= 0) v = v.slice(0, hash).trim();
  return unquote(v);
}

/** Minimal YAML subset: `key: value`, inline `[a, b]` lists and `- item` block lists. Values stay strings. */
export function parseFrontmatter(text) {
  const m = /^﻿?---\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(text);
  if (!m) return { data: {}, body: text, has: false };
  const data = {};
  let key = null;
  for (const line of m[1].split(/\r?\n/)) {
    if (!line.trim() || line.trim().startsWith('#')) continue;
    const item = /^\s*-\s+(.*)$/.exec(line);
    if (item && key) {
      if (!Array.isArray(data[key])) data[key] = [];
      const v = scalar(item[1]);
      if (v !== '') data[key].push(v);
      continue;
    }
    const kv = /^([A-Za-z0-9_-]+)\s*:\s*(.*)$/.exec(line);
    if (!kv) continue;
    key = kv[1];
    const v = scalar(kv[2]);
    if (v.startsWith('[') && v.endsWith(']')) {
      data[key] = v.slice(1, -1).split(',').map(scalar).filter((s) => s !== '');
    } else {
      data[key] = v;
    }
  }
  return { data, body: text.slice(m[0].length), has: true };
}

export const asList = (v) => (Array.isArray(v) ? v : v ? [v] : []);

export function readDoc(abs) {
  let text;
  try {
    text = fs.readFileSync(abs, 'utf8');
  } catch {
    return null;
  }
  const fm = parseFrontmatter(text);
  return { abs, text, data: fm.data, body: fm.body, hasFrontmatter: fm.has, mtimeMs: fs.statSync(abs).mtimeMs };
}

// ---------- globs ----------

export function globToRegExp(glob) {
  let g = toPosix(glob).replace(/^\.\//, '');
  if (g.endsWith('/')) g += '**';
  let re = '';
  for (let i = 0; i < g.length; i++) {
    const c = g[i];
    if (c === '*') {
      if (g[i + 1] === '*') {
        if (g[i + 2] === '/') {
          re += '(?:.*/)?';
          i += 2;
        } else {
          re += '.*';
          i += 1;
        }
      } else {
        re += '[^/]*';
      }
    } else if (c === '?') {
      re += '[^/]';
    } else {
      re += c.replace(/[.+^${}()|[\]\\]/g, '\\$&');
    }
  }
  return new RegExp(`^${re}$`, process.platform === 'win32' ? 'i' : '');
}

export function matchAny(rel, globs) {
  const p = toPosix(rel);
  return asList(globs).some((g) => globToRegExp(g).test(p));
}

/** Path relative to root in posix form, or null when the file is outside the project. */
export function relPath(root, file, cwd) {
  const abs = path.isAbsolute(file) ? file : path.resolve(cwd || root, file);
  const rel = toPosix(path.relative(root, abs));
  if (rel === '' || rel.startsWith('..') || path.isAbsolute(rel)) return null;
  return rel;
}

// ---------- iterations ----------

export function readIteration(root, id, base = 'docs/iterations') {
  const rel = `${base}/${id}`;
  const abs = path.join(root, rel);
  const state = readDoc(path.join(abs, 'state.md'));
  const contract = readDoc(path.join(abs, 'contract.md'));
  const phase = PHASES.includes(state?.data.phase) ? state.data.phase : 'brief';
  return {
    id,
    rel,
    abs,
    phase,
    state,
    contract,
    title: state?.data.title || contract?.data.summary || id,
    contractStatus: contract ? contract.data.status || 'draft' : 'none',
    touch: asList(contract?.data.touch),
    preapproved: asList(contract?.data.preapproved),
    protectedTests: asList(contract?.data.protected_tests),
  };
}

export function listIterations(root) {
  const dir = path.join(root, 'docs/iterations');
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((d) => d.isDirectory() && d.name !== 'archive')
    .map((d) => readIteration(root, d.name))
    .sort((a, b) => a.id.localeCompare(b.id));
}

export const activeIterations = (root) => listIterations(root).filter((i) => i.phase !== 'done');

// ---------- decisions ----------

// Fields with a fixed vocabulary: only the first word counts, so a copied template comment is harmless.
const ENUM_FIELDS = new Set(['tier', 'decided_by', 'reviewed', 'status']);

/**
 * Parse `### D-... title` entries followed by `- key: value` lines. Free-text values are kept
 * whole (a "#" is content, not a comment) and may continue on indented lines below the field,
 * including further paragraphs after a blank line as long as they stay indented.
 */
export function parseDecisions(text, source) {
  const out = [];
  const lines = text.split(/\r?\n/);
  let cur = null;
  let lastKey = null;
  let gap = false;
  let inFence = false;
  for (const line of lines) {
    if (/^\s*```/.test(line)) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const head = /^###\s+(D-[A-Za-z0-9._-]+)\s*(.*)$/.exec(line);
    if (head) {
      cur = { id: head[1], title: head[2].trim(), source, fields: {} };
      lastKey = null;
      out.push(cur);
      continue;
    }
    if (/^#{1,3}\s/.test(line)) {
      cur = null;
      lastKey = null;
      continue;
    }
    if (!cur) continue;
    const kv = /^\s*-\s*([A-Za-z_]+)\s*[:：]\s*(.*)$/.exec(line);
    if (kv) {
      lastKey = kv[1].toLowerCase();
      gap = false;
      const raw = kv[2].trim();
      cur.fields[lastKey] = ENUM_FIELDS.has(lastKey) ? raw.split(/\s/)[0] || '' : unquote(raw);
      continue;
    }
    if (!line.trim()) {
      // A blank line may separate paragraphs of one value; what follows decides.
      if (lastKey) gap = true;
    } else if (lastKey && !ENUM_FIELDS.has(lastKey) && /^\s{2,}\S/.test(line)) {
      cur.fields[lastKey] = `${cur.fields[lastKey]}${gap ? '\n\n' : ' '}${line.trim()}`.trim();
      gap = false;
    } else {
      lastKey = null; // unindented text ends the value
    }
  }
  for (const d of out) {
    const m = /^D-(\d{4})(\d{2})(\d{2})-/.exec(d.id);
    d.date = d.fields.date || (m ? `${m[1]}-${m[2]}-${m[3]}` : '');
  }
  return out;
}

export function decisionFiles(root) {
  const files = [];
  const log = path.join(root, 'docs/decisions/log.md');
  if (fs.existsSync(log)) files.push(log);
  for (const base of ['docs/iterations', 'docs/iterations/archive']) {
    const dir = path.join(root, base);
    if (!fs.existsSync(dir)) continue;
    for (const d of fs.readdirSync(dir, { withFileTypes: true })) {
      if (!d.isDirectory() || d.name === 'archive') continue;
      const f = path.join(dir, d.name, 'decisions.md');
      if (fs.existsSync(f)) files.push(f);
    }
  }
  return files;
}

export function collectDecisions(root) {
  return decisionFiles(root).flatMap((f) => parseDecisions(fs.readFileSync(f, 'utf8'), toPosix(path.relative(root, f))));
}

// ---------- review findings ----------

export const FINDING_SEVERITIES = ['blocker', 'major', 'minor'];
export const FINDING_DISPOSITIONS = ['open', 'fixed', 'declined', 'deferred', 'listed'];

/**
 * Findings are listed in a ```wf-findings block, one per line:
 *   F-1 | blocker | src/a.js:10 | open
 * The fourth field may carry a note after the keyword, e.g. "declined: internal callers guarantee it".
 */
export function parseFindings(text) {
  const out = [];
  const re = /```wf-findings[^\n]*\n([\s\S]*?)```/g;
  let m;
  while ((m = re.exec(text || ''))) {
    for (const line of m[1].split(/\r?\n/)) {
      const t = line.trim();
      if (!t || t.startsWith('#')) continue;
      const [id, severity, location, disposition = ''] = t.split('|').map((s) => s.trim());
      if (!id || !severity) continue;
      out.push({ id, severity: severity.toLowerCase(), location: location || '', disposition: disposition.split(/[:：\s]/)[0].toLowerCase() || 'open', raw: t });
    }
  }
  return out;
}

export const openBlockers = (text) => parseFindings(text).filter((f) => f.severity === 'blocker' && f.disposition === 'open');

export const isUnreviewed = (d) =>
  d.fields.decided_by === 'agent' && d.fields.reviewed !== 'true' && d.fields.status !== 'superseded';
export const isOpen = (d) => d.fields.status === 'open';

export function collectAdrs(root) {
  const dir = path.join(root, 'docs/adr');
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((f) => f.endsWith('.md'))
    .map((f) => ({ file: `docs/adr/${f}`, doc: readDoc(path.join(dir, f)) }))
    .filter((a) => a.doc && a.doc.hasFrontmatter);
}

// ---------- git ----------

export function git(root, args) {
  try {
    return execFileSync('git', args, { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).replace(/\s+$/, '');
  } catch {
    return null;
  }
}

/** Uncommitted paths (staged, unstaged and untracked), posix, relative to root. */
export function changedFiles(root) {
  const raw = git(root, ['status', '--porcelain=v1', '-z', '--untracked-files=all']);
  if (!raw) return [];
  const parts = raw.split('\0');
  const out = [];
  for (let i = 0; i < parts.length; i++) {
    const entry = parts[i];
    if (entry.length < 4) continue;
    const code = entry.slice(0, 2);
    out.push({ code, path: toPosix(entry.slice(3)) });
    if (code[0] === 'R' || code[0] === 'C') i++; // next token is the original path
  }
  return out;
}

// ---------- local, untracked state ----------

const localFile = (root) => path.join(root, '.workflow', 'local.json');

export function readLocal(root) {
  try {
    return JSON.parse(fs.readFileSync(localFile(root), 'utf8'));
  } catch {
    return {};
  }
}

export function writeLocal(root, data) {
  try {
    fs.mkdirSync(path.dirname(localFile(root)), { recursive: true });
    fs.writeFileSync(localFile(root), `${JSON.stringify(data, null, 2)}\n`);
  } catch {
    // Local bookkeeping must never break a hook.
  }
}

export function appendLog(root, name, record) {
  try {
    fs.mkdirSync(path.join(root, '.workflow'), { recursive: true });
    fs.appendFileSync(path.join(root, '.workflow', name), `${JSON.stringify({ at: new Date().toISOString(), ...record })}\n`);
  } catch {
    // Same as above.
  }
}

export function readLog(root, name) {
  try {
    return fs
      .readFileSync(path.join(root, '.workflow', name), 'utf8')
      .split('\n')
      .filter(Boolean)
      .map((l) => JSON.parse(l));
  } catch {
    return [];
  }
}

export const lineCount = (abs) => {
  try {
    return fs.readFileSync(abs, 'utf8').split(/\r?\n/).length;
  } catch {
    return 0;
  }
};
