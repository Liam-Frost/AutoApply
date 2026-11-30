"""Preparation material for a round: the plan that fits the applicant's time, and the pieces it needs.

Shapes: an artifact is ``sessions.artifact_json(row)`` - {id, session_id, kind, title, objective, body, has_answers,
revealed_at, version, replaces_id, current, by, basis, created_at} (``answers`` only from ``reveal``). A plan task is
{id, title, why, minutes, artifact_id, done, done_when} - the five of the contract (sessions._plan normalises one) and
``done_when``, what the applicant can see they did. A task's id is stable: made from the kind and the objective of its
piece, so that a plan made again keeps the tasks that were done.

Queued by the routes (handlers.py calls these as the body of a ``prep_generate`` task, payload["what"]):
plan -> ``plan(session_id)``; artifact -> ``generate(session_id, kind, objective)``; regenerate ->
``regenerate(artifact_id)``. Synchronous from the routes: ``edit``, ``reveal``, ``remove``.

What the writing is made from (``context``): the round (stage / components / role family / level / date / budget),
its claims (a correction wins over the original), what is unknown, the invitation, the posting (and whether it is only a
summary), ``knowledge.read("profile")``, ``knowledge.stories()``, the résumé the application used - and how that is
known: "sent" (named by the draft the application was sent from), "draft" (named by its draft, not sent), "unknown"
(the applicant's current résumé in the library - whether it is the one this application used is not known), "none" -
the applicant's notes, and their confirmed reusable experiences, only ever through ``experience.relevant``. The rules
the model is given are in prompts.py: questions made from a reported topic say "original practice, based on the
reported topic ..."; nothing claims to be the real questions; no number or outcome is made up ("add a figure you can
stand behind").

The program's part: storage and versions, the budget (a plan never sums to more minutes than the budget - the tasks
that do not fit, the least important, are left out), the order (the employer's explicit asks first, whatever order the
model gave), the basis of a piece checked against what it was given (claim ids of this session, names of the materials
offered), and reuse - a piece that exists and is current for the same kind and objective is not written again.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import clock, db, knowledge, llm
from ..models import SENT, Application, Document, Draft, PrepArtifact, PrepAttempt, PrepClaim, PrepSession, PrepSource, now
from . import ARTIFACT_KINDS, prompts
from .sessions import artifact_json, session_json

log = logging.getLogger("autoapply.prep")

CAP = {"posting": 12000, "profile": 12000, "stories": 15000, "resume": 10000, "notes": 4000, "experience": 2500, "previous": 15000}
RESUME_KINDS = ("resume_site", "resume_portal", "resume_docx", "tailored_resume")
# the order of a plan's tasks, by what they rest on: what the employer asks first
BASES = ("employer_ask", "posting_requirement", "unverified_topic", "applicant_material", "earlier_debrief", "final_check")
EDITABLE = ("title", "body", "answers")


def _cut(text: str, n: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= n else text[:n] + "\n[... cut here]"


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def task_id(kind: str, objective: str) -> str:
    """A plan task's id: the same piece (kind and objective) gives the same id, plan after plan."""
    return "t" + hashlib.sha1(f"{kind}\n{_norm(objective)}".encode("utf-8")).hexdigest()[:10]


# --- what the writing is made from -------------------------------------------------------------------------------------

