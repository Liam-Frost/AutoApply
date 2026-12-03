"""An old piece of preparation (Markdown: a body, and answers kept apart) made typed content - the body of a
``prep_generate`` task, payload {what: "convert", artifact_id}.

The piece becomes the type its kind fits (materials.KIND_CTYPE: a review a study module, a question bank a question
set, ...) as a NEW VERSION of the same family (sessions.add_content / a set's new version, ``replaces``): the Markdown
stays as the version before, readable. The model reads the body and the answers and maps them faithfully: each question
with its options, the right answer, the explanation and the model answer taken from the answers. What it cannot map
with confidence - a choice question whose right answer the answers do not give, a question the check cannot use - is
named, and the conversion fails saying so instead of inventing an answer; nothing is stored then.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from .. import db
from ..models import PrepArtifact, PrepSession
from . import materials, prompts

log = logging.getLogger("autoapply.prep")
_CHECKED = re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s+(.+?)\s*$")


def _checklist(row: PrepArtifact) -> dict[str, Any] | None:
    """Convert plain Markdown checkboxes verbatim, keeping headings as groups."""
    if (row.answers or "").strip():
        return None
    items = []
    group = ""
    for line in (row.body or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            group = line.lstrip("#").strip()
            continue
        match = _CHECKED.fullmatch(line)
        if not match:
            return None
        items.append({"id": f"i{len(items) + 1}", "text": match.group(1), "required": True, "group": group, "claim_ids": []})
    if not items:
        return None
    return {"title": row.title, "summary": "", "objectives": [], "minutes": None, "content": {"items": items}, "questions": [], "refs": {}}


def _prompt(row: PrepArtifact, ctype: str, ctx: dict[str, Any], problems: list[str]) -> str:
    claims = [c for c in ctx["claims"] if c["id"] in {int(x) for x in (row.basis or {}).get("claims") or [] if str(x).isdigit()}]
    out = ["# The document", f"Kind: {row.kind}; it becomes: {ctype}", f"Title: {row.title}"]
    if row.objective:
        out.append(f"What it was written for: {row.objective}")
    out += ["", "## Its body", row.body or "", "", "## Its answers (kept apart from the body)", row.answers or "(none)"]
    if claims:
        out += ["", "# Facts it was written from (where the document states one, cite it with the token)"] + [materials._claim_line(c, token=True) for c in claims]
    out += ["", "# Language", "Keep the document's own language for its text and its questions; technical terms, code and quotes stay as they are."]
    if problems:
        out += ["", "# Your previous answer could not be used", "Map the document again without these problems:"] + [f"- {p}" for p in problems[:20]]
    return "\n".join(out)


def run(artifact_id: int) -> dict[str, Any]:
    """Convert a Markdown piece (by any id of its family: its current version is converted). Returns artifact_json of
    the new, typed version (with content and problems). KeyError: no such piece; ValueError: a piece that is typed
    already, one whose kind has no type, a document the model could not map without inventing (the problems said)."""
    from .sessions import TIMED_ACTIVITIES, _current_of, resolve_activity

    with db.session() as s:
        row = s.get(PrepArtifact, int(artifact_id))
        if row is None:
            raise KeyError(artifact_id)
        row = _current_of(s, row)
        if row.ctype:
            raise ValueError("this piece is typed already")
        ctype = materials.KIND_CTYPE.get(row.kind)
        if ctype is None:
            raise ValueError(f"a piece of kind {row.kind!r} has no typed form")
        session = s.get(PrepSession, row.session_id)
        timed_tasks = []
        for p in session.plan or []:
            if isinstance(p, dict):
                activity = resolve_activity(s, session, p)
                if activity["type"] in TIMED_ACTIVITIES and activity.get("legacy_artifact_id") == row.id:
                    timed_tasks.append(p)
        s.expunge(row)
    ctx = materials.context(row.session_id)
    claims = {c["id"] for c in ctx["claims"]}
    problems: list[str] = []
    ready = _checklist(row) if ctype == "checklist" else None
    if ready is None:
        system = "\n\n".join([prompts.CONVERT_SYSTEM, "The type it becomes: " + prompts.CTYPE_GUIDE[ctype], prompts.QUESTION_GUIDE, prompts.EDITORIAL, prompts.SHARED_RULES])
        schema = materials.piece_schema(ctype, problems=True)
        for _ in range(2):
            got = materials.ask(_prompt(row, ctype, ctx, problems), schema, system=system, max_tokens=16000)
            ready, problems, _minor = materials.check_piece(ctype, got, claims, strict=True)
            if ready is not None or any(p.startswith("the model could not map") for p in problems):
                break
    if ready is None:
        raise ValueError("the document could not be converted without inventing: " + "; ".join(problems)[:500])
    from . import content as C

    cited = C.cited([ready.get("content"), ready.get("intro"), ready["questions"]])
    basis = {"claims": list(dict.fromkeys(c for c in [*((row.basis or {}).get("claims") or []), *cited] if c in claims)),
             "materials": list((row.basis or {}).get("materials") or []), "converted_from": row.id}
    spec = {"ctype": ctype, "title": row.title, "keep_title": row.by == "user", "summary": "", "objectives": [], "component": row.component or "", "minutes": row.minutes,
            "mock_minutes": next((p["minutes"] for p in timed_tasks if p.get("minutes")), None), "shared": False}
    # (the document's own language is kept, and which one it is was never recorded: "")
    return materials.store_piece(row.session_id, spec, ready, langs={"study": "", "practice": ""}, basis=basis,
                                 replaces=row.id, mock=bool(timed_tasks))
