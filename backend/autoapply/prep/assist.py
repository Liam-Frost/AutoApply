"""Help on one question or one piece, asked from the practice or the study page - the body of a ``prep_generate`` task,
payload {what: "assist", action, question_id | artifact_id | attempt_id, session_id} (prep.ASSIST_ACTIONS).

Each is one small call about its target only; nothing writes the whole pack again:
- hint / explain (a question): a nudge that gives nothing away / why the answer is the answer - kept on the question's
  family for its session (practice.note_assist; GET /practice shows them);
- analyse (an answer): what it shows, the gap that cost it, what to practise next - kept on the attempt
  (``evaluation.assist``; the evaluations before stay as they were);
- similar (a question) / more_practice (a set, a module, or a question's set): new questions, checked, appended to the
  set (questions.append_to_set: a new version of the set; earlier answers keep the exact question ids they answered); a
  module without a set gets one, linked from a new version of it;
- deepen / examples (a module, a guide, a brief): a new version (sessions.add_content, replaces) in which only the
  sections the model returns are changed - every other section stays as it was, word for word.
Every call goes through materials.ask (metered as preparation material).
"""
from __future__ import annotations

import json
import logging
from typing import Any

from .. import db, llm
from ..models import PrepArtifact, PrepAttempt, PrepQuestion, PrepSession, now
from . import content as C
from . import materials, prompts
from .sessions import language_of

log = logging.getLogger("autoapply.prep")

SYSTEM = "You help an applicant who is preparing for a hiring round, on one thing at a time."
TEXT_SCHEMA = llm.obj({"text": {"type": "string"}})
QUESTIONS_SCHEMA = llm.obj({"questions": {"type": "array", "items": C.question_schema()}})
SECTIONED = ("knowledge_module", "interview_guide", "company_brief")


def _sections_schema() -> dict[str, Any]:
    return llm.obj({"sections": C.content_schema("knowledge_module")["properties"]["sections"]})


def _question_text(q: PrepQuestion, *, solution: bool) -> str:
    data: dict[str, Any] = {"qtype": q.qtype, "title": q.title, "prompt": q.prompt, "payload": q.payload, "difficulty": q.difficulty, "competencies": q.competencies}
    if solution:
        data["solution"] = q.solution
    return json.dumps(data, ensure_ascii=False)[:12000]


def _lang(s: Any, session_id: int | None, which: str) -> str:
    row = s.get(PrepSession, session_id) if session_id else None
    return language_of(row, which) if row is not None else str(db.get_setting("ui.lang") or "zh")


def _say(action: str, lang: str, body: list[str]) -> str:
    """A text the model writes about one thing (a hint, an explanation, an analysis)."""
    got = materials.ask("\n".join([*body, "", "# Language", prompts.language(lang)]), TEXT_SCHEMA,
                        system="\n\n".join([SYSTEM, prompts.ASSIST[action], prompts.SHARED_RULES]), max_tokens=3000, small=action == "hint")
    text = str((got or {}).get("text") or "").strip() if isinstance(got, dict) else ""
    if not text:
        raise llm.LLMError("the model wrote nothing")
    return text[:8000]


def _new_questions(action: str, lang: str, body: list[str], claims: set[int]) -> list[dict[str, Any]]:
    """New questions, checked; asked once more with the problems when none can be used."""
    problems: list[str] = []
    for _ in range(2):
        extra = ["", "# Your previous answer could not be used"] + [f"- {p}" for p in problems[:20]] if problems else []
        got = materials.ask("\n".join([*body, "", "# Language", prompts.languages(lang, lang), *extra]), QUESTIONS_SCHEMA,
                            system="\n\n".join([SYSTEM, prompts.ASSIST[action], prompts.QUESTION_GUIDE, prompts.EDITORIAL, prompts.SHARED_RULES]), max_tokens=10000)
        clean, problems = [], []
        for n, q in enumerate((got or {}).get("questions") or [] if isinstance(got, dict) else []):
            ok, why = C.validate_question(q, claim_ids=claims)
            problems += [f"question {n + 1}: {w}" for w in why]
            if ok is not None:
                clean.append(ok)
        if clean:
            return clean
        problems = problems or ["no question was written"]
    raise ValueError("the model's questions could not be used: " + "; ".join(problems)[:400])


def _claims(s: Any, session_id: int | None) -> set[int]:
    from .sessions import scope

    return scope(s, session_id)[0] if session_id else set()


# --- on a question ---------------------------------------------------------------------------------------------------------

