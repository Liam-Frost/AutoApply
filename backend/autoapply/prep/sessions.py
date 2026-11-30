"""Preparation sessions: one per hiring round, made from the calendar item of the round, from an application and a
stage, or by hand - and the hub that lists them beside the rounds on the calendar that have none yet.

A session is found again by its key (``todo:<id>``, ``mail:<message_id>``, ``application:<id>:<stage>``,
``manual:<uuid>``): asking twice for the session of one calendar item gives the same one. A session of a calendar item
follows that item - its date is read from the item each time, so an interview the employer moved shows its new date.

What kind of round it is (stage), what it tests (components), what kind of job (role_family) and at what level is
guessed here from the calendar item, the mail that invited to it and the posting - plain rules over the category and
words such as "video", "recorded", "HackerRank", "SQL"; no model call. Where nothing says, the guess says so ("other",
[] , "general", "unknown") and the applicant corrects it.

Every function returns plain dicts ready for JSON; the shapes are the ``*_json`` functions below, which the other
modules of prep/ use as well so that the page gets one shape whichever module answered.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from .. import clock, db
from ..models import (EVENT_FOLLOWUPS, Application, MailEvent, PrepArtifact, PrepAttempt, PrepClaim, PrepExperience, PrepSession, PrepSource, Task, Todo,
                      now)
from . import CLAIM_STATUSES, COMPONENTS, LEVELS, ROLE_FAMILIES, SESSION_STATUSES, STAGES

log = logging.getLogger("autoapply.prep")

RECENT = timedelta(days=7)        # a round over longer ago than this is not offered on the hub any more (a session of it stays)
RESEARCH_DEFAULT: dict[str, Any] = {"state": "none", "mode": "", "provider": "", "started_at": None, "finished_at": None, "error": "", "steps": [], "queries": [],
                                    "unknown": [], "task_id": None}
BUDGET = (5, 24 * 60)             # the least and the most minutes a budget can be


def _iso(dt: datetime | None, spec: str = "minutes") -> str | None:
    return dt.isoformat(timespec=spec) if dt is not None else None


# --- the shapes (JSON) -----------------------------------------------------------------------------------------------

def research_of(row: PrepSession) -> dict[str, Any]:
    """The session's research record with every field there (a new session has none)."""
    return {**RESEARCH_DEFAULT, **(row.research or {})}


def _when(s: Any, row: PrepSession) -> tuple[datetime | None, bool, Todo | None]:
    """When the round is: the calendar item's date when the session has one (it may have been moved since), else the
    session's own."""
    t = s.get(Todo, row.todo_id) if row.todo_id else None
    if t is not None:
        return t.due_at, bool((t.payload or {}).get("date_only") or (t.payload or {}).get("all_day")), t
    return row.due_at, bool(row.date_only), None


def over(due: datetime | None, date_only: bool, at: datetime | None = None) -> bool:
    """Is the round's time past? A whole day: once that day is over."""
    if due is None:
        return False
    at = at or clock.now()
    return at >= (due.replace(hour=0, minute=0) + timedelta(days=1) if date_only else due)


def progress(row: PrepSession) -> dict[str, int]:
    """How far the plan is done: {done, total} over its tasks ({0, 0} without a plan)."""
    plan = [p for p in (row.plan or []) if isinstance(p, dict)]
    return {"done": sum(1 for p in plan if p.get("done")), "total": len(plan)}


def prep_status(row: PrepSession, *, has_work: bool, due: datetime | None = None, date_only: bool = False, at: datetime | None = None) -> str:
    """What the hub shows for a session (prep.PREP_STATUSES):

    - archived / done / to_review: the status the applicant set;
    - researching: its research is queued or running;
    - to_review: active, and the round's time is past (the debrief is what is left to do) - said, not written;
    - to_research: nothing done yet (no research that finished, no plan, no material, no practice);
    - in_progress: anything else.

    ``has_work``: the session has material or practice answers."""
    if row.status in ("archived", "done", "to_review"):
        return row.status
    state = research_of(row)["state"]
    if state in ("queued", "running"):
        return "researching"
    if over(due, date_only, at):
        return "to_review"
    if state != "done" and not row.plan and not has_work:
        return "to_research"
    return "in_progress"


def session_json(s: Any, row: PrepSession, *, has_work: bool | None = None) -> dict[str, Any]:
    """A session as the page gets it:

    {id, key, application_id, todo_id, message_id, job_id, company, role, stage, components, role_family, level,
     due_at ("YYYY-MM-DDTHH:MM" local, or null), date_only, category ("interview"|"assessment"|"" - of its calendar
     item), link (the item's link, "" when none), status, budget_minutes, notes, plan: [{id, title, why, minutes,
     artifact_id, done}], research: {state, mode, provider, started_at, finished_at, error, steps: [{at, text}],
     queries, unknown, task_id}, prep_status, progress: {done, total}, invitation: {message_id, subject, summary,
     received_at, due_text} or null, created_at, updated_at}"""
    due, date_only, todo = _when(s, row)
    if has_work is None:
        has_work = bool(s.query(PrepArtifact.id).filter_by(session_id=row.id).first() or s.query(PrepAttempt.id).filter_by(session_id=row.id).first())
    app = s.get(Application, row.application_id) if row.application_id else None
    p = dict(todo.payload or {}) if todo is not None else {}
    mid = row.message_id or str(p.get("message_id") or "") or None
    m = s.query(MailEvent).filter_by(message_id=mid).first() if mid else None
    return {"id": row.id, "key": row.key, "application_id": row.application_id, "todo_id": row.todo_id, "message_id": row.message_id,
            "job_id": app.job_id if app is not None else None, "company": row.company, "role": row.role, "stage": row.stage,
            "components": list(row.components or []), "role_family": row.role_family, "level": row.level,
            "due_at": _iso(due), "date_only": date_only, "category": str(p.get("category") or ""), "link": str(p.get("link") or ""),
            "status": row.status, "budget_minutes": row.budget_minutes, "notes": row.notes or "", "plan": list(row.plan or []),
            "research": research_of(row), "prep_status": prep_status(row, has_work=has_work, due=due, date_only=date_only), "progress": progress(row),
            "invitation": ({"message_id": m.message_id, "subject": m.subject or "", "summary": m.summary or "", "received_at": _iso(m.received_at),
                            "due_text": str(p.get("due_text") or (m.asks or {}).get("due_text") or "")} if m is not None else None),
            "created_at": _iso(row.created_at, "seconds"), "updated_at": _iso(row.updated_at, "seconds")}


