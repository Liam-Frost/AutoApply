"""The research of a round: what is publicly known about it, as claims with their sources.

STUB: the research agent implements this module. The signatures and the shapes below are the specification; keep them.

What is already in place for it:
- the route ``POST /api/preparation/sessions/{id}/research`` {mode} queues a ``prep_research`` task (ref
  ``prep.ref_research(id)``, payload {session_id, mode}) and writes research {state: "queued", mode, task_id, error: "",
  finished_at: null} with ``sessions.note_research``; the handler (handlers.py) calls ``run`` and, when run raises,
  writes state "failed" with the error;
- ``sessions.note_research(session_id, step=..., **fields)`` to write state / provider / started_at / finished_at /
  queries / unknown and add progress steps;
- ``search.state() / search() / read()``; the tables PrepSource and PrepClaim (models.py), the constants in prep/__init__.

The rules (the contract's "Research"): the invitation's own claims first (status "confirmed", from the mail event);
"confirmed" only for what the employer or the platform says about this round, "reported" for candidates, "inferred"
says from what, "unknown" listed; a quote is copied or left empty; the program checks each quote against the page it
read itself (whitespace / quote marks normalised) and sets ``verified``; nothing is dropped for being unverifiable.
Modes: quick (about 2 searches / 3 pages / a minute), standard (about 4 searches / 8 pages / three minutes). Costs go
through metering. Between steps it looks whether the session's research.state became "cancelled" and stops if so.
"""
from __future__ import annotations

from typing import Any


def run(session_id: int, mode: str = "quick") -> dict[str, Any]:
    """The body of a ``prep_research`` task: research the session's round in ``mode`` ("quick" | "standard").

    Writes the session's research record as it goes (state "running" -> "done" | "failed" | "cancelled", provider,
    started_at, finished_at, steps, queries, unknown, error) and the PrepSource / PrepClaim rows (a second run replaces
    what an earlier run found, keeping the claims the applicant corrected).

    Returns (the task's result) {"session_id": int, "state": "done" | "failed" | "cancelled", "provider": str,
    "sources": <number of sources>, "claims": <number of claims>, "verified": <claims whose quote was found>,
    "unknown": <number of unknown items>}. KeyError: no such session."""
    raise NotImplementedError("the research agent implements this")


def cancel(session_id: int) -> dict[str, Any]:
    """Stop the session's research: a queued task is cancelled (tasks.cancel); a running one is told through the
    session's research.state = "cancelled" and stops at its next step. Returns {"state": the research state after this
    ("cancelled", or what it was when nothing was queued or running), "task_cancelled": bool}. KeyError: no such
    session."""
    raise NotImplementedError("the research agent implements this")