def _resume(s: Any, app: Application | None) -> dict[str, Any]:
    """The résumé an application used, from the draft its form was filled from (the approved one, else the latest):
    {how: "sent" | "draft", name, path, note} - or how "none" when no draft names one."""
    if app is None:
        return {"how": "none", "name": "", "path": "", "note": ""}
    drafts = s.query(Draft).filter_by(application_id=app.id).order_by(Draft.version).all()
    used = next((d for d in reversed(drafts) if d.review_status in ("approved", "closed")), drafts[-1] if drafts else None)
    for m in (used.materials if used is not None else None) or []:
        doc = s.get(Document, int(m["document_id"])) if str(m.get("document_id") or "").isdigit() else None
        words = " ".join(str(m.get(k) or "") for k in ("slot", "slot_label", "label", "name", "kind"))
        if not ((doc is not None and doc.kind in RESUME_KINDS) or re.search(r"r[ée]sum[ée]|\bcv\b|curriculum", words, re.I)):
            continue
        path = str(m.get("path") or (doc.path if doc is not None else "") or "")
        sent = app.status in SENT or app.submitted_at is not None
        note = ""
        if doc is not None and (doc.meta or {}).get("overwritten_by"):
            note = "the file was written over later: what it holds now may not be what was sent"
        return {"how": "sent" if sent else "draft", "name": str(m.get("name") or (doc.name if doc is not None else "") or Path(path).name), "path": path, "note": note}
    return {"how": "none", "name": "", "path": "", "note": ""}


def _read(path: str) -> str:
    from ..materials import _doc_text

    try:
        return _doc_text(path) if path and Path(path).is_file() else ""
    except Exception:  # noqa: BLE001 - a file that cannot be read is said to be so, not a failure of the plan
        log.exception("could not read %s", path)
        return ""


def context(session_id: int) -> dict[str, Any]:
    """Everything the writing of a session's material is made from (see the module's docstring). KeyError: no such
    session."""
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        session = session_json(s, row)
        sources = {x.id: x for x in s.query(PrepSource).filter_by(session_id=row.id)}
        claims = []
        for c in s.query(PrepClaim).filter_by(session_id=row.id).order_by(PrepClaim.id):
            corr = c.correction or {}
            src = sources.get(c.source_id) if c.source_id else None
            claims.append({"id": c.id, "topic": c.topic or "", "statement": str(corr.get("statement") or c.statement or ""), "status": str(corr.get("status") or c.status),
                           "corrected_by_applicant": bool(corr), "correction_reason": str(corr.get("reason") or ""), "quote": c.quote or "", "verified": bool(c.verified),
                           "scope": c.scope or "", "said_on": c.said_on or "",
                           "source": {"title": src.title, "url": src.final_url or src.url, "kind": src.kind, "read": src.read} if src is not None else None})
        app = s.get(Application, row.application_id) if row.application_id else None
        posting = None
        if app is not None and app.job is not None:
            j = app.job
            from ..fulltext import partial_note

            posting = {"company": j.company or "", "title": j.title or "", "location": j.location or "", "text": j.jd_text or j.summary or "",
                       "partial": partial_note(j.jd_partial or "") if j.jd_text else partial_note("summary") if j.summary else ""}
        resume = _resume(s, app)
        job_for_library = app.job if app is not None else None
        resume_text = _read(resume["path"]) if resume["how"] in ("sent", "draft") else ""
    if not resume_text:
        # the library's résumé: the applicant's current one - which one this application used is not known
        from ..materials import resume_text as library_resume

        lost = f"the file {resume['name'] or 'its draft names'} ({resume['how']}) cannot be read any more; " if resume["how"] in ("sent", "draft") else ""
        text = ""
        try:
            text = library_resume(job_for_library) if job_for_library is not None else _library_resume()
        except Exception:  # noqa: BLE001
            log.exception("could not read the library's résumé")
        if text.strip():
            resume = {"how": "unknown", "name": "", "path": "", "note": lost + "this is the applicant's current résumé from the library; whether this application used it is not known"}
            resume_text = text
        elif lost:
            resume = {**resume, "note": lost.rstrip("; ")}
    profile = knowledge.read("profile")
    profile = "" if knowledge.blank(profile) else profile
    from . import experience

    return {"session": session, "claims": claims, "unknown": list((session.get("research") or {}).get("unknown") or []), "posting": posting,
            "profile": profile, "stories": knowledge.stories(), "resume": {**resume, "text": resume_text}, "notes": session.get("notes") or "",
            "experiences": experience.relevant(session)}


def _library_resume() -> str:
    from ..materials import _docs, _doc_text

    for k in ("resume_site", "resume_portal"):
        d = _docs(k)
        if d:
            return _doc_text(d[0].path)
    return ""