def source_json(row: PrepSource) -> dict[str, Any]:
    """{id, session_id, url, final_url, title, kind, read, fetched_at, published, excerpt, fingerprint}"""
    return {"id": row.id, "session_id": row.session_id, "url": row.url, "final_url": row.final_url, "title": row.title, "kind": row.kind, "read": row.read,
            "fetched_at": _iso(row.fetched_at, "seconds"), "published": row.published or "", "excerpt": row.excerpt or "", "fingerprint": row.fingerprint or ""}


def claim_json(row: PrepClaim, source: PrepSource | None = None) -> dict[str, Any]:
    """{id, session_id, topic, statement, status, source_id, quote, verified, scope, said_on, correction: {statement,
    status, reason, at} | null, created_at, source: {id, url, final_url, title, kind, read} | null}. ``statement`` and
    ``status`` are the original; the page shows the correction over them when there is one."""
    return {"id": row.id, "session_id": row.session_id, "topic": row.topic, "statement": row.statement, "status": row.status, "source_id": row.source_id,
            "quote": row.quote or "", "verified": bool(row.verified), "scope": row.scope or "", "said_on": row.said_on or "", "correction": row.correction,
            "created_at": _iso(row.created_at, "seconds"),
            "source": ({"id": source.id, "url": source.url, "final_url": source.final_url, "title": source.title, "kind": source.kind, "read": source.read}
                       if source is not None else None)}


def artifact_json(row: PrepArtifact, *, answers: bool = False) -> dict[str, Any]:
    """{id, session_id, kind, title, objective, body, has_answers, revealed_at, version, replaces_id, current, by, basis,
    created_at} - and ``answers`` only when asked for (``answers=True``: the reveal)."""
    out = {"id": row.id, "session_id": row.session_id, "kind": row.kind, "title": row.title, "objective": row.objective or "", "body": row.body or "",
           "has_answers": bool((row.answers or "").strip()), "revealed_at": _iso(row.revealed_at, "seconds"), "version": row.version,
           "replaces_id": row.replaces_id, "current": bool(row.current), "by": row.by, "basis": row.basis or {}, "created_at": _iso(row.created_at, "seconds")}
    if answers:
        out["answers"] = row.answers or ""
    return out


def attempt_json(row: PrepAttempt) -> dict[str, Any]:
    """{id, session_id, artifact_id, question, mode, seconds_allowed, seconds_used, answer, started_at, submitted_at,
    evaluation: {by, at, summary, items: [{point, quote, feedback}], limits} | null, evaluations: [...]}"""
    return {"id": row.id, "session_id": row.session_id, "artifact_id": row.artifact_id, "question": row.question or "", "mode": row.mode,
            "seconds_allowed": row.seconds_allowed, "seconds_used": row.seconds_used, "answer": row.answer or "", "started_at": _iso(row.started_at, "seconds"),
            "submitted_at": _iso(row.submitted_at, "seconds"), "evaluation": row.evaluation, "evaluations": list(row.evaluations or [])}


def experience_json(row: PrepExperience) -> dict[str, Any]:
    """{id, session_id, application_id, company, role_family, stage, topics, facts, feelings, employer_said, advice,
    draft: {...} | null, reusable, confirmed (bool), confirmed_at, created_at}"""
    return {"id": row.id, "session_id": row.session_id, "application_id": row.application_id, "company": row.company, "role_family": row.role_family,
            "stage": row.stage, "topics": list(row.topics or []), "facts": row.facts or "", "feelings": row.feelings or "", "employer_said": row.employer_said or "",
            "advice": row.advice or "", "draft": row.draft, "reusable": bool(row.reusable), "confirmed": row.confirmed_at is not None,
            "confirmed_at": _iso(row.confirmed_at, "seconds"), "created_at": _iso(row.created_at, "seconds")}


