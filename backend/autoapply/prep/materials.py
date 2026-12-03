"""Preparation material for a round: the plan that fits the applicant's time, and the typed pieces it needs.

The pipeline (each step one model call, metered as prep_materials through ``ask``):

1. The plan (``plan``) - one structured call that is both the strategist and the content planner: tasks, each with an
   activity (prep.ACTIVITY_TYPES) and, when the task needs a piece, its spec {ctype, title, summary, objectives,
   component, minutes, shared, reuse, claim_ids, material}. The model is given the round without time words (stage,
   parts, role family, level; the date as an absolute time and the hours left, counted by the program, only to size the
   plan), the research's summary (``PrepSession.assessment``) with every claim in one line by id, the posting and the
   applicant's material, their earlier debriefs, the content this preparation has, the general modules of other
   preparations that may be reused, and the tasks that are kept (done or locked). The program then keeps the done and
   locked tasks as they are, sizes the new ones to the budget (``_fit``), takes a spec's objectives that an existing
   piece of the same type already covers off it (or links that piece instead of writing another), and writes each piece
   that is not reused - linking the task's activity to the piece's root. A reused piece is linked, not copied. A piece
   that could not be written leaves its task without content and is in the plan task's result (``failed``: what the page
   shows, with "try again"); its spec is kept in the session's progress (``pending``) so that trying again writes that
   same piece for that task. Nothing written before is deleted.
2. A piece (``write_piece``) - one structured call per spec with a slim context: the spec, only the claims it rests on
   (by id, statement, status, scope, so that the model can cite them as {{claim:<id>}}; never a date, a deadline or the
   whole table), only the applicant's material its type may use (``ALLOWED``) and the languages (study text in the
   session's study language, questions in its practice language). The answer is checked (content.validate_content /
   validate_question); when it cannot be used the model is asked once more with the problems listed; then the piece is
   stored through sessions.add_content / questions.add_set (a module's exercises as a question set of their own, linked
   from it). A second failure raises: the task fails and says why; the content before stays.
3. ``generate`` (the "new material" popover: an old kind or a ctype, and what the applicant wants it for) and
   ``regenerate`` (a new version of a piece, its previous content given to keep what the applicant changed) write a
   piece the same way. ``edit`` / ``reveal`` / ``remove`` are the applicant's own, synchronous from the routes (``edit``
   for Markdown pieces; a typed one is sessions.edit_content).

The instructions are in prompts.py. Queued by the routes (handlers.py calls these as the body of a ``prep_generate``
task, payload["what"]): plan -> ``plan(session_id)``; artifact -> ``generate(session_id, kind, objective)``;
regenerate -> ``regenerate(artifact_id)``.
"""
from __future__ import annotations

import hashlib
import json as _json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import clock, db, knowledge, llm
from ..models import SENT, Application, Document, Draft, PrepArtifact, PrepAttempt, PrepClaim, PrepSession, PrepSource, now
from . import ACTIVITY_TYPES, ARTIFACT_KINDS, prompts
from . import content as C
from .sessions import (ACTIVITY_CONTENT, TIMED_ACTIVITIES, activity_of, artifact_json, compatible, language_of, progress_of, root_of, session_json,
                       typed_fields)

log = logging.getLogger("autoapply.prep")

CAP = {"posting": 6000, "profile": 3000, "stories": 6000, "resume": 4000, "notes": 2000, "experience": 2500, "previous": 12000, "claims": 60, "statement": 200}
RESUME_KINDS = ("resume_site", "resume_portal", "resume_docx", "tailored_resume")
# the order of a plan's tasks, by what they rest on: what the employer asks first
BASES = ("employer_ask", "posting_requirement", "unverified_topic", "applicant_material", "earlier_debrief", "final_check")
EDITABLE = ("title", "body", "answers")
# the types the pipeline writes, and how many minutes a piece of each is when nothing says
WRITTEN = ("knowledge_module", "question_set", "interview_guide", "checklist", "company_brief")
MINUTES = {"knowledge_module": 20, "question_set": 20, "interview_guide": 15, "checklist": 5, "company_brief": 10}
WITH_QUESTIONS = ("knowledge_module", "question_set", "interview_guide")
# an old kind of piece (the "new material" popover, a Markdown piece written again) and the type written for it now
KIND_CTYPE = {"brief": "company_brief", "review": "knowledge_module", "questions": "question_set", "checklist": "checklist", "va_guide": "interview_guide",
              "ask_back": "interview_guide", "deep_dive": "question_set"}
CTYPE_KIND = {"company_brief": "brief", "knowledge_module": "review", "question_set": "questions", "checklist": "checklist", "interview_guide": "va_guide"}
# the applicant's material a piece may be given, by its type (general knowledge needs none of it)
MATERIALS = ("stories", "resume", "posting", "invitation")
ALLOWED = {"knowledge_module": (), "question_set": ("stories", "resume", "posting"), "interview_guide": ("stories", "resume", "posting", "invitation"),
           "checklist": ("invitation",), "company_brief": ("posting",)}
REQUESTED = (*WRITTEN, "simulation")
# claims about when the round is: the page says the date live; a piece never gets them
DATE_TOPICS = ("deadline", "date")
# claims about how the round runs: a checklist gets these whatever its spec names
FORMAT_TOPICS = ("platform", "duration", "format", "process", "what to do", "structure", "count", "language")