def _on_question(action: str, question_id: int) -> dict[str, Any]:
    from . import practice, questions

    with db.session() as s:
        q = s.get(PrepQuestion, int(question_id))
        if q is None:
            raise KeyError(question_id)
        lang = q.language or _lang(s, q.session_id, "practice")
        text = _question_text(q, solution=True)
        set_id, session_id, claims = q.set_id, q.session_id, _claims(s, q.session_id)
        others = []
        if set_id and action == "similar":
            set_row = s.get(PrepArtifact, set_id)
            others = [r.title for r in questions.set_rows(s, set_row)] if set_row is not None else []
    if action in ("hint", "explain"):
        head = "# The question (its solution is for you only: " + ("never give it away)" if action == "hint" else "explain it)")
        got = _say(action, lang, [head, text])
        return {"action": action, "question_id": int(question_id), "notes": practice.note_assist(int(question_id), action, got)}
    if action == "similar":
        if not set_id:
            raise ValueError("this question is in no set to add to")
        body = ["# The question", text, "", "# The set has these questions already (do not repeat them)", *[f"- {t}" for t in others]]
        new = _new_questions(action, lang, body, claims)
        out = questions.append_to_set(set_id, new)
        note = "\n".join(f"- {q['title']}" for q in new)
        return {"action": action, "question_id": int(question_id), "set": out["id"], "added": len(new), "notes": practice.note_assist(int(question_id), action, note)}
    if action == "more_practice":
        if not set_id:
            raise ValueError("this question is in no set to add to")
        return _more_practice(set_id)
    raise ValueError(f"{action} is not a help on a question")


# --- on an answer ------------------------------------------------------------------------------------------------------------

def _analyse(attempt_id: int) -> dict[str, Any]:
    with db.session() as s:
        a = s.get(PrepAttempt, int(attempt_id))
        if a is None:
            raise KeyError(attempt_id)
        q = s.get(PrepQuestion, a.question_id) if a.question_id else None
        lang = (q.language if q is not None and q.language else "") or _lang(s, a.session_id, "practice")
        body = ["# The question", _question_text(q, solution=True) if q is not None else a.question or "", "", "# The applicant's answer",
                json.dumps(a.response, ensure_ascii=False)[:12000] if a.response else (a.answer or "")]
        if a.score:
            body += ["", "# The program's score of it", json.dumps(a.score, ensure_ascii=False)]
        ev = a.evaluation if isinstance(a.evaluation, dict) else None
        if ev and ev.get("summary"):
            body += ["", "# The feedback it had", str(ev.get("summary") or "")] + [f"- {i.get('point')}: {i.get('feedback')}" for i in ev.get("items") or [] if isinstance(i, dict)]
    text = _say("analyse", lang, body)
    with db.session() as s:
        a = s.get(PrepAttempt, int(attempt_id))
        if a is None:
            raise KeyError(attempt_id)       # (deleted while it was being written)
        ev = dict(a.evaluation) if isinstance(a.evaluation, dict) else {"by": "model", "at": now().isoformat(timespec="seconds"), "summary": "", "items": [], "limits": ""}
        ev["assist"] = [*(ev.get("assist") if isinstance(ev.get("assist"), list) else []), {"action": "analyse", "text": text, "at": now().isoformat(timespec="seconds")}][-10:]
        a.evaluation = ev
        return {"action": "analyse", "attempt_id": a.id, "assist": ev["assist"]}


# --- on a piece --------------------------------------------------------------------------------------------------------------

def _more_practice(artifact_id: int) -> dict[str, Any]:
    from . import questions
    from .sessions import _current_of, add_content, root_of, typed_fields

    with db.session() as s:
        a = s.get(PrepArtifact, int(artifact_id))
        if a is None:
            raise KeyError(artifact_id)
        a = _current_of(s, a)
        if a.ctype not in ("question_set", "knowledge_module"):
            raise ValueError("more practice is for a question set or a study module")
        claims = _claims(s, a.session_id)
        lang = _lang(s, a.session_id, "practice")
        sets = [root_of(a)] if a.ctype == "question_set" else [int(x) for x in (a.content or {}).get("set_ids") or []]
        have = []
        for root in sets[:1]:
            r = s.get(PrepArtifact, root)
            have = [q.title for q in questions.set_rows(s, r)] if r is not None else []
            lang = (r.language if r is not None and r.language else lang)
        body = ["# The piece", f"Type: {a.ctype}; title: {a.title}", f"Summary: {a.summary or ''}", "Objectives:", *[f"- {o}" for o in a.objectives or []],
                "", "# Questions it has already (do not repeat them)", *([f"- {t}" for t in have] or ["(none)"])]
        if a.ctype == "knowledge_module":
            body += ["", "# Its sections", *[f"- {x.get('title')}" for x in (a.content or {}).get("sections") or [] if isinstance(x, dict)]]
        module = {"id": a.id, "session_id": a.session_id, "fields": typed_fields(a), "title": a.title, "basis": dict(a.basis or {}), "component": a.component or "",
                  "shared": bool(a.shared)}
    new = _new_questions("more_practice", lang, body, claims)
    if sets:
        out = questions.append_to_set(sets[0], new)
        return {"action": "more_practice", "artifact_id": int(artifact_id), "set": out["id"], "added": len(new)}
    # (a module without exercises: they become its set, and a new version of the module links it)
    made = questions.add_set(module["session_id"], title=module["title"], questions=new, component=module["component"], language=lang, shared=module["shared"],
                             basis=module["basis"], summary=module["fields"]["summary"] or "", objectives=module["fields"]["objectives"] or [])
    f = module["fields"]
    content = {**(f["content"] or {}), "set_ids": [made["root"]]}
    out = add_content(module["session_id"], f["ctype"], title=module["title"], summary=f["summary"] or "", objectives=f["objectives"] or [], content=content,
                      minutes=f["minutes"], component=f["component"] or "", language=f["language"] or "", shared=bool(f["shared"]), basis=module["basis"],
                      replaces=module["id"])
    return {"action": "more_practice", "artifact_id": out["id"], "set": made["id"], "added": len(new)}