# --- the guess: what kind of round, what it tests ---------------------------------------------------------------------
# (order matters: the first rule that matches names the stage)
_VA = r"\b(recorded|pre-?recorded|one-?way|asynchronous|async video|hirevue|video assessment|video interview|sonru|spark hire|willo|vidcruiter)\b"
_INTERVIEW_STAGES: tuple[tuple[str, str], ...] = (
    ("system_design", r"\bsystem design\b"),
    ("case", r"\bcase (study|interview|exercise)\b|\bcase-study\b"),
    ("portfolio", r"\bportfolio\b"),
    ("final", r"\b(final|onsite|on-site|super ?day|last round)\b"),
    ("technical", r"\b(technical|coding|live coding|pair programming|whiteboard|algorithm)\b"),
    ("behavioral", r"\b(behaviou?ral|competency|values)\b"),
    ("manager", r"\b(hiring manager|team lead|manager)\b"),
    ("screen", r"\b(phone screen|screening|recruiter|introductory|intro call|first round|initial (call|interview)|chat)\b"),
)
_COMPONENTS: tuple[tuple[str, str], ...] = (
    ("coding", r"\b(hackerrank|codility|codesignal|leetcode|coderpad|coding|programming|algorithms?|data structures?|live code)\b"),
    ("sql", r"\bsql\b"),
    ("system_design", r"\bsystem design\b"),
    ("tech_knowledge", r"\b(technical (questions|knowledge)|fundamentals|multiple[- ]choice)\b"),
    ("project_deep_dive", r"\b(your projects?|walk (us|me) through|past projects?|deep dive|portfolio)\b"),
    ("behavioral", r"\b(behaviou?ral|tell (us|me) about a time|competenc(y|ies))\b"),
    ("motivation", r"\b(motivation|why (do )?you want|why us|interest in the role)\b"),
    ("situational", r"\b(situational|judge?ment test|sjt)\b"),
    ("case", r"\bcase (study|interview|exercise)\b"),
    ("communication", r"\b(presentation|present to|communication)\b"),
)
_STAGE_COMPONENTS = {"behavioral": ["behavioral"], "system_design": ["system_design"], "case": ["case"], "portfolio": ["project_deep_dive"]}
_FAMILIES: tuple[tuple[str, str], ...] = (
    ("data_engineering", r"\b(data engineer\w*|etl|data platform|data pipelines?)\b"),
    ("ml_ai", r"\b(machine learning|ml|ai|deep learning|computer vision|nlp|llm)\b"),
    ("data_science", r"\b(data scien\w*|data analy\w*|analytics|statistic\w*|quantitative)\b"),
    ("devops_sre", r"\b(devops|sre|site reliability|infrastructure|cloud engineer\w*|platform engineer\w*)\b"),
    ("embedded", r"\b(embedded|firmware|hardware|fpga|asic|electrical|electronics)\b"),
    ("security", r"\b(security|cyber\w*)\b"),
    ("product", r"\b(product manag\w*|product owner)\b"),
    ("business_analysis", r"\b(business analy\w*|business systems)\b"),
    ("finance", r"\b(financ\w*|accounting|accountant|audit\w*|actuar\w*|investment)\b"),
    ("healthcare", r"\b(health\w*|clinical|nurs\w*|medical|pharma\w*)\b"),
    ("software", r"\b(software|developer|programmer|full[- ]?stack|front[- ]?end|back[- ]?end|web|mobile|qa|test engineer|engineer\w*)\b"),
)
_LEVELS: tuple[tuple[str, str], ...] = (
    ("intern", r"\b(intern\w*|co-?op|student|placement|summer analyst)\b"),
    ("manager", r"\b(manager|director|head of)\b"),
    ("staff", r"\b(staff|principal|distinguished)\b"),
    ("senior", r"\b(senior|sr\.?|lead)\b"),
    ("junior", r"\b(junior|jr\.?)\b"),
    ("entry", r"\b(new grad\w*|graduate|entry[- ]level|associate)\b"),
    ("mid", r"\b(intermediate|mid[- ]level|ii|iii)\b"),
)


def _first(rules: tuple[tuple[str, str], ...], text: str, default: str) -> str:
    return next((name for name, pat in rules if re.search(pat, text, re.I)), default)


def guess(category: str = "", texts: list[str] | tuple[str, ...] = (), title: str = "") -> dict[str, Any]:
    """What a round is, from plain rules: ``category`` of the calendar item ("interview" | "assessment" | ""), ``texts``
    about the round (the item's title and body, the invitation's subject, summary and what it asks) and the job
    ``title`` (the posting's). Returns {stage, components, role_family, level}; "other" / [] / "general" / "unknown"
    when nothing says. No model call: the applicant corrects what is wrong."""
    text = " \n".join(str(x or "") for x in texts)
    if category == "assessment":
        stage = "va" if re.search(_VA, text, re.I) else "oa"
    elif category == "interview":
        stage = "va" if re.search(r"\b(recorded|pre-?recorded|one-?way|asynchronous|hirevue)\b", text, re.I) else _first(_INTERVIEW_STAGES, text, "other")
    else:
        stage = "other"
    comps = [name for name, pat in _COMPONENTS if re.search(pat, text, re.I)]
    for c in _STAGE_COMPONENTS.get(stage, []):
        if c not in comps:
            comps.append(c)
    return {"stage": stage, "components": [c for c in COMPONENTS if c in comps], "role_family": _first(_FAMILIES, title, "general"),
            "level": _first(_LEVELS, title, "unknown")}


def _mail_of(s: Any, message_id: str | None) -> MailEvent | None:
    return s.query(MailEvent).filter_by(message_id=message_id).first() if message_id else None


def _texts(t: Todo | None, m: MailEvent | None) -> list[str]:
    out: list[str] = []
    if t is not None:
        p = t.payload or {}
        out += [str(t.title or ""), str(t.body or ""), str(p.get("due_text") or "")]
    if m is not None:
        out += [m.subject or "", m.summary or "", str((m.asks or {}).get("action") or ""), str((m.asks or {}).get("due_text") or "")]
    return out


