"""Practice: the applicant's answers to practice questions (text, optionally timed; a VA question practised as timed
text or recorded elsewhere), and the feedback on them - and practice runs through a question set of the bank
(questions.py): learning or a timed mock, at the end of this module.

Shape: an attempt is ``sessions.attempt_json(row)`` - {id, session_id, artifact_id, question, mode, seconds_allowed,
seconds_used, answer, started_at, submitted_at, evaluation, evaluations}. An evaluation is {by: "model" | "self", at:
"YYYY-MM-DDTHH:MM:SS+00:00", summary: str, items: [{point, quote, feedback}], limits: str} - one by the model also has
``rubric`` (technical | behavioural | deep_dive | design_case | va: the points it judged by). Per point, a quote from the
applicant's own answer ("" and feedback "not shown" when the answer does not cover it): a quote the program does not
find in the answer is emptied - the feedback stays, the quote is not shown as theirs. ``limits`` says it is the
model's judgement and what it could not judge. A re-evaluation is added to ``evaluations`` (newest last) and becomes
``evaluation``; the earlier ones are kept.

A VA question practised by recording elsewhere may be saved without text (mode "va", answer ""): there is nothing for
the model to read, so ``evaluate`` makes no call and adds nothing - it returns the attempt with ``skipped:
"no_answer"`` - and the applicant's own assessment (``self_assess``) is the feedback.

Nothing here changes the application's real stage.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import db, knowledge, llm
from ..models import PrepArtifact, PrepAttempt, PrepPractice, PrepQuestion, PrepSession, now
from . import ATTEMPT_MODES, PRACTICE_MODES, prompts, ref_attempt
from . import content as C
from .sessions import attempt_json, planning_session, practice_json

log = logging.getLogger("autoapply.prep")

FIELDS = ("question", "answer", "mode", "artifact_id", "seconds_allowed", "seconds_used", "started_at")
ANSWER_MAX = 30000


def _seconds(v: Any, name: str) -> int | None:
    if v in (None, ""):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{name} is a number of seconds") from e
    if n < 0 or n > 24 * 3600:
        raise ValueError(f"{name} is between 0 and 86400")
    return n


def submit(session_id: int, **fields: Any) -> dict[str, Any]:
    """Save a practice answer (synchronous, from the route; the route then queues its evaluation as a prep_evaluate
    task). ``fields``: question (str, needed), answer (str, needed - may be short; may be empty only for mode "va": an
    answer recorded elsewhere), mode ("text" | "timed" | "va", default "text"), artifact_id (int, optional - must be of
    this session), seconds_allowed, seconds_used (int, optional), started_at (ISO, optional). submitted_at is now. The
    answer is saved whether the model can be reached or not. Returns attempt_json (evaluation null). KeyError: no such
    session (or artifact); ValueError: no question or answer, an unknown mode, an artifact of another session, a field
    not listed."""
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise ValueError(f"not a field of a practice answer: {', '.join(sorted(unknown))}")
    question = str(fields.get("question") or "").strip()[:8000]
    answer = str(fields.get("answer") or "").strip()[:ANSWER_MAX]
    mode = str(fields.get("mode") or "text")
    if mode not in ATTEMPT_MODES:
        raise ValueError(f"mode is one of {', '.join(ATTEMPT_MODES)}")
    if not question:
        raise ValueError("the question is needed")
    if not answer and mode != "va":
        raise ValueError("the answer is needed")
    allowed, used = _seconds(fields.get("seconds_allowed"), "seconds_allowed"), _seconds(fields.get("seconds_used"), "seconds_used")
    started = None
    if fields.get("started_at") not in (None, ""):
        try:
            started = datetime.fromisoformat(str(fields["started_at"]).replace("Z", "+00:00"))
        except ValueError as e:
            raise ValueError("started_at is a date and time (ISO)") from e
        if started.tzinfo is not None:      # (kept in UTC without a zone, as submitted_at)
            started = started.astimezone(timezone.utc).replace(tzinfo=None)
    with db.session() as s:
        row = s.get(PrepSession, int(session_id))
        if row is None:
            raise KeyError(session_id)
        art = None
        if fields.get("artifact_id") not in (None, ""):
            try:
                art = s.get(PrepArtifact, int(fields["artifact_id"]))
            except (TypeError, ValueError) as e:
                raise ValueError("artifact_id is a number") from e
            if art is None:
                raise KeyError(fields["artifact_id"])
            if art.session_id != row.id:
                raise ValueError("that piece of material is of another preparation")
        a = PrepAttempt(session_id=row.id, artifact_id=art.id if art is not None else None, question=question, mode=mode, seconds_allowed=allowed, seconds_used=used,
                        answer=answer, started_at=started, submitted_at=now().replace(tzinfo=None), evaluation=None, evaluations=[])
        s.add(a)
        s.flush()
        return attempt_json(a)


# --- the model's feedback ----------------------------------------------------------------------------------------------

_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"', "«": '"', "»": '"',
                         "「": '"', "」": '"', "–": "-", "—": "-", " ": " "})


def _plain(text: str) -> str:
    return " ".join(str(text or "").translate(_QUOTES).split()).casefold()


def quoted(quote: str, answer: str) -> bool:
    """Is ``quote`` copied from ``answer``? (spaces, quote marks and case aside; a quote cut with "..." is looked for
    part by part, in order)"""
    q = _plain(quote).strip(" \"'")
    if not q:
        return False
    hay, at = _plain(answer), 0
    for part in re.split(r"\s*(?:\.\.\.|…)\s*", q):
        part = part.strip(" \"'")
        if not part:
            continue
        found = hay.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


def _rubric_hint(mode: str, artifact_kind: str, stage: str, components: list[str]) -> str:
    """The rubric the program suggests (the model may choose another that fits the question better)."""
    if mode == "va" or artifact_kind == "va_guide" or stage == "va":
        return "va"
    if artifact_kind == "deep_dive" or stage == "portfolio":
        return "deep_dive"
    if stage in ("system_design", "case") or set(components) & {"system_design", "case"} and stage not in ("behavioral",):
        return "design_case"
    if stage in ("behavioral", "screen", "manager") or artifact_kind in ("ask_back",):
        return "behavioural"
    return "technical"


EVAL_SCHEMA = llm.obj({"rubric": {"type": "string", "enum": list(prompts.RUBRICS)}, "summary": {"type": "string"},
                       "items": {"type": "array", "items": llm.obj({"point": {"type": "string"}, "quote": {"type": "string"}, "feedback": {"type": "string"}})},
                       "limits": {"type": "string"}})


_QTYPE_RUBRIC = {"video": "va", "behavioral": "behavioural", "project_deep_dive": "deep_dive", "system_design": "design_case", "case": "design_case"}


def _bank_question(q: PrepQuestion) -> list[str]:
    """A bank question as the model reads it: the question as the applicant saw it, and its solution's points as the
    rubric (the model judges by them and does not quote them)."""
    out = ["", f"# The question ({q.qtype})", q.prompt or q.title or "", "", "## What the applicant was shown with it", json.dumps(q.payload or {}, ensure_ascii=False)[:8000],
           "", "# The reference solution / the points of a good answer (for you; judge the applicant's answer by them, do not quote this)",
           json.dumps(q.solution or {}, ensure_ascii=False)[:8000]]
    if q.qtype in C.REVIEWED:
        out += ["", "Nothing ran this code or query: judge it by reading it, and say in limits that it was not executed."]
    return out


def _prompt(a: PrepAttempt, art: PrepArtifact | None, sess: PrepSession | None, hint: str, q: PrepQuestion | None = None) -> str:
    out = ["# The round"]
    if sess is not None:
        out += [f"{sess.company or 'unknown company'} - {sess.role or 'unknown role'}; stage: {prompts.STAGE_WORDS.get(sess.stage, sess.stage)}; level: {sess.level}; "
                f"role family: {sess.role_family}"]
    if q is not None:
        out += _bank_question(q)
        art = None          # (the set's own text adds nothing to the question)
    else:
        out += ["", "# The question", a.question or ""]
    if art is not None:
        out += ["", f"# The practice material it came from ({art.kind}: {art.title})", (art.body or "")[:6000]]
        if (art.answers or "").strip():
            out += ["", "# The reference solution / outline (for you; judge the applicant's answer, do not quote this)", (art.answers or "")[:6000]]
    timing = f"mode: {a.mode}"
    if a.seconds_allowed is not None:
        timing += f"; time allowed: {a.seconds_allowed} s"
    if a.seconds_used is not None:
        timing += f"; time used: {a.seconds_used} s" + (" (over the time allowed)" if a.seconds_allowed is not None and a.seconds_used > a.seconds_allowed else "")
    out += ["", "# How it was answered", timing]
    if hint in ("behavioural", "deep_dive", "va"):
        stories, profile = knowledge.stories(), knowledge.read("profile")
        out += ["", "# The applicant's own material (to judge whether the facts in the answer are supported)",
                ("## Profile\n" + profile[:6000] if not knowledge.blank(profile) else "") + ("\n## Stories\n" + stories[:8000] if stories else "")]
    out += ["", "# The applicant's answer", a.answer or "", "", "# Rubrics",
            *[f"- {k}: {'; '.join(v)}" for k, v in prompts.RUBRICS.items()], f"The program suggests: {hint}.", "", "# Language", prompts.language()]
    return "\n".join(out)


def evaluate(attempt_id: int) -> dict[str, Any]:
    """Evaluate an answer with the model (the body of a prep_evaluate task): adds an evaluation by "model" {by, at,
    rubric, summary, items, limits}; a quote not found in the answer is emptied. Returns attempt_json with the new
    evaluation - or, for an attempt with no text (a VA answer recorded elsewhere), attempt_json with ``skipped:
    "no_answer"`` and nothing added (no model call). KeyError: no such attempt. The model's failure is raised (the answer
    stays saved; a later evaluation can be asked for)."""
    with db.session() as s:
        a = s.get(PrepAttempt, int(attempt_id))
        if a is None:
            raise KeyError(attempt_id)
        if not (a.answer or "").strip():
            return {**attempt_json(a), "skipped": "no_answer"}
        art = s.get(PrepArtifact, a.artifact_id) if a.artifact_id else None
        sess = s.get(PrepSession, a.session_id)
        q = s.get(PrepQuestion, a.question_id) if a.question_id else None
        hint = _rubric_hint(a.mode, art.kind if art is not None else "", sess.stage if sess is not None else "", list(sess.components or []) if sess is not None else [])
        if q is not None:
            hint = _QTYPE_RUBRIC.get(q.qtype, "technical")
        prompt, answer = _prompt(a, art, sess, hint, q), a.answer or ""
        reviewed = q is not None and q.qtype in C.REVIEWED
    got = llm.json(prompt, EVAL_SCHEMA, system=prompts.EVAL_SYSTEM, max_tokens=6000)
    got = got if isinstance(got, dict) else {}
    items = []
    for it in got.get("items") or []:
        if not isinstance(it, dict) or not str(it.get("point") or "").strip():
            continue
        quote = str(it.get("quote") or "").strip()
        if quote and not quoted(quote, answer):
            log.info("attempt %s: a quote that is not in the answer was emptied", attempt_id)
            quote = ""
        items.append({"point": str(it["point"]).strip()[:300], "quote": quote[:1500], "feedback": str(it.get("feedback") or "").strip()[:3000]})
    rubric = str(got.get("rubric") or hint)
    evaluation = {"by": "model", "at": now().isoformat(timespec="seconds"), "rubric": rubric if rubric in prompts.RUBRICS else hint,
                  "summary": str(got.get("summary") or "").strip()[:4000], "items": items, "limits": str(got.get("limits") or "").strip()[:2000]}
    if reviewed:
        evaluation["executed"] = False         # (the model read the code; nothing ran it)
    return _add(attempt_id, evaluation)


def _add(attempt_id: int, evaluation: dict[str, Any]) -> dict[str, Any]:
    with db.session() as s:
        a = s.get(PrepAttempt, int(attempt_id))
        if a is None:
            raise KeyError(attempt_id)         # (deleted while it was being judged)
        a.evaluations = [*(a.evaluations or []), evaluation]
        a.evaluation = evaluation
        return attempt_json(a)


def self_assess(attempt_id: int, summary: str) -> dict[str, Any]:
    """The applicant's own assessment of an answer: adds an evaluation {by: "self", at, summary, items: [], limits: ""}.
    Returns attempt_json. KeyError: no such attempt; ValueError: an empty summary."""
    summary = str(summary or "").strip()[:4000]
    if not summary:
        raise ValueError("write a line on how it went")
    with db.session() as s:
        if s.get(PrepAttempt, int(attempt_id)) is None:
            raise KeyError(attempt_id)
    return _add(attempt_id, {"by": "self", "at": now().isoformat(timespec="seconds"), "summary": summary, "items": [], "limits": ""})


# --- practice runs through a question set --------------------------------------------------------------------------------
# A practice (PrepPractice) freezes the exact question ids at its start: a question changed later does not change what
# was asked. Learning: each answer is scored (choice types) or queued for the model's feedback (the rest) at once, and
# its solution shows. Mock: timed when the set or the applicant gives minutes; nothing shows - no solution, no score, no
# feedback - until it is finished, and then the open answers are queued for feedback. Every answer is saved before any
# model is asked anything.

DRAFT_MAX = 60000          # characters of one draft (a response not submitted yet)


def _practice(s: Any, practice_id: int) -> PrepPractice:
    p = s.get(PrepPractice, int(practice_id))
    if p is None:
        raise KeyError(practice_id)
    return p


def _utcnow() -> datetime:
    return now().replace(tzinfo=None)


def _time_up(p: PrepPractice) -> bool:
    return p.mode == "mock" and p.deadline_at is not None and _utcnow() > p.deadline_at


def start(set_id: int, mode: str = "learning", *, question_ids: list[int] | None = None, minutes: int | None = None, fresh: bool = False,
          session_id: int | None = None) -> dict[str, Any]:
    """Start a practice of a question set (``set_id``: any version of it), or give the one still going of the same set
    and mode (unless ``fresh``: that one is abandoned and a new one starts). ``question_ids``: the exact questions to
    redo (an earlier practice's wrong ones) - they must be of this set; else the set's current questions in order.
    ``minutes``: the time of a mock (else the set's config.minutes, else the questions' minutes added up; none: not
    timed). ``session_id``: practise it for that session (a shared set its plan links to: sessions.planning_session) -
    the practice, its answers and its plan task are that session's. Returns practice_json. KeyError: no such set; ValueError: an unknown mode, not a question set, a question of
    another set, a set without questions."""
    from .questions import _set, set_rows

    if mode not in PRACTICE_MODES:
        raise ValueError(f"mode is one of {', '.join(PRACTICE_MODES)}")
    with db.session() as s:
        cur, root = _set(s, set_id)
        sid = planning_session(s, cur, session_id).id
        q = s.query(PrepPractice).filter_by(session_id=sid, set_id=root, mode=mode, state="active").order_by(PrepPractice.id.desc())
        if not fresh and not question_ids:
            going = q.first()
            if going is not None:
                return practice_json(going)
        for old in q.all() if fresh else []:
            old.state = "abandoned"
        rows = set_rows(s, cur)
        if question_ids:
            ids = [int(x) for x in dict.fromkeys(question_ids)]
            mine = {r.id: r for r in s.query(PrepQuestion).filter(PrepQuestion.id.in_(ids))}
            if any(i not in mine or mine[i].set_id != root for i in ids):
                raise ValueError("a question to redo is not of this set")
            rows = [mine[i] for i in ids]
        if not rows:
            raise ValueError("this set has no questions")
        seconds = None
        if mode == "mock":
            m = minutes if minutes not in (None, "") else (cur.content or {}).get("config", {}).get("minutes") or sum(r.minutes or 0 for r in rows) or None
            try:
                seconds = max(60, min(600 * 60, int(m) * 60)) if m else None
            except (TypeError, ValueError) as e:
                raise ValueError("minutes is a number") from e
        at = _utcnow()
        p = PrepPractice(session_id=sid, set_id=root, mode=mode, question_ids=[r.id for r in rows], state="active", position=0, drafts={}, flags=[],
                         seconds_allowed=seconds, started_at=at, deadline_at=at + timedelta(seconds=seconds) if seconds else None)
        s.add(p)
        s.flush()
        return practice_json(p)


def _latest(s: Any, practice_id: int) -> dict[int, PrepAttempt]:
    out: dict[int, PrepAttempt] = {}
    for a in s.query(PrepAttempt).filter_by(practice_id=practice_id, kind="question").order_by(PrepAttempt.id):
        out[a.question_id] = a
    return out


def _evaluating(s: Any, attempt_ids: list[int]) -> dict[int, int]:
    """{attempt id: the id of its feedback task still queued or running}."""
    from ..models import Task

    if not attempt_ids:
        return {}
    refs = {ref_attempt(a): a for a in attempt_ids}
    return {refs[t.ref]: t.id for t in s.query(Task).filter(Task.kind == "prep_evaluate", Task.ref.in_(list(refs)), Task.status.in_(("queued", "running")))}


def shows_solutions(p: PrepPractice, answered: set[int]) -> set[int]:
    """The questions whose solutions a practice may show: learning - those answered in it; a mock - all of them once
    it is finished, none before."""
    if p.mode == "mock":
        return set(p.question_ids or []) if p.state == "finished" else set()
    return set(answered)


def get(practice_id: int) -> dict[str, Any]:
    """A practice as its page reads it: {practice, set: {id (its current version), root, title, intro, config,
    session_id} (null when the set was deleted), questions: [public, in the practice's order], attempts: {qid: the latest attempt (+ evaluating_task)},
    solutions: {qid: solution} (only what shows_solutions allows), assist: {qid: [{action, text, at}]} (none in a mock
    not finished), history:
    [the set's other practices, newest first]}. KeyError: no such practice."""
    from .questions import _set

    with db.session() as s:
        p = _practice(s, practice_id)
        try:
            cur, root = _set(s, p.set_id)
        except KeyError:
            cur, root = None, p.set_id        # (the set was deleted: the practice and its answers stay readable)
        rows = {q.id: q for q in s.query(PrepQuestion).filter(PrepQuestion.id.in_(p.question_ids or []))}
        qs = [rows[i] for i in p.question_ids or [] if i in rows]
        latest = _latest(s, p.id)
        hide = p.mode == "mock" and p.state != "finished"
        busy = _evaluating(s, [a.id for a in latest.values()])
        attempts = {str(q): {**attempt_json(a, hide_score=hide), "evaluating_task": busy.get(a.id)} for q, a in latest.items()}
        show = shows_solutions(p, set(latest))
        sess = s.get(PrepSession, p.session_id)
        # (a hint or an explanation is help, and a mock gives none until it is finished - the same rule as its solutions)
        notes = ((sess.progress or {}).get("assist") or {}) if sess is not None and not hide else {}
        history = [practice_json(x) for x in s.query(PrepPractice).filter(PrepPractice.set_id == root, PrepPractice.id != p.id).order_by(PrepPractice.id.desc())]
        return {"practice": practice_json(p),
                "set": {"id": cur.id, "root": root, "title": cur.title, "intro": (cur.content or {}).get("intro") or "", "config": (cur.content or {}).get("config") or {},
                        "session_id": cur.session_id} if cur is not None else None,
                "questions": [C.public_question(q) for q in qs], "attempts": attempts,
                "solutions": {str(q.id): dict(q.solution or {}) for q in qs if q.id in show},
                "assist": {str(q.id): list(notes.get(q.key) or []) for q in qs if notes.get(q.key)}, "history": history}


def autosave(practice_id: int, *, position: Any = None, drafts: Any = None, flags: Any = None) -> dict[str, Any]:
    """Keep where the applicant is in a practice: ``position`` (the index of the question shown), ``drafts`` ({qid:
    response not submitted}, merged into those kept; null removes one), ``flags`` (the qids marked to come back to).
    A practice no longer going keeps what it had (an autosave arriving late is not an error). Returns practice_json.
    KeyError: no such practice; ValueError: a value of the wrong shape."""
    with db.session() as s:
        p = _practice(s, practice_id)
        if p.state != "active":
            return practice_json(p)
        if _time_up(p):
            drafts = None       # (a mock's drafts are final at its deadline: finish takes them as answers, so none may come after it)
        ids = [int(x) for x in p.question_ids or []]
        if position is not None:
            try:
                p.position = max(0, min(len(ids) - 1, int(position)))
            except (TypeError, ValueError) as e:
                raise ValueError("position is a number") from e
        if drafts is not None:
            if not isinstance(drafts, dict):
                raise ValueError("drafts is {question id: response}")
            kept = dict(p.drafts or {})
            for k, v in drafts.items():
                if not str(k).isdigit() or int(k) not in ids:
                    continue
                if v is None:
                    kept.pop(str(k), None)
                elif len(json.dumps(v, ensure_ascii=False)) <= DRAFT_MAX:
                    kept[str(k)] = v
            p.drafts = kept
        if flags is not None:
            if not isinstance(flags, list):
                raise ValueError("flags is a list of question ids")
            p.flags = [int(x) for x in dict.fromkeys(flags) if str(x).isdigit() and int(x) in ids]
        return practice_json(p)


def answer(practice_id: int, question_id: int, response: Any, seconds_used: Any = None) -> dict[str, Any]:
    """Answer a question of a practice. The answer is saved first; a choice question is then scored by the program; an
    open one (code, SQL, text) is queued for the model's feedback in learning mode, and in a mock at its finish. A mock
    takes changes until it is finished (the latest answer counts) unless its set says no going back; an answer after
    its time is up is refused (finishing is still possible). Returns {attempt, solution (learning only), task_id (an
    evaluation queued; else null)}. KeyError: no such practice or question; ValueError: a practice not going, a question
    not in it, a response it cannot take, a mock whose time is up."""
    from .. import tasks
    from .questions import _set

    with db.session() as s:
        p = _practice(s, practice_id)
        if p.state != "active":
            raise ValueError("this practice is not going any more")
        if int(question_id) not in [int(x) for x in p.question_ids or []]:
            raise ValueError("this question is not in this practice")
        if _time_up(p):
            raise ValueError("the time of this mock is up: finish it to see how it went")
        q = s.get(PrepQuestion, int(question_id))
        if q is None:
            raise KeyError(question_id)
        cur, root = _set(s, p.set_id)
        before = _latest(s, p.id).get(q.id)
        if p.mode == "mock" and before is not None and not (cur.content or {}).get("config", {}).get("allow_back", True):
            raise ValueError("this mock does not allow going back to an answered question")
        clean = C.check_response(q.qtype, q.payload or {}, response)
        a = PrepAttempt(session_id=p.session_id, artifact_id=root, kind="question", question_id=q.id, practice_id=p.id, question=(q.title or q.prompt or "")[:8000],
                        response=clean, answer=C.answer_text(q.qtype, clean)[:ANSWER_MAX], mode="va" if q.qtype == "video" else "timed" if p.seconds_allowed else "text",
                        seconds_allowed=p.seconds_allowed, seconds_used=_seconds(seconds_used, "seconds_used"), started_at=p.started_at, submitted_at=_utcnow(),
                        evaluation=None, evaluations=[], score=C.score(q.qtype, q.payload or {}, q.solution or {}, clean))
        s.add(a)
        p.drafts = {k: v for k, v in (p.drafts or {}).items() if k != str(q.id)}
        s.flush()
        aid, learning, open_ = a.id, p.mode == "learning", q.qtype not in C.SCORED
        solution = dict(q.solution or {}) if learning else None
    tid = tasks.enqueue("prep_evaluate", ref=ref_attempt(aid), payload={"attempt_id": aid}, priority=40) if learning and open_ and C.answer_text(q.qtype, clean).strip() else None
    with db.session() as s:
        row = s.get(PrepAttempt, aid)
        out = {"attempt": {**attempt_json(row, hide_score=not learning), "evaluating_task": tid}, "task_id": tid}
    if learning:
        out["solution"] = solution
    return out


def _result(s: Any, p: PrepPractice, at: datetime) -> dict[str, Any]:
    latest = _latest(s, p.id)
    rows = {q.id: q for q in s.query(PrepQuestion).filter(PrepQuestion.id.in_(p.question_ids or []))}
    points = max_points = scored = 0
    wrong: list[int] = []
    weak: dict[str, int] = {}
    for qid in p.question_ids or []:
        q = rows.get(qid)
        if q is None or q.qtype not in C.SCORED:
            continue
        a = latest.get(qid)
        sc = (a.score if a is not None else None) or C.score(q.qtype, q.payload or {}, q.solution or {}, {}) or {}
        max_points += int(sc.get("max") or 0)
        if a is None:
            continue
        scored += 1
        points += int(sc.get("points") or 0)
        if sc.get("correct") is False:
            wrong.append(qid)
            for c in q.competencies or []:
                weak[c] = weak.get(c, 0) + 1
    return {"answered": sum(1 for qid in p.question_ids or [] if qid in latest), "total": len(p.question_ids or []), "points": points, "max_points": max_points,
            "scored": scored, "seconds": int((at - p.started_at).total_seconds()) if p.started_at else None, "wrong": wrong,
            "weak": sorted(weak, key=lambda c: -weak[c])}


def _drafts_as_answers(s: Any, p: PrepPractice, at: datetime) -> None:
    """A mock's drafts become its answers at its finish: what was typed and autosaved in time counts even when the
    page could not send it (the clock reached nought; an answer sent after the deadline is refused). Every draft kept
    was saved before the deadline (autosave takes none after it). A draft that differs from the answer sent is the
    latest answer - unless the set allows no going back; one the question cannot take (half a choice) is left out."""
    if p.mode != "mock" or not p.drafts:
        return
    from .questions import _set

    try:
        cur, root = _set(s, p.set_id)
    except KeyError:
        return
    back = (cur.content or {}).get("config", {}).get("allow_back", True)
    latest = _latest(s, p.id)
    when = min(at, p.deadline_at) if p.deadline_at is not None else at
    for qid in [int(x) for x in p.question_ids or []]:
        draft = (p.drafts or {}).get(str(qid))
        q = s.get(PrepQuestion, qid)
        if draft is None or q is None or (qid in latest and not back):
            continue
        try:
            clean = C.check_response(q.qtype, q.payload or {}, draft)
        except ValueError:
            continue
        if qid in latest and latest[qid].response == clean:
            continue
        s.add(PrepAttempt(session_id=p.session_id, artifact_id=root, kind="question", question_id=q.id, practice_id=p.id, question=(q.title or q.prompt or "")[:8000],
                          response=clean, answer=C.answer_text(q.qtype, clean)[:ANSWER_MAX], mode="va" if q.qtype == "video" else "timed" if p.seconds_allowed else "text",
                          seconds_allowed=p.seconds_allowed, seconds_used=None, started_at=p.started_at, submitted_at=when,
                          evaluation=None, evaluations=[], score=C.score(q.qtype, q.payload or {}, q.solution or {}, clean)))
    p.drafts = {}
    s.flush()


def finish(practice_id: int) -> dict[str, Any]:
    """Finish a practice (also after a mock's time is up): a mock's drafts saved in time are taken as its answers
    (_drafts_as_answers); its result {answered, total, points, max_points, scored,
    seconds, wrong: [qids answered wrong], weak: [competencies of those]} is kept; a mock's open answers are queued for
    feedback now; the plan's practice / mock task is ticked when its rule holds (sessions.sync_plan). A practice that
    is finished already gives its result again. Returns {practice, result, task_ids}. KeyError: no such practice;
    ValueError: an abandoned practice."""
    from .. import tasks
    from .sessions import sync_plan

    with db.session() as s:
        p = _practice(s, practice_id)
        if p.state == "abandoned":
            raise ValueError("this practice was abandoned")
        if p.state == "finished":
            return {"practice": practice_json(p), "result": p.result, "task_ids": []}
        at = _utcnow()
        _drafts_as_answers(s, p, at)
        p.result = _result(s, p, at)
        p.state, p.finished_at = "finished", at
        todo = [a.id for qid, a in _latest(s, p.id).items() if p.mode == "mock" and not a.evaluations and (a.answer or "").strip()
                and (s.get(PrepQuestion, qid) is not None and s.get(PrepQuestion, qid).qtype not in C.SCORED)]
        sid, root, out = p.session_id, p.set_id, practice_json(p)
    ids = [tasks.enqueue("prep_evaluate", ref=ref_attempt(a), payload={"attempt_id": a}, priority=40) for a in todo]
    sync_plan(sid, root)
    return {"practice": out, "result": out["result"], "task_ids": ids}


def abandon(practice_id: int) -> dict[str, Any]:
    """Stop a practice without a result (what was answered stays). Returns practice_json. KeyError: no such practice."""
    with db.session() as s:
        p = _practice(s, practice_id)
        if p.state == "active":
            p.state, p.finished_at = "abandoned", _utcnow()
        return practice_json(p)


def note_assist(question_id: int, action: str, text: str) -> list[dict[str, Any]]:
    """Keep a help the model gave on a question (a hint, an explanation) for its session, filed under the question's
    family so that a later version shows it too (GET /practice: ``assist``). Returns the notes of that question. KeyError:
    no such question (or it has no session)."""
    with db.session() as s:
        q = s.get(PrepQuestion, int(question_id))
        sess = s.get(PrepSession, q.session_id) if q is not None and q.session_id else None
        if sess is None:
            raise KeyError(question_id)
        prog = dict(sess.progress or {})
        notes = dict(prog.get("assist") or {})
        notes[q.key] = [*(notes.get(q.key) or []), {"action": str(action)[:40], "text": str(text or "")[:8000], "at": now().isoformat(timespec="seconds")}][-20:]
        sess.progress = {**prog, "assist": notes}
        return list(notes[q.key])