def _rework(action: str, artifact_id: int, section_id: str = "") -> dict[str, Any]:
    """deepen / examples: the sections the model returns (by id) replace those of the piece; the rest stays verbatim."""
    from .sessions import _current_of, add_content

    with db.session() as s:
        a = s.get(PrepArtifact, int(artifact_id))
        if a is None:
            raise KeyError(artifact_id)
        a = _current_of(s, a)
        if a.ctype not in SECTIONED or not (a.content or {}).get("sections"):
            raise ValueError("this piece has no sections to work on")
        claims = _claims(s, a.session_id)
        lang = a.language or _lang(s, a.session_id, "study")
        content = dict(a.content or {})
        piece = {"id": a.id, "session_id": a.session_id, "ctype": a.ctype, "title": a.title, "summary": a.summary or "", "objectives": list(a.objectives or []),
                 "minutes": a.minutes, "component": a.component or "", "language": a.language or "", "shared": bool(a.shared), "basis": dict(a.basis or {})}
    ids = [str(x.get("id")) for x in content["sections"] if isinstance(x, dict)]
    body = ["# The piece", f"Type: {piece['ctype']}; title: {piece['title']}", f"Summary: {piece['summary']}", "Objectives:", *[f"- {o}" for o in piece["objectives"]],
            "", "# Its sections (JSON)", json.dumps(content["sections"], ensure_ascii=False)[:20000]]
    if section_id and section_id in ids:
        body += ["", f"# The section to work on: {section_id} (return only that one)"]
    body += ["", "# Language", prompts.language(lang)]
    system = "\n\n".join([SYSTEM, prompts.ASSIST[action], prompts.EDITORIAL, prompts.SHARED_RULES])
    problems: list[str] = []
    for _ in range(2):
        extra = ["", "# Your previous answer could not be used"] + [f"- {p}" for p in problems] if problems else []
        got = materials.ask("\n".join([*body, *extra]), _sections_schema(), system=system, max_tokens=12000)
        changed = {str(x.get("id")): x for x in ((got or {}).get("sections") or [] if isinstance(got, dict) else []) if isinstance(x, dict) and str(x.get("id")) in ids}
        if section_id in ids:
            changed = {k: v for k, v in changed.items() if k == section_id}
        if changed:
            break
        problems = ["no section came back with the id of one of the piece's sections"]
    else:
        raise ValueError("the model changed no section of the piece")
    sections = []
    for old in content["sections"]:
        new = changed.get(str(old.get("id"))) if isinstance(old, dict) else None
        sections.append({"id": old["id"], "title": str(new.get("title") or old.get("title") or ""), "blocks": new.get("blocks") or old.get("blocks") or []} if new else old)
    out = add_content(piece["session_id"], piece["ctype"], title=piece["title"], summary=piece["summary"], objectives=piece["objectives"], content={**content, "sections": sections},
                      minutes=piece["minutes"], component=piece["component"], language=piece["language"], shared=piece["shared"], basis=piece["basis"], replaces=piece["id"])
    return {"action": action, "artifact_id": out["id"], "sections": sorted(changed), "problems": out.get("problems") or []}


def run(payload: dict[str, Any]) -> dict[str, Any]:
    """One help (see the module's docstring). ``payload``: {action, question_id | artifact_id | attempt_id,
    session_id?, section_id? (deepen / examples: only that section)}. Returns what was made ({action, ...}). KeyError:
    no such target; ValueError: an action that does not fit its target, an answer of the model that could not be used."""
    from . import ASSIST_ACTIONS

    action = str(payload.get("action") or "")
    if action not in ASSIST_ACTIONS:
        raise ValueError(f"action is one of {', '.join(ASSIST_ACTIONS)}")
    if payload.get("attempt_id") not in (None, ""):
        if action != "analyse":
            raise ValueError("an answer can only be analysed")
        return _analyse(int(payload["attempt_id"]))
    if payload.get("question_id") not in (None, ""):
        return _on_question(action, int(payload["question_id"]))
    if payload.get("artifact_id") not in (None, ""):
        if action == "more_practice" or (action == "similar"):
            return _more_practice(int(payload["artifact_id"]))
        if action in ("deepen", "examples"):
            return _rework(action, int(payload["artifact_id"]), str(payload.get("section_id") or ""))
        raise ValueError(f"{action} is not a help on a piece")
    raise ValueError("give one of question_id, artifact_id, attempt_id")
