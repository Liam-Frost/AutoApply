// Release support: what changed since the last tag, which version that implies, the change notes,
// and whether the project is ready to release. The workflow does not choose a release tool; it
// checks, proposes and records.
import fs from 'node:fs';
import path from 'node:path';
import {
  git, changedFiles, activeIterations, listIterations, collectDecisions, isUnreviewed, readIteration,
  WORK_PHASES, openBlockers,
} from './core.mjs';
import { parseConventional } from '../lint-commit.mjs';
import { atOrAbove } from './delivery.mjs';

const SEP = '\x1f';
const END = '\x1e';

export function lastTag(root, prefix = 'v') {
  return git(root, ['describe', '--tags', '--abbrev=0', '--match', `${prefix}[0-9]*`]) || null;
}

export function tagDate(root, tag) {
  const out = tag && git(root, ['log', '-1', '--format=%cs', tag]);
  return out || '';
}

/**
 * Commits since a tag. `types` is the project's list of commit types; a subject such as
 * "calendar: month view" has the shape of a Conventional Commit without being one, and only a
 * known type makes it count.
 */
export function commitsSince(root, tag, types) {
  const range = tag ? [`${tag}..HEAD`] : [];
  const raw = git(root, ['log', ...range, '--no-merges', `--format=%h${SEP}%s${SEP}%b${END}`]);
  if (!raw) return [];
  return raw
    .split(END)
    .map((c) => c.replace(/^\s+/, ''))
    .filter(Boolean)
    .map((c) => {
      const [hash, subject, body = ''] = c.split(SEP);
      const cc = parseConventional(subject, types);
      const breaking = !!cc?.breaking || /^BREAKING[ -]CHANGE:/m.test(body);
      return { hash, subject, body: body.trim(), type: cc?.type || 'other', scope: cc?.scope || '', description: cc?.description || subject, breaking };
    });
}

export function parseVersion(tag, prefix = 'v') {
  const m = /^(\d+)\.(\d+)\.(\d+)/.exec(String(tag || '').replace(new RegExp(`^${prefix}`), ''));
  return m ? { major: +m[1], minor: +m[2], patch: +m[3] } : null;
}

/**
 * Semantic version implied by the commits. Before 1.0.0 a breaking change bumps the minor version:
 * going to 1.0.0 is a statement about stability, and that is for a person to make.
 */
export function nextVersion(current, commits) {
  if (!current) return { version: '0.1.0', bump: 'initial' };
  const breaking = commits.some((c) => c.breaking);
  const feature = commits.some((c) => c.type === 'feat');
  const fix = commits.some((c) => c.type === 'fix' || c.type === 'perf');
  let { major, minor, patch } = current;
  let bump = 'none';
  if (breaking && major > 0) [major, minor, patch, bump] = [major + 1, 0, 0, 'major'];
  else if (breaking || feature) [minor, patch, bump] = [minor + 1, 0, breaking ? 'minor (breaking, pre-1.0)' : 'minor'];
  else if (fix) [patch, bump] = [patch + 1, 'patch'];
  return { version: `${major}.${minor}.${patch}`, bump };
}

const GROUPS = [
  ['feat', 'Features'],
  ['fix', 'Fixes'],
  ['perf', 'Performance'],
  ['refactor', 'Refactoring'],
  ['docs', 'Documentation'],
];

/** Lines such as "- Does not cover: concurrent imports", in either template language. */
export function knownGaps(root, sinceDate) {
  const gaps = [];
  const all = [...listIterations(root)];
  const archive = path.join(root, 'docs/iterations/archive');
  if (fs.existsSync(archive)) {
    for (const d of fs.readdirSync(archive, { withFileTypes: true })) {
      if (d.isDirectory()) all.push(readIteration(root, d.name, 'docs/iterations/archive'));
    }
  }
  for (const it of all) {
    if (!it.contract || it.contractStatus !== 'confirmed') continue;
    if (sinceDate && it.id.slice(0, 10) < sinceDate) continue;
    const re = /^\s*-\s*(?:Does not cover|不覆盖什么)\s*[:：]\s*(\S.*)$/gm;
    let m;
    while ((m = re.exec(it.contract.text))) gaps.push({ iteration: it.id, text: m[1].trim() });
  }
  return gaps;
}

export function renderChangelog({ version, date, commits, decisions = [], gaps = [] }) {
  const lines = [`# ${version || 'Unreleased'}${date ? ` (${date})` : ''}`];
  const item = (c) => `- ${c.scope ? `**${c.scope}**: ` : ''}${c.description} (${c.hash})`;

  const breaking = commits.filter((c) => c.breaking);
  if (breaking.length) lines.push('', '## Breaking changes', '', ...breaking.map(item));
  for (const [type, title] of GROUPS) {
    const group = commits.filter((c) => c.type === type);
    if (group.length) lines.push('', `## ${title}`, '', ...group.map(item));
  }
  const rest = commits.filter((c) => !GROUPS.some(([t]) => t === c.type));
  if (rest.length) lines.push('', '## Other changes', '', ...rest.map(item));

  if (decisions.length) {
    lines.push('', '## Decisions in this release', '');
    for (const d of decisions) lines.push(`- ${d.id} ${d.title}${d.fields.why ? ` — ${d.fields.why}` : ''}`);
  }
  if (gaps.length) {
    lines.push('', '## Known gaps in the checks', '', 'What the acceptance checks of the included iterations do not cover.', '');
    for (const g of gaps) lines.push(`- ${g.text} (${g.iteration})`);
  }
  if (breaking.length) lines.push('', '## Upgrade notes', '', '- Describe how to migrate for each breaking change above.');
  if (!commits.length) lines.push('', 'No commits since the last release.');
  return `${lines.join('\n')}\n`;
}

