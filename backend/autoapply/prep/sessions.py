"""Preparation sessions and the hub of actual rounds that are available to prepare for.

A linked session belongs to a stable recruitment round. It follows the current calendar date without replacing
its plan, materials, or practice history. Earlier sessions still resolve by calendar item, invitation, application
and preparation stage, or a standalone manual key.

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
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import object_session

from .. import clock, db, recruitment
from ..models import (EVENT_FOLLOWUPS, Application, MailEvent, PrepArtifact, PrepAttempt, PrepClaim, PrepExperience, PrepPractice, PrepQuestion, PrepSession,
                      PrepSource, RecruitmentRound, Task, Todo, now)
from . import ACTIVITY_TYPES, CLAIM_STATUSES, COMPONENTS, LANGUAGES, LEVELS, ROLE_FAMILIES, SESSION_STATUSES, STAGES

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


ROUND_STAGES = {
    "online_assessment": "oa", "video_assessment": "va", "recruiter_screening": "screen",
    "hiring_manager_interview": "manager", "technical_interview": "technical", "behavioral_interview": "behavioral",
    "system_design_interview": "system_design", "case_interview": "case", "portfolio_review": "portfolio",
    "final_interview": "final", "panel_interview": "other", "interview": "other",
}


def _round_calendar(s: Any, round_id: int, at: datetime | None = None) -> Todo | None:
    at = at or clock.now()
    items = []
    for t in s.query(Todo).filter(Todo.round_id == round_id, Todo.kind.in_(("followup", "note")), Todo.status != "dismissed"):
        p = t.payload or {}
        if (p.get("category") in EVENT_FOLLOWUPS or p.get("recruitment_event") in ("meeting", "deadline")) and (
            not p.get("cancelled") and p.get("recruitment_event_status") not in ("cancelled", "superseded") and not p.get("tracking_only")
        ):
            items.append(t)
    future = [t for t in items if t.due_at is not None and t.due_at >= at and t.status == "open"]
    if future:
        return min(future, key=lambda t: (t.due_at, t.id))
    return max(items, default=None, key=lambda t: (t.due_at or datetime.min, t.id))


def _confirmation_due(item: Todo | None, at: datetime) -> bool:
    if item is None or item.due_at is None:
        return False
    time_status, _ = recruitment._temporal([recruitment.event_json(item)], at)
    return time_status in ("overdue", "past_scheduled_time", "completion_unconfirmed")


def _when(s: Any, row: PrepSession) -> tuple[datetime | None, bool, Todo | None]:
    """When the round is: the calendar item's date when the session has one (it may have been moved since), else the
    session's own."""
    t = _round_calendar(s, row.round_id) if row.round_id else s.get(Todo, row.todo_id) if row.todo_id else None
    if t is not None:
        p = t.payload or {}
        if p.get("assessment_expired") or p.get("deadline", {}).get("status", "confirmed") != "confirmed":
            return None, False, t
        return t.due_at, bool((t.payload or {}).get("date_only") or (t.payload or {}).get("all_day")), t
    return (None, False, None) if row.round_id else (row.due_at, bool(row.date_only), None)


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


def language_of(row: PrepSession, which: str) -> str:
    """The language a session's study material (``which`` "study") or practice ("practice") is written in: the
    session's own choice, else the setting prep.<which>_language, else the interface's (ui.lang)."""
    return str((row.languages or {}).get(which) or db.get_setting(f"prep.{which}_language") or db.get_setting("ui.lang") or "zh")


def plan_progress(row: PrepSession) -> dict[str, int]:
    """{done, total, minutes (of every task), minutes_left (of the tasks not done)}."""
    plan = [p for p in (row.plan or []) if isinstance(p, dict)]
    mins = [int(p.get("minutes") or 0) for p in plan]
    return {**progress(row), "minutes": sum(mins), "minutes_left": sum(m for m, p in zip(mins, plan) if not p.get("done"))}


def progress_of(row: PrepSession) -> dict[str, Any]:
    """The session's progress record with its parts there: {study: {}, checklists: {}, ...}."""
    p = dict(row.progress or {})
    p.setdefault("study", {})
    p.setdefault("checklists", {})
    return p


def prep_status(row: PrepSession, *, has_work: bool, due: datetime | None = None, date_only: bool = False, at: datetime | None = None,
                hiring_round: RecruitmentRound | None = None, next_kind: str = "", inactive_application: bool = False) -> str:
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
    if hiring_round is not None:
        if next_kind == "review":
            return "to_review"
        if next_kind == "done" and (inactive_application or hiring_round.outcome in ("passed", "failed")
                                    or hiring_round.execution_status in (recruitment.INACTIVE | {"completed"})
                                    or hiring_round.assessment_availability == "expired"):
            return "done"
    elif over(due, date_only, at):
        return "to_review"
    if state != "done" and not row.plan and not has_work:
        return "to_research"
    return "in_progress"


def session_json(s: Any, row: PrepSession, *, has_work: bool | None = None, at: datetime | None = None) -> dict[str, Any]:
    """A session as the page gets it:

    {id, key, application_id, todo_id, message_id, job_id, company, role, stage, components, role_family, level,
     due_at ("YYYY-MM-DDTHH:MM" local, or null), date_only, category ("interview"|"assessment"|"" - of its calendar
     item), link (the item's link, "" when none), status, budget_minutes, notes, plan: [{id, title, summary, why,
     minutes, artifact_id, done, done_when, basis, locked, activity}], research: {state, mode, provider, started_at,
     finished_at, error, steps: [{at, text}], queries, unknown, task_id}, prep_status, assessment (the synthesis, {}
     before one), progress: {study, checklists} (what the applicant got through, per piece), plan_progress: {done,
     total, minutes, minutes_left}, languages: {study, practice}, next_action: {kind, ...} (next_action), invitation:
     {message_id, subject, summary, received_at, due_text} or null, created_at, updated_at}"""
    due, date_only, todo = _when(s, row)
    if has_work is None:
        has_work = bool(s.query(PrepArtifact.id).filter_by(session_id=row.id).first() or s.query(PrepAttempt.id).filter_by(session_id=row.id).first())
    app = s.get(Application, row.application_id) if row.application_id else None
    hiring_round = s.get(RecruitmentRound, row.round_id) if row.round_id else None
    action = next_action(s, row, due=due, date_only=date_only, at=at)
    inactive_application = bool(app and recruitment.lifecycle_of(app, has_rounds=bool(hiring_round)) in recruitment.TERMINAL)
    p = dict(todo.payload or {}) if todo is not None else {}
    mid = row.message_id or str(p.get("message_id") or "") or None
    m = s.query(MailEvent).filter_by(message_id=mid).first() if mid else None
    return {"id": row.id, "key": row.key, "application_id": row.application_id, "round_id": row.round_id,
            "round_name": hiring_round.name if hiring_round else "", "round_number": hiring_round.round_number if hiring_round else None,
            "todo_id": todo.id if todo is not None else row.todo_id, "message_id": row.message_id,
            "job_id": app.job_id if app is not None else None, "company": row.company, "role": row.role, "stage": row.stage,
            "components": list(row.components or []), "role_family": row.role_family, "level": row.level,
            "due_at": _iso(due), "date_only": date_only, "category": str(p.get("category") or ""),
            "link": "" if p.get("assessment_expired") else str(p.get("link") or ""), "deadline": p.get("deadline"),
            "round_availability": hiring_round.assessment_availability if hiring_round else None,
            "status": row.status, "budget_minutes": row.budget_minutes, "notes": row.notes or "", "plan": resolved_plan(s, row),
            "research": research_of(row), "prep_status": prep_status(row, has_work=has_work, due=due, date_only=date_only, at=at, hiring_round=hiring_round, next_kind=action["kind"], inactive_application=inactive_application), "assessment": dict(row.assessment or {}),
            "progress": progress_of(row), "plan_progress": plan_progress(row), "languages": {"study": "", "practice": "", **(row.languages or {})},
            "next_action": action,
            "invitation": ({"message_id": m.message_id, "subject": m.subject or "", "summary": m.summary or "", "received_at": _iso(m.received_at),
                            "due_text": str(p.get("due_text") or (m.asks or {}).get("due_text") or "")} if m is not None else None),
            "created_at": _iso(row.created_at, "seconds"), "updated_at": _iso(row.updated_at, "seconds")}