def offered(ctx: dict[str, Any]) -> list[str]:
    """The names of the materials the model is given (what ``basis.materials`` may name)."""
    names = []
    if ctx["session"].get("invitation"):
        names.append("invitation")
    if ctx["posting"]:
        names.append("posting")
    for k in ("profile", "stories", "notes"):
        if str(ctx.get(k) or "").strip():
            names.append(k)
    if ctx["resume"]["text"].strip():
        names.append(f"resume ({ctx['resume']['how']})")
    names += [f"experience:{e['id']}" for e in ctx["experiences"]]
    return names


def _when(session: dict[str, Any]) -> str:
    if not session.get("due_at"):
        return "not known"
    return session["due_at"][:10] + " (the day only; no time given)" if session.get("date_only") else session["due_at"].replace("T", " ")


def facts_text(ctx: dict[str, Any], *, budget: bool = False) -> str:
    """The facts as the model reads them."""
    se = ctx["session"]
    out = ["# The round", f"Company: {se.get('company') or 'unknown'}", f"Role: {se.get('role') or 'unknown'}",
           f"Stage: {se.get('stage')} - {prompts.STAGE_WORDS.get(se.get('stage') or 'other', '')}",
           f"What it tests (as far as known): {', '.join(se.get('components') or []) or 'not known'}",
           f"Role family: {se.get('role_family')}; level: {se.get('level')}", f"When: {_when(se)}", f"Today: {clock.today().isoformat()}"]
    if budget:
        out.append(f"Budget: {int(se.get('budget_minutes') or 0)} minutes")
    inv = se.get("invitation")
    if inv:
        out += ["", "# The invitation (the employer's mail, as the program summarised it)", f"Subject: {inv.get('subject') or ''}", f"Summary: {inv.get('summary') or ''}"]
        if inv.get("due_text"):
            out.append(f"Date as the mail says it: {inv['due_text']}")
    out += ["", "# What is known about this round (claims)"]
    if ctx["claims"]:
        for c in ctx["claims"]:
            bits = [c["status"] + (", the quote was found on the page the program read" if c["verified"] else "")]
            if c["corrected_by_applicant"]:
                bits.append(f"corrected by the applicant: {c['correction_reason']}")
            line = f"- [claim {c['id']}] ({'; '.join(bits)}) {c['topic']}: {c['statement']}"
            if c["scope"] or c["said_on"]:
                line += f" (applies to: {c['scope'] or '-'}; said on: {c['said_on'] or '-'})"
            if c["source"]:
                line += f" - source: {c['source']['title'] or c['source']['url']} [{c['source']['kind']}, read: {c['source']['read']}]"
            if c["quote"]:
                line += f' - quote: "{c["quote"][:400]}"'
            out.append(line)
    else:
        out.append("(nothing researched yet, or nothing found)")
    if ctx["unknown"]:
        out += ["", "# Unknown (looked for, not found)"] + [f"- {u}" for u in ctx["unknown"]]
    p = ctx["posting"]
    out += ["", "# The posting"]
    if p:
        out += [f"{p['title']} - {p['company']}" + (f" ({p['location']})" if p["location"] else "")] + ([p["partial"]] if p["partial"] else []) + [_cut(p["text"], CAP["posting"])]
    else:
        out.append("(no posting: this round is not linked to an application)")
    out += ["", "# The applicant's profile", _cut(ctx["profile"], CAP["profile"]) or "(empty)"]
    out += ["", "# The applicant's stories", _cut(ctx["stories"], CAP["stories"]) or "(none written)"]
    r = ctx["resume"]
    how = {"sent": "the résumé named by the draft this application was sent from", "draft": "the résumé named by this application's draft (not sent)",
           "unknown": "which résumé this application used is not known; this is the applicant's current one", "none": "no résumé is known"}[r["how"]]
    out += ["", f"# The résumé - {how}" + (f" ({r['name']})" if r["name"] else "") + (f" - note: {r['note']}" if r["note"] else ""), _cut(r["text"], CAP["resume"]) or "(none)"]
    if ctx["notes"].strip():
        out += ["", "# The applicant's own notes for this round", _cut(ctx["notes"], CAP["notes"])]
    if ctx["experiences"]:
        out += ["", "# The applicant's own debriefs of earlier rounds (confirmed by them, given for reuse)"]
        for e in ctx["experiences"]:
            out += [f"## [experience:{e['id']}] {e['company']} - {e['stage']} ({e['role_family']}); matched on: {', '.join(e.get('why') or [])}",
                    _cut("\n".join(x for x in (f"What happened: {e['facts']}" if e["facts"] else "", f"The employer said: {e['employer_said']}" if e["employer_said"] else "",
                                                f"Advice for next time: {e['advice']}" if e["advice"] else "", f"Topics: {', '.join(e['topics'])}" if e["topics"] else "") if x),
                         CAP["experience"])]
    out += ["", "# Materials you may name in materials_used", ", ".join(offered(ctx)) or "(none)"]
    return "\n".join(out)