def _job_of(s: Any, application_id: Any) -> tuple[Application | None, Any]:
    a = s.get(Application, int(application_id)) if application_id else None
    return a, (a.job if a is not None else None)


def _names(job: Any, t: Todo | None) -> tuple[str, str]:
    """Company and role: the posting's; else what the calendar item's title says ("Acme · Analyst：Interview")."""
    if job is not None:
        from ..discover import company_name

        return company_name(job.company or ""), job.title or ""
    head = re.split(r"[：:]", str(t.title or "") if t is not None else "", maxsplit=1)[0]
    company, _, role = head.partition(" · ")
    return company.strip()[:200], role.strip()[:200]


# --- the hub ---------------------------------------------------------------------------------------------------------

def _rounds(s: Any, at: datetime) -> list[Todo]:
    """The rounds on the calendar a session can be made for: interviews and assessments from the employers' mail, not
    dismissed or called off, ahead or over within the last week - and those without a date yet that are still open."""
    out = []
    for t in s.query(Todo).filter(Todo.kind == "followup", Todo.status != "dismissed").order_by(Todo.id):
        p = t.payload or {}
        if str(p.get("category") or "") not in EVENT_FOLLOWUPS or p.get("cancelled") or p.get("contact_id"):
            continue
        if t.due_at is None and t.status != "open":
            continue
        if t.due_at is not None and t.due_at < at - RECENT:
            continue
        out.append(t)
    return out


def hub() -> dict[str, Any]:
    """The hub: every session, and every round on the calendar that has no session yet. Reading it writes nothing.

    Returns {rows: [{session_id (null for a round without a session), key, company, role, stage, due_at, date_only,
    application_id, todo_id, category, status (the session's, "" without one), prep_status, progress: {done, total}}],
    experiences: <number of confirmed experiences>}. A round without a session has key "todo:<id>", the guessed stage,
    prep_status "to_research" and progress {0, 0}. Order: what is still to come first (soonest first, undated after),
    then what is over, then done and archived sessions."""
    at = clock.now()
    rows: list[dict[str, Any]] = []
    with db.session() as s:
        sessions = s.query(PrepSession).order_by(PrepSession.id).all()
        worked = {sid for (sid,) in s.query(PrepArtifact.session_id).distinct()} | {sid for (sid,) in s.query(PrepAttempt.session_id).distinct()}
        for r in sessions:
            due, date_only, todo = _when(s, r)
            rows.append({"session_id": r.id, "key": r.key, "company": r.company, "role": r.role, "stage": r.stage, "due_at": _iso(due), "date_only": date_only,
                         "application_id": r.application_id, "todo_id": r.todo_id, "category": str((todo.payload or {}).get("category") or "") if todo is not None else "",
                         "status": r.status, "prep_status": prep_status(r, has_work=r.id in worked, due=due, date_only=date_only, at=at), "progress": progress(r)})
        made = {r.todo_id for r in sessions if r.todo_id} | {int(r.key[5:]) for r in sessions if r.key.startswith("todo:") and r.key[5:].isdigit()}
        for t in _rounds(s, at):
            if t.id in made:
                continue
            p = t.payload or {}
            a, job = _job_of(s, p.get("application_id"))
            company, role = _names(job, t)
            g = guess(str(p.get("category") or ""), _texts(t, _mail_of(s, p.get("message_id"))), role)
            rows.append({"session_id": None, "key": f"todo:{t.id}", "company": company, "role": role, "stage": g["stage"], "due_at": _iso(t.due_at),
                         "date_only": bool(p.get("date_only") or p.get("all_day")), "application_id": a.id if a is not None else None, "todo_id": t.id,
                         "category": str(p.get("category") or ""), "status": "", "prep_status": "to_research", "progress": {"done": 0, "total": 0}})
        experiences = s.query(PrepExperience).filter(PrepExperience.confirmed_at.isnot(None)).count()

    def order(r: dict[str, Any]) -> tuple:
        put_away = r["prep_status"] in ("done", "archived")
        past = r["due_at"] is not None and over(datetime.fromisoformat(r["due_at"]), r["date_only"], at)
        return (put_away, past, r["due_at"] is None, (r["due_at"] or "") if not past else "", -(datetime.fromisoformat(r["due_at"]).timestamp()) if past else 0,
                r["session_id"] or 0)

    rows.sort(key=order)
    return {"rows": rows, "experiences": experiences}


# --- making one ----------------------------------------------------------------------------------------------------

def _existing(s: Any, key: str) -> PrepSession | None:
    return s.query(PrepSession).filter_by(key=key).first()


def _matches(category: str, stage: str) -> bool:
    """Is a calendar item of this category the round of this stage? (an assessment: oa / va; an interview: the rest)"""
    return (category == "assessment") == (stage in ("oa", "va"))


