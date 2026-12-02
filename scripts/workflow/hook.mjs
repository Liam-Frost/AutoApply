#!/usr/bin/env node
// Single entry point for every tool's lifecycle hooks.
//   node scripts/workflow/hook.mjs <claude|codex|antigravity> <session-start|pre-edit|pre-shell|stop>
// It reads the tool's JSON event on stdin, runs the shared logic in lib/, and writes the answer in
// that tool's own output format. Any failure exits 0 with no output: a broken hook must never
// block the user's session.
import fs from 'node:fs';
import { findRoot, loadConfig, appendLog, readLocal, writeLocal } from './lib/core.mjs';
import { evaluateEdit, evaluateCommand, takeConsents } from './lib/guard.mjs';
import { buildSnapshot } from './lib/snapshot.mjs';
import { evaluateStop } from './lib/stop.mjs';

const [tool = 'claude', event = ''] = process.argv.slice(2);

// A hook that cannot do its job still lets the session continue, but it must not fail silently:
// if a tool changes its event format, the guard would otherwise stop guarding with nobody noticing.
// Problems are appended to .workflow/hook-errors.jsonl and the session snapshot reports them.
function recordProblem(kind, detail) {
  try {
    appendLog(findRoot(process.cwd()), 'hook-errors.jsonl', { tool, event, kind, detail: String(detail).slice(0, 300) });
  } catch {
    // Nothing more can be done from inside a hook.
  }
}

let inputUnreadable = false;

function readInput() {
  if (process.stdin.isTTY) return {};
  let raw = '';
  try {
    raw = fs.readFileSync(0, 'utf8').trim();
    return raw ? JSON.parse(raw) : {};
  } catch (err) {
    inputUnreadable = true;
    recordProblem('unreadable-input', `${err?.message || err} (${raw.length} characters received)`);
    return {};
  }
}

const emit = (obj) => process.stdout.write(`${JSON.stringify(obj)}\n`);

/** Files touched by an apply_patch style command, with the text each one gains. */
export function parsePatch(patch) {
  const targets = [];
  let cur = null;
  for (const line of String(patch).split(/\r?\n/)) {
    const head = /^\*\*\* (?:Update|Add|Delete) File: (.+)$/.exec(line);
    if (head) {
      cur = { file: head[1].trim(), newText: '' };
      targets.push(cur);
      continue;
    }
    const move = /^\*\*\* Move to: (.+)$/.exec(line);
    if (move) {
      cur = { file: move[1].trim(), newText: cur ? cur.newText : '' };
      targets.push(cur);
      continue;
    }
    if (cur && line.startsWith('+')) cur.newText += `${line.slice(1)}\n`;
  }
  return targets;
}

export function extractEdits(toolName, input) {
  if (toolName === 'antigravity') {
    const a = input.toolCall?.args || {};
    if (!a.TargetFile) return [];
    const chunks = Array.isArray(a.ReplacementChunks) ? a.ReplacementChunks.map((c) => c?.ReplacementContent || '') : [];
    return [{ file: a.TargetFile, newText: [a.CodeContent, a.ReplacementContent, ...chunks].filter(Boolean).join('\n'), blind: typeof a.CodeContent !== 'string' }];
  }
  const ti = input.tool_input || {};
  if (typeof ti.command === 'string' && /^\*\*\* (?:Begin Patch|Update File|Add File|Delete File)/m.test(ti.command)) {
    return parsePatch(ti.command);
  }
  const file = ti.file_path || ti.notebook_path || ti.path;
  if (!file) return [];
  if (typeof ti.content === 'string') return [{ file, newText: ti.content }];
  const replacements = Array.isArray(ti.edits) ? ti.edits : typeof ti.old_string === 'string' ? [ti] : [];
  if (replacements.length) return [{ file, replacements }];
  return [{ file, newText: ti.new_string || ti.new_source, blind: true }];
}

function extractCommand(toolName, input) {
  if (toolName === 'antigravity') return input.toolCall?.args?.CommandLine || '';
  const ti = input.tool_input || {};
  return typeof ti.command === 'string' ? ti.command : '';
}

const cwdOf = (input) => input.cwd || input.workspacePaths?.[0] || process.cwd();