def source_json(row: PrepSource) -> dict[str, Any]:
    """{id, session_id, url, final_url, title, kind, read, fetched_at, published, excerpt, fingerprint}"""
    return {"id": row.id, "session_id": row.session_id, "url": row.url, "final_url": row.final_url, "title": row.title, "kind": row.kind, "read": row.read,
            "fetched_at": _iso(row.fetched_at, "seconds"), "published": row.published or "", "excerpt": row.excerpt or "", "fingerprint": row.fingerprint or "",
            "access": dict(row.access or {})}


def claim_json(row: PrepClaim, source: PrepSource | None = None) -> dict[str, Any]:
    """{id, session_id, topic, statement, status, source_id, quote, verified, scope, said_on, correction: {statement,
    status, reason, at} | null, created_at, source: {id, url, final_url, title, kind, read} | null}. ``statement`` and
    ``status`` are the original; the page shows the correction over them when there is one."""
    return {"id": row.id, "session_id": row.session_id, "topic": row.topic, "statement": row.statement, "status": row.status, "source_id": row.source_id,
            "quote": row.quote or "", "verified": bool(row.verified), "evidence_kind": row.evidence_kind or "", "scope": row.scope or "", "said_on": row.said_on or "", "correction": row.correction,
            "created_at": _iso(row.created_at, "seconds"),
            "source": ({"id": source.id, "url": source.url, "final_url": source.final_url, "title": source.title, "kind": source.kind, "read": source.read}
                       if source is not None else None)}


def root_of(row: PrepArtifact) -> int:
    """The id of a piece's first version: what stays the same across its versions (progress, plan activities and
    questions are filed under it). Read through the row's own database session; a detached row answers its own id."""
    s = object_session(row)
    if s is None:
        return row.id
    seen, at = {row.id}, row
    while at.replaces_id and at.replaces_id not in seen:
        before = s.get(PrepArtifact, at.replaces_id)
        if before is None:
            break
        seen.add(before.id)
        at = before
    return at.id


def artifact_json(row: PrepArtifact, *, answers: bool = False, content: bool = False, root: int | None = None) -> dict[str, Any]:
    """{id, session_id, kind, ctype ("legacy_document" for a Markdown piece), schema_version, title, summary,
    objectives, objective, minutes, language, component, shared, root, body, has_answers, revealed_at, version,
    replaces_id, current, by, basis, created_at} - ``answers`` only when asked for (``answers=True``: the reveal),
    ``content`` (the typed payload) only with ``content=True``."""
    out = {"id": row.id, "session_id": row.session_id, "kind": row.kind, "ctype": row.ctype or "legacy_document", "schema_version": row.schema_version or 0,
           "title": row.title, "summary": row.summary or "", "objectives": list(row.objectives or []), "objective": row.objective or "", "minutes": row.minutes,
           "language": row.language or "", "component": row.component or "", "shared": bool(row.shared), "root": root if root is not None else root_of(row),
           "body": row.body or "", "has_answers": bool((row.answers or "").strip()), "revealed_at": _iso(row.revealed_at, "seconds"), "version": row.version,
           "replaces_id": row.replaces_id, "current": bool(row.current), "by": row.by, "basis": row.basis or {}, "created_at": _iso(row.created_at, "seconds")}
    if answers:
        out["answers"] = row.answers or ""
    if row.ctype == "question_set" and isinstance(row.content, dict):
        config = row.content.get("config")
        out["timed_minutes"] = config.get("minutes") if isinstance(config, dict) else None
        out["question_count"] = len(row.content.get("question_keys") or [])
    if isinstance(row.content, dict) and row.ctype in ("knowledge_module", "interview_guide", "company_brief", "checklist"):
        key = "items" if row.ctype == "checklist" else "sections"
        ids = [entry["id"] for entry in (row.content.get(key) or []) if isinstance(entry, dict) and entry.get("id")]
        if row.ctype == "checklist":
            out.update(checklist_item_keys=ids, checklist_count=len(ids))
        else:
            out.update(section_keys=ids, section_count=len(ids))
    if content:
        out["content"] = row.content if row.ctype else None
    return out


def attempt_json(row: PrepAttempt, *, hide_score: bool = False) -> dict[str, Any]:
    """{id, session_id, artifact_id, kind ("custom" | "question"), question_id, practice_id, question, response, score,
    mode, seconds_allowed, seconds_used, answer, started_at, submitted_at, evaluation: {by, at, summary, items: [{point,
    quote, feedback}], limits} | null, evaluations: [...]}. ``hide_score``: a mock not finished yet - its score and
    feedback are not shown."""
    return {"id": row.id, "session_id": row.session_id, "artifact_id": row.artifact_id, "kind": row.kind or "custom", "question_id": row.question_id,
            "practice_id": row.practice_id, "question": row.question or "", "response": row.response, "score": None if hide_score else row.score, "mode": row.mode,
            "seconds_allowed": row.seconds_allowed, "seconds_used": row.seconds_used, "answer": row.answer or "", "started_at": _iso(row.started_at, "seconds"),
            "submitted_at": _iso(row.submitted_at, "seconds"), "evaluation": None if hide_score else row.evaluation,
            "evaluations": [] if hide_score else list(row.evaluations or [])}


def _utc(dt: datetime | None) -> str | None:
    """A time the program keeps (UTC without a zone) with its zone said, for a page that counts down to it."""
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if dt is not None and dt.tzinfo is None else _iso(dt, "seconds")


def practice_json(row: PrepPractice) -> dict[str, Any]:
    """{id, session_id, set_id, mode, question_ids, state, position, drafts, flags, seconds_allowed, started_at,
    deadline_at, finished_at (UTC, with the zone), seconds_left (a timed one still going; else null), result}"""
    left = None
    if row.deadline_at is not None and row.state == "active":
        left = max(0, int((row.deadline_at - now().replace(tzinfo=None)).total_seconds()))
    return {"id": row.id, "session_id": row.session_id, "set_id": row.set_id, "mode": row.mode, "question_ids": list(row.question_ids or []), "state": row.state,
            "position": row.position or 0, "drafts": dict(row.drafts or {}), "flags": list(row.flags or []), "seconds_allowed": row.seconds_allowed,
            "started_at": _utc(row.started_at), "deadline_at": _utc(row.deadline_at), "finished_at": _utc(row.finished_at), "seconds_left": left, "result": row.result}


