"""Practice: the applicant's answers to practice questions (text, optionally timed; a VA question practised as timed
text or recorded elsewhere), and the feedback on them.

STUB: the materials agent implements this module. The signatures and the shapes below are the specification; keep them.

Shape: an attempt is ``sessions.attempt_json(row)`` - {id, session_id, artifact_id, question, mode, seconds_allowed,
seconds_used, answer, started_at, submitted_at, evaluation, evaluations}. An evaluation is {by: "model" | "self", at:
"YYYY-MM-DDTHH:MM:SS", summary: str, items: [{point, quote, feedback}], limits: str}: per point, a quote from the
applicant's own answer ("" and feedback "not shown" when the answer does not cover it); ``limits`` says it is the
model's judgement and what it could not judge. A re-evaluation is added to ``evaluations`` (newest last) and becomes
``evaluation``; the earlier ones are kept. Nothing here changes the application's real stage.
"""
from __future__ import annotations

from typing import Any


def submit(session_id: int, **fields: Any) -> dict[str, Any]:
    """Save a practice answer (synchronous, from the route; the route then queues its evaluation as a prep_evaluate
    task). ``fields``: question (str, needed), answer (str, needed - may be short), mode ("text" | "timed" | "va",
    default "text"), artifact_id (int, optional - must be of this session), seconds_allowed, seconds_used (int,
    optional), started_at (ISO, optional). submitted_at is now. The answer is saved whether the model can be reached or
    not. Returns attempt_json (evaluation null). KeyError: no such session (or artifact); ValueError: no question or
    answer, an unknown mode, an artifact of another session, a field not listed."""
    raise NotImplementedError("the materials agent implements this")


def evaluate(attempt_id: int) -> dict[str, Any]:
    """Evaluate an answer with the model (the body of a prep_evaluate task): adds an evaluation by "model". Returns
    attempt_json with the new evaluation. KeyError: no such attempt."""
    raise NotImplementedError("the materials agent implements this")


def self_assess(attempt_id: int, summary: str) -> dict[str, Any]:
    """The applicant's own assessment of an answer: adds an evaluation {by: "self", at, summary, items: [], limits: ""}.
    Returns attempt_json. KeyError: no such attempt; ValueError: an empty summary."""
    raise NotImplementedError("the materials agent implements this")
