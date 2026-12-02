"""The debrief after a real round, kept as the applicant's experience for the next similar one.

The way it goes: after the round (from the check-in card, or the session's Review tab) a quick line or a detailed
form -> ``draft`` saves it unconfirmed and the route queues a prep_reflect task -> ``write_draft`` (the task) has the
model draft four parts (what happened / how it felt / what the employer said and where / advice for next time) -> the
applicant edits and ``confirm``s, ticking "reuse for later rounds". Only confirmed, reusable experiences are ever given
to a later session (``relevant``: same company first, then the same stage / role family). Deleting one, or un-ticking
reusable, removes it from every later use: ``relevant`` is the only way material and plans get experiences, and it
reads the table each time. Nothing here changes the application's real stage.

Shape: an experience is ``sessions.experience_json(row)`` - {id, session_id, application_id, company, role_family,
stage, topics, facts, feelings, employer_said, advice, draft, reusable, confirmed, confirmed_at, created_at}. ``draft``
is {"input": {text, mode, platform, topics, difficulty, helped, surprised}, "parts": {facts, feelings, employer_said,
advice, topics} | null (null until the model has drafted), "at": ISO | null (when the model drafted), "error": "" | str
(why the model's drafting failed)}. It is kept after confirming - the applicant's own first words stay readable beside
what they confirmed; it is never given to a later session (only the confirmed columns are).
``relevant`` adds ``why``: the list of what matched ("company", "stage", "role_family").
"""
from __future__ import annotations

import logging
import re
from typing import Any

from .. import db, llm, recruitment
from ..models import PrepExperience, PrepSession, RecruitmentRound, Task, now
from . import REFLECTION_MODES, ROLE_FAMILIES, STAGES, prompts
from .sessions import experience_json

log = logging.getLogger("autoapply.prep")

DRAFT_FIELDS = ("mode", "platform", "topics", "difficulty", "helped", "surprised")
PARTS = ("facts", "feelings", "employer_said", "advice")
CONFIRM_FIELDS = (*PARTS, "topics", "reusable")
UPDATE_FIELDS = (*CONFIRM_FIELDS, "company", "stage", "role_family")
MOST = 5            # experiences given to one session
TEXT_MAX = 20000


def _topics(v: Any) -> list[str]:
    if v in (None, ""):
        return []
    if isinstance(v, str):
        v = [x for x in re.split(r"[,;\n、，；]", v)]
    if not isinstance(v, list):
        raise ValueError("topics are a list of words")
    out: list[str] = []
    for x in v:
        t = " ".join(str(x or "").split())[:80]
        if t and t.casefold() not in {o.casefold() for o in out}:
            out.append(t)
    return out[:20]


def _text(v: Any, n: int = TEXT_MAX) -> str:
    if v is None:
        return ""
    if not isinstance(v, (str, int, float)):
        raise ValueError("a text field is a string")
    return str(v).strip()[:n]


def _norm_company(name: str) -> str:
    return re.sub(r"[^0-9a-zÀ-￿]+", "", str(name or "").casefold())


# --- the debrief, from the applicant's words to a confirmed experience ----------------------------------------------

def draft(session_id: int, text: str, **fields: Any) -> dict[str, Any]:
    """Save what the applicant wrote after the round as an unconfirmed experience of the session (company, role_family,
    stage and application from the session) - synchronous, from the route, which then queues write_draft as a
    prep_reflect task. ``fields``: mode ("quick" | "deep", default "quick"), platform, topics (list of str), difficulty,
    helped, surprised (str) - all optional. Returns experience_json (confirmed False, draft.parts null). KeyError: no
    such session; ValueError: empty text, an unknown mode or field."""
    unknown = set(fields) - set(DRAFT_FIELDS)
    if unknown:
        raise ValueError(f"not a field of a debrief: {', '.join(sorted(unknown))}")
    text = _text(text)
    if not text:
        raise ValueError("write what happened, a line is enough")
    mode = str(fields.get("mode") or "quick")
    if mode not in REFLECTION_MODES:
        raise ValueError(f"mode is one of {', '.join(REFLECTION_MODES)}")
    given = {"text": text, "mode": mode, "platform": _text(fields.get("platform"), 200), "topics": _topics(fields.get("topics")),
             "difficulty": _text(fields.get("difficulty"), 200), "helped": _text(fields.get("helped"), 4000), "surprised": _text(fields.get("surprised"), 4000)}
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        e = PrepExperience(session_id=row.id, application_id=row.application_id, company=row.company or "", role_family=row.role_family or "general",
                           stage=row.stage or "other", topics=list(given["topics"]), draft={"input": given, "parts": None, "at": None, "error": ""}, reusable=False)
        s.add(e)
        s.flush()
        return experience_json(e)