def experience_json(row: PrepExperience) -> dict[str, Any]:
    """{id, session_id, application_id, company, role_family, stage, topics, facts, feelings, employer_said, advice,
    draft: {...} | null, reusable, confirmed (bool), confirmed_at, created_at}"""
    s = object_session(row)
    session = s.get(PrepSession, row.session_id) if s is not None and row.session_id else None
    return {"id": row.id, "session_id": row.session_id, "application_id": row.application_id,
            "round_id": session.round_id if session is not None else None, "company": row.company, "role_family": row.role_family,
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
        if str(p.get("category") or "") not in EVENT_FOLLOWUPS or p.get("cancelled") or p.get("contact_id") or p.get("recruitment_inactive") or p.get("tracking_only"):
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
    application_id, todo_id, category, status (the session's, "" without one), prep_status, progress: {done, total},
    plan: {done, total, minutes, minutes_left}, next_action: {kind, ...}}], experiences: <number of confirmed
    experiences>}. A round without a session has key "todo:<id>", the guessed stage, prep_status "to_research",
    progress {0, 0} and next_action {kind: "research"}. Order, by urgency: what is still to come first (soonest first,
    undated after), then what is over, then done and archived sessions."""
    at = clock.now()
    rows: list[dict[str, Any]] = []
    with db.session() as s:
        sessions = s.query(PrepSession).order_by(PrepSession.id).all()
        worked = {sid for (sid,) in s.query(PrepArtifact.session_id).distinct()} | {sid for (sid,) in s.query(PrepAttempt.session_id).distinct()}
        for r in sessions:
            data = session_json(s, r, has_work=r.id in worked, at=at)
            rows.append({"session_id": r.id, **{k: data[k] for k in ("key", "company", "role", "stage", "due_at", "date_only", "application_id",
                                                                   "round_id", "round_name", "round_number", "todo_id", "category", "status",
                                                                   "prep_status", "next_action", "round_availability", "deadline")},
                         "progress": progress(r), "plan": data["plan_progress"]})
        made_rounds = {r.round_id for r in sessions if r.round_id}
        for hiring_round in s.query(RecruitmentRound).order_by(RecruitmentRound.id):
            if hiring_round.id in made_rounds or hiring_round.type not in ROUND_STAGES or not _round_active(s, hiring_round):
                continue
            todo = _round_calendar(s, hiring_round.id, at)
            if hiring_round.execution_status == "unknown" and (
                todo is None or todo.status != "open" or todo.due_at is None or _confirmation_due(todo, at)
            ):
                continue
            p = (todo.payload or {}) if todo is not None else {}
            if todo is not None and todo.due_at is not None and todo.due_at < at - RECENT:
                continue
            _, job = _job_of(s, hiring_round.application_id)
            company, role = _names(job, todo)
            deadline = p.get("deadline")
            due = todo.due_at if todo is not None and (not deadline or deadline["status"] == "confirmed") else None
            rows.append({"session_id": None, "key": f"round:{hiring_round.id}", "company": company, "role": role,
                         "round_id": hiring_round.id, "round_name": hiring_round.name, "round_number": hiring_round.round_number,
                         "stage": ROUND_STAGES[hiring_round.type], "due_at": _iso(due), "deadline": deadline,
                         "round_availability": hiring_round.assessment_availability,
                         "date_only": bool(p.get("date_only") or p.get("all_day")), "application_id": hiring_round.application_id,
                         "todo_id": todo.id if todo is not None else None, "category": str(p.get("category") or ""),
                         "status": "", "prep_status": "to_research", "progress": {"done": 0, "total": 0},
                         "plan": {"done": 0, "total": 0, "minutes": 0, "minutes_left": 0},
                         "next_action": {"kind": "confirm_completion" if _confirmation_due(todo, at) else "research"}})
        made = {r.todo_id for r in sessions if r.todo_id} | {int(r.key[5:]) for r in sessions if r.key.startswith("todo:") and r.key[5:].isdigit()}
        for t in _rounds(s, at):
            if t.round_id or t.id in made:
                continue
            p = t.payload or {}
            a, job = _job_of(s, p.get("application_id"))
            company, role = _names(job, t)
            g = guess(str(p.get("category") or ""), _texts(t, _mail_of(s, p.get("message_id"))), role)
            rows.append({"session_id": None, "key": f"todo:{t.id}", "company": company, "role": role, "stage": g["stage"], "due_at": _iso(t.due_at),
                         "date_only": bool(p.get("date_only") or p.get("all_day")), "application_id": a.id if a is not None else None, "todo_id": t.id,
                         "category": str(p.get("category") or ""), "status": "", "prep_status": "to_research", "progress": {"done": 0, "total": 0},
                         "plan": {"done": 0, "total": 0, "minutes": 0, "minutes_left": 0}, "next_action": {"kind": "research"}})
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
           message_id: str | None = None, round_id: int | None = None) -> dict[str, Any]:
    """Make the session of a round, or give the one there is (the same key: the same session). One of:

    - ``round_id``: the stable recruitment round, shared by its calendar items and invitation messages;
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
    given = [x for x in (todo_id, application_id, manual, message_id, round_id) if x not in (None, "", {})]
    if len(given) != 1:
        raise ValueError("give one of round_id, todo_id, application_id (with stage), message_id or manual")
    if stage not in (None, "") and stage not in STAGES:
        raise ValueError(f"unknown stage {stage}")
    if manual is not None and not isinstance(manual, dict):
        raise ValueError("manual is an object {company, role, stage, due_at}")
    with db.session() as s:
        last = s.query(PrepSession.id).order_by(PrepSession.id.desc()).first()
    try:
        out = _create(todo_id, application_id, stage, manual, message_id, round_id)
    except IntegrityError:      # the same key made by another request at the same moment: that one is the session
        out = _create(todo_id, application_id, stage, manual, message_id, round_id)
    if (out.get("todo_id") or out.get("round_id")) and out["id"] > (last[0] if last else 0):
        out = _auto_research(out)
    return out


def _focus(session_id: int, focus: Any) -> dict[str, Any] | None:
    """A research of one part ({component?: key, claim_id?: id, text?: str}), checked; None: the whole round."""
    if focus in (None, {}, ""):
        return None
    if not isinstance(focus, dict) or set(focus) - {"component", "claim_id", "text"}:
        raise ValueError("focus is {component?, claim_id?, text?}")
    out: dict[str, Any] = {}
    if focus.get("component"):
        out["component"] = str(focus["component"])[:40]
    if focus.get("claim_id") not in (None, ""):
        with db.session() as s:
            c = s.get(PrepClaim, int(focus["claim_id"])) if str(focus["claim_id"]).isdigit() else None
            if c is None or c.session_id != int(session_id):
                raise ValueError("focus.claim_id is not a claim of this preparation")
        out["claim_id"] = int(focus["claim_id"])
    if str(focus.get("text") or "").strip():
        out["text"] = " ".join(str(focus["text"]).split())[:500]
    return out or None


def queue_research(session_id: int, mode: str = "quick", focus: dict[str, Any] | None = None, *, recruitment_auto: bool = False) -> int:
    """Queue the research of a session's round (a prep_research task in the preparation lane) and say so in its
    research record (state "queued"). ``focus``: research only one part ({component?, claim_id?, text?}). Returns the
    task's id. KeyError: no such session; ValueError: an unknown mode, a focus that is not of this session."""
    from .. import tasks
    from . import RESEARCH_MODES, ref_research

    if mode not in RESEARCH_MODES:
        raise ValueError(f"mode is one of {', '.join(RESEARCH_MODES)}")
    require(session_id)
    payload: dict[str, Any] = {"session_id": int(session_id), "mode": mode}
    if recruitment_auto:
        payload["recruitment_auto"] = True
    f = _focus(session_id, focus)
    if f:
        payload["focus"] = f
    tid = tasks.enqueue("prep_research", ref=ref_research(session_id), payload=payload, priority=80)
    note_research(session_id, state="queued", mode=mode, task_id=tid, error="", finished_at=None)
    return tid


def _auto_research(session: dict[str, Any]) -> dict[str, Any]:
    """The setting prep.auto_research: a session just made from a calendar item (an interview or an assessment from an
    employer's mail) gets a quick research of its round, once - only one that was never researched. Returns the session
    as it is now."""
    if not db.get_setting("prep.auto_research") or session["research"]["state"] != "none":
        return session
    if session.get("round_id"):
        with db.session() as s:
            hiring_round = s.get(RecruitmentRound, session["round_id"])
            if hiring_round is None or not _round_active(s, hiring_round):
                return session
    try:
        queue_research(session["id"], "quick", recruitment_auto=bool(session.get("round_id")))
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


def _round_active(s: Any, hiring_round: RecruitmentRound) -> bool:
    a = s.get(Application, hiring_round.application_id)
    return (a is not None and recruitment.lifecycle_of(a, has_rounds=True) not in recruitment.TERMINAL
            and not recruitment.round_stopped(hiring_round))


