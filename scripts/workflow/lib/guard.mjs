// Decision-tier guard: decides whether an edit or a shell command may proceed or must be put to the user.
// Tier D = ask every time. Tier C = ask unless the executing contract pre-approved the path.
import path from 'node:path';
import { loadConfig, relPath, matchAny, activeIterations, parseFrontmatter, readDoc, readLocal, writeLocal, WORK_PHASES } from './core.mjs';

// Matches a frontmatter line that sets the confirmed state, with or without a leading patch `+`.
const SETS_CONFIRMED = /^\s*\+?\s*status\s*:\s*["']?confirmed\b/m;

const allow = (target) => ({ decision: 'allow', target });
const ask = (tier, target, reason) => ({ decision: 'ask', tier, target, reason });

const TIER_HELP = {
  D: 'Tier D: ask the user every time, naming the document and exactly what changes. A contract cannot pre-approve this.',
  C: 'Tier C: ask the user first. It needs an entry in the decision log, with the reason written by the user.',
};

function applyReplacements(text, replacements) {
  if (text == null) return null;
  for (const replacement of replacements) {
    const { old_string: old, new_string: next, replace_all: all } = replacement || {};
    if (typeof old !== 'string' || !old || typeof next !== 'string') return null;
    const at = text.indexOf(old);
    if (at === -1 || (!all && text.includes(old, at + old.length))) return null;
    if (all) text = text.replaceAll(old, () => next);
    else text = text.replace(old, () => next);
  }
  return text;
}

export function evaluateEdit(root, file, opts = {}) {
  const cfg = opts.config || loadConfig(root);
  const rel = relPath(root, file, opts.cwd);
  if (!rel) return allow(String(file));

  if (matchAny(rel, cfg.tiers.D)) {
    return ask('D', rel, `${rel} is a tier D path (governance or the workflow's own machinery). ${TIER_HELP.D}`);
  }

  if (matchAny(rel, cfg.freezable)) {
    const doc = readDoc(path.join(root, rel));
    if (doc?.data.status === 'confirmed') {
      return ask('D', rel, `${rel} is confirmed, so editing it reopens a frozen document. ${TIER_HELP.D}`);
    }
    const updated = opts.replacements ? applyReplacements(doc?.text, opts.replacements) : undefined;
    if ((opts.newText && SETS_CONFIRMED.test(opts.newText))
        || (updated != null && parseFrontmatter(updated).data.status === 'confirmed')) {
      return ask('D', rel, `This edit marks ${rel} as confirmed. Confirmation is the user's decision. ${TIER_HELP.D}`);
    }
    // Some tools cannot show a hook what an edit contains. There, any edit to a freezable document asks.
    if (opts.blind || updated === null) {
      return ask('D', rel, `${rel} is a document that can be frozen, and this tool cannot show what the edit contains. ${TIER_HELP.D}`);
    }
  }

  // Fixes made during review and delivery are bound by the same contract as the original work.
  const executing = activeIterations(root).filter((i) => WORK_PHASES.includes(i.phase) && i.contractStatus === 'confirmed');

  if (matchAny(rel, cfg.tiers.C) && !executing.some((i) => matchAny(rel, i.preapproved))) {
    return ask('C', rel, `${rel} is a tier C path and the executing contract does not pre-approve it. ${TIER_HELP.C}`);
  }

  if (executing.length) {
    const guarded = executing.find((i) => matchAny(rel, i.protectedTests));
    if (guarded) {
      return ask(
        'C',
        rel,
        `${rel} is an acceptance test protected by the contract of ${guarded.id}. Changing it during execution changes what "done" means. ${TIER_HELP.C}`,
      );
    }
    // Documentation is never scoped by the touch list; tier and freeze rules above still apply to it.
    if (!rel.startsWith('docs/')) {
      const scoped = executing.filter((i) => i.touch.length);
      if (scoped.length && !scoped.some((i) => matchAny(rel, i.touch))) {
        const ids = scoped.map((i) => i.id).join(', ');
        return ask('C', rel, `${rel} is outside the touch list of the active iteration (${ids}). Widening scope is a tier C decision. ${TIER_HELP.C}`);
      }
    }
  }

  return allow(rel);
}

export function evaluateCommand(root, command, opts = {}) {
  const cfg = opts.config || loadConfig(root);
  const cmd = String(command || '');
  for (const pattern of cfg.destructive_commands || []) {
    let re;
    try {
      re = new RegExp(pattern);
    } catch {
      continue;
    }
    if (re.test(cmd)) {
      return ask('D', `cmd:${cmd.trim()}`, `This command is destructive and hard to undo: ${cmd.trim()}. ${TIER_HELP.D}`);
    }
  }
  return allow(`cmd:${cmd.trim()}`);
}

// ---------- one-shot consent tokens ----------
// Used only where a hook cannot make the tool prompt the user itself. The agent asks in chat, the user
// agrees, the agent records that consent, and the next attempt on the same target consumes it.

export function grantConsent(root, target, note, minutes) {
  const local = readLocal(root);
  const cfg = loadConfig(root);
  const ttl = (minutes || cfg.consent_minutes || 15) * 60_000;
  const consents = (local.consents || []).filter((c) => c.expires > Date.now());
  consents.push({ target, note: note || '', granted: Date.now(), expires: Date.now() + ttl });
  writeLocal(root, { ...local, consents });
}

export function takeConsents(root, targets) {
  const local = readLocal(root);
  const live = (local.consents || []).filter((c) => c.expires > Date.now());
  const wanted = new Set(targets);
  const available = new Set(live.map((c) => c.target));
  const missing = [...wanted].filter((target) => !available.has(target));
  if (missing.length) {
    if (live.length !== (local.consents || []).length) writeLocal(root, { ...local, consents: live });
    return missing;
  }
  const remaining = live.filter((c) => !wanted.delete(c.target));
  writeLocal(root, { ...local, consents: remaining });
  return [];
}

export const listConsents = (root) => (readLocal(root).consents || []).filter((c) => c.expires > Date.now());