def _draft_prompt(e: PrepExperience, session: PrepSession | None) -> str:
    i = dict((e.draft or {}).get("input") or {})
    lines = ["# The round", f"Company: {e.company or 'unknown'}", f"Stage: {prompts.STAGE_WORDS.get(e.stage, e.stage)}"]
    if session is not None:
        lines.append(f"Role: {session.role or 'unknown'}")
    lines += ["", "# What the applicant wrote after it", str(i.get("text") or "")]
    for key, label in (("platform", "Platform (their words)"), ("difficulty", "How difficult (their words)"), ("helped", "What helped (their words)"),
                       ("surprised", "What surprised them (their words)")):
        if str(i.get(key) or "").strip():
            lines += ["", f"# {label}", str(i[key])]
    if i.get("topics"):
        lines += ["", "# Topics they named", ", ".join(i["topics"])]
    lines += ["", "# Language", "Write the parts in the language the applicant wrote in. Keep technical terms and quoted words as they are."]
    return "\n".join(lines)


DRAFT_SCHEMA = llm.obj({"facts": {"type": "string"}, "feelings": {"type": "string"}, "employer_said": {"type": "string"}, "advice": {"type": "string"},
                        "topics": {"type": "array", "items": {"type": "string"}}})


def write_draft(experience_id: int) -> dict[str, Any]:
    """The model's drafting (the body of a prep_reflect task): fills draft.parts from draft.input (and the session's
    round), without inventing what the applicant did not say. Does not confirm. Returns experience_json. KeyError: no
    such experience. When the model cannot be reached, draft.error says so and the error is raised (the task fails;
    the applicant's words stay saved and can be confirmed by hand)."""
    with db.session() as s:
        e = s.get(PrepExperience, int(experience_id))
        if e is None:
            raise KeyError(experience_id)
        if e.confirmed_at is not None or not (e.draft or {}).get("input"):
            return experience_json(e)       # confirmed meanwhile (or nothing to draft from): the applicant's version stands
        session = s.get(PrepSession, e.session_id) if e.session_id else None
        prompt = _draft_prompt(e, session)
    try:
        got = llm.json(prompt, DRAFT_SCHEMA, system=prompts.DEBRIEF_SYSTEM, small=True, max_tokens=4000)
    except Exception as err:
        with db.session() as s:
            e = s.get(PrepExperience, int(experience_id))
            if e is not None and e.draft is not None:
                e.draft = {**e.draft, "error": f"{type(err).__name__}: {err}"[:300]}
        raise
    got = got if isinstance(got, dict) else {}
    parts = {k: _text(got.get(k)) for k in PARTS}
    parts["topics"] = _topics(got.get("topics") if isinstance(got.get("topics"), list) else [])
    with db.session() as s:
        e = s.get(PrepExperience, int(experience_id))
        if e is None:
            raise KeyError(experience_id)
        if e.confirmed_at is None and e.draft is not None:
            e.draft = {**e.draft, "parts": parts, "at": now().isoformat(timespec="seconds"), "error": ""}
        return experience_json(e)


def _apply(e: PrepExperience, fields: dict[str, Any]) -> None:
    for k, v in fields.items():
        if k in PARTS:
            setattr(e, k, _text(v))
        elif k == "topics":
            e.topics = _topics(v)
        elif k == "reusable":
            e.reusable = bool(v)
        elif k == "company":
            e.company = " ".join(str(v or "").split())[:200]
        elif k in ("stage", "role_family"):
            allowed = STAGES if k == "stage" else ROLE_FAMILIES
            if v not in allowed:
                raise ValueError(f"unknown {k} {v}")
            setattr(e, k, v)


def confirm(experience_id: int, **fields: Any) -> dict[str, Any]:
    """The applicant confirms the experience as they edited it: ``fields`` facts, feelings, employer_said, advice (str),
    topics (list of str), reusable (bool). A part not sent is taken from the model's draft when there is one, else it
    stays as it is. Sets confirmed_at (again, when it is confirmed a second time). Returns experience_json. KeyError: no
    such experience; ValueError: an unknown field, or nothing at all to keep."""
    unknown = set(fields) - set(CONFIRM_FIELDS)
    if unknown:
        raise ValueError(f"cannot confirm {', '.join(sorted(unknown))}")
    with db.session() as s:
        e = s.get(PrepExperience, int(experience_id))
        if e is None:
            raise KeyError(experience_id)
        parts = dict(((e.draft or {}).get("parts")) or {})
        filled = {k: parts[k] for k in (*PARTS, "topics") if k not in fields and parts.get(k) and not getattr(e, k)}
        _apply(e, {**filled, **fields})
        if not any((getattr(e, k) or "").strip() for k in PARTS):
            # (a quick line confirmed before the model drafted it: the applicant's own words are what happened)
            text = str(((e.draft or {}).get("input") or {}).get("text") or "").strip()
            if not text:
                raise ValueError("an experience needs at least what happened")
            e.facts = text[:TEXT_MAX]
        first_confirmation = e.confirmed_at is None
        e.confirmed_at = now()
        if first_confirmation and e.session_id:
            session = s.get(PrepSession, e.session_id)
            hiring_round = s.get(RecruitmentRound, session.round_id) if session is not None and session.round_id else None
            if hiring_round is not None:
                recruitment.audit(s, hiring_round, "retrospective_recorded", source="user", at=e.confirmed_at,
                                  after={"session_id": session.id, "experience_id": e.id})
        return experience_json(e)


