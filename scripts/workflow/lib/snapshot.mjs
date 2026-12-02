// Builds the cold-start snapshot that replaces the hand-written AI_CONTEXT.md.
// Everything in it is derived from files, so it cannot drift from the repository.
import path from 'node:path';
import {
  loadConfig, readDoc, activeIterations, collectDecisions, isOpen, isUnreviewed,
  git, lineCount, readLocal, writeLocal, readLog,
} from './core.mjs';
import { evaluateStop } from './stop.mjs';
import { readCachedStatus, refreshInBackground, renderDelivery } from './delivery.mjs';
import { hookStatus } from '../install-git-hooks.mjs';

const WEEK_MS = 7 * 24 * 3600 * 1000;

function stripHtmlComments(text) {
  // Removing one comment can join the surrounding text into a new comment opener.
  let previous;
  do {
    previous = text;
    text = text.replace(/<!--[\s\S]*?(?:-->|$)/g, '');
  } while (text !== previous);
  return text;
}

/** Text between every `<!-- wf:NAME:start -->` / `<!-- wf:NAME:end -->` pair, with HTML comments removed. */
export function extractMarked(text, name) {
  const re = new RegExp(`<!--\\s*wf:${name}:start\\s*-->([\\s\\S]*?)<!--\\s*wf:${name}:end\\s*-->`, 'g');
  const parts = [];
  let m;
  while ((m = re.exec(text || ''))) parts.push(stripHtmlComments(m[1]));
  return parts.join('\n');
}

// Template placeholders such as "- [Invariant 1]" carry no information and are dropped.
const isPlaceholder = (line) => /^\s*[-*]\s*\[[^\]]*\]\s*$/.test(line) || /^\s*[-*]\s*\.\.\.\s*$/.test(line);

const isHeading = (line) => /^#{1,6}\s/.test(line);

export function meaningfulLines(text, max) {
  const kept = stripHtmlComments(text)
    .split(/\r?\n/)
    .map((l) => l.trimEnd())
    .filter((l) => l.trim() && l.trim() !== '---' && !/^\s*[-*]\s*$/.test(l) && !isPlaceholder(l));
  // A heading with nothing under it says nothing; drop it.
  const lines = kept.filter((l, i) => !isHeading(l) || (i + 1 < kept.length && !isHeading(kept[i + 1])));
  return lines.length > max ? [...lines.slice(0, max), `… (${lines.length - max} more lines in the file)`] : lines;
}

