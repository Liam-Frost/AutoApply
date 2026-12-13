#!/usr/bin/env node
// Structural checks on the workflow's documents. Runs from a git pre-commit hook and in CI, so it
// also covers edits made by hand or by tools that have no hooks.
// Exit 1 when there are errors. Warnings never fail the run.
// Iterations and decisions dated from PRINCIPLE_RULES_FROM (lib/core.mjs) on are also held to the
// rules that keep work with the agent: user touchpoints and real-output acceptance in the contract,
// touchpoint counts in state.md, a review from another model family, the work-in-progress limit,
// and a `why` that is a reason.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  findRoot, loadConfig, CONFIG_REL, PHASES, readDoc, listIterations, parseDecisions, decisionFiles,
  collectAdrs, lineCount, toPosix, parseFindings, FINDING_SEVERITIES, FINDING_DISPOSITIONS, git,
  collectDecisions, underPrincipleRules, HARD_LIMITS, NO_REASON, modelFamily, parseTouchpoints,
} from './lib/core.mjs';
import { indexIsCurrent, INDEX_REL } from './build-index.mjs';
import { extractMarked, meaningfulLines, wipStatus } from './lib/snapshot.mjs';

const TIERS = ['B', 'C', 'D'];
const DECIDERS = ['human', 'agent'];
const STATUSES = ['open', 'active', 'superseded'];

function walk(dir, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const d of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, d.name);
    if (d.isDirectory()) walk(p, out);
    else if (d.name.endsWith('.md')) out.push(p);
  }
  return out;
}

/**
 * Markdown files whose links are checked. In a git repository this is what git tracks or would
 * track, so a directory the project ignores (private notes, build output) is left alone.
 */
function linkCheckedDocs(root) {
  const listed = git(root, ['ls-files', '--cached', '--others', '--exclude-standard', '-z', '--', 'docs', 'AGENTS.md']);
  if (listed === null) {
    const files = walk(path.join(root, 'docs'));
    if (fs.existsSync(path.join(root, 'AGENTS.md'))) files.push(path.join(root, 'AGENTS.md'));
    return files;
  }
  return listed
    .split('\0')
    .filter((f) => f.endsWith('.md'))
    .map((f) => path.join(root, f))
    .filter((f) => fs.existsSync(f));
}