def _from_round(s: Any, round_id: int, *, stage: str | None = None, todo: Todo | None = None,
                mail: MailEvent | None = None) -> dict[str, Any]:
    hiring_round = s.get(RecruitmentRound, int(round_id))
    if hiring_round is None:
        raise KeyError(round_id)
    row = s.query(PrepSession).filter_by(round_id=hiring_round.id).order_by(PrepSession.id).first()
    if row is not None:
        return session_json(s, row)
    _, job = _job_of(s, hiring_round.application_id)
    todo = todo if todo is not None else _round_calendar(s, hiring_round.id)
    p = (todo.payload or {}) if todo is not None else {}
    mail = mail if mail is not None else _mail_of(s, p.get("message_id"))
    if mail is None:
        mail = s.query(MailEvent).filter_by(round_id=hiring_round.id).order_by(MailEvent.received_at, MailEvent.id).first()
    company, role = _names(job, todo)
    stage = stage or ROUND_STAGES.get(hiring_round.type, "other")
    category = "assessment" if stage in ("oa", "va") else "interview"
    g = guess(category, _texts(todo, mail) + [hiring_round.name or ""], role)
    components = sorted(set(g["components"]) | set(_STAGE_COMPONENTS.get(stage, [])), key=COMPONENTS.index)
    row = _add(s, key=f"round:{hiring_round.id}", round_id=hiring_round.id, application_id=hiring_round.application_id,
               todo_id=todo.id if todo is not None else None, message_id=mail.message_id if mail is not None else None,
               company=company, role=role, stage=stage, components=components, role_family=g["role_family"], level=g["level"])
    return session_json(s, row)