# --- the plan --------------------------------------------------------------------------------------------------------

PLAN_SCHEMA = llm.obj({
    "tasks": {"type": "array", "items": llm.obj({
        "title": {"type": "string"}, "why": {"type": "string", "description": "which requirement of the employer or which evidence"},
        "minutes": {"type": "integer"}, "done_when": {"type": "string"}, "basis": {"type": "string", "enum": list(BASES)},
        "artifact": llm.obj({"kind": {"type": "string", "enum": list(ARTIFACT_KINDS)}, "objective": {"type": "string"}})})},
})


def _fit(tasks: list[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    """The tasks in their order (by what they rest on: the employer's asks first; the model's order within), cut to the
    budget: those that do not fit are left out from the end; the first one is kept and shortened to the budget. A budget
    of 0: a reading list (every task 0 minutes)."""
    tasks = sorted(tasks, key=lambda t: BASES.index(t["basis"]) if t["basis"] in BASES else len(BASES))
    if budget <= 0:
        return [{**t, "minutes": 0} for t in tasks[:3]]
    out, used = [], 0
    for t in tasks:
        m = max(0, t["minutes"])
        if used + m > budget:
            if out:
                continue        # (a shorter one further down may still fit)
            m = budget
        out.append({**t, "minutes": m})
        used += m
    return out


def plan(session_id: int) -> dict[str, Any]:
    """Write the session's plan (a task body): a short ordered list of tasks that fits budget_minutes, each with why
    (which requirement or evidence), minutes and what done means - saved in PrepSession.plan - then the artifacts those
    tasks need (each task's artifact_id set to its piece; a current piece of the same kind and objective is used, not
    written again). A task that was done in the plan before (the same id: the same piece) stays done.

    Returns {"session_id": int, "plan": [{id, title, why, minutes, artifact_id, done, done_when}], "artifact_ids":
    [int, ...], "failed": [{kind, objective, error}] (the pieces that could not be written; their tasks stay, without
    a piece)}. KeyError: no such session. The model's failure on the plan itself is raised (the plan before stays)."""
    ctx = context(session_id)
    budget = int(ctx["session"].get("budget_minutes") or 0)
    prompt = facts_text(ctx, budget=True) + f"\n\n# The task\nPlan the preparation for this round in at most {budget} minutes." + \
        (" The budget is 0: a reading list only." if budget <= 0 else "") + "\n\n# Language\n" + prompts.language()
    got = llm.json(prompt, PLAN_SCHEMA, system=prompts.PLAN_SYSTEM + "\n\n" + prompts.SHARED_RULES, max_tokens=6000)
    raw = got.get("tasks") if isinstance(got, dict) else None
    tasks = []
    for t in raw if isinstance(raw, list) else []:
        if not isinstance(t, dict):
            continue
        a = t.get("artifact") if isinstance(t.get("artifact"), dict) else {}
        kind = str(a.get("kind") or "")
        if kind not in ARTIFACT_KINDS:
            continue
        try:
            minutes = int(t.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        tasks.append({"title": str(t.get("title") or "")[:300], "why": str(t.get("why") or "")[:1000], "minutes": minutes, "done_when": str(t.get("done_when") or "")[:500],
                      "basis": str(t.get("basis") or ""), "kind": kind, "objective": " ".join(str(a.get("objective") or "").split())[:2000]})
    tasks = _fit(tasks, budget)
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        was_done = {str(p.get("id")) for p in (row.plan or []) if isinstance(p, dict) and p.get("done")}
    seen: dict[str, int] = {}
    items = []
    for t in tasks:
        base = task_id(t["kind"], t["objective"])
        seen[base] = seen.get(base, 0) + 1
        tid = base if seen[base] == 1 else f"{base}-{seen[base]}"        # (two tasks on one piece: the second keeps an id of its own)
        items.append({"id": tid, "title": t["title"], "why": t["why"], "minutes": t["minutes"], "artifact_id": None, "done": tid in was_done,
                      "done_when": t["done_when"], "_kind": t["kind"], "_objective": t["objective"]})
    _save_plan(session_id, items)
    # the pieces the tasks need: one each (kind and objective), an existing current one used as it is
    pieces: dict[tuple[str, str], int | None] = {}
    failed = []
    for it in items:
        key = (it["_kind"], _norm(it["_objective"]))
        if key not in pieces:
            have = _current(session_id, it["_kind"], it["_objective"])
            if have is None:
                try:
                    have = _write(ctx, it["_kind"], it["_objective"])["id"]
                except Exception as e:  # noqa: BLE001 - one piece that could not be written does not lose the plan or the others
                    log.exception("could not write the %s piece of session %s", it["_kind"], session_id)
                    failed.append({"kind": it["_kind"], "objective": it["_objective"], "error": f"{type(e).__name__}: {e}"[:300]})
            pieces[key] = have
        it["artifact_id"] = pieces[key]
    items = [{k: v for k, v in it.items() if not k.startswith("_")} for it in items]
    with db.session() as s:        # (writing the pieces takes minutes: what the applicant ticked meanwhile is theirs)
        row = s.get(PrepSession, int(session_id))
        now_done = {str(p.get("id")): bool(p.get("done")) for p in ((row.plan if row is not None else None) or []) if isinstance(p, dict)}
    for it in items:
        it["done"] = now_done.get(it["id"], it["done"])
    _save_plan(session_id, items)
    return {"session_id": int(session_id), "plan": items, "artifact_ids": sorted({i for i in pieces.values() if i is not None}), "failed": failed}


def _save_plan(session_id: int, items: list[dict[str, Any]]) -> None:
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        row.plan = [{k: v for k, v in it.items() if not k.startswith("_")} for it in items]
        row.updated_at = now()


def _current(session_id: int, kind: str, objective: str) -> int | None:
    """The current piece of this kind and objective in the session, if there is one."""
    with db.session() as s:
        for a in s.query(PrepArtifact).filter_by(session_id=int(session_id), kind=kind, current=True).order_by(PrepArtifact.id.desc()):
            if _norm(a.objective) == _norm(objective):
                return a.id
    return None


# --- one piece -------------------------------------------------------------------------------------------------------

ARTIFACT_SCHEMA = llm.obj({"title": {"type": "string"}, "body": {"type": "string", "description": "Markdown, without the solutions"},
                           "answers": {"type": "string", "description": "Markdown: solutions, outlines and common mistakes, kept apart; \"\" when none"},
                           "claims_used": {"type": "array", "items": {"type": "integer"}}, "materials_used": {"type": "array", "items": {"type": "string"}}})


def _compose(ctx: dict[str, Any], kind: str, objective: str, previous: PrepArtifact | None = None) -> str:
    out = [facts_text(ctx), "", f"# The piece to write: {kind}", prompts.KINDS[kind]]
    if objective:
        out += ["", "# Its objective (what the applicant or the plan asked for)", objective]
    if previous is not None:
        out += ["", f"# The version before (version {previous.version}, written by {'the applicant' if previous.by == 'user' else 'the model'})",
                "Write it again, better. Keep what the applicant added or changed in it unless it is wrong - then say why in the body.",
                "## Its body", _cut(previous.body, CAP["previous"]), "## Its answers", _cut(previous.answers, CAP["previous"]) or "(none)"]
    out += ["", "# Language", prompts.language()]
    return "\n".join(out)


def _ask(ctx: dict[str, Any], kind: str, objective: str, previous: PrepArtifact | None = None) -> dict[str, Any]:
    got = llm.json(_compose(ctx, kind, objective, previous), ARTIFACT_SCHEMA, system=prompts.ARTIFACT_SYSTEM + "\n\n" + prompts.SHARED_RULES, max_tokens=12000)
    got = got if isinstance(got, dict) else {}
    claim_ids = {c["id"] for c in ctx["claims"]}
    names = offered(ctx)
    used_claims = []
    for x in got.get("claims_used") or []:
        try:
            if int(x) in claim_ids and int(x) not in used_claims:
                used_claims.append(int(x))
        except (TypeError, ValueError):
            continue
    used = [n for n in names if any(str(m).strip().casefold() == n.casefold() or n.casefold().startswith(str(m).strip().casefold() + " ") for m in (got.get("materials_used") or []))]
    body = str(got.get("body") or "").strip()
    if not body:
        raise llm.LLMError("the model wrote an empty piece")
    return {"title": " ".join(str(got.get("title") or "").split())[:300] or kind, "body": body, "answers": str(got.get("answers") or "").strip(),
            "basis": {"claims": used_claims, "materials": used}}


def _write(ctx: dict[str, Any], kind: str, objective: str) -> dict[str, Any]:
    got = _ask(ctx, kind, objective)
    with db.session() as s:
        if s.get(PrepSession, int(ctx["session"]["id"])) is None:
            raise KeyError(ctx["session"]["id"])        # (deleted while it was being written)
        a = PrepArtifact(session_id=int(ctx["session"]["id"]), kind=kind, title=got["title"], objective=objective, body=got["body"], answers=got["answers"],
                         version=1, replaces_id=None, current=True, by="model", basis=got["basis"])
        s.add(a)
        s.flush()
        return artifact_json(a)


def generate(session_id: int, kind: str, objective: str = "") -> dict[str, Any]:
    """Write one piece of material (a task body) of ``kind`` (prep.ARTIFACT_KINDS) for the session, with the
    applicant's ``objective`` when given. A piece of that kind that is current stays current (several of a kind may be
    open at once). Returns artifact_json of the new artifact (version 1, by "model"; basis {claims: [ids], materials:
    [names]}). KeyError: no such session; ValueError: an unknown kind."""
    if kind not in ARTIFACT_KINDS:
        raise ValueError(f"kind is one of {', '.join(ARTIFACT_KINDS)}")
    return _write(context(session_id), kind, " ".join(str(objective or "").split())[:2000])


def _family(s: Any, row: PrepArtifact) -> list[PrepArtifact]:
    """Every version of a piece (the one before, before that ... and those after)."""
    rows = s.query(PrepArtifact).filter_by(session_id=row.session_id, kind=row.kind).all()
    by_id = {r.id: r for r in rows}
    ids = {row.id}
    root = row
    while root.replaces_id and root.replaces_id in by_id and root.replaces_id not in ids:
        root = by_id[root.replaces_id]
        ids.add(root.id)
    grew = True
    while grew:
        grew = False
        for r in rows:
            if r.id not in ids and r.replaces_id in ids:
                ids.add(r.id)
                grew = True
    return [by_id[i] for i in sorted(ids)]


def _new_version(s: Any, row: PrepArtifact, **fields: Any) -> PrepArtifact:
    family = _family(s, row)
    for r in family:
        r.current = False
    a = PrepArtifact(session_id=row.session_id, kind=row.kind, title=row.title, objective=row.objective, body=row.body, answers=row.answers,
                     version=max(r.version for r in family) + 1, replaces_id=row.id, current=True, basis=dict(row.basis or {}), revealed_at=row.revealed_at)
    for k, v in fields.items():
        setattr(a, k, v)
    s.add(a)
    s.flush()
    # (a plan task that pointed at the version before points at this one)
    sess = s.get(PrepSession, row.session_id)
    if sess is not None and any(isinstance(p, dict) and p.get("artifact_id") in {r.id for r in family} for p in (sess.plan or [])):
        old = {r.id for r in family}
        sess.plan = [{**p, "artifact_id": a.id} if isinstance(p, dict) and p.get("artifact_id") in old else p for p in sess.plan]
    return a


def regenerate(artifact_id: int) -> dict[str, Any]:
    """Write a piece again (a task body): a new version (version + 1, replaces_id = this one, by "model", current); the
    one before stays, no longer current - the applicant's edits in it are given to the model to keep, and the version
    stays readable. Returns artifact_json of the new version. KeyError: no such artifact."""
    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)
        session_id, kind, objective = row.session_id, row.kind, row.objective or ""
        s.expunge(row)
    ctx = context(session_id)
    got = _ask(ctx, kind, objective, previous=row)
    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)         # (removed while it was being written)
        a = _new_version(s, row, title=got["title"], body=got["body"], answers=got["answers"], basis=got["basis"], by="model", revealed_at=None)
        return artifact_json(a)


def edit(artifact_id: int, **fields: Any) -> dict[str, Any]:
    """The applicant's edit: ``fields`` any of title, body, answers (str). Makes a new version (by "user", replaces_id =
    this one, current; the one before stays, no longer current). Returns artifact_json of the new version. KeyError: no
    such artifact; ValueError: an unknown field or nothing to change."""
    unknown = set(fields) - set(EDITABLE)
    if unknown:
        raise ValueError(f"cannot change {', '.join(sorted(unknown))}")
    if any(v is not None and not isinstance(v, str) for v in fields.values()):
        raise ValueError("title, body and answers are text")
    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)
        changes = {k: (" ".join(v.split())[:300] if k == "title" else v) for k, v in fields.items() if v is not None and v != (getattr(row, k) or "")}
        if not changes:
            raise ValueError("nothing to change")
        if "title" in changes and not changes["title"]:
            raise ValueError("a piece needs a title")
        a = _new_version(s, row, by="user", **changes)
        return artifact_json(a)


