// Delivery status from GitHub, through the gh CLI: default-branch CI, the active iteration's pull
// requests, and open security alerts. Everything degrades to "unavailable" when gh is missing, not
// signed in, or a feature is switched off for the repository.
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync, spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { activeIterations, asList, SEVERITIES, readLocal, writeLocal } from './core.mjs';

const CACHE = 'delivery.json';
const PAGE = 100;
const BAD = ['FAILURE', 'ERROR', 'TIMED_OUT', 'CANCELLED', 'ACTION_REQUIRED', 'STARTUP_FAILURE'];
const OK = ['SUCCESS', 'SKIPPED', 'NEUTRAL'];

export function gh(root, args) {
  try {
    const out = execFileSync('gh', args, {
      cwd: root, windowsHide: true, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout: 20_000, maxBuffer: 16 * 1024 * 1024,
    });
    return JSON.parse(out);
  } catch {
    return null;
  }
}

// ---------- pure summaries (covered by tests with fixture data) ----------

/** Latest run of each workflow on the default branch. `runs` is newest first, as gh returns it. */
export function summarizeRuns(runs) {
  if (!Array.isArray(runs)) return null;
  const latest = new Map();
  for (const r of runs) if (!latest.has(r.workflowName)) latest.set(r.workflowName, r);
  const list = [...latest.values()];
  const up = (v) => String(v || '').toUpperCase();
  return {
    workflows: list.length,
    failing: list.filter((r) => up(r.status) === 'COMPLETED' && BAD.includes(up(r.conclusion))).map((r) => r.workflowName),
    running: list.filter((r) => up(r.status) !== 'COMPLETED').map((r) => r.workflowName),
    headSha: runs[0]?.headSha || '',
  };
}

const CODE_FALLBACK = { error: 'high', warning: 'medium', note: 'low' };
export const codeSeverity = (a) => a?.rule?.security_severity_level || CODE_FALLBACK[a?.rule?.severity] || 'low';
export const depSeverity = (a) => a?.security_advisory?.severity || a?.security_vulnerability?.severity || 'low';

/** Counts by severity. `null` in means the feature is off or not readable, and comes back as `null`. */
export function summarizeAlerts(list, pick) {
  if (!Array.isArray(list)) return null;
  const out = { total: list.length, capped: list.length >= PAGE, critical: 0, high: 0, medium: 0, low: 0 };
  for (const a of list) {
    const s = String(pick(a) || '').toLowerCase();
    if (SEVERITIES.includes(s)) out[s] += 1;
  }
  return out;
}

export function summarizePr(pr) {
  if (!pr || typeof pr.number !== 'number') return null;
  const checks = asList(pr.statusCheckRollup);
  const stateOf = (c) => String(c.conclusion || c.state || c.status || '').toUpperCase();
  return {
    number: pr.number,
    title: pr.title || '',
    state: pr.state || '',
    merged: !!pr.mergedAt,
    autoMerge: !!pr.autoMergeRequest,
    review: pr.reviewDecision || '',
    total: checks.length,
    failing: checks.filter((c) => BAD.includes(stateOf(c))).map((c) => c.name || c.context || 'check'),
    pending: checks.filter((c) => !BAD.includes(stateOf(c)) && !OK.includes(stateOf(c))).length,
    url: pr.url || '',
  };
}

export function atOrAbove(summary, threshold) {
  if (!summary) return 0;
  const from = Math.max(0, SEVERITIES.indexOf(threshold));
  return SEVERITIES.slice(from).reduce((n, s) => n + (summary[s] || 0), 0);
}