export function buildSnapshot(root, opts = {}) {
  const cfg = loadConfig(root);
  const warnings = [];
  const sections = [];

  // --- bootstrap state
  const freeze = readDoc(path.join(root, 'docs/spec/DESIGN_FREEZE.md'));
  if (!freeze) {
    warnings.push('No docs/spec/DESIGN_FREEZE.md. New project: run /wf-bootstrap. Existing project: run /wf-adopt.');
  } else if (freeze.data.status !== 'confirmed') {
    warnings.push('docs/spec/DESIGN_FREEZE.md is still a draft. Finish /wf-bootstrap or /wf-adopt before structural work.');
  }

  // --- hard constraints
  const contract = readDoc(path.join(root, 'docs/governance/PROJECT_CONTRACT.md'));
  const constraints = contract ? meaningfulLines(extractMarked(contract.text, 'hard-constraints'), 15) : [];
  sections.push([
    '## Hard constraints (docs/governance/PROJECT_CONTRACT.md)',
    ...(constraints.length ? constraints : ['None recorded yet.']),
  ]);

  // --- iterations
  const active = activeIterations(root);
  if (!active.length) {
    sections.push([
      '## Iteration',
      'No active iteration. Trivial and local changes can proceed directly; structural work starts with /wf-brief.',
    ]);
  }
  for (const it of active) {
    const block = [`## Active iteration: ${it.id} (phase: ${it.phase})`, `Files: ${it.rel}/ · contract: ${it.contractStatus}`];
    if (it.contract?.data.summary) block.push(`Goal: ${it.contract.data.summary}`);
    if (it.touch.length) block.push(`Touch list: ${it.touch.join(', ')}`);
    if (it.phase === 'executing') block.push(`Execution takes ${it.rel}/contract.md as its only brief.`);
    if (it.state) {
      const updated = it.state.data.updated ? ` (updated ${it.state.data.updated})` : '';
      block.push(`State${updated}:`, ...meaningfulLines(it.state.body, 12));
    }
    sections.push(block);
  }

  // --- decisions
  const decisions = collectDecisions(root);
  const open = decisions.filter(isOpen);
  const unreviewed = decisions.filter(isUnreviewed);
  const limit = cfg.wip.max_unreviewed_decisions;
  const decisionBlock = ['## Decisions', `Open, waiting for the user: ${open.length}`];
  for (const d of open.slice(0, 5)) decisionBlock.push(`- ${d.id} ${d.title} (${d.source})`);
  decisionBlock.push(`Made by an agent and not yet reviewed by the user: ${unreviewed.length} (limit ${limit})`);
  sections.push(decisionBlock);
  if (unreviewed.length > limit) {
    warnings.push(
      `Unreviewed agent decisions exceed the limit (${unreviewed.length} > ${limit}). Do not start a new iteration; ask the user to review docs/governance/DECISION_INDEX.md first.`,
    );
  }

  // --- delivery status, from a cache that is refreshed in the background
  if (cfg.delivery.github !== false) {
    const cached = readCachedStatus(root);
    const stale = !cached || Date.now() - cached.at > cfg.delivery.status_ttl_minutes * 60_000;
    if (stale && opts.refreshDelivery !== false) refreshInBackground(root);
    if (cached?.available) {
      const d = renderDelivery(cached, cfg);
      sections.push(d.lines);
      warnings.push(...d.warnings);
    }
  }

  // --- housekeeping warnings
  const agentsLines = lineCount(path.join(root, 'AGENTS.md'));
  if (agentsLines > cfg.budgets.agents_md_lines) {
    warnings.push(`AGENTS.md is ${agentsLines} lines (budget ${cfg.budgets.agents_md_lines}). /wf-consolidate should bring it back.`);
  }

  const local = readLocal(root);
  let sessions = local.sessionsSinceConsolidate || 0;
  if (opts.count) {
    sessions += 1;
    writeLocal(root, { ...local, sessionsSinceConsolidate: sessions });
  }
  if (sessions >= cfg.consolidate.every_sessions) {
    warnings.push(`${sessions} sessions since the last consolidation. Suggest /wf-consolidate when the current work reaches a boundary.`);
  }

  const stop = evaluateStop(root, { config: cfg });
  if (stop.stale) warnings.push(stop.message);

  if (cfg.commit.convention !== 'none') {
    const hooks = hookStatus(root);
    if (hooks && !hooks['commit-msg']) {
      warnings.push('The commit-msg hook is not installed in this clone, so the commit convention is not enforced here. Run: node scripts/workflow/install-git-hooks.mjs');
    }
  }

  const hookProblems = readLog(root, 'hook-errors.jsonl').filter((r) => Date.now() - Date.parse(r.at) < WEEK_MS);
  if (hookProblems.length) {
    const last = hookProblems[hookProblems.length - 1];
    warnings.push(
      `${hookProblems.length} hook problem(s) in the last 7 days (latest: ${last.tool} ${last.event}, ${last.kind}). The guard may not be working; see .workflow/hook-errors.jsonl.`,
    );
  }

  const recentD = readLog(root, 'guard-log.jsonl').filter((r) => r.tier === 'D' && Date.now() - Date.parse(r.at) < WEEK_MS);
  if (recentD.length > 5) {
    warnings.push(`${recentD.length} tier D requests in the last 7 days. That is unusually many; governance documents should change rarely.`);
  }

  // --- assemble
  const lines = [
    '# Workflow snapshot',
    'Generated from files on disk by scripts/workflow/session-context.mjs. Where chat and files disagree, files win.',
    `Language for documents and replies: ${cfg.language}`,
  ];
  if (warnings.length) lines.push('', '## Warnings', ...warnings.map((w) => `- ${w}`));
  for (const s of sections) lines.push('', ...s);

  const log = git(root, ['log', '-5', '--format=%h %ad %s', '--date=short']);
  if (log) lines.push('', '## Recent commits', ...log.split('\n'));

  const budget = cfg.budgets.session_context_lines;
  if (lines.length > budget) return [...lines.slice(0, budget - 1), '… (snapshot truncated to the line budget)'].join('\n');
  return lines.join('\n');
}

export function markConsolidated(root) {
  writeLocal(root, { ...readLocal(root), sessionsSinceConsolidate: 0 });
}