def create(*, todo_id: int | None = None, application_id: int | None = None, stage: str | None = None, manual: dict[str, Any] | None = None,
           message_id: str | None = None) -> dict[str, Any]:
    """Make the session of a round, or give the one there is (the same key: the same session). One of:

    - ``todo_id``: the calendar item of the round (a followup Todo of category interview / assessment) - key
      ``todo:<id>``; company, role, application, invitation and date come from it, the rest is guessed (``guess``);
    - ``application_id`` and ``stage``: an application's round. Its calendar item of the matching category (assessment
      for oa / va, interview otherwise) is used when it has one - with the stage given; else the key is
      ``application:<id>:<stage>``;
    - ``message_id``: the invitation (MailEvent) - its calendar item when it has one, else key ``mail:<message_id>``;
    - ``manual``: {company, role, stage?, due_at? ("YYYY-MM-DD" or "YYYY-MM-DDTHH:MM"), date_only?} - always a new
      session (key ``manual:<uuid>``).

    Returns session_json. KeyError: the item / application / mail is not there. ValueError: none or several of these
    given, a calendar item that is not a round, a stage not in STAGES, a manual session without company or role, a date
    that cannot be read."""
    given = [x for x in (todo_id, application_id, manual, message_id) if x not in (None, "", {})]
    if len(given) != 1:
        raise ValueError("give one of todo_id, application_id (with stage), message_id or manual")
    if stage not in (None, "") and stage not in STAGES:
        raise ValueError(f"unknown stage {stage}")
    if manual is not None and not isinstance(manual, dict):
        raise ValueError("manual is an object {company, role, stage, due_at}")
    with db.session() as s:
        last = s.query(PrepSession.id).order_by(PrepSession.id.desc()).first()
    try:
        out = _create(todo_id, application_id, stage, manual, message_id)
    except IntegrityError:      # the same key made by another request at the same moment: that one is the session
        out = _create(todo_id, application_id, stage, manual, message_id)
    if out.get("todo_id") and out["id"] > (last[0] if last else 0):
        out = _auto_research(out)
    return out


def queue_research(session_id: int, mode: str = "quick") -> int:
    """Queue the research of a session's round (a prep_research task in the preparation lane) and say so in its
    research record (state "queued"). Returns the task's id. KeyError: no such session; ValueError: an unknown mode."""
    from .. import tasks
    from . import RESEARCH_MODES, ref_research

    if mode not in RESEARCH_MODES:
        raise ValueError(f"mode is one of {', '.join(RESEARCH_MODES)}")
    require(session_id)
    tid = tasks.enqueue("prep_research", ref=ref_research(session_id), payload={"session_id": int(session_id), "mode": mode}, priority=80)
    note_research(session_id, state="queued", mode=mode, task_id=tid, error="", finished_at=None)
    return tid


def _auto_research(session: dict[str, Any]) -> dict[str, Any]:
    """The setting prep.auto_research: a session just made from a calendar item (an interview or an assessment from an
    employer's mail) gets a quick research of its round, once - only one that was never researched. Returns the session
    as it is now."""
    if not db.get_setting("prep.auto_research") or session["research"]["state"] != "none":
        return session
    try:
        queue_research(session["id"], "quick")
    except Exception:  # noqa: BLE001 - the session is made either way; the applicant can start the research
        log.exception("could not queue the research of session %s", session["id"])
        return session
    with db.session() as s:
        row = s.get(PrepSession, session["id"])
        return session_json(s, row) if row is not None else session


def on_new_round(todo_id: int) -> int | None:
    """A new interview or assessment arrived on the calendar from an employer's mail (reminders.from_mail). With
    prep.auto_research on, its session is made and its quick research queued (create -> _auto_research). Returns the
    session's id, or None (the setting is off). Never raises: the mail is handled whatever happens here."""
    if not db.get_setting("prep.auto_research"):
        return None
    try:
        return int(create(todo_id=int(todo_id))["id"])
    except Exception:  # noqa: BLE001
        log.exception("could not start the preparation of calendar item %s", todo_id)
        return None


def _create(todo_id: Any, application_id: Any, stage: Any, manual: Any, message_id: Any) -> dict[str, Any]:
    with db.session() as s:
        if manual:
            return _manual(s, manual)
        if application_id not in (None, ""):
            if not stage:
                raise ValueError("an application's session needs the stage of the round")
            a, job = _job_of(s, application_id)
            if a is None:
                raise KeyError(application_id)
            item = next((t for t in s.query(Todo).filter(Todo.kind == "followup", Todo.status != "dismissed").order_by(Todo.id.desc())
                         if str((t.payload or {}).get("application_id") or "") == str(a.id) and not (t.payload or {}).get("cancelled")
                         and str((t.payload or {}).get("category") or "") in EVENT_FOLLOWUPS and _matches(str((t.payload or {}).get("category") or ""), str(stage))), None)
            if item is not None:
                return _from_todo(s, item, stage=str(stage))
            key = f"application:{a.id}:{stage}"
            row = _existing(s, key)
            if row is None:
                company, role = _names(job, None)
                g = guess("assessment" if stage in ("oa", "va") else "interview", [], role)
                row = _add(s, key=key, application_id=a.id, company=company, role=role, stage=str(stage), components=_STAGE_COMPONENTS.get(str(stage), []),
                           role_family=g["role_family"], level=g["level"])
            return session_json(s, row)
        if message_id not in (None, ""):
            m = _mail_of(s, str(message_id))
            if m is None:
                raise KeyError(message_id)
            item = next((t for t in s.query(Todo).filter(Todo.kind == "followup").order_by(Todo.id.desc()) if (t.payload or {}).get("message_id") == m.message_id), None)
            if item is not None:
                return _from_todo(s, item, stage=stage or None)
            key = f"mail:{m.message_id}"
            row = _existing(s, key)
            if row is None:
                a, job = _job_of(s, m.application_id)
                company, role = _names(job, None)
                g = guess(m.category if m.category in EVENT_FOLLOWUPS else "", _texts(None, m), role)
                row = _add(s, key=key, application_id=a.id if a is not None else None, message_id=m.message_id, company=company or m.company_guess or "", role=role,
                           stage=str(stage or g["stage"]), components=g["components"], role_family=g["role_family"], level=g["level"])
            return session_json(s, row)
        t = s.get(Todo, int(todo_id))  # type: ignore[arg-type]
        if t is None:
            raise KeyError(todo_id)
        return _from_todo(s, t, stage=stage or None)


