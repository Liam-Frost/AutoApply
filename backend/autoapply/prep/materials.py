"""Preparation material for a round: the plan that fits the applicant's time, and the pieces it needs.

STUB: the materials agent implements this module. The signatures and the shapes below are the specification; keep them.

Shapes: an artifact is ``sessions.artifact_json(row)`` - {id, session_id, kind, title, objective, body, has_answers,
revealed_at, version, replaces_id, current, by, basis, created_at} (``answers`` only from ``reveal``). A plan task is
{id, title, why, minutes, artifact_id, done} (sessions._plan normalises one).

Queued by the routes (handlers.py calls these as the body of a ``prep_generate`` task, payload["what"]):
plan -> ``plan(session_id)``; artifact -> ``generate(session_id, kind, objective)``; regenerate ->
``regenerate(artifact_id)``. Synchronous from the routes: ``edit``, ``reveal``, ``remove``.

Sources for the writing (the contract's "Materials"): the round (stage / components), its claims (a correction wins
over the original), the posting, ``knowledge.read("profile")``, ``knowledge.stories()``, the résumé the application
used when known (materials.whereabouts / documents), relevant confirmed experiences (experience.relevant), and the
budget. Questions made from a reported topic say "original practice, based on the reported topic ..."; nothing claims
to be the real questions; no number or outcome is made up ("add a figure you can stand behind").
"""
from __future__ import annotations

from typing import Any


def plan(session_id: int) -> dict[str, Any]:
    """Write the session's plan (a task body): a short ordered list of tasks that fits budget_minutes, each with why
    (which requirement or evidence), minutes and what done means - saved in PrepSession.plan - then the artifacts those
    tasks need (each task's artifact_id set to its piece).

    Returns {"session_id": int, "plan": [{id, title, why, minutes, artifact_id, done}], "artifact_ids": [int, ...]}.
    KeyError: no such session."""
    raise NotImplementedError("the materials agent implements this")


def generate(session_id: int, kind: str, objective: str = "") -> dict[str, Any]:
    """Write one piece of material (a task body) of ``kind`` (prep.ARTIFACT_KINDS) for the session, with the
    applicant's ``objective`` when given. A piece of that kind that is current stays current (several of a kind may be
    open at once). Returns artifact_json of the new artifact (version 1, by "model"). KeyError: no such session;
    ValueError: an unknown kind."""
    raise NotImplementedError("the materials agent implements this")


def regenerate(artifact_id: int) -> dict[str, Any]:
    """Write a piece again (a task body): a new version (version + 1, replaces_id = this one, by "model", current); the
    one before stays, no longer current. Returns artifact_json of the new version. KeyError: no such artifact."""
    raise NotImplementedError("the materials agent implements this")


def edit(artifact_id: int, **fields: Any) -> dict[str, Any]:
    """The applicant's edit: ``fields`` any of title, body, answers (str). Makes a new version (by "user", replaces_id =
    this one, current; the one before stays, no longer current). Returns artifact_json of the new version. KeyError: no
    such artifact; ValueError: an unknown field or nothing to change."""
    raise NotImplementedError("the materials agent implements this")


def reveal(artifact_id: int) -> dict[str, Any]:
    """Show a piece's answers: sets revealed_at (the first time). Returns {"answers": str (Markdown, "" when it has
    none), "revealed_at": "YYYY-MM-DDTHH:MM:SS"}. KeyError: no such artifact."""
    raise NotImplementedError("the materials agent implements this")


def remove(artifact_id: int) -> dict[str, Any]:
    """Delete a piece with all its versions; practice answers made from it stay (their artifact_id becomes null) and a
    plan task that pointed at it keeps its place without it. Returns {"deleted": True}. KeyError: no such artifact."""
    raise NotImplementedError("the materials agent implements this")
