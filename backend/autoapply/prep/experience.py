"""The debrief after a real round, kept as the applicant's experience for the next similar one.

STUB: the materials agent implements this module. The signatures and the shapes below are the specification; keep them.

The way it goes: after the round (from the check-in card, or the session's Review tab) a quick line or a detailed
form -> ``draft`` saves it unconfirmed and the route queues a prep_reflect task -> ``write_draft`` (the task) has the
model draft four parts (what happened / how it felt / what the employer said and where / advice for next time) -> the
applicant edits and ``confirm``s, ticking "reuse for later rounds". Only confirmed, reusable experiences are ever given
to a later session (``relevant``: same company first, then the same stage / role family). Deleting one, or un-ticking
reusable, removes it from every later use. Nothing here changes the application's real stage.

Shape: an experience is ``sessions.experience_json(row)`` - {id, session_id, application_id, company, role_family,
stage, topics, facts, feelings, employer_said, advice, draft, reusable, confirmed, confirmed_at, created_at}. ``draft``
is {"input": {text, mode, platform, topics, difficulty, helped, surprised}, "parts": {facts, feelings, employer_said,
advice, topics} | null (null until the model has drafted), "at": ISO | null, "error": "" | str} until confirmed; after
confirming it may be kept or set to null (the materials agent decides and says so here).
"""
from __future__ import annotations

from typing import Any


def draft(session_id: int, text: str, **fields: Any) -> dict[str, Any]:
    """Save what the applicant wrote after the round as an unconfirmed experience of the session (company, role_family,
    stage and application from the session) - synchronous, from the route, which then queues write_draft as a
    prep_reflect task. ``fields``: mode ("quick" | "deep", default "quick"), platform, topics (list of str), difficulty,
    helped, surprised (str) - all optional. Returns experience_json (confirmed False, draft.parts null). KeyError: no
    such session; ValueError: empty text, an unknown mode or field."""
    raise NotImplementedError("the materials agent implements this")


def write_draft(experience_id: int) -> dict[str, Any]:
    """The model's drafting (the body of a prep_reflect task): fills draft.parts from draft.input (and the session's
    round), without inventing what the applicant did not say. Does not confirm. Returns experience_json. KeyError: no
    such experience."""
    raise NotImplementedError("the materials agent implements this")


def confirm(experience_id: int, **fields: Any) -> dict[str, Any]:
    """The applicant confirms the experience as they edited it: ``fields`` facts, feelings, employer_said, advice (str),
    topics (list of str), reusable (bool). Sets confirmed_at. Returns experience_json. KeyError: no such experience;
    ValueError: an unknown field."""
    raise NotImplementedError("the materials agent implements this")


def find(company: str = "", stage: str = "", role_family: str = "", q: str = "") -> list[dict[str, Any]]:
    """The applicant's experiences ("My experiences"), confirmed and unconfirmed, newest first, filtered: company
    (case-insensitive part of the name), stage, role_family (exact), q (words in facts / feelings / employer_said /
    advice / topics / company). Returns [experience_json]."""
    raise NotImplementedError("the materials agent implements this")


def relevant(session: dict[str, Any]) -> list[dict[str, Any]]:
    """The confirmed, reusable experiences to show to (and give the model for) a session: ``session`` is a
    sessions.session_json dict (company, stage, role_family, id are used). Same company first, then the same stage,
    then the same role family; not the ones written in this session; at most 5. Returns [experience_json]."""
    raise NotImplementedError("the materials agent implements this")


def update(experience_id: int, **fields: Any) -> dict[str, Any]:
    """Change an experience: facts, feelings, employer_said, advice (str), topics (list of str), reusable (bool),
    company, stage, role_family. Does not confirm one that is not confirmed. Returns experience_json. KeyError: no such
    experience; ValueError: an unknown field or a value out of its list."""
    raise NotImplementedError("the materials agent implements this")


def delete(experience_id: int) -> dict[str, Any]:
    """Delete an experience (it is out of every later use at once). Returns {"deleted": True}. KeyError: no such
    experience."""
    raise NotImplementedError("the materials agent implements this")