def _from_todo(s: Any, t: Todo, *, stage: str | None) -> dict[str, Any]:
    p = t.payload or {}
    category = str(p.get("category") or "")
    if t.kind != "followup" or category not in EVENT_FOLLOWUPS:
        raise ValueError("this calendar item is not an interview or an assessment")
    key = f"todo:{t.id}"
    row = _existing(s, key)
    if row is not None:
        return session_json(s, row)
    a, job = _job_of(s, p.get("application_id"))
    company, role = _names(job, t)
    mid = str(p.get("message_id") or "") or None
    g = guess(category, _texts(t, _mail_of(s, mid)), role)
    row = _add(s, key=key, application_id=a.id if a is not None else None, todo_id=t.id, message_id=mid, company=company, role=role, stage=stage or g["stage"],
               components=g["components"] if not stage else sorted(set(g["components"]) | set(_STAGE_COMPONENTS.get(stage, [])), key=COMPONENTS.index),
               role_family=g["role_family"], level=g["level"], due_at=t.due_at, date_only=bool(p.get("date_only") or p.get("all_day")))
    return session_json(s, row)


def _manual(s: Any, manual: dict[str, Any]) -> dict[str, Any]:
    company, role = " ".join(str(manual.get("company") or "").split())[:200], " ".join(str(manual.get("role") or "").split())[:200]
    if not company and not role:
        raise ValueError("a session needs the company or the role")
    stage = str(manual.get("stage") or "other")
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage}")
    due, date_only = _date(manual.get("due_at"), manual.get("date_only"))
    g = guess("", [], role)
    row = _add(s, key=f"manual:{uuid.uuid4().hex}", company=company, role=role, stage=stage, components=_STAGE_COMPONENTS.get(stage, []),
               role_family=g["role_family"], level=g["level"], due_at=due, date_only=date_only)
    return session_json(s, row)


def _date(value: Any, date_only: Any = None) -> tuple[datetime | None, bool]:
    """A date the page sent ("2026-12-03" or "2026-12-03T14:30"), local time; ValueError when it cannot be read."""
    text = str(value or "").strip()
    if not text:
        return None, False
    try:
        d = datetime.fromisoformat(text[:19])
    except ValueError as e:
        raise ValueError(f"not a date: {text[:40]}") from e
    if d.tzinfo is not None:
        d = clock.to_local(d)
    whole = ("T" not in text and " " not in text) if date_only is None else bool(date_only)
    return d.replace(tzinfo=None), whole


def _add(s: Any, **fields: Any) -> PrepSession:
    """A new session. (Two requests that make the same key at once: the second fails on the unique key and create()
    reads the first one's.)"""
    row = PrepSession(research=dict(RESEARCH_DEFAULT), plan=[], **fields)
    s.add(row)
    s.flush()
    return row


# --- reading, changing, deleting --------------------------------------------------------------------------------------

def get(session_id: int) -> dict[str, Any]:
    """Everything the session's page shows:

    {session: session_json, claims: [claim_json (with its source)], sources: [source_json], artifacts: [artifact_json
     without answers - the current version of each], attempts: [attempt_json, newest first], failures: [the queued
     work that failed - _failures], experiences:
     [experience_json - the confirmed reusable ones relevant to this round, from experience.relevant; [] until that is
     there], search: {provider, ready, ...} (search.state(); {provider: "none", ready: false} until that is there)}.

    KeyError: no such session."""
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        sources = s.query(PrepSource).filter_by(session_id=row.id).order_by(PrepSource.id).all()
        by_id = {x.id: x for x in sources}
        claims = [claim_json(c, by_id.get(c.source_id) if c.source_id else None)
                  for c in s.query(PrepClaim).filter_by(session_id=row.id).order_by(PrepClaim.topic, PrepClaim.id)]
        artifacts = [artifact_json(a) for a in s.query(PrepArtifact).filter_by(session_id=row.id, current=True).order_by(PrepArtifact.id)]
        attempts = [attempt_json(a) for a in s.query(PrepAttempt).filter_by(session_id=row.id).order_by(PrepAttempt.id.desc())]
        session = session_json(s, row, has_work=bool(artifacts or attempts))
        out = {"session": session, "claims": claims, "sources": [source_json(x) for x in sources], "artifacts": artifacts, "attempts": attempts,
               "failures": _failures(s, row.id, artifacts)}
    out["experiences"] = _relevant(session)
    out["search"] = _search_state()
    return out


_WORK = {"prep_generate": None, "prep_evaluate": "evaluate"}       # the queued work of a session whose failure the page says (its research says its own)