def update(experience_id: int, **fields: Any) -> dict[str, Any]:
    """Change an experience: facts, feelings, employer_said, advice (str), topics (list of str), reusable (bool),
    company, stage, role_family. Does not confirm one that is not confirmed. Returns experience_json. KeyError: no such
    experience; ValueError: an unknown field or a value out of its list."""
    unknown = set(fields) - set(UPDATE_FIELDS)
    if unknown:
        raise ValueError(f"cannot change {', '.join(sorted(unknown))}")
    with db.session() as s:
        e = s.get(PrepExperience, int(experience_id))
        if e is None:
            raise KeyError(experience_id)
        _apply(e, fields)
        return experience_json(e)


def delete(experience_id: int) -> dict[str, Any]:
    """Delete an experience (it is out of every later use at once; its drafting, if still queued, is called off).
    Returns {"deleted": True}. KeyError: no such experience."""
    with db.session() as s:
        e = s.get(PrepExperience, int(experience_id))
        if e is None:
            raise KeyError(experience_id)
        for t in s.query(Task).filter(Task.kind == "prep_reflect", Task.ref == f"prep_experience:{e.id}", Task.status.in_(("queued", "held", "waiting_human"))):
            t.status, t.error, t.finished_at = "cancelled", "the experience was deleted", now()
        s.delete(e)
    return {"deleted": True}


# --- finding them --------------------------------------------------------------------------------------------------

def _haystack(e: PrepExperience) -> str:
    i = ((e.draft or {}).get("input") or {}) if e.confirmed_at is None else {}
    return " \n".join([e.facts or "", e.feelings or "", e.employer_said or "", e.advice or "", " ".join(e.topics or []), e.company or "", str(i.get("text") or "")]).casefold()


def find(company: str = "", stage: str = "", role_family: str = "", q: str = "") -> list[dict[str, Any]]:
    """The applicant's experiences ("My experiences"), confirmed and unconfirmed, newest first, filtered: company
    (case-insensitive part of the name), stage, role_family (exact), q (every word in facts / feelings / employer_said
    / advice / topics / company - and, for one not confirmed yet, the words the applicant wrote). Returns
    [experience_json]."""
    words = [w.casefold() for w in str(q or "").split() if w]
    company = str(company or "").strip().casefold()
    out = []
    with db.session() as s:
        for e in s.query(PrepExperience).order_by(PrepExperience.created_at.desc(), PrepExperience.id.desc()):
            if company and company not in (e.company or "").casefold():
                continue
            if stage and e.stage != stage:
                continue
            if role_family and e.role_family != role_family:
                continue
            if words:
                hay = _haystack(e)
                if not all(w in hay for w in words):
                    continue
            out.append(experience_json(e))
    return out


def relevant(session: dict[str, Any]) -> list[dict[str, Any]]:
    """The confirmed, reusable experiences to show to (and give the model for) a session: ``session`` is a
    sessions.session_json dict (company, stage, role_family, id are used). Same company first, then the same stage,
    then the same role family (newest first within each); not the ones written in this session; at most 5. An
    experience that matches none of the three is not given. Returns [experience_json + why: ["company" | "stage" |
    "role_family", ...] - what matched]."""
    sid = session.get("id")
    company = _norm_company(str(session.get("company") or ""))
    stage, family = str(session.get("stage") or ""), str(session.get("role_family") or "")
    ranked: list[tuple[int, Any, int, dict[str, Any]]] = []
    with db.session() as s:
        rows = (s.query(PrepExperience).filter(PrepExperience.confirmed_at.isnot(None), PrepExperience.reusable.is_(True))
                .order_by(PrepExperience.confirmed_at.desc(), PrepExperience.id.desc()).all())
        for n, e in enumerate(rows):
            if sid is not None and e.session_id == sid:
                continue
            why = []
            if company and _norm_company(e.company) == company:
                why.append("company")
            if stage and stage != "other" and e.stage == stage:
                why.append("stage")
            if family and family != "general" and e.role_family == family:
                why.append("role_family")
            if not why:
                continue
            tier = 0 if "company" in why else 1 if "stage" in why else 2
            ranked.append((tier, -len(why), n, {**experience_json(e), "why": why}))
    ranked.sort(key=lambda x: (x[0], x[1], x[2]))
    return [x[3] for x in ranked[:MOST]]