function age(ms) {
  const min = Math.round(ms / 60_000);
  if (min < 1) return 'just now';
  if (min < 90) return `${min} min ago`;
  const h = Math.round(min / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}

function alertText(label, s) {
  if (!s) return `${label} unavailable`;
  if (!s.total) return `${label} 0`;
  const top = SEVERITIES.slice().reverse().filter((k) => s[k]).map((k) => `${s[k]} ${k}`);
  return `${label} ${s.total}${s.capped ? '+' : ''}${top.length ? ` (${top.join(', ')})` : ''}`;
}

/** Lines for the session snapshot plus the warnings worth raising. */
export function renderDelivery(status, cfg, now = Date.now()) {
  const lines = [`## Delivery (${status.repo}, checked ${age(now - status.at)})`];
  const warnings = [];
  const threshold = cfg.delivery?.alert_threshold || 'high';

  const ci = status.ci;
  if (!ci || !ci.workflows) lines.push(`Default branch ${status.branch}: no CI runs found`);
  else if (ci.failing.length) {
    lines.push(`Default branch ${status.branch} CI: FAILING (${ci.failing.join(', ')})`);
    warnings.push(`CI is failing on ${status.branch} (${ci.failing.join(', ')}). Find out why before building on top of it.`);
  } else if (ci.running.length) lines.push(`Default branch ${status.branch} CI: running (${ci.running.join(', ')})`);
  else lines.push(`Default branch ${status.branch} CI: passing`);

  for (const pr of status.prs || []) {
    const bits = [];
    if (pr.merged) bits.push('merged');
    else bits.push(String(pr.state).toLowerCase());
    if (pr.total) bits.push(`checks ${pr.total - pr.failing.length - pr.pending}/${pr.total} passing`);
    if (pr.failing.length) bits.push(`failing: ${pr.failing.join(', ')}`);
    if (pr.pending) bits.push(`${pr.pending} pending`);
    if (pr.review) bits.push(`review ${pr.review.toLowerCase()}`);
    if (pr.autoMerge) bits.push('auto-merge on');
    lines.push(`PR #${pr.number} ${pr.title}: ${bits.join(' · ')}`);
    if (!pr.merged && pr.failing.length) warnings.push(`PR #${pr.number} has failing checks (${pr.failing.join(', ')}). /wf-pr picks this up.`);
  }

  const a = status.alerts || {};
  lines.push(`Open alerts: ${alertText('code scanning', a.code)} · ${alertText('dependencies', a.deps)} · ${alertText('secrets', a.secrets)}`);
  const serious = atOrAbove(a.code, threshold) + atOrAbove(a.deps, threshold) + atOrAbove(a.secrets, threshold);
  if (serious) {
    warnings.push(
      `${serious} open security alert(s) at "${threshold}" or above. They block a release. Fixing one is an ordinary change; a dependency bump is tier C.`,
    );
  }
  return { lines, warnings };
}

// ---------- fetching and caching ----------

export function fetchStatus(root) {
  const repo = gh(root, ['repo', 'view', '--json', 'nameWithOwner,defaultBranchRef']);
  if (!repo?.nameWithOwner) return { at: Date.now(), available: false };
  const name = repo.nameWithOwner;
  const branch = repo.defaultBranchRef?.name || 'main';
  const api = (p) => gh(root, ['api', `repos/${name}/${p}?state=open&per_page=${PAGE}`]);

  const numbers = [...new Set(activeIterations(root).flatMap((i) => asList(i.state?.data.prs)).map(Number).filter(Boolean))];
  return {
    at: Date.now(),
    available: true,
    repo: name,
    branch,
    ci: summarizeRuns(gh(root, ['run', 'list', '--branch', branch, '--limit', '30', '--json', 'workflowName,status,conclusion,headSha,createdAt,event'])),
    prs: numbers
      .map((n) => summarizePr(gh(root, ['pr', 'view', String(n), '--json', 'number,title,state,mergedAt,reviewDecision,statusCheckRollup,autoMergeRequest,url'])))
      .filter(Boolean),
    alerts: {
      code: summarizeAlerts(api('code-scanning/alerts'), codeSeverity),
      deps: summarizeAlerts(api('dependabot/alerts'), depSeverity),
      secrets: summarizeAlerts(api('secret-scanning/alerts'), () => 'critical'),
    },
  };
}

const cacheFile = (root) => path.join(root, '.workflow', CACHE);

export function readCachedStatus(root) {
  try {
    return JSON.parse(fs.readFileSync(cacheFile(root), 'utf8'));
  } catch {
    return null;
  }
}

export function writeCachedStatus(root, status) {
  try {
    fs.mkdirSync(path.dirname(cacheFile(root)), { recursive: true });
    fs.writeFileSync(cacheFile(root), `${JSON.stringify(status, null, 2)}\n`);
  } catch {
    // The cache is a convenience; failing to write it must not break anything.
  }
}

/** Refresh the cache in a detached process so session start never waits on the network. */
export function refreshInBackground(root) {
  if (process.env.WF_OFFLINE) return false;
  const local = readLocal(root);
  if (local.deliveryRefreshStarted && Date.now() - local.deliveryRefreshStarted < 2 * 60_000) return false;
  writeLocal(root, { ...local, deliveryRefreshStarted: Date.now() });
  try {
    const script = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../delivery-status.mjs');
    spawn(process.execPath, [script, '--refresh', '--quiet'], { cwd: root, detached: true, stdio: 'ignore', windowsHide: true }).unref();
    return true;
  } catch {
    return false;
  }
}