function checkLinks(root, file, errors) {
  const text = fs.readFileSync(file, 'utf8').replace(/```[\s\S]*?```/g, '').replace(/`[^`\n]*`/g, '');
  const re = /\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g;
  let m;
  while ((m = re.exec(text))) {
    const target = m[1];
    if (/^([a-z][a-z0-9+.-]*:|#|\/\/)/i.test(target) || target.startsWith('<')) continue;
    const clean = decodeURIComponent(target.split('#')[0].split('?')[0]);
    if (!clean) continue;
    const abs = clean.startsWith('/') ? path.join(root, clean) : path.resolve(path.dirname(file), clean);
    if (!fs.existsSync(abs)) errors.push(`${toPosix(path.relative(root, file))}: broken link to ${target}`);
  }
}

/** Body of the first `## <heading>` section whose title starts with one of `titles`, or null. */
function section(text, titles) {
  const lines = String(text || '').split(/\r?\n/);
  const start = lines.findIndex((l) => /^##\s/.test(l) && titles.some((t) => l.replace(/^##\s+/, '').trim().toLowerCase().startsWith(t.toLowerCase())));
  if (start < 0) return null;
  const rest = lines.slice(start + 1);
  const end = rest.findIndex((l) => /^##\s/.test(l));
  return (end < 0 ? rest : rest.slice(0, end)).join('\n');
}

const TOUCHPOINT_TITLES = ['用户触点', 'User touchpoints'];
const REAL_OUTPUT_TITLES = ['真实产出验收', 'Real-output acceptance'];
const EMPTY_WORDS = ['', '-', '—', '无', 'none', 'n/a'];

/** The contract of an iteration under the product-principle rules: touchpoints and real-output acceptance. */
function checkContractPrinciples(rel, text, errors) {
  const where = `${rel}/contract.md`;
  const tp = section(text, TOUCHPOINT_TITLES);
  if (tp === null) errors.push(`${where}: the section "用户触点" (user touchpoints) is missing. List every touchpoint this iteration adds or removes, or an empty block and "净增：0"`);
  else {
    const { found, rows } = parseTouchpoints(tp);
    if (!found) errors.push(`${where}: the user touchpoints section has no wf-touchpoints block`);
    let added = 0;
    let removed = 0;
    for (const r of rows) {
      if (r.change === '+') {
        added += 1;
        if (!HARD_LIMITS.includes(r.limit)) {
          errors.push(`${where}: touchpoint "${r.what}" is added without a hard limit (one of ${HARD_LIMITS.join(', ')}). Take it out of the scope, or name the limit it rests on`);
        }
        if (EMPTY_WORDS.includes(r.words.toLowerCase()) || NO_REASON.some((n) => r.words.includes(n))) {
          errors.push(`${where}: touchpoint "${r.what}" is added without the owner's own words approving it`);
        }
      } else if (r.change === '-') removed += 1;
      else errors.push(`${where}: touchpoint row "${r.raw}" must start with + or -`);
    }
    const net = /(?:净增|net)\s*[：:]\s*([+-]?\d+)/i.exec(tp);
    if (!net) errors.push(`${where}: the user touchpoints section does not state the net count ("净增：<n>")`);
    else if (Number(net[1]) !== added - removed) {
      errors.push(`${where}: the net count says ${net[1]}, but the block adds ${added} and removes ${removed}`);
    }
  }
  const ro = section(text, REAL_OUTPUT_TITLES);
  if (ro === null) {
    errors.push(`${where}: the section "真实产出验收" (real-output acceptance) is missing. Passing tests are not acceptance`);
  } else if (!/^\s*(?:[-*]\s*)?(?:本轮没有用户可见的能力|this iteration has no user-visible capability)\s*[。.]?\s*$/im.test(ro)) {
    const filled = (label) => new RegExp(`^\\s*[-*]\\s*(?:${label})\\s*[：:]\\s*[^<\\s]`, 'mi').test(ro);
    if (!filled('产物|artefact|artifact') || !filled('谁来看|looked at by')) {
      errors.push(`${where}: real-output acceptance must name, for each capability, the artefact a person will look at ("产物：") and who looks at it ("谁来看："), or say that the iteration has no user-visible capability`);
    }
  }
}

/** A `why` that records no reason: only an option's letter or number, or a stock phrase. */
const isTokenWhy = (why) =>
  /^\s*(?:选项|方案|option)?\s*[A-Za-z0-9一二三四五六七八九十]\s*[。.!！]?\s*$/i.test(why) ||
  /^\s*(?:按建议|按推荐|按建议处理|同意|同意推荐|就这样|可以|好|ok|okay|yes|as recommended|go with the recommendation|推荐\s*[A-Za-z0-9]\s*就选\s*[A-Za-z0-9])\s*[。.!！]?\s*$/i.test(why);

export function lint(root) {
  const errors = [];
  const warnings = [];
  const cfg = loadConfig(root);

  // --- config
  const cfgFile = path.join(root, CONFIG_REL);
  if (!fs.existsSync(cfgFile)) warnings.push(`${CONFIG_REL} is missing; defaults are in use.`);
  else {
    try {
      JSON.parse(fs.readFileSync(cfgFile, 'utf8'));
    } catch (e) {
      errors.push(`${CONFIG_REL} is not valid JSON: ${e.message}`);
    }
  }

  // --- always-loaded budget
  const agents = lineCount(path.join(root, 'AGENTS.md'));
  if (!agents) warnings.push('AGENTS.md is missing.');
  else if (agents > cfg.budgets.agents_md_lines) {
    warnings.push(`AGENTS.md is ${agents} lines, over the budget of ${cfg.budgets.agents_md_lines}.`);
  }

  // --- decisions
  // A `why` copied from another decision, or one that is only a letter, is not a reason. From
  // PRINCIPLE_RULES_FROM on it must be recorded as "no reason given", so that nobody cites it later
  // to justify a user touchpoint.
  const whyCount = new Map();
  const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  for (const d of collectDecisions(root)) {
    const w = norm(d.fields.why);
    if (w && !NO_REASON.includes(w)) whyCount.set(w, (whyCount.get(w) || 0) + 1);
  }
  const seen = new Map();
  for (const file of decisionFiles(root)) {
    const rel = toPosix(path.relative(root, file));
    for (const d of parseDecisions(fs.readFileSync(file, 'utf8'), rel)) {
      const where = `${rel}: ${d.id}`;
      if (!/^D-\d{8}-[a-z0-9][a-z0-9-]*$/.test(d.id)) errors.push(`${where}: id must look like D-YYYYMMDD-short-name`);
      if (seen.has(d.id)) errors.push(`${where}: duplicate id, also in ${seen.get(d.id)}`);
      seen.set(d.id, rel);
      const f = d.fields;
      if (!TIERS.includes(f.tier)) errors.push(`${where}: tier must be one of ${TIERS.join(', ')}`);
      if (!DECIDERS.includes(f.decided_by)) errors.push(`${where}: decided_by must be human or agent`);
      if (!['true', 'false'].includes(f.reviewed)) errors.push(`${where}: reviewed must be true or false`);
      if (!STATUSES.includes(f.status)) errors.push(`${where}: status must be one of ${STATUSES.join(', ')}`);
      // migrated_from relaxes the rule below, so it has to point at something real.
      if (f.migrated_from && !fs.existsSync(path.join(root, f.migrated_from.split('#')[0].trim()))) {
        errors.push(`${where}: migrated_from points to ${f.migrated_from}, which does not exist`);
      }
      if (f.tier === 'C' && f.status === 'active' && !f.why) {
        // A decision migrated from older documents may have no recorded reason. That is something
        // to ask the owner about, not something to invent, so it warns instead of failing.
        if (f.migrated_from) warnings.push(`${where}: migrated without a "why"; ask the owner for the reason`);
        else errors.push(`${where}: an active tier C decision needs a "why" written by the user`);
      }
      if (f.tier === 'D' && f.decided_by === 'agent') errors.push(`${where}: a tier D decision cannot be decided by an agent`);
      if (f.decided_by === 'human' && f.why && underPrincipleRules(d.id)) {
        const w = norm(f.why);
        if (!NO_REASON.includes(w) && (isTokenWhy(w) || whyCount.get(w) > 1)) {
          errors.push(`${where}: the "why" is ${isTokenWhy(w) ? 'only an option or a stock phrase' : 'word for word the why of another decision'}. Record it as "why: ${NO_REASON[0]}"; such a decision cannot justify a user touchpoint`);
        }
      }
      if (f.brief && !fs.existsSync(path.join(root, f.brief))) errors.push(`${where}: brief ${f.brief} does not exist`);
    }
  }

  // --- iterations
  for (const it of listIterations(root)) {
    if (!it.state) {
      errors.push(`${it.rel}: state.md is missing`);
      continue;
    }
    if (!PHASES.includes(it.state.data.phase)) errors.push(`${it.rel}/state.md: phase must be one of ${PHASES.join(', ')}`);
    const idx = PHASES.indexOf(it.phase);
    const strict = underPrincipleRules(it.id);
    if (idx >= PHASES.indexOf('contracted') && !it.contract) errors.push(`${it.rel}: phase is ${it.phase} but contract.md is missing`);
    if (idx >= PHASES.indexOf('executing') && it.contract && it.contractStatus !== 'confirmed') {
      errors.push(`${it.rel}: phase is ${it.phase} but contract.md is not confirmed`);
    }
    if (it.contractStatus === 'confirmed' && !/```wf-verify\s*\n[\s\S]*?\S[\s\S]*?```/.test(it.contract.text)) {
      warnings.push(`${it.rel}/contract.md: confirmed without any command in its wf-verify block`);
    }

    // --- review findings gate delivery
    const review = readDoc(path.join(it.abs, 'review.md'));
    const delivering = idx >= PHASES.indexOf('delivering');
    if (delivering && !review) {
      if (strict) errors.push(`${it.rel}: phase is ${it.phase} but there is no review.md. A structural iteration is reviewed by another model family before delivery`);
      else warnings.push(`${it.rel}: phase is ${it.phase} but there is no review.md`);
    }
    if (review) {
      for (const f of parseFindings(review.text)) {
        const where = `${it.rel}/review.md: ${f.id}`;
        if (!FINDING_SEVERITIES.includes(f.severity)) errors.push(`${where}: severity must be one of ${FINDING_SEVERITIES.join(', ')}`);
        if (!FINDING_DISPOSITIONS.includes(f.disposition)) errors.push(`${where}: disposition must start with one of ${FINDING_DISPOSITIONS.join(', ')}`);
        if (delivering && f.severity === 'blocker' && f.disposition === 'open') {
          errors.push(`${where}: an open blocker cannot go to delivery. Fix it, or record why it is declined`);
        }
      }
      const reviewer = String(review.data.reviewer || '').trim().toLowerCase();
      const executor = String(it.state.data.executor || '').trim().toLowerCase();
      if (strict) {
        // A structural iteration is reviewed by another model family; the same family, whatever
        // the tool or the model size, does not count as a review.
        if (!reviewer || !executor) {
          errors.push(`${it.rel}: a review needs both "executor" in state.md and "reviewer" in review.md, so that the model families can be compared`);
        } else {
          const a = modelFamily(executor);
          const b = modelFamily(reviewer);
          if (a && b && a === b) {
            errors.push(`${it.rel}: the review (${reviewer}) is from the same model family as the implementation (${executor}). A structural iteration needs a review from another family`);
          } else if (!a || !b) {
            if (reviewer === executor) errors.push(`${it.rel}: the review was done by the same tool and model as the implementation (${reviewer})`);
            else warnings.push(`${it.rel}: cannot tell the model family of "${!a ? executor : reviewer}"; write it as "<tool> / <model>"`);
          }
        }
      } else if (reviewer && executor && reviewer === executor) {
        const msg = `${it.rel}: the review was done by the same tool and model as the implementation (${reviewer})`;
        if (review.data.depth === 'deep') errors.push(`${msg}. A deep review needs a different one`);
        else warnings.push(msg);
      }
    }

    if (!strict) continue;
    // --- the rules that keep work with the agent (iterations from PRINCIPLE_RULES_FROM on)
    if (it.contract) checkContractPrinciples(it.rel, it.contract.text, errors);
    if (it.phase !== 'done') {
      for (const key of ['touchpoints_added', 'touchpoints_removed']) {
        if (!/^\d+$/.test(String(it.state.data[key] ?? '').trim())) {
          errors.push(`${it.rel}/state.md: "${key}" must be a number: the user touchpoints this iteration has added and removed so far`);
        }
      }
      const wip = wipStatus(root, { config: cfg, exclude: it.rel });
      if (wip.exceeded) {
        errors.push(
          `${it.rel}: ${wip.count} agent decisions outside this iteration are waiting for the owner's review (limit ${wip.limit}). No iteration goes ahead over the limit; see node scripts/workflow/session-context.mjs --wip`,
        );
      }
    }
  }

  // --- ADRs and briefs
  for (const a of collectAdrs(root)) {
    for (const key of ['id', 'title', 'status']) {
      if (!a.doc.data[key]) errors.push(`${a.file}: frontmatter is missing "${key}"`);
    }
  }
  for (const file of walk(path.join(root, 'docs/decisions/briefs'))) {
    const doc = readDoc(file);
    const rel = toPosix(path.relative(root, file));
    if (!doc.data.id) errors.push(`${rel}: frontmatter is missing "id"`);
  }

  // --- links (templates are full of placeholders, so they are skipped)
  for (const file of linkCheckedDocs(root)) {
    if (!toPosix(file).includes('/docs/workflow/')) checkLinks(root, file, errors);
  }

  // --- the project contract should not stay a template
  const contract = readDoc(path.join(root, 'docs/governance/PROJECT_CONTRACT.md'));
  if (contract && !meaningfulLines(extractMarked(contract.text, 'hard-constraints'), 1).length) {
    warnings.push('docs/governance/PROJECT_CONTRACT.md records no hard constraints yet; it is still the installed template.');
  }

  // --- generated artefacts
  if (seen.size || collectAdrs(root).length || fs.existsSync(path.join(root, INDEX_REL))) {
    if (!indexIsCurrent(root)) errors.push(`${INDEX_REL} is out of date. Run: node scripts/workflow/build-index.mjs`);
  }
  const src = path.join(root, '.agents/skills');
  const copy = path.join(root, '.claude/skills');
  if (fs.existsSync(src) && fs.existsSync(copy)) {
    for (const d of fs.readdirSync(src, { withFileTypes: true })) {
      if (!d.isDirectory() || !d.name.startsWith('wf-')) continue;
      const a = path.join(src, d.name, 'SKILL.md');
      const b = path.join(copy, d.name, 'SKILL.md');
      if (!fs.existsSync(b) || fs.readFileSync(a, 'utf8') !== fs.readFileSync(b, 'utf8')) {
        errors.push(`.claude/skills/${d.name} is out of sync. Run: node scripts/workflow/sync-adapters.mjs`);
      }
    }
  }

  return { errors, warnings };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { errors, warnings } = lint(findRoot(process.cwd()));
  // --quiet (used by the pre-commit hook) says nothing when there is nothing to say.
  const quiet = process.argv.includes('--quiet') && !errors.length && !warnings.length;
  for (const w of warnings) console.log(`warning  ${w}`);
  for (const e of errors) console.log(`error    ${e}`);
  if (!quiet) console.log(`${errors.length} error(s), ${warnings.length} warning(s)`);
  process.exit(errors.length ? 1 : 0);
}