def _failures(s: Any, sid: int, artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The session's queued work that failed, for the page to say why and offer it again: for each piece of work (a
    task's kind and ref - the plan, a piece of a kind, a piece written again, an answer's feedback) its latest task,
    when that one failed; and the pieces a plan could not write (its result's ``failed``) while none of that kind and
    objective is there. A later run of the same work that succeeds - or is queued - takes it off: nothing is stored.

    [{task_id, what: "plan" | "artifact" | "regenerate" | "evaluate" | "piece", error, at, kind? (of the piece),
      objective?, artifact_id?, attempt_id?}], newest first. (A debrief's drafting says its failure in the debrief:
    experience.draft.error; the research in research.error.)"""
    attempt_ids = [a for (a,) in s.query(PrepAttempt.id).filter_by(session_id=sid)]
    art_ids = [a for (a,) in s.query(PrepArtifact.id).filter_by(session_id=sid)]
    refs = [f"prep_attempt:{a}" for a in attempt_ids] + [f"prep_artifact:{a}" for a in art_ids]
    latest: dict[tuple[str, str], Task] = {}
    mine = Task.ref.like(f"prep:{sid}:%")
    q = s.query(Task).filter(Task.kind.in_(tuple(_WORK)), (mine | Task.ref.in_(refs)) if refs else mine).order_by(Task.id)
    for t in q:
        latest[(t.kind, t.ref)] = t
    have = {(a["kind"], " ".join((a["objective"] or "").split()).casefold()) for a in artifacts}
    out: list[dict[str, Any]] = []
    for t in latest.values():
        p = t.payload or {}
        at = _iso(t.finished_at, "seconds")
        if t.status == "failed":
            what = _WORK[t.kind] or str(p.get("what") or "artifact")
            item: dict[str, Any] = {"task_id": t.id, "what": what, "error": (t.error or "")[:500], "at": at}
            if what == "artifact":
                item.update(kind=str(p.get("kind") or ""), objective=str(p.get("objective") or ""))
            elif what == "regenerate":
                item["artifact_id"] = p.get("artifact_id")
            elif what == "evaluate":
                item["attempt_id"] = p.get("attempt_id")
            out.append(item)
        elif t.status == "done" and str(p.get("what") or "") == "plan":
            for f in (t.result or {}).get("failed") or []:
                if isinstance(f, dict) and (f.get("kind"), " ".join(str(f.get("objective") or "").split()).casefold()) not in have:
                    out.append({"task_id": t.id, "what": "piece", "error": str(f.get("error") or "")[:500], "at": at, "kind": str(f.get("kind") or ""),
                                "objective": str(f.get("objective") or "")})
    out.sort(key=lambda x: x["task_id"], reverse=True)
    return out


def _relevant(session: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        from . import experience

        return list(experience.relevant(session) or [])
    except NotImplementedError:
        return []
    except Exception:  # noqa: BLE001 - the page opens whatever this does; the experiences are a part of it
        log.exception("could not find the experiences for session %s", session.get("id"))
        return []


def _search_state() -> dict[str, Any]:
    try:
        from . import search

        return dict(search.state())
    except NotImplementedError:
        return {"provider": "none", "ready": False}
    except Exception:  # noqa: BLE001
        log.exception("could not tell how the web can be searched")
        return {"provider": "none", "ready": False}


def require(session_id: int) -> None:
    """KeyError when there is no such session (for a route that queues work for it)."""
    with db.session() as s:
        if s.get(PrepSession, int(session_id)) is None:
            raise KeyError(session_id)


UPDATABLE = ("budget_minutes", "notes", "stage", "components", "role_family", "level", "status", "plan", "company", "role", "due_at", "date_only")


def _plan(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        raise ValueError("the plan is a list")
    out = []
    for n, p in enumerate(items):
        if not isinstance(p, dict):
            raise ValueError("a task of the plan is an object")
        try:
            minutes = max(0, int(p.get("minutes") or 0))
            art = int(p["artifact_id"]) if p.get("artifact_id") not in (None, "") else None
        except (TypeError, ValueError) as e:
            raise ValueError("minutes and artifact_id of a task are numbers") from e
        out.append({"id": str(p.get("id") or f"t{n + 1}")[:40], "title": str(p.get("title") or "")[:300], "why": str(p.get("why") or "")[:1000],
                    "minutes": minutes, "artifact_id": art, "done": bool(p.get("done")), "done_when": str(p.get("done_when") or "")[:500]})
    return out


def update(session_id: int, **fields: Any) -> dict[str, Any]:
    """Change a session: budget_minutes (5..1440), notes, stage (STAGES), components (a list of COMPONENTS),
    role_family (ROLE_FAMILIES), level (LEVELS), status (active|to_review|done|archived), plan ([{id, title, why,
    minutes, artifact_id, done}]); for a session without a calendar item also company, role, due_at ("YYYY-MM-DD" /
    "YYYY-MM-DDTHH:MM" / null) and date_only (the date of one with an item is the item's: moved on the calendar).
    Returns session_json. KeyError: no such session; ValueError: an unknown field or a value out of its list."""
    unknown = set(fields) - set(UPDATABLE)
    if unknown:
        raise ValueError(f"cannot change {', '.join(sorted(unknown))}")
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        for k, v in fields.items():
            if k == "budget_minutes":
                try:
                    n = int(v)
                except (TypeError, ValueError) as e:
                    raise ValueError("budget_minutes is a number of minutes") from e
                if not BUDGET[0] <= n <= BUDGET[1]:
                    raise ValueError(f"budget_minutes is between {BUDGET[0]} and {BUDGET[1]}")
                row.budget_minutes = n
            elif k == "notes":
                row.notes = str(v or "")[:20000]
            elif k in ("stage", "role_family", "level", "status"):
                allowed = {"stage": STAGES, "role_family": ROLE_FAMILIES, "level": LEVELS, "status": SESSION_STATUSES}[k]
                if v not in allowed:
                    raise ValueError(f"unknown {k} {v}")
                setattr(row, k, v)
            elif k == "components":
                if not isinstance(v, list) or any(c not in COMPONENTS for c in v):
                    raise ValueError("components are a list of " + ", ".join(COMPONENTS))
                row.components = [c for c in COMPONENTS if c in v]
            elif k == "plan":
                row.plan = _plan(v)
            elif k in ("company", "role"):
                if row.todo_id:
                    raise ValueError(f"the {k} of a calendar item's session is the posting's")
                setattr(row, k, " ".join(str(v or "").split())[:200])
            elif k in ("due_at", "date_only"):
                if row.todo_id:
                    raise ValueError("the date of a calendar item's session is the item's: move it on the calendar")
        if not row.todo_id and ("due_at" in fields or "date_only" in fields):
            if "due_at" in fields:
                row.due_at, whole = _date(fields["due_at"], fields.get("date_only"))
                row.date_only = whole
            else:
                row.date_only = bool(fields["date_only"])
        row.updated_at = now()
        s.flush()
        return session_json(s, row)


def research_state(session_id: int) -> str:
    """The state of the session's research (prep.RESEARCH_STATES) - what a running research looks at between its
    steps to see whether it was cancelled. KeyError: no such session."""
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        return str(research_of(row)["state"])


def note_research(session_id: int, *, step: str | None = None, **fields: Any) -> dict[str, Any]:
    """Write into the session's research record (for research.py and the routes that queue it): the fields given
    replace theirs (state, mode, provider, started_at, finished_at, error, queries, unknown, task_id); ``step`` adds
    {at, text} to its steps. Returns the research record. KeyError: no such session."""
    bad = set(fields) - set(RESEARCH_DEFAULT)
    if bad:
        raise ValueError(f"not a field of the research: {', '.join(sorted(bad))}")
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        r = {**research_of(row), **fields}
        if step:
            r["steps"] = [*r.get("steps", []), {"at": now().isoformat(timespec="seconds"), "text": str(step)[:500]}][-200:]
        row.research = r
        return r


def correct_claim(claim_id: int, *, statement: str | None = None, status: str | None = None, reason: str = "") -> dict[str, Any]:
    """The applicant's correction of a claim: kept beside the original ({statement, status, reason, at}), which stays.
    ``reason`` is needed, and a new statement or status (CLAIM_STATUSES). Returns claim_json. KeyError: no such claim."""
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("say why it is not right")
    if status not in (None, "") and status not in CLAIM_STATUSES:
        raise ValueError(f"unknown status {status}")
    with db.session() as s:
        c = s.get(PrepClaim, int(claim_id))
        if c is None:
            raise KeyError(claim_id)
        new_statement = str(statement).strip()[:2000] if statement not in (None, "") else None
        was = c.correction if isinstance(c.correction, dict) else {}       # (a second correction keeps what the first one changed)
        c.correction = {"statement": new_statement if new_statement is not None else str(was.get("statement") or c.statement),
                        "status": status or str(was.get("status") or c.status), "reason": reason[:1000],
                        "at": now().isoformat(timespec="seconds")}
        src = s.get(PrepSource, c.source_id) if c.source_id else None
        return claim_json(c, src)


def delete(session_id: int) -> dict[str, Any]:
    """Delete a session and its sources, claims, material and practice answers; the work queued for it is cancelled. A
    confirmed experience written in it stays (the applicant's debrief, for later rounds) without the session; a draft
    that was never confirmed goes. Returns {deleted: true}. KeyError: no such session."""
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        sid = row.id
        attempts = [a for (a,) in s.query(PrepAttempt.id).filter_by(session_id=sid)]
        artifacts = [a for (a,) in s.query(PrepArtifact.id).filter_by(session_id=sid)]
        drafts = [e for (e,) in s.query(PrepExperience.id).filter(PrepExperience.session_id == sid, PrepExperience.confirmed_at.is_(None))]
        refs = {f"prep_attempt:{a}" for a in attempts} | {f"prep_artifact:{a}" for a in artifacts} | {f"prep_experience:{e}" for e in drafts}
        for t in s.query(Task).filter(Task.kind.like("prep_%"), Task.status.in_(("queued", "held", "waiting_human"))):
            if t.ref in refs or t.ref == f"prep:{sid}" or t.ref.startswith(f"prep:{sid}:"):
                t.status, t.error, t.finished_at = "cancelled", "the preparation was deleted", now()
        s.query(PrepExperience).filter(PrepExperience.id.in_(drafts)).delete(synchronize_session=False)
        s.query(PrepExperience).filter(PrepExperience.session_id == sid).update({"session_id": None}, synchronize_session=False)
        s.query(PrepAttempt).filter_by(session_id=sid).delete(synchronize_session=False)
        s.query(PrepClaim).filter_by(session_id=sid).delete(synchronize_session=False)
        s.query(PrepArtifact).filter_by(session_id=sid).delete(synchronize_session=False)
        s.query(PrepSource).filter_by(session_id=sid).delete(synchronize_session=False)
        s.delete(row)
    return {"deleted": True}


def for_todo(todo_id: int) -> dict[str, Any] | None:
    """The session of a calendar item (session_json), or None when it has none yet."""
    with db.session() as s:
        row = s.query(PrepSession).filter((PrepSession.todo_id == int(todo_id)) | (PrepSession.key == f"todo:{int(todo_id)}")).order_by(PrepSession.id).first()
        return session_json(s, row) if row is not None else None


def for_application(application_id: int) -> list[dict[str, Any]]:
    """An application's sessions (session_json each, oldest first) - for the application's page."""
    with db.session() as s:
        return [session_json(s, r) for r in s.query(PrepSession).filter_by(application_id=int(application_id)).order_by(PrepSession.id)]