/** Everything a release proposal needs, gathered from git and the decision logs. */
export function proposeRelease(root, cfg) {
  const prefix = cfg.release?.tag_prefix ?? 'v';
  const tag = lastTag(root, prefix);
  const since = tagDate(root, tag);
  const commits = commitsSince(root, tag, cfg.commit?.types);
  const decisions = collectDecisions(root).filter(
    (d) => d.fields.tier === 'C' && d.fields.status === 'active' && (!since || d.date >= since),
  );
  const base = { tag, since, commits, decisions, gaps: knownGaps(root, since) };

  // A version can only be derived from commits that say what kind of change they are. When the
  // project versions itself, or most commits are not Conventional Commits, propose nothing rather
  // than a confident "no change".
  const conventional = commits.filter((c) => c.type !== 'other').length;
  let reason = '';
  if ((cfg.release?.versioning || 'conventional') === 'project') reason = 'release.versioning is "project": this project versions itself';
  else if (commits.length && conventional * 2 < commits.length) {
    reason = `only ${conventional} of ${commits.length} commits follow Conventional Commits`;
  }
  if (reason) return { ...base, derivable: false, reason, version: null, bump: 'unknown', tagName: null };

  const next = nextVersion(parseVersion(tag, prefix), commits);
  return { ...base, derivable: true, reason: '', ...next, tagName: `${prefix}${next.version}` };
}

/**
 * Readiness checks. Each result is { id, ok, blocking, detail }. `status` is a delivery status
 * object (see delivery.mjs) or null when GitHub could not be queried.
 */
export function releaseReadiness(root, cfg, { status = null, smoke = null } = {}) {
  const results = [];
  const add = (id, ok, detail, blocking = true) => results.push({ id, ok, blocking, detail });

  const dirty = changedFiles(root);
  add('clean-tree', dirty.length === 0, dirty.length ? `${dirty.length} uncommitted path(s), e.g. ${dirty[0].path}` : 'working tree is clean');

  const busy = activeIterations(root).filter((i) => WORK_PHASES.includes(i.phase));
  add('no-open-iterations', busy.length === 0, busy.length ? `in progress: ${busy.map((i) => `${i.id} (${i.phase})`).join(', ')}` : 'no iteration is mid-flight');

  const blockers = activeIterations(root).flatMap((i) => {
    const file = path.join(i.abs, 'review.md');
    return fs.existsSync(file) ? openBlockers(fs.readFileSync(file, 'utf8')).map((f) => `${i.id} ${f.id}`) : [];
  });
  add('no-open-blockers', blockers.length === 0, blockers.length ? `open blocker findings: ${blockers.join(', ')}` : 'no open blocker findings');

  const unreviewed = collectDecisions(root).filter(isUnreviewed);
  add('decisions-reviewed', unreviewed.length === 0, unreviewed.length ? `${unreviewed.length} agent decision(s) not yet reviewed` : 'every agent decision has been reviewed');

  if (cfg.release?.require_ci !== false) {
    const head = git(root, ['rev-parse', 'HEAD']) || '';
    if (!status?.available) add('ci-green', false, 'could not query GitHub (gh missing or not signed in)');
    else if (!status.ci?.workflows) add('ci-green', false, `no CI runs found on ${status.branch}`);
    else if (status.ci.failing.length) add('ci-green', false, `failing on ${status.branch}: ${status.ci.failing.join(', ')}`);
    else if (status.ci.running.length) add('ci-green', false, `still running on ${status.branch}: ${status.ci.running.join(', ')}`);
    else if (status.ci.headSha && head && !head.startsWith(status.ci.headSha) && !status.ci.headSha.startsWith(head)) {
      add('ci-green', false, `the latest CI run is for ${status.ci.headSha.slice(0, 7)}, not for HEAD ${head.slice(0, 7)}`);
    } else add('ci-green', true, `CI is passing on ${status.branch}`);
  }

  if (status?.available) {
    const threshold = cfg.delivery?.alert_threshold || 'high';
    const a = status.alerts || {};
    const n = atOrAbove(a.code, threshold) + atOrAbove(a.deps, threshold) + atOrAbove(a.secrets, threshold);
    const unchecked = Object.entries({ 'code scanning': a.code, dependencies: a.deps, secrets: a.secrets })
      .filter(([, result]) => result == null)
      .map(([label]) => label);
    if (n) add('no-serious-alerts', false, `${n} open security alert(s) at "${threshold}" or above`);
    else if (unchecked.length) add('no-serious-alerts', false, `security alerts could not be checked: ${unchecked.join(', ')}`, false);
    else add('no-serious-alerts', true, `no open security alerts at "${threshold}" or above`);
  } else {
    add('no-serious-alerts', false, 'security alerts could not be checked', false);
  }

  if (smoke) {
    const failed = smoke.filter((r) => !r.ok);
    add('smoke', failed.length === 0, failed.length ? `failed: ${failed.map((r) => r.id).join(', ')}` : `${smoke.length} smoke command(s) passed`);
  } else {
    add('smoke', false, 'no smoke commands are configured, so nothing was run', false);
  }
  return results;
}