/** Turn a list of guard results into the tool's own answer. */
function answerGuard(root, results) {
  const asks = results.filter((r) => r.decision === 'ask');
  if (!asks.length) return;
  const reason = asks.map((r) => r.reason).join(' ');

  if (tool === 'codex') {
    // Codex hooks cannot prompt the user, so an ask becomes a denial that a one-shot consent token lifts.
    const missing = takeConsents(root, asks.map((r) => r.target));
    for (const r of asks) {
      appendLog(root, 'guard-log.jsonl', { tool, tier: r.tier, target: r.target, outcome: missing.length ? 'denied' : 'consented' });
    }
    if (!missing.length) return;
    const how = missing
      .map((target) => `node scripts/workflow/consent.mjs grant "${target}" --note "<what the user agreed to>"`)
      .join(' ; ');
    emit({
      hookSpecificOutput: {
        hookEventName: 'PreToolUse',
        permissionDecision: 'deny',
        permissionDecisionReason: `${reason} Ask the user in the conversation. Only after they agree, record it with: ${how} and then retry.`,
      },
    });
    return;
  }

  for (const r of asks) appendLog(root, 'guard-log.jsonl', { tool, tier: r.tier, target: r.target, outcome: 'asked' });
  if (tool === 'antigravity') emit({ decision: 'ask', reason });
  else emit({ hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: 'ask', permissionDecisionReason: reason } });
}

function onSessionStart(root, input) {
  // Count a session only on a genuine start, not on resume, clear or the re-injection after compaction.
  const text = buildSnapshot(root, { count: !input.source || input.source === 'startup' });
  if (tool === 'antigravity') emit({ injectSteps: [{ systemMessage: { systemMessage: text } }] });
  else emit({ hookSpecificOutput: { hookEventName: 'SessionStart', additionalContext: text } });
}

function onStop(root, input) {
  const cfg = loadConfig(root);
  const mode = cfg.strictness.check_stop;
  const result = mode === 'off' ? { stale: false } : evaluateStop(root, { config: cfg });

  if (!result.stale) {
    if (tool === 'codex') emit({}); // Codex expects JSON from a Stop hook.
    return;
  }

  if (tool === 'antigravity') {
    // No way to show a note without continuing, so "remind" is silent here and "block" continues once.
    if (mode !== 'block') return emit({});
    const local = readLocal(root);
    const key = `${input.conversationId || 'session'}:${result.iteration.id}`;
    if (local.lastStopBlock?.[key] && Date.now() - local.lastStopBlock[key] < 10 * 60_000) return emit({});
    writeLocal(root, { ...local, lastStopBlock: { ...(local.lastStopBlock || {}), [key]: Date.now() } });
    return emit({ decision: 'continue', reason: result.message });
  }

  // Claude Code and Codex share this shape. Block at most once per turn chain.
  if (mode === 'block' && !input.stop_hook_active) emit({ decision: 'block', reason: result.message });
  else emit({ systemMessage: result.message });
}

function main() {
  const input = readInput();
  const root = findRoot(cwdOf(input));
  const cwd = cwdOf(input);

  if (event === 'session-start') return onSessionStart(root, input);
  if (event === 'pre-edit') {
    const cfg = loadConfig(root);
    const edits = extractEdits(tool, input);
    // An edit event with no file in it means the event's shape is not the one this adapter expects.
    if (!edits.length && !inputUnreadable) recordProblem('no-target', `no file path found in a ${input.tool_name || input.toolCall?.name || 'tool'} event`);
    return answerGuard(root, edits.map(({ file, ...edit }) => evaluateEdit(root, file, { ...edit, cwd, config: cfg })));
  }
  if (event === 'pre-shell') {
    const command = extractCommand(tool, input);
    // Codex routes file edits through apply_patch on the same path as shell commands.
    const edits = extractEdits(tool, input);
    if (edits.length) return answerGuard(root, edits.map(({ file, ...edit }) => evaluateEdit(root, file, { ...edit, cwd })));
    // A shell event with no command in it is the same kind of drift as an edit event with no file.
    if (!command && !inputUnreadable) recordProblem('no-target', `no command found in a ${input.tool_name || input.toolCall?.name || 'tool'} event`);
    return answerGuard(root, command ? [evaluateCommand(root, command)] : []);
  }
  if (event === 'stop') return onStop(root, input);
  recordProblem('unknown-event', `the hook was called with an event name it does not handle: "${event}"`);
  process.stderr.write(`workflow hook: unknown event "${event}"\n`);
}

const invokedDirectly = process.argv[1] && fs.realpathSync(process.argv[1]) === fs.realpathSync(new URL(import.meta.url));
if (invokedDirectly) {
  try {
    main();
  } catch (err) {
    recordProblem('exception', err?.message || err);
    process.stderr.write(`workflow hook failed open: ${err?.message || err}\n`);
  }
}
