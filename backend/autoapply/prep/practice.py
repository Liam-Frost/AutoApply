"""Practice: the applicant's answers to practice questions (text, optionally timed; a VA question practised as timed
text or recorded elsewhere), and the feedback on them.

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

import logging
import re
from datetime import datetime, timezone
from typing import Any

from .. import db, knowledge, llm
from ..models import PrepArtifact, PrepAttempt, PrepSession, now
from . import ATTEMPT_MODES, prompts
from .sessions import attempt_json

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


def _prompt(a: PrepAttempt, art: PrepArtifact | None, sess: PrepSession | None, hint: str) -> str:
    out = ["# The round"]
    if sess is not None:
        out += [f"{sess.company or 'unknown company'} - {sess.role or 'unknown role'}; stage: {prompts.STAGE_WORDS.get(sess.stage, sess.stage)}; level: {sess.level}; "
                f"role family: {sess.role_family}"]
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
        hint = _rubric_hint(a.mode, art.kind if art is not None else "", sess.stage if sess is not None else "", list(sess.components or []) if sess is not None else [])
        prompt, answer = _prompt(a, art, sess, hint), a.answer or ""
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
