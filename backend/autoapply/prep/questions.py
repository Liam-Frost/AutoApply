"""The question bank: practice questions with an identity, and the sets they are practised in.

A question is a row of prep_questions (content.py says what each type holds). Its ``key`` is its family: a change is a
new row of the same key (version + 1, replaces_id, current), and the old row stays - an answer keeps the exact id it
answered. A question set is a piece of material (PrepArtifact, ctype "question_set") whose content names its questions
by key, in order: the set follows each question's current version, and a set made longer is a new version of the set.
A question's ``set_id`` is the root (first version id) of the set it was made for.

The pipeline (materials / assist) stores what the model wrote through ``add_set`` and ``append_to_set``; the practice
reads the current questions through ``set_rows``.
"""
from __future__ import annotations

import uuid
from typing import Any

from .. import db
from ..models import PrepArtifact, PrepQuestion, PrepSession
from . import content as C
from .sessions import _typed, artifact_json, root_of, scope, typed_fields

QUESTION_FIELDS = ("qtype", "title", "prompt", "payload", "solution", "difficulty", "minutes", "competencies", "component", "provenance", "provenance_note")


def set_rows(s: Any, artifact: PrepArtifact) -> list[PrepQuestion]:
    """The current questions of a set (any version of it), in the order of its current version."""
    from .sessions import _current_of

    cur = _current_of(s, artifact)
    keys = [str(k) for k in (cur.content or {}).get("question_keys") or []]
    if not keys:
        return []
    rows = {q.key: q for q in s.query(PrepQuestion).filter(PrepQuestion.key.in_(keys), PrepQuestion.current.is_(True))}
    return [rows[k] for k in keys if k in rows]


def _set(s: Any, artifact_id: int) -> tuple[PrepArtifact, int]:
    """A set (by any of its versions' ids): its current version and its root. KeyError / ValueError: not a set."""
    from .sessions import _current_of

    a = s.get(PrepArtifact, int(artifact_id))
    if a is None:
        raise KeyError(artifact_id)
    cur = _current_of(s, a)
    if cur.ctype != "question_set":
        raise ValueError("this piece is not a question set")
    return cur, root_of(a)


def set_questions(root: int) -> list[dict[str, Any]]:
    """The current questions of a set, in order, each with its solution (question_json(solution=True)) - for the
    program's own use, never for the page as it is. KeyError: no such piece; ValueError: not a question set."""
    with db.session() as s:
        a, _ = _set(s, root)
        return [C.question_json(q, solution=True) for q in set_rows(s, a)]


def _check(questions: Any, claims: set[int]) -> tuple[list[dict[str, Any]], list[str]]:
    if not isinstance(questions, list):
        raise ValueError("questions is a list")
    clean, problems = [], []
    for n, q in enumerate(questions[:C.CAP["questions"]]):
        got, why = C.validate_question(q, claim_ids=claims)
        problems += [f"question {n + 1}: {w}" for w in why]
        if got is not None:
            clean.append(got)
    return clean, problems


def _add_rows(s: Any, session_id: int, root: int, questions: list[dict[str, Any]], language: str) -> list[str]:
    keys = []
    for q in questions:
        row = PrepQuestion(session_id=session_id, set_id=root, key=uuid.uuid4().hex, version=1, replaces_id=None, current=True, language=language, **q)
        s.add(row)
        keys.append(row.key)
    s.flush()
    return keys


def add_set(session_id: int, *, title: str, summary: str = "", objectives: list[str] | tuple = (), intro: str = "", questions: list[dict[str, Any]],
            config: dict[str, Any] | None = None, component: str = "", minutes: int | None = None, language: str = "", shared: bool = False,
            basis: dict[str, Any] | None = None, module_ids: list[int] | tuple = ()) -> dict[str, Any]:
    """Store a question set and its questions (each checked by content.validate_question; one that cannot be used is
    left out and said). Returns artifact_json of the set with ``content`` and ``problems``. KeyError: no such session;
    ValueError: no usable question, no title."""
    with db.session() as s:
        return _add_set(s, int(session_id), questions=questions, intro=intro, config=config, module_ids=module_ids,
                        title=title, summary=summary, objectives=objectives, minutes=minutes, component=component,
                        language=language, shared=shared, basis=basis)


def _add_set(s: Any, session_id: int, *, questions: list[dict[str, Any]], intro: str, config: dict[str, Any] | None = None,
             module_ids: list[int] | tuple = (), replaces: int | None = None, by: str = "model", **meta: Any) -> dict[str, Any]:
    from .sessions import _store

    if s.get(PrepSession, session_id) is None:
        raise KeyError(session_id)
    clean, problems = _check(questions, scope(s, session_id)[0])
    if not clean:
        raise ValueError("no usable question: " + "; ".join(problems)[:500])
    content = {"intro": intro, "question_keys": [], "config": config or {}, "module_ids": list(module_ids)}
    fields, more = _typed("question_set", content, s, session_id, **meta)
    artifact = _store(s, session_id, fields, replaces, by)
    root = root_of(artifact)
    keys = _add_rows(s, session_id, root, clean, fields["language"])
    artifact.content = {**fields["content"], "question_keys": keys}
    return {**artifact_json(artifact, content=True, root=root), "problems": problems + more}


def append_to_set(root: int, questions: list[dict[str, Any]], *, by: str = "model") -> dict[str, Any]:
    """Add questions to a set (a hint's "similar", "more practice"): they are stored and the set gets a new version
    with their keys at the end. Returns artifact_json of the new version with content and problems. KeyError: no such
    piece; ValueError: not a question set, no usable question."""
    from .materials import _new_version

    with db.session() as s:
        cur, root_id = _set(s, root)
        clean, problems = _check(questions, scope(s, cur.session_id)[0])
        if not clean:
            raise ValueError("no usable question: " + "; ".join(problems)[:500])
        keys = _add_rows(s, cur.session_id, root_id, clean, cur.language or "")
        content = dict(cur.content or {})
        content["question_keys"] = [*content.get("question_keys", []), *keys][:C.CAP["questions"]]
        a = _new_version(s, cur, by=by, **{**typed_fields(cur), "content": content})
        return {**artifact_json(a, content=True, root=root_id), "problems": problems}


def new_question_version(question_id: int, **fields: Any) -> dict[str, Any]:
    """A changed question: a new row of its family (version + 1, replaces_id = this one, current; the earlier ones stay
    for the answers given to them), checked like a new one. Returns question_json with the solution. KeyError: no such
    question; ValueError: an unknown field, a question that cannot be used."""
    unknown = set(fields) - set(QUESTION_FIELDS)
    if unknown:
        raise ValueError(f"cannot change {', '.join(sorted(unknown))}")
    with db.session() as s:
        old = s.get(PrepQuestion, int(question_id))
        if old is None:
            raise KeyError(question_id)
        merged = {k: getattr(old, k) for k in QUESTION_FIELDS} | fields
        claims = scope(s, old.session_id)[0] if old.session_id else set()
        clean, problems = C.validate_question(merged, claim_ids=claims)
        if clean is None:
            raise ValueError("; ".join(problems) or "this question cannot be used")
        family = s.query(PrepQuestion).filter_by(key=old.key).all()
        for r in family:
            r.current = False
        row = PrepQuestion(session_id=old.session_id, set_id=old.set_id, key=old.key, version=max(r.version for r in family) + 1, replaces_id=old.id, current=True,
                           language=old.language, **clean)
        s.add(row)
        s.flush()
        return {**C.question_json(row, solution=True), "problems": problems}