def _create(todo_id: Any, application_id: Any, stage: Any, manual: Any, message_id: Any, round_id: Any) -> dict[str, Any]:
    with db.session() as s:
        if manual:
            return _manual(s, manual)
        if round_id not in (None, ""):
            return _from_round(s, int(round_id), stage=stage or None)
        if application_id not in (None, ""):
            if not stage:
                raise ValueError("an application's session needs the stage of the round")
            a, job = _job_of(s, application_id)
            if a is None:
                raise KeyError(application_id)
            matching = [r for r in s.query(RecruitmentRound).filter_by(application_id=a.id)
                        if ROUND_STAGES.get(r.type) == stage]
            if len(matching) == 1:
                return _from_round(s, matching[0].id, stage=stage)
            if len(matching) > 1:
                raise ValueError("select the specific recruitment round")
            item = next((t for t in s.query(Todo).filter(Todo.kind == "followup", Todo.round_id.is_(None), Todo.status != "dismissed").order_by(Todo.id.desc())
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
            if m.round_id:
                return _from_round(s, m.round_id, stage=stage or None, mail=m)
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
    if t.round_id:
        return _from_round(s, t.round_id, stage=stage, todo=t)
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
     without answers or content - the current version of each, ``linked`` false; then the shared pieces of other
     sessions this session's plan links to, ``linked`` true: read-only here], attempts: [attempt_json, newest first; the score of a
     mock not finished hidden], practices: [{id, set_id, mode, state, position, started_at, finished_at, deadline_at,
     result}, newest first], failures: [the queued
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
        roots = _roots(s, row.id)
        artifacts = [{**artifact_json(a, root=roots.get(a.id)), "linked": False}
                     for a in s.query(PrepArtifact).filter_by(session_id=row.id, current=True).order_by(PrepArtifact.id)]
        own = list(artifacts)
        artifacts += [{**artifact_json(a, root=r), "linked": True} for r, a in linked_pieces(s, row).items()]
        practices = s.query(PrepPractice).filter_by(session_id=row.id).order_by(PrepPractice.id.desc()).all()
        unfinished_mocks = {p.id for p in practices if p.mode == "mock" and p.state != "finished"}
        attempts = [attempt_json(a, hide_score=a.practice_id in unfinished_mocks) for a in s.query(PrepAttempt).filter_by(session_id=row.id).order_by(PrepAttempt.id.desc())]
        session = session_json(s, row, has_work=bool(artifacts or attempts))
        out = {"session": session, "claims": claims, "sources": [source_json(x) for x in sources], "artifacts": artifacts, "attempts": attempts,
               "practices": [{k: v for k, v in practice_json(p).items() if k in PRACTICE_LIST} for p in practices],
               "failures": _failures(s, row.id, own)}
    out["experiences"] = _relevant(session)
    out["search"] = _search_state()
    return out


PRACTICE_LIST = ("id", "set_id", "mode", "state", "position", "started_at", "finished_at", "deadline_at", "result")


def _roots(s: Any, session_id: int) -> dict[int, int]:
    """{artifact id: the id of its first version} for every piece of a session (one query)."""
    before = {a: r for a, r in s.query(PrepArtifact.id, PrepArtifact.replaces_id).filter_by(session_id=session_id)}
    out: dict[int, int] = {}
    for aid in before:
        at, seen = aid, {aid}
        while before.get(at) and before[at] in before and before[at] not in seen:
            at = before[at]
            seen.add(at)
        out[aid] = at
    return out


_WORK = {"prep_generate": None, "prep_evaluate": "evaluate"}     # the queued work of a session whose failure the page says (its research says its own)


def _failures(s: Any, sid: int, artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The session's queued work that failed, for the page to say why and offer it again: for each piece of work (a
    task's kind and ref - the plan, a piece of a kind, a piece written again, an answer's feedback) its latest task,
    when that one failed; and the pieces a plan could not write (its result's ``failed``) while none of that kind and
    objective is there. A later run of the same work that succeeds - or is queued - takes it off: nothing is stored.

    [{task_id, what: "plan" | "artifact" | "regenerate" | "evaluate" | "piece" | "synthesize" | "convert", error, at, kind? (of the piece),
      objective?, artifact_id?, attempt_id?}], newest first. (A debrief's drafting says its failure in the debrief:
    experience.draft.error; the research in research.error.)"""
    attempt_ids = [a for (a,) in s.query(PrepAttempt.id).filter_by(session_id=sid)]
    art_ids = [a for (a,) in s.query(PrepArtifact.id).filter_by(session_id=sid)]
    refs = [f"prep_attempt:{a}" for a in attempt_ids] + [f"prep_artifact:{a}" for a in art_ids] + [f"prep_artifact:{a}:convert" for a in art_ids]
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
                if p.get("plan_item_id"):
                    item["plan_item_id"] = str(p["plan_item_id"])
            elif what in ("regenerate", "convert"):
                item["artifact_id"] = p.get("artifact_id")
            elif what == "evaluate":
                item["attempt_id"] = p.get("attempt_id")
            out.append(item)
        elif t.status == "done" and str(p.get("what") or "") == "plan":
            for f in (t.result or {}).get("failed") or []:
                if isinstance(f, dict) and (f.get("kind"), " ".join(str(f.get("objective") or "").split()).casefold()) not in have:
                    out.append({"task_id": t.id, "what": "piece", "error": str(f.get("error") or "")[:500], "at": at, "kind": str(f.get("kind") or ""),
                                "objective": str(f.get("objective") or ""), "plan_item_id": f.get("plan_item_id")})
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


UPDATABLE = ("budget_minutes", "notes", "stage", "components", "role_family", "level", "status", "plan", "company", "role", "due_at", "date_only", "languages")


def _activity(a: Any) -> dict[str, Any] | None:
    """A plan task's activity {type, artifact_id (the piece's root), component?, url?}; None when it has none."""
    if not isinstance(a, dict) or not a.get("type"):
        return None
    if a["type"] not in ACTIVITY_TYPES:
        raise ValueError(f"an activity is one of {', '.join(ACTIVITY_TYPES)}")
    try:
        art = int(a["artifact_id"]) if a.get("artifact_id") not in (None, "") else None
    except (TypeError, ValueError) as e:
        raise ValueError("the artifact_id of an activity is a number") from e
    out: dict[str, Any] = {"type": a["type"], "artifact_id": art}
    if a.get("component"):
        out["component"] = str(a["component"])[:40]
    url = str(a.get("url") or "").strip()
    if url:
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError("the address of an activity is an http(s) address")
        out["url"] = url[:2000]
    return out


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
        out.append({"id": str(p.get("id") or f"t{n + 1}")[:40], "title": str(p.get("title") or "")[:300], "summary": str(p.get("summary") or "")[:1000],
                    "why": str(p.get("why") or "")[:1000], "minutes": minutes, "artifact_id": art, "done": bool(p.get("done")),
                    "done_when": str(p.get("done_when") or "")[:500], "basis": str(p.get("basis") or "")[:40], "locked": bool(p.get("locked")),
                    "activity": _activity(p.get("activity"))})
    return out


def _languages(v: Any, was: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(v, dict) or set(v) - {"study", "practice"} or any(x not in LANGUAGES for x in v.values()):
        raise ValueError("languages is {study, practice}, each one of " + ", ".join(repr(x) for x in LANGUAGES))
    return {"study": "", "practice": "", **(was or {}), **v}


def update(session_id: int, **fields: Any) -> dict[str, Any]:
    """Change a session: budget_minutes (5..1440), notes, stage (STAGES), components (a list of COMPONENTS),
    role_family (ROLE_FAMILIES), level (LEVELS), status (active|to_review|done|archived), plan ([{id, title, summary,
    why, minutes, artifact_id, done, done_when, basis, locked, activity: {type, artifact_id, component?, url?}}]),
    languages ({study?, practice?}: prep.LANGUAGES); for a session without a calendar item also company, role, due_at ("YYYY-MM-DD" /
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
            elif k == "languages":
                row.languages = _languages(v, row.languages)
            elif k in ("company", "role"):
                if row.todo_id:
                    raise ValueError(f"the {k} of a calendar item's session is the posting's")
                setattr(row, k, " ".join(str(v or "").split())[:200])
            elif k in ("due_at", "date_only"):
                if row.todo_id:
                    raise ValueError("the date of a calendar item's session is the item's: move it on the calendar")
        if not (row.todo_id or row.round_id) and ("due_at" in fields or "date_only" in fields):
            if "due_at" in fields:
                row.due_at, whole = _date(fields["due_at"], fields.get("date_only"))
                row.date_only = whole
            else:
                row.date_only = bool(fields["date_only"])
        row.updated_at = now()
        s.flush()
        return session_json(s, row)


def set_manual_task(session_id: int, item_id: str, done: bool) -> dict[str, Any]:
    """Update one manual activity in the latest plan without replacing other tasks."""
    if type(done) is not bool:
        raise ValueError("done must be a boolean")
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        row = s.get(PrepSession, session_id)
        if row is None:
            raise KeyError(session_id)
        items = list(row.plan or [])
        index = next((i for i, item in enumerate(items) if isinstance(item, dict) and str(item.get("id")) == item_id), None)
        if index is None:
            raise KeyError(item_id)
        if resolve_activity(s, row, items[index])["type"] not in ("intel", "experience", "external", "custom"):
            raise ValueError("this task is marked complete by its activity")
        items[index] = {**items[index], "done": done}
        row.plan, row.updated_at = items, now()
        return {"done": done}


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
    from . import source_browser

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
            if t.ref in refs or t.ref.removesuffix(":convert") in refs or t.ref == f"prep:{sid}" or t.ref.startswith(f"prep:{sid}:"):
                t.status, t.error, t.finished_at = "cancelled", "the preparation was deleted", now()
        for card in s.query(Todo).filter(Todo.kind == "research_access", Todo.ref.startswith(f"prep:{sid}:source:"), Todo.status == "open"):
            source_browser.close(card.id)
            card.status, card.done_at = "dismissed", now()
        s.query(PrepExperience).filter(PrepExperience.id.in_(drafts)).delete(synchronize_session=False)
        s.query(PrepExperience).filter(PrepExperience.session_id == sid).update({"session_id": None}, synchronize_session=False)
        s.query(PrepAttempt).filter_by(session_id=sid).delete(synchronize_session=False)
        s.query(PrepPractice).filter_by(session_id=sid).delete(synchronize_session=False)
        s.query(PrepQuestion).filter_by(session_id=sid).delete(synchronize_session=False)      # (their sets go with the session's pieces)
        s.query(PrepClaim).filter_by(session_id=sid).delete(synchronize_session=False)
        s.query(PrepArtifact).filter_by(session_id=sid).delete(synchronize_session=False)
        s.query(PrepSource).filter_by(session_id=sid).delete(synchronize_session=False)
        s.delete(row)
    return {"deleted": True}


def for_todo(todo_id: int) -> dict[str, Any] | None:
    """The session of a calendar item (session_json), or None when it has none yet."""
    with db.session() as s:
        item = s.get(Todo, int(todo_id))
        if item is not None and item.round_id:
            row = s.query(PrepSession).filter_by(round_id=item.round_id).order_by(PrepSession.id).first()
            return session_json(s, row) if row is not None else None
        row = s.query(PrepSession).filter((PrepSession.todo_id == int(todo_id)) | (PrepSession.key == f"todo:{int(todo_id)}")).order_by(PrepSession.id).first()
        return session_json(s, row) if row is not None else None


def for_application(application_id: int) -> list[dict[str, Any]]:
    """An application's sessions (session_json each, oldest first) - for the application's page."""
    with db.session() as s:
        return [session_json(s, r) for r in s.query(PrepSession).filter_by(application_id=int(application_id)).order_by(PrepSession.id)]


# --- what to do next, and the plan ticked by the work itself ----------------------------------------------------------
AUTO_DONE = ("study", "motivation", "practice", "timed", "mock", "checklist")
ACTIVITY_CONTENT = {"study": ("knowledge_module", "interview_guide", "company_brief"), "motivation": ("company_brief",),
                    "practice": ("question_set",), "timed": ("question_set",), "mock": ("question_set",), "checklist": ("checklist",)}
TIMED_ACTIVITIES = ("timed", "mock")
LEGACY_ACTIVITIES = (
    ("story", r"\bstar (?:story|stories|cards?)\b|故事卡|r[ée]cits? star"),
    ("mock", r"\b(mock|timed|simulation)\b|计时|限时|模拟|chronom[ée]tr"),
    ("checklist", r"\bcheck[ -]?list\b|检查清单|liste de v[ée]rification"),
    ("motivation", r"\bwhy (?:join|work|this|our)|motivation|申请动机|为什么选择"),
    ("intel", r"评估规则|测评规则|面试流程|assessment (?:rules|format)|r[èe]gles de l.[ée]valuation"),
)
SOON = timedelta(hours=24)                                   # a round this close: what is to be checked comes first


def activity_of(item: dict[str, Any]) -> dict[str, Any]:
    """A plan task's activity; a task from before activities has none: with a piece, it is studying it; without, a task
    the applicant ticks."""
    a = item.get("activity") if isinstance(item.get("activity"), dict) else None
    if a and a.get("type") in ACTIVITY_TYPES:
        return a
    inferred = _title_activity(item)
    return {"type": inferred or ("study" if item.get("artifact_id") else "custom"), "artifact_id": item.get("artifact_id")}


def _title_activity(item: dict[str, Any]) -> str | None:
    title = str(item.get("title") or "").casefold()
    return next((kind for kind, pattern in LEGACY_ACTIVITIES if re.search(pattern, title)), None)


def compatible(kind: str, piece: dict[str, Any]) -> bool:
    if piece.get("ctype") not in ACTIVITY_CONTENT.get(kind, ()) or piece.get("schema_version") != 1:
        return False
    content = piece.get("content") or {}
    if piece["ctype"] == "question_set":
        return bool(content.get("question_keys")) and (kind not in TIMED_ACTIVITIES or bool((content.get("config") or {}).get("minutes")))
    if piece["ctype"] == "checklist":
        return bool(content.get("items"))
    return bool(content.get("sections") or (piece["ctype"] == "interview_guide" and content.get("format")))


def resolve_activity(s: Any, row: PrepSession, item: dict[str, Any]) -> dict[str, Any]:
    """Resolve older plan links to the current piece and verify the activity can be performed with it."""
    act = activity_of(item)
    kind = act["type"]
    ref = act.get("artifact_id") or item.get("artifact_id")
    a = s.get(PrepArtifact, int(ref)) if str(ref or "").isdigit() else None
    if a and not a.ctype and kind == "study" and (inferred := _title_activity(item)):
        kind, act = inferred, {**act, "type": inferred}
    required = ACTIVITY_CONTENT.get(kind)
    out = {k: v for k, v in act.items() if k not in ("legacy_artifact_id", "content_type")}
    out["artifact_id"] = None
    if not required:
        return out
    out["content_type"] = required[0]
    if a is None:
        return out
    cur = _current_of(s, a)
    root = root_of(cur)
    if cur.session_id != row.id and not cur.shared:
        return out
    if compatible(kind, {"ctype": cur.ctype, "schema_version": cur.schema_version, "content": cur.content}):
        return {**act, "artifact_id": root}
    if not cur.ctype and cur.session_id == row.id:
        from .materials import KIND_CTYPE

        if KIND_CTYPE.get(cur.kind) in required:
            out["legacy_artifact_id"] = cur.id
        if kind == "study" and KIND_CTYPE.get(cur.kind) in required:
            return {**act, "artifact_id": root}
    return out


def resolved_plan(s: Any, row: PrepSession) -> list[dict[str, Any]]:
    plan = []
    for p in row.plan or []:
        if not isinstance(p, dict):
            continue
        act = resolve_activity(s, row, p)
        if act["type"] != "custom" or p.get("activity"):
            p = {**p, "activity": act}
        plan.append(p)
    return plan


def next_action(s: Any, row: PrepSession, *, due: datetime | None = None, date_only: bool = False, at: datetime | None = None) -> dict[str, Any]:
    """The one thing to do next for a session, from plain rules (no model): {kind (prep.NEXT_KINDS), plan_item_id?,
    artifact_id?, minutes?, practice_id? (a practice of that set still going)}.

    done: the session was put away, or every task of its plan is done; review: the round is over; research: nothing is
    known yet and there is no plan; synthesize: there are claims and no summary of them, and no plan yet; plan: no plan; else the first task
    not done - a task to check something first when the round is less than a day away. A task the program cannot tick
    (intel, experience, external, custom) is kind "plan" with its id."""
    at = at or clock.now()
    if row.status in ("done", "archived"):
        return {"kind": "done"}
    if row.round_id and (hiring_round := s.get(RecruitmentRound, row.round_id)) is not None:
        if hiring_round.execution_status == "completed":
            reviewed = s.query(PrepExperience.id).filter(PrepExperience.session_id == row.id, PrepExperience.confirmed_at.isnot(None)).first()
            return {"kind": "done" if reviewed else "review"}
        if not _round_active(s, hiring_round):
            return {"kind": "done"}
        if _confirmation_due(_round_calendar(s, hiring_round.id, at), at):
            return {"kind": "confirm_completion"}
    if row.status == "to_review" or (not row.round_id and over(due, date_only, at)):
        return {"kind": "review"}
    has_claims = s.query(PrepClaim.id).filter_by(session_id=row.id).first() is not None
    plan = [p for p in (row.plan or []) if isinstance(p, dict)]
    if not has_claims and not plan and research_of(row)["state"] != "done":
        return {"kind": "research"}
    if not plan:
        return {"kind": "synthesize"} if has_claims and not (row.assessment or {}).get("made_at") else {"kind": "plan"}
    todo = [p for p in plan if not p.get("done")]
    if not todo:
        return {"kind": "done"}
    if due is not None and due - at <= SOON:
        todo = [p for p in todo if activity_of(p)["type"] == "checklist"] + [p for p in todo if activity_of(p)["type"] != "checklist"]
    item = todo[0]
    act = resolve_activity(s, row, item)
    kind = ("mock" if act["type"] in TIMED_ACTIVITIES else "study" if act["type"] == "motivation" else act["type"]) if act["type"] in AUTO_DONE else "plan"
    out: dict[str, Any] = {"kind": kind, "plan_item_id": item.get("id"), "artifact_id": act.get("artifact_id"),
                           "minutes": int(item.get("minutes") or 0)}
    if kind in ("practice", "mock") and out["artifact_id"]:
        going = s.query(PrepPractice.id).filter_by(session_id=row.id, set_id=int(out["artifact_id"]), state="active",
                                                    mode="mock" if kind == "mock" else "learning").order_by(PrepPractice.id.desc()).first()
        if going:
            out["practice_id"] = going[0]
    return out


def _met(s: Any, row: PrepSession, prog: dict[str, Any], act: dict[str, Any]) -> bool:
    root = act.get("artifact_id")
    if not root:
        return False
    if act["type"] in ("study", "motivation"):
        return bool((prog["study"].get(str(root)) or {}).get("done"))
    if act["type"] == "checklist":
        return bool(root) and bool((prog["checklists"].get(str(root)) or {}).get("done"))
    q = s.query(PrepPractice).filter_by(session_id=row.id, state="finished", set_id=int(root))
    from .questions import set_rows

    ids = {p.id for p in set_rows(s, _current_of(s, s.get(PrepArtifact, root)))}
    if act["type"] in TIMED_ACTIVITIES:
        return any(p.seconds_allowed and ids and ids <= set(p.question_ids or []) for p in q.filter_by(mode="mock"))
    return any(ids and ids <= set(p.question_ids or []) and (p.result or {}).get("answered") == (p.result or {}).get("total")
               for p in q.filter_by(mode="learning"))


def _sync(s: Any, row: PrepSession, root: int | None) -> bool:
    """Tick the tasks whose work is done (of the piece ``root``; None: every task). Never unticks: the applicant may
    have ticked or unticked a task by hand, and only new work is a reason to change it."""
    prog, plan, changed = progress_of(row), [], False
    for p in row.plan or []:
        if isinstance(p, dict) and not p.get("done"):
            act = resolve_activity(s, row, p)
            if act["type"] in AUTO_DONE and (root is None or act.get("artifact_id") == root) and _met(s, row, prog, act):
                p, changed = {**p, "done": True}, True
        plan.append(p)
    if changed:
        row.plan = plan
        row.updated_at = now()
    return changed


def sync_plan(session_id: int, root: int | None = None) -> list[dict[str, Any]]:
    """Tick the plan's tasks whose work is done (prep.ACTIVITY_TYPES: study - the module marked done; practice - a
    practice of the set finished with every question answered; mock - a mock finished; checklist - every required item
    checked). Called by the work itself (a section marked, a practice finished), never by opening a piece. Returns
    the plan. KeyError: no such session."""
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        _sync(s, row, root)
        return list(row.plan or [])


# --- typed pieces ------------------------------------------------------------------------------------------------------
TYPED = ("ctype", "schema_version", "summary", "objectives", "content", "minutes", "language", "component", "shared")
EDITABLE_TYPED = ("title", "summary", "objectives", "content")


def typed_fields(row: PrepArtifact) -> dict[str, Any]:
    """A piece's typed columns, for a new version that must keep them (materials._new_version copies only the others)."""
    return {k: getattr(row, k) for k in TYPED}


def scope(s: Any, session_id: int) -> tuple[set[int], set[str], set[int]]:
    """What a piece of this session may point at: (claim ids, question keys, roots of its pieces)."""
    claims = {c for (c,) in s.query(PrepClaim.id).filter_by(session_id=session_id)}
    keys = {k for (k,) in s.query(PrepQuestion.key).filter_by(session_id=session_id)}
    return claims, keys, set(_roots(s, session_id).values())


def _basis(v: Any, claims: set[int]) -> dict[str, Any]:
    v = v if isinstance(v, dict) else {}
    ids = [int(x) for x in v.get("claims") or [] if str(x).isdigit() and int(x) in claims]
    return {**v, "claims": list(dict.fromkeys(ids)), "materials": [str(m)[:80] for m in v.get("materials") or []][:20]}


def _typed(ctype: str, content: Any, s: Any, session_id: int, **meta: Any) -> tuple[dict[str, Any], list[str]]:
    """The columns of a typed piece, checked (content.validate_content)."""
    from . import content as C

    if ctype not in C.CTYPES or ctype == "legacy_document":
        raise ValueError(f"ctype is one of {', '.join(c for c in C.CTYPES if c != 'legacy_document')}")
    claims, keys, roots = scope(s, session_id)
    clean, problems = C.validate_content(ctype, content, claim_ids=claims, question_keys=keys, roots=roots)
    title = " ".join(str(meta.get("title") or "").split())[:300]
    if not title:
        raise ValueError("a piece needs a title")
    minutes = meta.get("minutes")
    lang = str(meta.get("language") or "")
    return {"ctype": ctype, "schema_version": 1, "title": title, "summary": C.strip_tokens(" ".join(str(meta.get("summary") or "").split())[:500], claims),
            "objectives": [x for x in (" ".join(str(o).split())[:300] for o in (meta.get("objectives") or [])[:12]) if x], "content": clean,
            "minutes": max(1, min(600, int(minutes))) if str(minutes or "").isdigit() and int(minutes) > 0 else None, "language": lang if lang in LANGUAGES else "",
            "component": C._slug(meta.get("component")), "shared": bool(meta.get("shared")), "basis": _basis(meta.get("basis"), claims), "body": "", "answers": ""}, problems


def add_content(session_id: int, ctype: str, *, title: str, summary: str = "", objectives: list[str] | tuple = (), content: dict[str, Any], minutes: int | None = None,
                component: str = "", language: str = "", shared: bool = False, basis: dict[str, Any] | None = None, replaces: int | None = None,
                by: str = "model") -> dict[str, Any]:
    """Store a typed piece (content.CTYPES but legacy_document): checked by content.validate_content against the
    session's claims, question keys and pieces. ``replaces``: a piece of this session this one is a new version of (it
    and its earlier versions stop being current; a plan task that pointed at it follows; the root stays). Returns
    artifact_json with ``content`` and ``problems`` (what the check dropped or changed). KeyError: no such session or
    piece; ValueError: an unknown ctype, no title, content that cannot be used, a piece of another session."""
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        fields, problems = _typed(ctype, content, s, row.id, title=title, summary=summary, objectives=objectives, minutes=minutes, component=component,
                                  language=language, shared=shared, basis=basis)
        a = _store(s, row.id, fields, replaces, by)
        return {**artifact_json(a, content=True), "problems": problems}


def _store(s: Any, session_id: int, fields: dict[str, Any], replaces: Any, by: str) -> PrepArtifact:
    if replaces in (None, ""):
        a = PrepArtifact(session_id=session_id, kind=fields["ctype"], version=1, replaces_id=None, current=True, by=by, **fields)
        s.add(a)
        s.flush()
        return a
    from .materials import _new_version

    old = s.get(PrepArtifact, int(replaces))
    if old is None:
        raise KeyError(replaces)
    if old.session_id != session_id:
        raise ValueError("that piece is of another preparation")
    if not old.current:
        raise ValueError("this piece was updated while the new version was being prepared")
    if not old.ctype:
        sess = s.get(PrepSession, session_id)
        plan = []
        for p in sess.plan or []:
            if isinstance(p, dict):
                act = resolve_activity(s, sess, p)
                if act.get("legacy_artifact_id") == old.id and fields["ctype"] in ACTIVITY_CONTENT.get(act["type"], ()):
                    p = {**p, "activity": {k: v for k, v in act.items() if k not in ("legacy_artifact_id", "content_type")}}
                    p["activity"]["artifact_id"] = root_of(old)
            plan.append(p)
        if plan != sess.plan:
            sess.plan = plan
    # (the family keeps its kind: a Markdown piece turned typed stays one family, with the same root)
    return _new_version(s, old, by=by, revealed_at=None, **fields)


def edit_content(artifact_id: int, **fields: Any) -> dict[str, Any]:
    """The applicant's edit of a typed piece: any of title, summary, objectives, content - checked as add_content
    checks it - as a new version by "user". Returns artifact_json with content and problems. KeyError: no such piece;
    ValueError: a Markdown piece (materials.edit), an unknown field, nothing to change, content that cannot be used."""
    unknown = set(fields) - set(EDITABLE_TYPED)
    if unknown:
        raise ValueError(f"cannot change {', '.join(sorted(unknown))}")
    if not fields:
        raise ValueError("nothing to change")
    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)
        if not row.ctype:
            raise ValueError("this piece is a Markdown document: change its title, body or answers")
        merged = {"title": row.title, "summary": row.summary, "objectives": row.objectives or [], "content": row.content or {}, "minutes": row.minutes,
                  "component": row.component, "language": row.language, "shared": row.shared, "basis": row.basis, **fields}
        new, problems = _typed(row.ctype, merged.pop("content"), s, row.session_id, **merged)
        a = _store(s, row.session_id, new, row.id, "user")
        return {**artifact_json(a, content=True), "problems": problems}


def _current_of(s: Any, row: PrepArtifact) -> PrepArtifact:
    from .materials import _family

    return next((r for r in reversed(_family(s, row)) if r.current), row)


# --- progress through a piece -------------------------------------------------------------------------------------------

def plan_roots(row: PrepSession) -> set[int]:
    """The roots of the pieces a session's plan links to (its tasks' activities)."""
    out = set()
    for p in row.plan or []:
        a = p.get("activity") if isinstance(p, dict) else None
        if isinstance(a, dict) and str(a.get("artifact_id") or "").isdigit():
            out.add(int(a["artifact_id"]))
    return out


def linked_pieces(s: Any, row: PrepSession) -> dict[int, PrepArtifact]:
    """{root: current version} of the shared pieces of other sessions this session's plan links to (the planner reuses
    general material instead of writing it again)."""
    out = {}
    for r in sorted(plan_roots(row)):
        a = s.get(PrepArtifact, r)
        if a is not None and a.session_id != row.id:
            cur = _current_of(s, a)
            if cur.shared:
                out[r] = cur
    return out


def planning_session(s: Any, a: PrepArtifact, session_id: Any = None) -> PrepSession:
    """The session a piece is worked through for: its own (``session_id`` omitted, or its own), or another session whose
    plan links to it while it is shared - progress, practices and answers are then that session's. KeyError: no such
    session; ValueError: the piece is neither of that session nor a shared piece its plan links to."""
    sid = a.session_id if session_id in (None, "") else int(session_id)
    sess = s.get(PrepSession, sid)
    if sess is None:
        raise KeyError(session_id)
    if sid != a.session_id:
        root = root_of(a)
        if not (_current_of(s, a).shared and root in plan_roots(sess)):
            raise ValueError("this piece is not one of this preparation's, nor shared and linked by its plan")
    return sess


def _piece(s: Any, artifact_id: int, session_id: Any = None) -> tuple[PrepArtifact, PrepSession, int]:
    a = s.get(PrepArtifact, int(artifact_id))
    if a is None:
        raise KeyError(artifact_id)
    sess = planning_session(s, a, session_id)
    return _current_of(s, a), sess, root_of(a)


def _stamp() -> str:
    return now().isoformat(timespec="seconds")


def study_progress(artifact_id: int, *, section_id: str | None = None, section_done: bool | None = None, done: bool | None = None,
                   session_id: int | None = None) -> dict[str, Any]:
    """Record how far a piece was studied: a section marked done (``section_done`` false: not done) and / or the piece
    marked done. Marking the last section done marks the piece done; the plan's study task of it is ticked
    (sync_plan). Opening a piece records nothing. Returns {root, progress: {sections, done, at}, plan}. KeyError: no
    such piece; ValueError: a section it does not have, nothing to record. ``session_id``: record it for that session
    (planning_session: a shared piece its plan links to)."""
    if section_id in (None, "") and done is None:
        raise ValueError("say which section, or whether the piece is done")
    with db.session() as s:
        a, sess, root = _piece(s, artifact_id, session_id)
        prog = progress_of(sess)
        rec = {"sections": [], "done": False, "at": None, **(prog["study"].get(str(root)) or {})}
        if section_id not in (None, ""):
            ids = [str(x.get("id")) for x in (a.content or {}).get("sections") or [] if isinstance(x, dict)]
            if str(section_id) not in ids:
                raise ValueError("this piece has no such section")
            on = True if section_done is None else bool(section_done)
            rec["sections"] = [x for x in rec["sections"] if x != str(section_id)] + ([str(section_id)] if on else [])
            if on and set(ids) <= set(rec["sections"]):
                rec["done"] = True
        if done is not None:
            rec["done"] = bool(done)
        rec["at"] = _stamp()
        sess.progress = {**prog, "study": {**prog["study"], str(root): rec}}
        _sync(s, sess, root)
        return {"root": root, "progress": rec, "plan": list(sess.plan or [])}


def checklist(artifact_id: int, *, item_id: str | None = None, checked: bool | None = None, add: str | None = None, remove: str | None = None,
              session_id: int | None = None) -> dict[str, Any]:
    """Tick or untick an item of a checklist, add an item of the applicant's own, or remove one they added. The
    checklist is done when every required item is ticked (every item, when none is required); each change of that is
    kept in its history; the plan's checklist task is ticked (sync_plan). Returns {root, progress: {checked, extra,
    done, history}, items: [the piece's items and the added ones, {id, text, required, claim_ids, group, own}], plan}.
    KeyError: no such piece; ValueError: not a checklist, an item it does not have, removing one of its own items.
    ``session_id``: as study_progress."""
    with db.session() as s:
        a, sess, root = _piece(s, artifact_id, session_id)
        if a.ctype != "checklist":
            raise ValueError("this piece is not a checklist")
        prog = progress_of(sess)
        rec = {"checked": [], "extra": [], "done": False, "history": [], **(prog["checklists"].get(str(root)) or {})}
        items = [i for i in (a.content or {}).get("items") or [] if isinstance(i, dict)]
        extra_ids = {str(x.get("id")) for x in rec["extra"]}
        if add not in (None, ""):
            text = " ".join(str(add).split())[:1000]
            rec["extra"] = [*rec["extra"], {"id": "x" + uuid.uuid4().hex[:8], "text": text}][:60]
        elif remove not in (None, ""):
            if str(remove) not in extra_ids:
                raise ValueError("only an item you added can be removed")
            rec["extra"] = [x for x in rec["extra"] if str(x.get("id")) != str(remove)]
            rec["checked"] = [x for x in rec["checked"] if x != str(remove)]
        elif item_id not in (None, ""):
            if str(item_id) not in {str(i.get("id")) for i in items} | extra_ids:
                raise ValueError("this checklist has no such item")
            on = True if checked is None else bool(checked)
            rec["checked"] = [x for x in rec["checked"] if x != str(item_id)] + ([str(item_id)] if on else [])
        else:
            raise ValueError("say which item to tick, or what to add or remove")
        need = [str(i["id"]) for i in items if i.get("required")] or [str(i.get("id")) for i in items] + [str(x["id"]) for x in rec["extra"]]
        done = all(x in rec["checked"] for x in need)
        if done != bool(rec["done"]):
            rec["history"] = [*rec["history"], {"at": _stamp(), "done": done}][-50:]
        rec["done"] = done
        sess.progress = {**prog, "checklists": {**prog["checklists"], str(root): rec}}
        _sync(s, sess, root)
        every = [{**i, "own": False} for i in items] + [{"id": x["id"], "text": x["text"], "required": False, "claim_ids": [], "group": "", "own": True} for x in rec["extra"]]
        return {"root": root, "progress": rec, "items": every, "plan": list(sess.plan or [])}


# --- one piece, as its page reads it -----------------------------------------------------------------------------------

def _cited_claims(s: Any, session_id: int, ids: list[int]) -> list[dict[str, Any]]:
    """The claims a piece cites, numbered 1..n in the order they first appear (the page shows [n], never an id): {id,
    n, statement, status (the applicant's correction wins), corrected, scope, said_on, verified, quote, source: {id, url, title, kind,
    read} | null}."""
    rows = {c.id: c for c in s.query(PrepClaim).filter(PrepClaim.session_id == session_id, PrepClaim.id.in_(ids))} if ids else {}
    out = []
    for cid in ids:
        c = rows.get(cid)
        if c is None:
            continue
        corr = c.correction or {}
        src = s.get(PrepSource, c.source_id) if c.source_id else None
        out.append({"id": c.id, "n": len(out) + 1, "statement": str(corr.get("statement") or c.statement or ""), "status": str(corr.get("status") or c.status),
                    "corrected": bool(corr), "scope": c.scope or "", "said_on": c.said_on or "", "verified": bool(c.verified), "quote": c.quote or "",
                    "source": {"id": src.id, "url": src.final_url or src.url, "title": src.title, "kind": src.kind, "read": src.read} if src is not None else None})
    return out


def artifact_detail(artifact_id: int, session_id: int | None = None, *, exact: bool = False) -> dict[str, Any]:
    """A piece as its own page reads it - by any id of its family (its root, an older version): the current version;
    ``exact``: that very version (an earlier one is read-only: ``artifact.current`` false - the versions drawer and
    an earlier version opened from it; a set's questions are then those its keys name, as they are now).
    {artifact (artifact_json of the current version, with content), requested_id (the id asked for), questions: [public questions of a
    question set, in its order], progress (the study record, or the checklist's; null before any), claims: [cited
    claims, numbered], session: {id, company, role, stage, due_at, date_only}}; ``artifact.linked``: read for another
    session (``session_id``: a shared piece its plan links to) - progress and session are then that session's, the
    claims the piece's own. Writes nothing. KeyError: no such piece; ValueError: see planning_session."""
    from . import content as C
    from .questions import set_rows

    with db.session() as s:
        a = s.get(PrepArtifact, int(artifact_id))
        if a is None:
            raise KeyError(artifact_id)
        sess = planning_session(s, a, session_id)
        if not exact:
            a = _current_of(s, a)       # (a root or an older version leads to the current one: artifact.id is that one, root the family)
        root = root_of(a)
        if a.ctype != "question_set":
            qs = []
        elif exact and not a.current:
            keys = [str(k) for k in (a.content or {}).get("question_keys") or []]
            rows = {q.key: q for q in s.query(PrepQuestion).filter(PrepQuestion.key.in_(keys), PrepQuestion.current.is_(True))} if keys else {}
            qs = [C.public_question(rows[k]) for k in keys if k in rows]
        else:
            qs = [C.public_question(q) for q in set_rows(s, a)]
        prog = progress_of(sess) if sess is not None else {"study": {}, "checklists": {}}
        rec = (prog["checklists"] if a.ctype == "checklist" else prog["study"]).get(str(root))
        ids = C.cited(a.content or {})
        for q in qs:
            C.cited([q["prompt"], q["payload"]], ids)
        due, date_only, _ = _when(s, sess) if sess is not None else (None, False, None)
        return {"artifact": {**artifact_json(a, content=True, root=root), "linked": sess.id != a.session_id}, "requested_id": int(artifact_id), "questions": qs, "progress": rec, "claims": _cited_claims(s, a.session_id, ids),
                "session": {"id": sess.id, "company": sess.company, "role": sess.role, "stage": sess.stage, "due_at": _iso(due), "date_only": date_only}
                if sess is not None else None}