def _cut(text: str, n: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= n else text[:n] + "\n[... cut here]"


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def _line(v: Any, n: int = 300) -> str:
    return " ".join(str(v if v is not None else "").split())[:n]


def task_id(kind: str, objective: str) -> str:
    """A plan task's id: the same activity and title (or piece) give the same id, plan after plan."""
    return "t" + hashlib.sha1(f"{kind}\n{_norm(objective)}".encode("utf-8")).hexdigest()[:10]


def ask(prompt: str, schema: dict[str, Any], *, system: str, max_tokens: int = 8000, small: bool = False) -> Any:
    """The pipeline's model call (the plan, a piece, a conversion, a help): one place, metered as prep_materials."""
    return llm.json(prompt, schema, system=system, small=small, max_tokens=max_tokens)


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
    """Everything a session's material may be made from: {session (session_json), claims: [{id, topic, statement,
    status (a correction wins), corrected_by_applicant, correction_reason, quote, verified, scope, said_on, source}],
    unknown, posting, profile, stories, resume: {how, name, path, note, text}, notes, experiences (only through
    experience.relevant), languages: {study, practice} (codes)}. Each step takes from it only what it needs. KeyError:
    no such session."""
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        session = session_json(s, row)
        langs = {"study": language_of(row, "study"), "practice": language_of(row, "practice")}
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
    from . import experience, stories

    confirmed = stories.all_stories(reusable=True)
    saved = "\n\n".join("\n".join(f"{field}: {story[field]}" for field in stories.FIELDS) for story in confirmed)
    source_stories = "\n\n".join(part for part in (saved, knowledge.stories()) if part)

    return {"session": session, "claims": claims, "unknown": list((session.get("research") or {}).get("unknown") or []), "posting": posting,
            "profile": profile, "stories": source_stories, "resume": {**resume, "text": resume_text}, "notes": session.get("notes") or "",
            "experiences": experience.relevant(session), "languages": langs}


def _library_resume() -> str:
    from ..materials import _docs, _doc_text

    for k in ("resume_site", "resume_portal"):
        d = _docs(k)
        if d:
            return _doc_text(d[0].path)
    return ""


def offered(ctx: dict[str, Any]) -> list[str]:
    """The names of the materials there are (what a piece's ``basis.materials`` may name)."""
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
    """The round's date as an absolute time, and the hours left (counted here: the model only sizes the plan with it)."""
    if not session.get("due_at"):
        return "not known"
    try:
        due = datetime.fromisoformat(session["due_at"])
    except ValueError:
        return session["due_at"]
    hours = (due - clock.now()).total_seconds() / 3600
    left = f"about {round(hours)} hours after this plan is made" if hours >= 0 else "already past when this plan is made"
    if session.get("date_only"):
        return f"{session['due_at'][:10]} (the day only, no time given; its start is {left})"
    return f"{session['due_at'].replace('T', ' ')} ({left})"


def _claim_line(c: dict[str, Any], *, token: bool = False) -> str:
    ref = f"{{{{claim:{c['id']}}}}}" if token else f"[{c['id']}]"
    bits = [c["status"] + (", corrected by the applicant" if c.get("corrected_by_applicant") else "") + (", quote verified" if c.get("verified") else "")]
    line = f"- {ref} ({'; '.join(bits)}) {c['topic']}: {_line(c['statement'], CAP['statement'])}"
    extra = [f"applies to: {c['scope']}" if c.get("scope") else "", f"source: {c['source']['kind']}" if c.get("source") else ""]
    extra = [x for x in extra if x]
    return line + (f" ({'; '.join(extra)})" if extra else "")


def _assessment_text(a: dict[str, Any], unknown: list[str]) -> list[str]:
    if not (a or {}).get("made_at"):
        out = ["(the research has not been summed up yet: plan from the claims)"]
        return out + ([f"Unknown: {'; '.join(unknown[:12])}"] if unknown else [])
    out = []
    for o in a.get("overview") or []:
        out.append(f"- {o.get('label') or o.get('field')}: {o.get('value')} [{o.get('status')}; claims {', '.join(str(x) for x in o.get('claim_ids') or []) or '-'}]")
    for p in a.get("components") or []:
        mins = f"; {p['minutes']} min" if p.get("minutes") else ""
        out.append(f"- part `{p.get('key')}`: {p.get('name')} - {p.get('summary') or ''} (format: {p.get('format') or '-'}{mins}; areas: {', '.join(p.get('areas') or []) or '-'}) "
                   f"[{p.get('status')}; claims {', '.join(str(x) for x in p.get('claim_ids') or []) or '-'}]")
    if a.get("unknown") or unknown:
        out.append(f"Unknown: {'; '.join([*(a.get('unknown') or []), *unknown][:12])}")
    return out or ["(nothing definite)"]


def _applicant_text(ctx: dict[str, Any], what: tuple[str, ...]) -> list[str]:
    """The applicant's material a step is given: only the kinds in ``what``."""
    out: list[str] = []
    if "profile" in what:
        out += ["## The applicant's profile", _cut(ctx["profile"], CAP["profile"]) or "(empty)"]
    if "stories" in what:
        out += ["## The applicant's stories", _cut(ctx["stories"], CAP["stories"]) or "(none written)"]
    if "resume" in what:
        r = ctx["resume"]
        how = {"sent": "the résumé named by the draft this application was sent from", "draft": "the résumé named by this application's draft (not sent)",
               "unknown": "which résumé this application used is not known; this is the applicant's current one", "none": "no résumé is known"}[r["how"]]
        out += [f"## The résumé - {how}" + (f" ({r['name']})" if r["name"] else "") + (f" - note: {r['note']}" if r["note"] else ""), _cut(r["text"], CAP["resume"]) or "(none)"]
    if "posting" in what:
        p = ctx["posting"]
        out += ["## The posting"]
        out += ([f"{p['title']} - {p['company']}" + (f" ({p['location']})" if p["location"] else "")] + ([p["partial"]] if p["partial"] else []) + [_cut(p["text"], CAP["posting"])]
                if p else ["(no posting: this round is not linked to an application)"])
    if "invitation" in what:
        inv = ctx["session"].get("invitation")
        out += ["## The invitation (the employer's mail, as the program summarised it)"]
        out += [f"Subject: {inv.get('subject') or ''}", f"Summary: {inv.get('summary') or ''}"] if inv else ["(no invitation is linked)"]
    if "notes" in what and ctx["notes"].strip():
        out += ["## The applicant's own notes for this round", _cut(ctx["notes"], CAP["notes"])]
    return out


# --- the plan --------------------------------------------------------------------------------------------------------

SPEC_SCHEMA = llm.obj({"ctype": {"type": "string", "enum": list(WRITTEN)}, "title": {"type": "string"}, "summary": {"type": "string"},
                       "objectives": {"type": "array", "items": {"type": "string"}}, "component": {"type": "string"}, "minutes": {"type": "integer"},
                       "shared": {"type": "boolean"}, "reuse": {"type": ["integer", "null"]}, "claim_ids": {"type": "array", "items": {"type": "integer"}},
                       "material": {"type": "array", "items": {"type": "string", "enum": list(MATERIALS)}}})
PLAN_SCHEMA = llm.obj({
    "tasks": {"type": "array", "items": llm.obj({
        "title": {"type": "string"}, "summary": {"type": "string"}, "why": {"type": "string", "description": "which requirement of the employer or which evidence"},
        "minutes": {"type": "integer"}, "done_when": {"type": "string"}, "basis": {"type": "string", "enum": list(BASES)},
        "activity": {"type": "string", "enum": list(ACTIVITY_TYPES)}, "component": {"type": "string"}, "url": {"type": "string"},
        "content": {"anyOf": [{"type": "null"}, SPEC_SCHEMA]}})},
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


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _spec(v: Any, claims: set[int], minutes: int) -> dict[str, Any] | None:
    """A piece's spec as the planner wrote it, checked: None when it names no type the pipeline writes."""
    if not isinstance(v, dict) or v.get("ctype") not in WRITTEN:
        return None
    ctype = v["ctype"]
    objectives = list(dict.fromkeys(x for x in (_line(o, 200) for o in (v.get("objectives") if isinstance(v.get("objectives"), list) else [])) if x))[:4]
    reuse = _int(v.get("reuse"), 0) or None
    return {"ctype": ctype, "title": _line(v.get("title"), 80), "summary": _line(v.get("summary"), 300), "objectives": objectives, "component": C._slug(v.get("component")),
            "minutes": max(1, min(600, _int(v.get("minutes"), minutes) or minutes or MINUTES[ctype])), "shared": bool(v.get("shared")), "reuse": reuse,
            "claim_ids": [c for c in dict.fromkeys(_int(x) for x in (v.get("claim_ids") or [])) if c in claims],
            "material": [m for m in MATERIALS if m in (v.get("material") or []) and m in ALLOWED[ctype]], "request": ""}


def _activity(t: dict[str, Any], spec: dict[str, Any] | None) -> str:
    """Keep the planned action. Infer it from a piece only if the planner omitted a valid activity."""
    a = t.get("activity")
    if a == "external" and not str(t.get("url") or "").lower().startswith(("http://", "https://")):
        return "custom"
    if a in ACTIVITY_TYPES:
        return a
    return {"question_set": "practice", "checklist": "checklist"}.get(spec["ctype"], "study") if spec else "custom"


def _pieces(session_id: int) -> list[dict[str, Any]]:
    """The session's current pieces as the planner sees them: {root, id, ctype, title, objectives, minutes, component,
    done}."""
    from .sessions import _roots

    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        prog = progress_of(row)
        roots = _roots(s, row.id)
        out = []
        for a in s.query(PrepArtifact).filter_by(session_id=row.id, current=True).order_by(PrepArtifact.id):
            root = roots.get(a.id, a.id)
            # (a Markdown piece from before typed content is offered as what it is - a document, studied - never as
            # the type it would be written as now: a practice or a checklist task linked to it could not be done)
            ctype = a.ctype or "legacy_document"
            done = bool((prog["study"].get(str(root)) or {}).get("done") or (prog["checklists"].get(str(root)) or {}).get("done"))
            out.append({"root": root, "id": a.id, "ctype": ctype, "legacy": not a.ctype, "title": a.title or "", "objectives": list(a.objectives or []) or ([a.objective] if a.objective else []),
                        "minutes": a.minutes, "component": a.component or "", "done": done, "schema_version": a.schema_version, "content": a.content})
        return out


_WORD = re.compile(r"\w{3,}", re.U)
_STOP = {"the", "and", "for", "with", "from", "this", "that", "your", "you", "how", "what", "are", "can", "into", "use", "using", "its", "their"}


def _words(*texts: Any) -> set[str]:
    return {w for t in texts for w in _WORD.findall(str(t or "").casefold()) if w not in _STOP}


def shared_modules(session_id: int, words: set[str], n: int = 12) -> list[dict[str, Any]]:
    """General pieces of other preparations that may serve this one: current, shared, a module or a question set, by
    how many words of their title and objectives this round's words share (none: not offered). [{root, id, ctype, title,
    objectives, minutes, language, session_id}]."""
    with db.session() as s:
        rows = s.query(PrepArtifact).filter(PrepArtifact.session_id != int(session_id), PrepArtifact.shared.is_(True), PrepArtifact.current.is_(True),
                                            PrepArtifact.ctype.in_(("knowledge_module", "question_set"))).all()
        scored = []
        for a in rows:
            hit = len(_words(a.title, *(a.objectives or [])) & words)
            if hit:
                scored.append((-hit, a.id, {"root": root_of(a), "id": a.id, "ctype": a.ctype, "title": a.title or "", "objectives": list(a.objectives or []),
                                            "minutes": a.minutes, "language": a.language or "", "session_id": a.session_id,
                                            "component": a.component or "", "schema_version": a.schema_version, "content": a.content}))
        return [x for _, _, x in sorted(scored, key=lambda x: (x[0], x[1]))[:n]]


def plan_facts(ctx: dict[str, Any], *, budget: int, kept: list[dict[str, Any]], pieces: list[dict[str, Any]], shared: list[dict[str, Any]]) -> str:
    """What the planner reads: the round without time words (the date absolute, the hours left counted here), the
    research's summary, the claims one line each, the posting, the applicant, their debriefs, the content there is,
    what may be reused and what is kept."""
    se = ctx["session"]
    kept_minutes = sum(_int(p.get("minutes")) for p in kept)
    out = ["# The round", f"Stage: {se.get('stage')} - {prompts.STAGE_WORDS.get(se.get('stage') or 'other', '')}",
           f"Company: {se.get('company') or 'unknown'}; role: {se.get('role') or 'unknown'} (role family {se.get('role_family')}, level {se.get('level')})",
           f"Parts noted for it: {', '.join(se.get('components') or []) or 'not known'}", f"When: {_when(se)}",
           f"Budget: {budget} minutes" + (f" ({kept_minutes} of them taken by the tasks kept)" if kept_minutes else "")]
    out += ["", "# What the research adds up to"] + _assessment_text(se.get("assessment") or {}, ctx["unknown"])
    out += ["", "# The claims (one line each; cite them by id)"]
    out += [_claim_line(c) for c in ctx["claims"][:CAP["claims"]]] or ["(nothing researched yet, or nothing found)"]
    out += ["", "# The applicant and the posting"] + _applicant_text(ctx, ("invitation", "posting", "profile", "stories", "resume", "notes"))
    if ctx["experiences"]:
        out += ["", "# The applicant's own debriefs of earlier rounds (confirmed by them, given for reuse)"]
        for e in ctx["experiences"]:
            out += [f"## [experience:{e['id']}] {e['company']} - {e['stage']} ({e['role_family']}); matched on: {', '.join(e.get('why') or [])}",
                    _cut("\n".join(x for x in (f"What happened: {e['facts']}" if e["facts"] else "", f"The employer said: {e['employer_said']}" if e["employer_said"] else "",
                                                f"Advice for next time: {e['advice']}" if e["advice"] else "", f"Topics: {', '.join(e['topics'])}" if e["topics"] else "") if x),
                         CAP["experience"])]
    out += ["", "# Content there is (this preparation; reuse one by its id)"]
    out += [f"- id {p['root']}: {'legacy document (convert separately; not a typed piece)' if p['ctype'] == 'legacy_document' else p['ctype']} \"{p['title']}\" - objectives: {'; '.join(p['objectives']) or '-'}" + (f"; part {p['component']}" if p["component"] else "")
            + ("; timed" if compatible("mock", p) else "")
            + ("; done" if p["done"] else "") for p in pieces] or ["(none)"]
    out += ["", "# General modules that may be reused (from other preparations; reuse one by its id)"]
    out += [f"- id {p['root']}: {p['ctype']} \"{p['title']}\" - objectives: {'; '.join(p['objectives']) or '-'}" + (f"; language {p['language']}" if p["language"] else "")
            for p in shared] or ["(none)"]
    out += ["", "# Tasks kept as they are (do not plan them again)"]
    out += [f"- \"{p.get('title')}\" ({'done' if p.get('done') else 'locked'}, {_int(p.get('minutes'))} min)" for p in kept] or ["(none)"]
    left = max(0, budget - kept_minutes) if budget > 0 else 0
    out += ["", "# The task", f"Plan the preparation for this round in at most {left} minutes." + (" The budget is 0: a reading list only." if left <= 0 else "")]
    out += ["", "# Language", prompts.languages(ctx["languages"]["study"], ctx["languages"]["practice"]) + " Task titles, summaries and reasons in the study language."]
    return "\n".join(out)


def _round_words(ctx: dict[str, Any]) -> set[str]:
    se = ctx["session"]
    a = se.get("assessment") or {}
    texts = [se.get("role"), se.get("role_family"), " ".join(se.get("components") or []), (ctx["posting"] or {}).get("title")]
    texts += [f"{p.get('name')} {' '.join(p.get('areas') or [])}" for p in a.get("components") or []] + [o.get("value") for o in a.get("overview") or []]
    texts += [c["statement"] for c in ctx["claims"] if c["topic"] not in DATE_TOPICS]
    return _words(*texts)


def plan(session_id: int) -> dict[str, Any]:
    """Write the session's plan (a task body) and the pieces it needs (see the module's docstring). The tasks that were
    done or locked are kept as they are, with their pieces; the new ones fit what is left of the budget.

    Returns {"session_id": int, "plan": [{id, title, summary, why, minutes, artifact_id, done, done_when, basis,
    locked, activity: {type, artifact_id (root), component?, url?}}], "artifact_ids": [root, ...] (the pieces the plan
    links), "failed": [{kind (the old kind of the piece, for "try again"), objective (its title), ctype, plan_item_id,
    error}]}. KeyError: no such session. The model's failure on the plan itself is raised (the plan before stays)."""
    ctx = context(session_id)
    budget = int(ctx["session"].get("budget_minutes") or 0)
    claims = {c["id"] for c in ctx["claims"]}
    old = [p for p in (ctx["session"].get("plan") or []) if isinstance(p, dict)]
    kept = [p for p in old if p.get("done") or p.get("locked")]
    pieces = _pieces(session_id)
    shared = shared_modules(session_id, _round_words(ctx))
    prompt = plan_facts(ctx, budget=budget, kept=kept, pieces=pieces, shared=shared)
    got = ask(prompt, PLAN_SCHEMA, system=prompts.PLAN_SYSTEM + "\n\n" + prompts.SHARED_RULES, max_tokens=8000)
    raw = got.get("tasks") if isinstance(got, dict) else None
    if not isinstance(raw, list):
        raise ValueError("the model did not return a preparation plan")
    tasks = []
    for t in raw:
        if not isinstance(t, dict) or not _line(t.get("title")):
            continue
        minutes = max(0, _int(t.get("minutes")))
        spec = _spec(t.get("content"), claims, minutes)
        activity = _activity(t, spec)
        required = ACTIVITY_CONTENT.get(activity)
        if not required:
            spec = None
        elif spec is None or spec["ctype"] not in required:
            spec = {**_request_spec(required[0], _line(t.get("summary"), 500) or _line(t["title"], 120)),
                    "title": _line(t["title"], 120), "minutes": minutes or MINUTES[required[0]]}
        tasks.append({"title": _line(t.get("title"), 120), "summary": _line(t.get("summary"), 500), "why": _line(t.get("why"), 1000), "minutes": minutes,
                      "done_when": _line(t.get("done_when"), 500), "basis": str(t.get("basis") or ""), "activity": activity,
                      "component": C._slug(t.get("component") or (spec or {}).get("component")), "url": _line(t.get("url"), 2000), "spec": spec})
    if not tasks and old and len(kept) != len(old):
        raise ValueError("the model returned no usable preparation tasks")
    left = max(0, budget - sum(_int(p.get("minutes")) for p in kept)) if budget > 0 else 0
    tasks = [] if budget > 0 and left <= 0 else _fit(tasks, left)

    # each spec: reused (the planner's choice of a piece offered, or a piece of the same type that covers every objective
    # of it), shared with an earlier task of this plan, or written - without the objectives a piece of its type has already
    offered_roots = {p["root"]: p for p in pieces} | {p["root"]: p for p in shared}
    planned = {}
    coverage: dict[tuple[str, str, bool], set[str]] = {}
    timed_objectives = {}
    for t in tasks:
        if t["activity"] in TIMED_ACTIVITIES and t["spec"] and t["spec"]["objectives"]:
            spec = t["spec"]
            key = (spec["ctype"], t["component"], frozenset(_norm(o) for o in spec["objectives"]))
            timed_objectives.setdefault(key, spec["minutes"])
    for n, t in enumerate(tasks):
        spec = t["spec"]
        if spec is None:
            continue
        key = (spec["ctype"], t["component"], frozenset(_norm(o) for o in spec["objectives"]))
        timing = timed_objectives.get(key) if spec["ctype"] == "question_set" else None
        eligible = [p for p in offered_roots.values() if p["ctype"] == spec["ctype"] and compatible("mock" if timing else t["activity"], p)
                    and (not t["component"] or not p["component"] or p["component"] == t["component"])]
        objectives = {_norm(o) for o in spec["objectives"]}
        reuse = next((p for p in eligible if p["root"] == spec["reuse"]), None)
        if reuse is None and objectives:
            reuse = next((p for p in eligible if objectives <= {_norm(o) for o in p["objectives"]}), None)
        if reuse is not None:
            t["link"] = ("root", reuse["root"])
            continue
        if timing:
            t["timed"] = True
            spec["mock_minutes"] = timing
        if objectives:
            t["link"] = ("task", planned[key]) if key in planned else None
            planned.setdefault(key, n)
        if t.get("link") is None:
            covered = coverage.setdefault((spec["ctype"], t["component"], bool(t.get("timed"))),
                                          {_norm(o) for p in eligible for o in p["objectives"]})
            missing = [o for o in spec["objectives"] if _norm(o) not in covered]
            spec["objectives"] = missing or spec["objectives"]
            covered.update(objectives)

    ids = {str(p.get("id")) for p in kept}
    items = []
    for t in tasks:
        base = task_id(t["activity"], t["spec"]["title"] if t["spec"] and t["spec"]["title"] else t["title"])
        tid, k = base, 1
        while tid in ids:
            k += 1
            tid = f"{base}-{k}"        # (two tasks of one name: the second keeps an id of its own)
        ids.add(tid)
        act: dict[str, Any] = {"type": t["activity"], "artifact_id": None}
        if t["component"]:
            act["component"] = t["component"]
        if t["activity"] == "external" and t["url"]:
            act["url"] = t["url"]
        items.append({"id": tid, "title": t["title"], "summary": t["summary"], "why": t["why"], "minutes": t["minutes"], "artifact_id": None, "done": False,
                      "done_when": t["done_when"], "basis": t["basis"] if t["basis"] in BASES else "", "locked": False, "activity": act})
    initial = [*kept, *items]
    _save_plan(session_id, initial, pending={}, expected=old)
    # Keep an independent snapshot: task bindings are filled in below.
    writing = [{**p, "activity": dict(p["activity"]) if isinstance(p.get("activity"), dict) else p.get("activity")} for p in initial]

    # the pieces: linked, or written now (one call each; one that fails leaves its task without a piece)
    roots: dict[int, int | None] = {}
    failed, pending = [], {}
    for n, (t, it) in enumerate(zip(tasks, items)):
        link = t.get("link")
        if t["spec"] is None:
            continue
        if link is not None and link[0] == "root":
            roots[n] = link[1]
        elif link is not None:
            roots[n] = roots.get(link[1])
            first = items[link[1]]["id"]
            if roots[n] is None and first in pending:
                # (the piece it shares could not be written: "try again" links it to this task as well)
                pending[first]["also"] = [*pending[first].get("also", []), it["id"]]
        else:
            spec = {**t["spec"], "title": t["spec"]["title"] or t["title"], "component": t["spec"]["component"] or t["component"]}
            try:
                roots[n] = write_piece(session_id, spec, ctx=ctx, mock=bool(t.get("timed")) or t["activity"] in TIMED_ACTIVITIES)["root"]
            except Exception as e:  # noqa: BLE001 - one piece that could not be written does not lose the plan or the others
                log.exception("could not write the %s piece of session %s", spec["ctype"], session_id)
                roots[n] = None
                failed.append({"kind": CTYPE_KIND[spec["ctype"]], "objective": spec["title"], "ctype": spec["ctype"], "plan_item_id": it["id"],
                               "error": f"{type(e).__name__}: {e}"[:300]})
                pending[it["id"]] = {**spec, "activity": t["activity"]}
        if roots.get(n):
            it["activity"]["artifact_id"] = roots[n]
            it["artifact_id"] = _current_id(roots[n])
    _save_plan(session_id, [*kept, *items], pending=pending, expected=writing, merge_progress=True)
    from .sessions import sync_plan

    sync_plan(session_id)        # (a reused piece that was studied already ticks its task)
    from .sessions import resolved_plan

    with db.session() as s:
        plan_now = resolved_plan(s, s.get(PrepSession, int(session_id)))
    linked = sorted({r for r in roots.values() if r})
    return {"session_id": int(session_id), "plan": plan_now, "artifact_ids": linked, "failed": failed}


def _current_id(root: int) -> int:
    """The id of the current version of a piece (by its root)."""
    from .sessions import _current_of

    with db.session() as s:
        a = s.get(PrepArtifact, int(root))
        return _current_of(s, a).id if a is not None else int(root)


def _save_plan(session_id: int, items: list[dict[str, Any]], *, pending: dict[str, Any], expected: list[dict[str, Any]], merge_progress: bool = False) -> None:
    from sqlalchemy import text

    from .sessions import resolved_plan

    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        actual = resolved_plan(s, row)
        if merge_progress:
            state = {p.get("id"): {k: p.get(k) for k in ("done", "locked")} for p in actual}

            def structure(p: dict[str, Any]) -> dict[str, Any]:
                act = activity_of(p)
                return {**{k: v for k, v in p.items() if k not in ("done", "locked", "activity")},
                        "activity": {k: act.get(k) for k in ("type", "artifact_id", "component", "url")}}

            if list(map(structure, actual)) != list(map(structure, expected)):
                raise ValueError("the preparation plan changed while its content was being written")
            items = [{**p, **state.get(p.get("id"), {})} for p in items]
        elif actual != expected:
            raise ValueError("the preparation plan changed while the new plan was being prepared")
        row.plan = [{k: v for k, v in it.items() if not k.startswith("_")} for it in items]
        row.progress = {**(row.progress or {}), "pending": pending}
        row.updated_at = now()


# --- one piece -------------------------------------------------------------------------------------------------------

def _without(schema: dict[str, Any], *keys: str) -> dict[str, Any]:
    props = {k: v for k, v in schema["properties"].items() if k not in keys}
    return {**schema, "properties": props, "required": [k for k in schema["required"] if k not in keys]}


def piece_schema(ctype: str, *, problems: bool = False) -> dict[str, Any]:
    """What the model writes for a piece of this type: {title, summary, objectives, minutes} and its content (a set:
    its intro), with its questions inline (the program stores them and links them by key). ``problems``: also a list
    of what could not be done (a conversion)."""
    props: dict[str, Any] = {"title": {"type": "string"}, "summary": {"type": "string"}, "objectives": {"type": "array", "items": {"type": "string"}},
                             "minutes": {"type": "integer"}}
    if ctype == "question_set":
        props["intro"] = {"type": "string"}
    else:
        props["content"] = _without(C.content_schema(ctype), "set_ids", "module_ids")
    if ctype in WITH_QUESTIONS:
        props["questions"] = {"type": "array", "items": C.question_schema()}
    if problems:
        props["problems"] = {"type": "array", "items": {"type": "string"}}
    return llm.obj(props)


def _given_claims(ctx: dict[str, Any], spec: dict[str, Any]) -> list[dict[str, Any]]:
    """The claims a piece may cite: those its spec names (none named: every claim, for a piece asked for by hand), a
    checklist's format claims, a guide's part's claims - never the date of the round."""
    a = ctx["session"].get("assessment") or {}
    want = list(spec.get("claim_ids") or [])
    if spec.get("claim_ids") is None:
        want = [c["id"] for c in ctx["claims"]]
    if spec["ctype"] == "checklist":
        want += [c["id"] for c in ctx["claims"] if _norm(c["topic"]) in FORMAT_TOPICS]
    if spec.get("component"):
        want += [x for p in a.get("components") or [] if p.get("key") == spec["component"] for x in p.get("claim_ids") or []]
    by_id = {c["id"]: c for c in ctx["claims"] if _norm(c["topic"]) not in DATE_TOPICS and c["status"] != "unknown"}
    return [by_id[i] for i in dict.fromkeys(want) if i in by_id][:CAP["claims"]]


def piece_prompt(ctx: dict[str, Any], spec: dict[str, Any], *, previous: str = "", problems: list[str] | None = None) -> tuple[str, list[str]]:
    """The slim context of one piece: its brief, the claims it may cite, only the applicant's material its type may use,
    the languages. No date, no "today", no table of everything known. Returns (prompt, names of the materials given)."""
    se = ctx["session"]
    ctype = spec["ctype"]
    out = ["# The piece", f"Type: {ctype}", f"Title: {spec.get('title') or '(choose a short one)'}"]
    if spec.get("summary"):
        out.append(f"Summary: {spec['summary']}")
    if spec.get("objectives"):
        out += ["Objectives:"] + [f"- {o}" for o in spec["objectives"]]
    if spec.get("request"):
        out += ["What the applicant asked it for:", spec["request"]]
    out.append(f"Minutes: {spec.get('minutes') or MINUTES[ctype]} (the applicant's time for it: size the piece to it)")
    out.append(f"Round: {prompts.STAGE_WORDS.get(se.get('stage') or 'other', '')}; for a {se.get('role_family')} role, level {se.get('level')}")
    if spec.get("shared"):
        out.append("General knowledge: write it for any employer (no employer's name, no facts about this round).")
    else:
        out.append(f"Employer and role: {se.get('company') or 'unknown'} - {se.get('role') or 'unknown'}")
    part = next((p for p in (se.get("assessment") or {}).get("components") or [] if spec.get("component") and p.get("key") == spec["component"]), None)
    if part is not None:
        mins = f"; {part['minutes']} min" if part.get("minutes") else ""
        out.append(f"Part of the round it serves (key {part['key']}): {part.get('name')} - {part.get('summary') or ''} (format: {part.get('format') or '-'}{mins}; "
                   f"areas: {', '.join(part.get('areas') or []) or '-'}; {part.get('status')})")
    elif spec.get("component"):
        out.append(f"Part of the round it serves: {spec['component']}")
    given = [] if spec.get("shared") else _given_claims(ctx, spec)
    if given:
        out += ["", "# Facts you may cite (write the token where you use the fact)"] + [_claim_line(c, token=True) for c in given]
    what = tuple(m for m in (spec.get("material") or ()) if m in ALLOWED[ctype])
    if what:
        out += ["", "# The applicant's material"] + _applicant_text(ctx, what)
    names = [n for n in offered(ctx) if any(n == m or n.startswith(m + " ") for m in what)]
    if previous:
        out += ["", "# The version before", "Write it again, better. Keep what the applicant added or changed in it unless it is wrong.", _cut(previous, CAP["previous"])]
    out += ["", "# Language", prompts.languages(ctx["languages"]["study"], ctx["languages"]["practice"])]
    if problems:
        out += ["", "# Your previous answer could not be used", "Write the piece again without these problems:"] + [f"- {p}" for p in problems[:20]]
    return "\n".join(out), names


def piece_system(ctype: str) -> str:
    parts = [prompts.WRITE_SYSTEM, "What to write: " + prompts.CTYPE_GUIDE[ctype], prompts.EDITORIAL, prompts.SHARED_RULES]
    if ctype in WITH_QUESTIONS:
        parts.insert(2, prompts.QUESTION_GUIDE)
    return "\n\n".join(parts)


_REF = re.compile(r"^q(\d+)$")


def _refs(v: Any, keep: dict[str, str | None], problems: list[str]) -> Any:
    """The question_ref blocks of a content with their local keys ("q1" ...) made the questions' real keys; a block that
    points at no usable question is dropped."""
    if isinstance(v, list):
        out = []
        for x in v:
            if isinstance(x, dict) and x.get("type") == "question_ref":
                key = keep.get(str(x.get("key") or "").strip().lower())
                if not key:
                    problems.append(f"a question_ref to {x.get('key')!r} points at no question and was dropped")
                    continue
                x = {**x, "key": key}
            out.append(_refs(x, keep, problems))
        return out
    if isinstance(v, dict):
        return {k: _refs(x, keep, problems) for k, x in v.items()}
    return v


def check_piece(ctype: str, got: Any, claims: set[int], *, strict: bool = False) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    """The model's piece, checked before anything is stored: (ready, fatal problems, other problems). ``ready``:
    {title, summary, objectives, minutes, content | intro, questions (checked), refs: {"q1": index in questions}}.
    ``strict``: a question that cannot be used is fatal (a conversion must keep every one)."""
    if not isinstance(got, dict):
        return None, ["the answer is not an object"], []
    fatal: list[str] = []
    minor: list[str] = []
    raw = got.get("questions") if isinstance(got.get("questions"), list) else []
    questions, refs = [], {}
    for n, q in enumerate(raw[:C.CAP["questions"]]):
        clean, why = C.validate_question(q, claim_ids=claims)
        (fatal if strict and clean is None else minor).extend(f"question {n + 1}: {w}" for w in why)
        if clean is not None:
            refs[f"q{n + 1}"] = len(questions)
            questions.append(clean)
    if ctype == "question_set" and len(questions) < 2:
        fatal.append(f"a question set needs at least 2 usable questions ({len(questions)} of {len(raw)} could be used)")
    ready: dict[str, Any] = {"title": _line(got.get("title"), 80), "summary": _line(got.get("summary"), 300),
                             "objectives": [x for x in (_line(o, 200) for o in (got.get("objectives") if isinstance(got.get("objectives"), list) else [])[:4]) if x],
                             "minutes": max(0, _int(got.get("minutes"))) or None, "questions": questions, "refs": refs}
    if ctype == "question_set":
        ready["intro"] = C.strip_tokens(str(got.get("intro") or "").strip()[:C.CAP["text"]], claims)
    else:
        content = got.get("content")
        try:
            # (the local keys checked here; the stored check is against the session's own keys and pieces)
            local = {k: f"local-{k}" for k in refs}
            _, why = C.validate_content(ctype, _refs(content, local, minor) if isinstance(content, dict) else content, claim_ids=claims)
            minor += why
            ready["content"] = content
        except ValueError as e:
            fatal.append(str(e))
    if strict and isinstance(got.get("problems"), list) and got["problems"]:
        fatal += [f"the model could not map: {_line(p, 300)}" for p in got["problems"][:10]]
    return (None if fatal else ready), fatal, minor


def store_piece(session_id: int, spec: dict[str, Any], ready: dict[str, Any], *, langs: dict[str, str], basis: dict[str, Any], replaces: int | None = None,
                mock: bool = False, by: str = "model") -> dict[str, Any]:
    """Store a checked piece and its exercises in one transaction."""
    from .questions import _add_set
    from .sessions import _store, _typed

    ctype = spec["ctype"]
    title = spec.get("title") if spec.get("keep_title") and spec.get("title") else (ready["title"] or spec.get("title") or ctype)
    summary = ready["summary"] or spec.get("summary") or ""
    objectives = ready["objectives"] or spec.get("objectives") or []
    minutes = spec.get("minutes") or ready["minutes"]
    common = {"title": title, "summary": summary, "objectives": objectives, "component": spec.get("component") or "",
              "shared": bool(spec.get("shared")), "basis": basis}
    with db.session() as s:
        if s.get(PrepSession, session_id) is None:
            raise KeyError(session_id)
        if ctype == "question_set":
            limit = max(1, min(600, _int(spec.get("mock_minutes") or minutes, MINUTES["question_set"]))) if mock else None
            config = {"minutes": limit, "allow_back": spec.get("allow_back", True)}
            return _add_set(s, session_id, intro=ready["intro"], questions=ready["questions"], minutes=minutes, language=langs["practice"],
                            config=config, replaces=replaces, by=by, **common)
        content = dict(ready["content"])
        keys: dict[str, str | None] = {}
        problems: list[str] = []
        if ready["questions"]:
            exercise_minutes = sum(q.get("minutes") or 0 for q in ready["questions"]) or None
            exercises = _add_set(s, session_id, intro="", questions=ready["questions"], minutes=exercise_minutes, language=langs["practice"],
                                 by=by, **common)
            order = exercises["content"]["question_keys"]
            keys = {ref: (order[i] if i < len(order) else None) for ref, i in ready["refs"].items()}
            content["set_ids"] = [exercises["root"]]
            problems.extend(exercises["problems"])
        content = _refs(content, keys, problems)
        fields, more = _typed(ctype, content, s, session_id, minutes=minutes, language=langs["study"], **common)
        artifact = _store(s, session_id, fields, replaces, by)
        return {**artifact_json(artifact, content=True), "problems": problems + more}


def write_piece(session_id: int, spec: dict[str, Any], *, ctx: dict[str, Any] | None = None, previous: str = "", replaces: int | None = None,
                mock: bool = False) -> dict[str, Any]:
    """Write one piece from its spec ({ctype, title, summary, objectives, component, minutes, shared, claim_ids (None:
    every claim), material, request}) and store it (a new piece, or a new version of ``replaces``). The model's answer is
    checked; one that cannot be used is asked for once more with its problems; a second failure raises ValueError.
    Returns artifact_json of the piece (with content and problems). KeyError: no such session."""
    ctx = ctx or context(session_id)
    claims = {c["id"] for c in ctx["claims"]}
    system = piece_system(spec["ctype"])
    schema = piece_schema(spec["ctype"])
    problems: list[str] = []
    for _ in range(2):
        prompt, names = piece_prompt(ctx, spec, previous=previous, problems=problems)
        got = ask(prompt, schema, system=system, max_tokens=16000)
        ready, fatal, minor = check_piece(spec["ctype"], got, claims)
        if ready is not None:
            break
        problems = fatal + minor[:10]       # (what made it unusable first, then what else was wrong with it)
    else:
        raise ValueError("the model's piece could not be used: " + "; ".join(problems)[:400])
    cited = C.cited([ready.get("content"), ready.get("intro"), ready["questions"], ready["summary"]])
    given = set() if spec.get("shared") else {c["id"] for c in _given_claims(ctx, spec)}
    basis = {"claims": [c for c in dict.fromkeys([*cited, *(x for x in spec.get("claim_ids") or [] if x in given)]) if c in claims], "materials": names}
    return store_piece(int(session_id), spec, ready, langs=ctx["languages"], basis=basis, replaces=replaces, mock=mock)


def _request_spec(ctype: str, objective: str) -> dict[str, Any]:
    """The spec of a piece the applicant asked for by hand: its type, what it is for; every claim may be cited."""
    return {"ctype": ctype, "title": "", "summary": "", "objectives": [], "component": "", "minutes": MINUTES[ctype], "shared": False, "reuse": None,
            "claim_ids": None, "material": list(ALLOWED[ctype]), "request": objective}


def generate(session_id: int, kind: str, objective: str = "", *, plan_item_id: str = "") -> dict[str, Any]:
    """Write one piece (a task body) of ``kind`` - an old kind (prep.ARTIFACT_KINDS, written as the type that fits it:
    KIND_CTYPE) or a type of WRITTEN - for what the applicant wants it for (``objective``). When it is a piece a plan
    could not write ("try again": the same type and its title), that piece is written from its spec and its task is
    linked to it. Returns artifact_json of the new piece (with content). KeyError: no such session; ValueError: an
    unknown kind, a piece the model could not write."""
    ctype = "question_set" if kind == "simulation" else KIND_CTYPE.get(kind, kind)
    if ctype not in WRITTEN:
        raise ValueError(f"kind is one of {', '.join([*ARTIFACT_KINDS, *WRITTEN])}")
    objective = " ".join(str(objective or "").split())[:2000]
    ctx = context(session_id)
    pending = dict(((ctx["session"].get("progress") or {}).get("pending") or {}))
    pending_id = next((k for k, sp in pending.items() if isinstance(sp, dict) and sp.get("ctype") == ctype and objective and _norm(sp.get("title")) == _norm(objective)), None)
    item = plan_item_id or pending_id
    saved = pending.get(item) or {}
    spec = {**saved, "keep_title": True} if saved.get("ctype") == ctype else _request_spec(ctype, objective)
    timed = kind == "simulation"
    if item:
        task = next((p for p in ctx["session"]["plan"] if p.get("id") == item), None)
        act = (task or {}).get("activity") or {}
        if ctype not in ACTIVITY_CONTENT.get(act.get("type"), ()):
            raise ValueError("that content type does not fit the preparation task")
        if act.get("artifact_id"):
            from .sessions import artifact_detail

            return artifact_detail(act["artifact_id"], session_id)["artifact"]
        timed = timed or act["type"] in TIMED_ACTIVITIES or bool(spec.get("mock_minutes"))
        if saved.get("ctype") != ctype:
            spec = {**spec, "title": task["title"], "summary": task.get("summary") or "", "request": objective or task["title"],
                    "minutes": task.get("minutes") or MINUTES[ctype], "component": act.get("component") or ""}
    out = write_piece(session_id, spec, ctx=ctx, mock=timed)
    if item:
        _link(session_id, item, out["root"], out["id"])
    return out


def _link(session_id: int, item_id: str, root: int, current: int) -> None:
    """A plan task gets the piece written for it after all (and its spec is no longer pending) - with the tasks of the
    plan that share it (the spec's ``also``)."""
    from .sessions import resolve_activity

    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            return
        spec = ((row.progress or {}).get("pending") or {}).get(item_id) or {}
        ids = {item_id, *(str(x) for x in spec.get("also") or [])}
        plan = []
        for p in row.plan or []:
            if isinstance(p, dict) and str(p.get("id")) in ids:
                act = resolve_activity(s, row, p)
                act = {k: v for k, v in act.items() if k not in ("legacy_artifact_id", "content_type")}
                p = {**p, "artifact_id": current, "activity": {**act, "artifact_id": root}}
            plan.append(p)
        row.plan = plan
        prog = dict(row.progress or {})
        prog["pending"] = {k: v for k, v in (prog.get("pending") or {}).items() if k != item_id}
        row.progress = prog
        row.updated_at = now()
        # (the page shows the plan's failed pieces from its task's result: this one is written now)
        from ..models import Task
        from . import ref_plan

        t = s.query(Task).filter_by(kind="prep_generate", ref=ref_plan(int(session_id))).order_by(Task.id.desc()).first()
        if t is not None and isinstance(t.result, dict) and t.result.get("failed"):
            t.result = {**t.result, "failed": [f for f in t.result["failed"] if not (isinstance(f, dict) and f.get("plan_item_id") == item_id)]}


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
    """A new version of a piece: every column of the one before (its typed ones too), then ``fields`` over them."""
    family = _family(s, row)
    for r in family:
        r.current = False
    a = PrepArtifact(session_id=row.session_id, kind=row.kind, title=row.title, objective=row.objective, body=row.body, answers=row.answers,
                     version=max(r.version for r in family) + 1, replaces_id=row.id, current=True, basis=dict(row.basis or {}), revealed_at=row.revealed_at,
                     **typed_fields(row))
    for k, v in fields.items():
        setattr(a, k, v)
    s.add(a)
    s.flush()
    # (a plan task that pointed at the version before points at this one; its activity names the root, which stays)
    sess = s.get(PrepSession, row.session_id)
    if sess is not None and any(isinstance(p, dict) and p.get("artifact_id") in {r.id for r in family} for p in (sess.plan or [])):
        old = {r.id for r in family}
        sess.plan = [{**p, "artifact_id": a.id} if isinstance(p, dict) and p.get("artifact_id") in old else p for p in sess.plan]
    return a


def _previous_text(s: Any, row: PrepArtifact) -> str:
    """A piece as the model is given it to write again: a typed one's content (a set: its questions), a Markdown one's
    body and answers."""
    if not row.ctype:
        return f"## Its body\n{row.body or ''}\n\n## Its answers\n{row.answers or '(none)'}"
    from .questions import set_rows

    data: dict[str, Any] = {"title": row.title, "summary": row.summary, "objectives": row.objectives, "content": row.content}
    if row.ctype == "question_set":
        data["questions"] = [{"qtype": q.qtype, "title": q.title, "prompt": q.prompt, "payload": q.payload, "solution": q.solution} for q in set_rows(s, row)]
    return _json.dumps(data, ensure_ascii=False)[:CAP["previous"]]


def regenerate(artifact_id: int) -> dict[str, Any]:
    """Write a piece again (a task body): a new version (version + 1, replaces_id = this one, by "model", current) from
    the same spec, the version before given to the model to keep what the applicant changed; that one stays, no longer
    current. A Markdown piece is written again as the type that fits its kind. Returns artifact_json of the new version.
    KeyError: no such artifact; ValueError: a piece that cannot be written again (a link to a page), or that the model
    could not write."""
    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)
        from .sessions import _current_of

        row = _current_of(s, row)
        ctype = row.ctype or KIND_CTYPE.get(row.kind, "")
        if ctype not in WRITTEN:
            raise ValueError("this piece cannot be written again")
        basis = dict(row.basis or {})
        names = [str(m) for m in basis.get("materials") or []]
        spec = {"ctype": ctype, "title": row.title if row.ctype else "", "summary": row.summary or "", "objectives": list(row.objectives or []),
                "component": row.component or "", "minutes": row.minutes or MINUTES[ctype], "shared": bool(row.shared),
                "claim_ids": [int(x) for x in basis.get("claims") or [] if str(x).isdigit()] or None,
                "material": [m for m in MATERIALS if m in ALLOWED[ctype] and (not row.ctype or any(n == m or n.startswith(m + " ") for n in names))],
                "request": "" if row.ctype else (row.objective or ""), "keep_title": bool(row.ctype)}
        config = (row.content or {}).get("config") or {}
        spec["mock_minutes"] = config.get("minutes")
        spec["allow_back"] = config.get("allow_back", True)
        session_id, previous, current_id = row.session_id, _previous_text(s, row), row.id
    return write_piece(session_id, spec, previous=previous, replaces=current_id, mock=bool(spec["mock_minutes"]))


def edit(artifact_id: int, **fields: Any) -> dict[str, Any]:
    """The applicant's edit of a Markdown piece: ``fields`` any of title, body, answers (str). Makes a new version (by
    "user", replaces_id = this one, current; the one before stays, no longer current). Returns artifact_json of the new
    version. KeyError: no such artifact; ValueError: an unknown field or nothing to change."""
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
            plan = []
            for p in sess.plan:
                if isinstance(p, dict):
                    act = p.get("activity") if isinstance(p.get("activity"), dict) else None
                    if p.get("artifact_id") in ids:
                        p = {**p, "artifact_id": None}
                    if act is not None and act.get("artifact_id") in ids:
                        p = {**p, "activity": {**act, "artifact_id": None}}
                plan.append(p)
            sess.plan = plan
        s.query(PrepArtifact).filter(PrepArtifact.id.in_(ids)).delete(synchronize_session=False)
    return {"deleted": True}