def reveal(artifact_id: int) -> dict[str, Any]:
    """Show a piece's answers: sets revealed_at (the first time). Returns {"answers": str (Markdown, "" when it has
    none), "revealed_at": "YYYY-MM-DDTHH:MM:SS"}. KeyError: no such artifact."""
    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)
        if row.revealed_at is None:
            row.revealed_at = now().replace(tzinfo=None)
        at: datetime = row.revealed_at
        return {"answers": row.answers or "", "revealed_at": at.isoformat(timespec="seconds")}


def remove(artifact_id: int) -> dict[str, Any]:
    """Delete a piece with all its versions; practice answers made from it stay (their artifact_id becomes null) and a
    plan task that pointed at it keeps its place without it. Returns {"deleted": True}. KeyError: no such artifact."""
    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)
        ids = {r.id for r in _family(s, row)}
        s.query(PrepAttempt).filter(PrepAttempt.artifact_id.in_(ids)).update({"artifact_id": None}, synchronize_session=False)
        sess = s.get(PrepSession, row.session_id)
        if sess is not None and sess.plan:
            sess.plan = [{**p, "artifact_id": None} if isinstance(p, dict) and p.get("artifact_id") in ids else p for p in sess.plan]
        s.query(PrepArtifact).filter(PrepArtifact.id.in_(ids)).delete(synchronize_session=False)
    return {"deleted": True}
