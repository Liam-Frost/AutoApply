"""Typed preparation content: what a piece of material and a practice question may hold, the program's check of what the
model (or the applicant) wrote, the program's own scoring of the questions that have one right answer, and what of a
question the page may see.

The shapes are the contract's (docs/private/PREP_WORKSPACE_CONTRACT.md, sections 1.3 and 1.4). The model writes to the
JSON schemas here (``content_schema``, ``question_schema``); strict structured output allows no free-form maps, so where
the stored shape is a map ({option id: why}, {language: code}) the schema asks for a list of pairs and the check turns
it into the map. The check is strict about what would break the page or the scoring (an option id twice, a solution
naming an option that is not there, an SJT whose best and worst answers are the same) and forgiving about the rest: a
block of a type the page does not know is dropped and said; a citation of a claim that is not in the session is taken
out of the text. Every size is capped.

A question's ``solution`` never goes into ``payload`` or into a piece's ``content``: what the page gets before the
answer is ``public_question``.
"""
from __future__ import annotations

import re
from typing import Any

CTYPES = ("knowledge_module", "question_set", "interview_guide", "checklist", "company_brief", "external_resource", "legacy_document")
QTYPES = ("single_choice", "multiple_choice", "sjt", "ranking", "coding", "sql", "tech_qa", "behavioral", "project_deep_dive", "system_design", "case", "open", "video")
SCORED = ("single_choice", "multiple_choice", "sjt", "ranking")          # the program scores these itself
OPEN = ("tech_qa", "behavioral", "project_deep_dive", "system_design", "case", "open", "video")
REVIEWED = ("coding", "sql")                                              # the model reads the code; nothing runs it
BLOCK_TYPES = ("markdown", "definition", "takeaway", "code", "example", "table", "steps", "pitfalls", "question_ref", "set_ref", "resource", "checklist", "context_ref")
PROVENANCE = ("original", "original_reported_topic", "original_posting", "public_resource", "candidate_reported", "own_experience")
DIFFICULTIES = ("", "easy", "medium", "hard")
STATUSES = ("confirmed", "reported", "inferred", "unknown", "conflict")
CONTEXT_REFS = ("due", "format", "component")
CODE_LANGUAGES = ("python", "java", "javascript", "typescript", "cpp", "c", "csharp", "go", "kotlin", "swift", "ruby", "rust", "scala", "php", "sql", "r", "matlab", "bash", "text")

# the most there may be of anything (a piece or a question past these is cut, not refused)
CAP = {"text": 8000, "short": 300, "code": 20000, "sections": 30, "blocks": 60, "options": 10, "items": 60, "rows": 50, "columns": 12, "tables": 6,
       "examples": 10, "questions": 120, "list": 20}

_TOKEN = re.compile(r"\{\{\s*claim\s*:\s*(\d+)\s*\}\}")
_SLUG = re.compile(r"[^a-z0-9_-]+")


# --- small helpers -----------------------------------------------------------------------------------------------------

def _s(v: Any, n: int = CAP["text"]) -> str:
    return str(v if v is not None else "").strip()[:n]


def _line(v: Any, n: int = CAP["short"]) -> str:
    return " ".join(str(v if v is not None else "").split())[:n]


def _strs(v: Any, n: int = CAP["list"], size: int = CAP["short"]) -> list[str]:
    out = [_line(x, size) for x in (v if isinstance(v, list) else [])]
    return [x for x in out if x][:n]


def _int(v: Any, lo: int, hi: int) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, n))


def _ids(v: Any, allowed: set[int]) -> list[int]:
    out: list[int] = []
    for x in v if isinstance(v, list) else []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n in allowed and n not in out:
            out.append(n)
    return out


def _slug(v: Any) -> str:
    return _SLUG.sub("-", str(v or "").strip().lower()).strip("-")[:40]


def _pairs(v: Any, key: str, value: str, n: int = CAP["text"]) -> dict[str, str]:
    """A map from a map, or from the list of pairs a strict schema returns ([{key, value}])."""
    if isinstance(v, dict):
        return {str(k): _s(x, n) for k, x in v.items() if str(k).strip()}
    out: dict[str, str] = {}
    for x in v if isinstance(v, list) else []:
        if isinstance(x, dict) and str(x.get(key) or "").strip():
            out[str(x[key]).strip()] = _s(x.get(value), n)
    return out


# --- citations ---------------------------------------------------------------------------------------------------------

def strip_tokens(text: str, claim_ids: set[int]) -> str:
    """The text with every citation of a claim that is not one of ``claim_ids`` taken out (the rest kept as written)."""
    return _TOKEN.sub(lambda m: m.group(0) if int(m.group(1)) in claim_ids else "", str(text or ""))


def _strip_all(v: Any, claim_ids: set[int]) -> Any:
    if isinstance(v, str):
        return strip_tokens(v, claim_ids)
    if isinstance(v, list):
        return [_strip_all(x, claim_ids) for x in v]
    if isinstance(v, dict):
        return {k: _strip_all(x, claim_ids) for k, x in v.items()}
    return v


def cited(v: Any, out: list[int] | None = None) -> list[int]:
    """The claim ids a piece of content cites, in the order they first appear: the tokens in its text and its
    ``claim_ids`` lists (a checklist item, a line of a guide's format)."""
    out = [] if out is None else out
    if isinstance(v, str):
        for m in _TOKEN.finditer(v):
            if int(m.group(1)) not in out:
                out.append(int(m.group(1)))
    elif isinstance(v, list):
        for x in v:
            cited(x, out)
    elif isinstance(v, dict):
        for k, x in v.items():
            if k == "claim_ids" and isinstance(x, list):
                for c in x:
                    if isinstance(c, int) and c not in out:
                        out.append(c)
            else:
                cited(x, out)
    return out


# --- the JSON schemas the model writes to ---------------------------------------------------------------------------------

def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}
_INTS = {"type": "array", "items": {"type": "integer"}}
_OPT_INT = {"type": ["integer", "null"]}
_CODES = {"type": "array", "items": _obj({"language": _STR, "code": _STR})}
_WHY = {"type": "array", "items": _obj({"id": _STR, "text": _STR})}
_OPTIONS = {"type": "array", "items": _obj({"id": _STR, "text": _STR})}

_BLOCK_SCHEMAS = {
    "markdown": {"text": _STR}, "definition": {"term": _STR, "text": _STR}, "takeaway": {"text": _STR},
    "code": {"language": _STR, "code": _STR, "caption": _STR},
    "example": {"title": _STR, "problem": _STR, "steps": _STRS, "result": _STR},
    "table": {"caption": _STR, "columns": _STRS, "rows": {"type": "array", "items": _STRS}},
    "steps": {"items": {"type": "array", "items": _obj({"title": _STR, "text": _STR})}}, "pitfalls": {"items": _STRS},
    "question_ref": {"key": _STR}, "set_ref": {"set_id": {"type": "integer"}}, "resource": {"title": _STR, "url": _STR, "note": _STR},
    "checklist": {"items": _STRS}, "context_ref": {"what": {"type": "string", "enum": list(CONTEXT_REFS)}, "component": _STR},
}


def block_schema(types: tuple[str, ...] = BLOCK_TYPES) -> dict[str, Any]:
    """One block: any of the block types (each with its id and type)."""
    return {"anyOf": [_obj({"id": _STR, "type": {"type": "string", "enum": [t]}, **_BLOCK_SCHEMAS[t]}) for t in types]}


def _sections(types: tuple[str, ...] = BLOCK_TYPES) -> dict[str, Any]:
    return {"type": "array", "items": _obj({"id": _STR, "title": _STR, "blocks": {"type": "array", "items": block_schema(types)}})}


_FORMAT_LINE = _obj({"label": _STR, "value": _STR, "status": {"type": "string", "enum": list(STATUSES)}, "claim_ids": _INTS})


def content_schema(ctype: str) -> dict[str, Any]:
    """The JSON schema of a piece's ``content`` of this ctype, for llm.json. (A question set's questions are written
    with ``question_schema`` and stored by the program: the set's content names them by key.) ValueError: an unknown
    ctype, or legacy_document (Markdown, no schema)."""
    if ctype == "knowledge_module":
        return _obj({"sections": _sections(), "set_ids": _INTS, "prerequisites": _STRS})
    if ctype == "question_set":
        return _obj({"intro": _STR, "question_keys": _STRS, "config": _obj({"minutes": _OPT_INT, "allow_back": {"type": "boolean"}}), "module_ids": _INTS})
    if ctype == "interview_guide":
        return _obj({"format": {"type": "array", "items": _FORMAT_LINE}, "sections": _sections(), "set_ids": _INTS})
    if ctype == "checklist":
        return _obj({"items": {"type": "array", "items": _obj({"id": _STR, "text": _STR, "required": {"type": "boolean"}, "claim_ids": _INTS, "group": _STR})}})
    if ctype == "company_brief":
        return _obj({"sections": _sections()})
    if ctype == "external_resource":
        return _obj({"url": _STR, "title": _STR, "note": _STR, "kind": _STR})
    raise ValueError(f"no schema for ctype {ctype!r}")


_OPEN_PAYLOAD = _obj({"context": _STR, "requirements": _STRS, "constraints": _STRS, "star": {"type": "boolean"}})
_OPEN_SOLUTION = _obj({"points": _STRS, "outline": _STR, "model_answer": _STR, "follow_ups": _STRS, "pitfalls": _STRS})
_Q_PARTS = {
    "single_choice": (_obj({"options": _OPTIONS}), _obj({"correct": _STR, "why": _WHY, "explanation": _STR})),
    "multiple_choice": (_obj({"options": _OPTIONS, "min": _OPT_INT, "max": _OPT_INT}), _obj({"correct": _STRS, "why": _WHY, "explanation": _STR})),
    "sjt": (_obj({"scenario": _STR, "options": _OPTIONS, "ask": {"type": "string", "enum": ["most_least", "rank"]}}),
            _obj({"most": _STR, "least": _STR, "order": _STRS, "why": _WHY, "explanation": _STR})),
    "ranking": (_obj({"options": _OPTIONS}), _obj({"order": _STRS, "explanation": _STR})),
    "coding": (_obj({"languages": _STRS, "starter": _CODES, "input": _STR, "output": _STR,
                     "examples": {"type": "array", "items": _obj({"input": _STR, "output": _STR, "explanation": _STR})}, "constraints": _STRS}),
               _obj({"approach": _STR, "code": _CODES, "complexity": _obj({"time": _STR, "space": _STR}),
                     "tests": {"type": "array", "items": _obj({"input": _STR, "output": _STR})}, "points": _STRS})),
    "sql": (_obj({"dialect": _STR, "tables": {"type": "array", "items": _obj({"name": _STR, "columns": {"type": "array", "items": _obj({"name": _STR, "type": _STR})},
                                                                              "rows": {"type": "array", "items": _STRS}})}, "expected_columns": _STRS}),
            _obj({"query": _STR, "result": _obj({"columns": _STRS, "rows": {"type": "array", "items": _STRS}}), "explanation": _STR, "points": _STRS})),
    "open": (_OPEN_PAYLOAD, _OPEN_SOLUTION),
    "video": (_obj({"prep_seconds": {"type": "integer"}, "answer_seconds": {"type": "integer"}}), _OPEN_SOLUTION),
}


def question_schema() -> dict[str, Any]:
    """The JSON schema of one question as the model writes it: {qtype, title, prompt, difficulty, minutes,
    competencies, component, provenance, provenance_note, payload, solution} - payload and solution by qtype."""
    common = {"title": _STR, "prompt": _STR, "difficulty": {"type": "string", "enum": list(DIFFICULTIES)}, "minutes": _OPT_INT, "competencies": _STRS,
              "component": _STR, "provenance": {"type": "string", "enum": list(PROVENANCE)}, "provenance_note": _STR}
    variants = []
    for group, (payload, solution) in _Q_PARTS.items():
        names = [q for q in OPEN if q != "video"] if group == "open" else [group]
        variants.append(_obj({"qtype": {"type": "string", "enum": names}, **common, "payload": payload, "solution": solution}))
    return {"anyOf": variants}


# --- checking a question ----------------------------------------------------------------------------------------------

def _options(v: Any, problems: list[str]) -> list[dict[str, str]] | None:
    out, seen = [], set()
    for o in (v if isinstance(v, list) else [])[:CAP["options"]]:
        if not isinstance(o, dict):
            continue
        oid, text = _line(o.get("id"), 40), _s(o.get("text"), 2000)
        if not oid or not text:
            problems.append("an option without an id or a text was dropped")
            continue
        if oid in seen:
            problems.append(f"option id {oid} twice")
            return None
        seen.add(oid)
        out.append({"id": oid, "text": text})
    if len(out) < 2:
        problems.append("fewer than two options")
        return None
    return out


def _why(v: Any, ids: set[str]) -> dict[str, str]:
    return {k: x for k, x in _pairs(v, "id", "text", 2000).items() if k in ids}


def _order(v: Any, ids: list[str]) -> list[str] | None:
    order = [str(x) for x in (v if isinstance(v, list) else [])]
    return order if sorted(order) == sorted(ids) and len(set(order)) == len(order) else None


def _choice(qtype: str, payload: dict[str, Any], solution: dict[str, Any], problems: list[str]) -> tuple[dict, dict] | None:
    opts = _options(payload.get("options"), problems)
    if opts is None:
        return None
    ids = [o["id"] for o in opts]
    why, explanation = _why(solution.get("why"), set(ids)), _s(solution.get("explanation"))
    if qtype == "single_choice":
        correct = str(solution.get("correct") or "")
        if correct not in ids:
            problems.append("the right answer is not one of the options")
            return None
        return {"options": opts}, {"correct": correct, "why": why, "explanation": explanation}
    if qtype == "multiple_choice":
        correct = [str(x) for x in (solution.get("correct") if isinstance(solution.get("correct"), list) else [])]
        if not correct or any(c not in ids for c in correct) or len(set(correct)) != len(correct):
            problems.append("the right answers are not options (or none, or one twice)")
            return None
        pub: dict[str, Any] = {"options": opts}
        lo, hi = _int(payload.get("min"), 1, len(ids)), _int(payload.get("max"), 1, len(ids))
        if lo is not None:
            pub["min"] = lo
        if hi is not None and (lo is None or hi >= lo):
            pub["max"] = hi
        return pub, {"correct": correct, "why": why, "explanation": explanation}
    if qtype == "ranking":
        order = _order(solution.get("order"), ids)
        if order is None:
            problems.append("the order is not every option once")
            return None
        return {"options": opts}, {"order": order, "explanation": explanation}
    # sjt: the model's reference judgement, never the employer's key
    ask = payload.get("ask") if payload.get("ask") in ("most_least", "rank") else "most_least"
    sol: dict[str, Any] = {"why": why, "explanation": explanation, "basis": "reference"}
    order = _order(solution.get("order"), ids) if solution.get("order") else None
    if ask == "rank":
        if order is None:
            problems.append("a ranked SJT needs the order of every option")
            return None
        sol.update(order=order, most=order[0], least=order[-1])
    else:
        most, least = str(solution.get("most") or ""), str(solution.get("least") or "")
        if most not in ids or least not in ids:
            problems.append("the most / least effective answers are not options")
            return None
        if most == least:
            problems.append("the most and the least effective answers are the same")
            return None
        sol.update(most=most, least=least)
        if order is not None:
            sol["order"] = order
    return {"scenario": _s(payload.get("scenario")), "options": opts, "ask": ask}, sol


def _codes(v: Any) -> dict[str, str]:
    return {k.lower(): x for k, x in _pairs(v, "language", "code", CAP["code"]).items() if x}


def _coding(payload: dict[str, Any], solution: dict[str, Any], problems: list[str]) -> tuple[dict, dict] | None:
    starter = _codes(payload.get("starter"))
    langs = [x.lower() for x in _strs(payload.get("languages"), 12, 20)] or list(starter)
    if not langs:
        problems.append("a coding question names no language")
        return None
    examples = [{"input": _s(e.get("input"), 2000), "output": _s(e.get("output"), 2000), "explanation": _s(e.get("explanation"), 2000)}
                for e in (payload.get("examples") if isinstance(payload.get("examples"), list) else [])[:CAP["examples"]] if isinstance(e, dict)]
    comp = solution.get("complexity") if isinstance(solution.get("complexity"), dict) else {}
    tests = [{"input": _s(t.get("input"), 2000), "output": _s(t.get("output"), 2000)}
             for t in (solution.get("tests") if isinstance(solution.get("tests"), list) else [])[:CAP["examples"]] if isinstance(t, dict)]
    sol = {"approach": _s(solution.get("approach")), "code": _codes(solution.get("code")), "complexity": {"time": _line(comp.get("time"), 100), "space": _line(comp.get("space"), 100)},
           "tests": tests, "points": _strs(solution.get("points"))}
    if not sol["approach"] and not sol["code"]:
        problems.append("a coding question without an approach or a reference solution")
        return None
    return {"languages": langs, "starter": {k: v for k, v in starter.items() if k in langs}, "input": _s(payload.get("input"), 2000),
            "output": _s(payload.get("output"), 2000), "examples": examples, "constraints": _strs(payload.get("constraints"))}, sol


def _rows(v: Any, width: int) -> list[list[Any]]:
    out = []
    for r in (v if isinstance(v, list) else [])[:CAP["rows"]]:
        if isinstance(r, list):
            out.append([x if isinstance(x, (int, float)) or x is None else _s(x, 500) for x in r[:width]])
    return out


def _sql(payload: dict[str, Any], solution: dict[str, Any], problems: list[str]) -> tuple[dict, dict] | None:
    tables = []
    for t in (payload.get("tables") if isinstance(payload.get("tables"), list) else [])[:CAP["tables"]]:
        if not isinstance(t, dict) or not _line(t.get("name"), 80):
            continue
        cols = [{"name": _line(c.get("name"), 80), "type": _line(c.get("type"), 40)} for c in (t.get("columns") if isinstance(t.get("columns"), list) else [])[:CAP["columns"]]
                if isinstance(c, dict) and _line(c.get("name"), 80)]
        if cols:
            tables.append({"name": _line(t["name"], 80), "columns": cols, "rows": _rows(t.get("rows"), len(cols))})
    query = _s(solution.get("query"), CAP["code"])
    if not tables or not query:
        problems.append("an SQL question needs its tables and a reference query")
        return None
    res = solution.get("result") if isinstance(solution.get("result"), dict) else {}
    rcols = _strs(res.get("columns"), CAP["columns"], 80)
    return ({"dialect": _line(payload.get("dialect"), 40) or "SQL", "tables": tables, "expected_columns": _strs(payload.get("expected_columns"), CAP["columns"], 80)},
            {"query": query, "result": {"columns": rcols, "rows": _rows(res.get("rows"), len(rcols) or CAP["columns"])}, "explanation": _s(solution.get("explanation")),
             "points": _strs(solution.get("points"))})


def _open(qtype: str, payload: dict[str, Any], solution: dict[str, Any], problems: list[str]) -> tuple[dict, dict] | None:
    sol = {"points": _strs(solution.get("points")), "outline": _s(solution.get("outline")), "model_answer": _s(solution.get("model_answer")),
           "follow_ups": _strs(solution.get("follow_ups")), "pitfalls": _strs(solution.get("pitfalls"))}
    if not sol["points"] and not sol["outline"]:
        problems.append("an open question without the points of a good answer")
        return None
    if qtype == "video":
        return {"prep_seconds": _int(payload.get("prep_seconds"), 0, 600) or 30, "answer_seconds": _int(payload.get("answer_seconds"), 10, 1800) or 120}, sol
    pub: dict[str, Any] = {}
    if _s(payload.get("context")):
        pub["context"] = _s(payload.get("context"))
    for k in ("requirements", "constraints"):
        if _strs(payload.get(k)):
            pub[k] = _strs(payload.get(k))
    if payload.get("star") is not None:
        pub["star"] = bool(payload.get("star"))
    return pub, sol


def validate_question(q: dict[str, Any], *, claim_ids: set[int]) -> tuple[dict[str, Any] | None, list[str]]:
    """Check one question (as the model or the applicant wrote it). Returns (clean, problems): ``clean`` is
    {qtype, title, prompt, payload, solution, difficulty, minutes, competencies, component, provenance,
    provenance_note} or None when it cannot be used (an unknown qtype, no prompt, options that break the scoring);
    ``problems`` says what was wrong or changed."""
    problems: list[str] = []
    if not isinstance(q, dict):
        return None, ["a question is an object"]
    qtype = str(q.get("qtype") or "")
    if qtype not in QTYPES:
        return None, [f"unknown qtype {qtype!r}"]
    prompt = strip_tokens(_s(q.get("prompt")), claim_ids)
    payload = q.get("payload") if isinstance(q.get("payload"), dict) else {}
    solution = q.get("solution") if isinstance(q.get("solution"), dict) else {}
    if not prompt and not (qtype == "sjt" and _s(payload.get("scenario"))):
        return None, ["a question without a prompt"]
    if qtype in SCORED:
        parts = _choice(qtype, payload, solution, problems)
    elif qtype == "coding":
        parts = _coding(payload, solution, problems)
    elif qtype == "sql":
        parts = _sql(payload, solution, problems)
    else:
        parts = _open(qtype, payload, solution, problems)
    if parts is None:
        return None, problems
    provenance = str(q.get("provenance") or "original")
    if provenance not in PROVENANCE:
        problems.append(f"unknown provenance {provenance!r}: original")
        provenance = "original"
    difficulty = str(q.get("difficulty") or "")
    clean = {"qtype": qtype, "title": _line(q.get("title")) or _line(prompt, 120), "prompt": prompt, "payload": _strip_all(parts[0], claim_ids),
             "solution": _strip_all(parts[1], claim_ids), "difficulty": difficulty if difficulty in DIFFICULTIES else "", "minutes": _int(q.get("minutes"), 1, 240),
             "competencies": _strs(q.get("competencies"), 8, 80), "component": _slug(q.get("component")), "provenance": provenance,
             "provenance_note": _s(q.get("provenance_note"), 1000)}
    return clean, problems


# --- checking a piece's content ----------------------------------------------------------------------------------------

def _block(b: Any, ctx: dict[str, Any], problems: list[str]) -> dict[str, Any] | None:
    if not isinstance(b, dict):
        return None
    t = str(b.get("type") or "")
    if t not in BLOCK_TYPES:
        problems.append(f"a block of unknown type {t!r} was dropped")
        return None
    c = ctx["claims"]
    out: dict[str, Any] = {"type": t}
    if t in ("markdown", "takeaway"):
        out["text"] = strip_tokens(_s(b.get("text")), c)
        ok = bool(out["text"])
    elif t == "definition":
        out.update(term=_line(b.get("term")), text=strip_tokens(_s(b.get("text")), c))
        ok = bool(out["term"] and out["text"])
    elif t == "code":
        out.update(language=_line(b.get("language"), 20).lower() or "text", code=_s(b.get("code"), CAP["code"]), caption=strip_tokens(_line(b.get("caption")), c))
        ok = bool(out["code"])
    elif t == "example":
        out.update(title=_line(b.get("title")), problem=strip_tokens(_s(b.get("problem")), c), steps=[strip_tokens(x, c) for x in _strs(b.get("steps"), CAP["list"], 2000)],
                   result=strip_tokens(_s(b.get("result")), c))
        ok = bool(out["problem"] or out["steps"])
    elif t == "table":
        cols = _strs(b.get("columns"), CAP["columns"], 200)
        out.update(caption=strip_tokens(_line(b.get("caption")), c), columns=cols, rows=[[strip_tokens(str(x if x is not None else ""), c) for x in r] for r in _rows(b.get("rows"), len(cols))])
        ok = bool(cols)
    elif t == "steps":
        items = [{"title": _line(i.get("title")), "text": strip_tokens(_s(i.get("text"), 2000), c)} for i in (b.get("items") if isinstance(b.get("items"), list) else [])[:CAP["list"]]
                 if isinstance(i, dict)]
        out["items"] = [i for i in items if i["title"] or i["text"]]
        ok = bool(out["items"])
    elif t in ("pitfalls", "checklist"):
        out["items"] = [strip_tokens(x, c) for x in _strs(b.get("items"), CAP["list"], 2000)]
        ok = bool(out["items"])
    elif t == "question_ref":
        out["key"] = _line(b.get("key"), 64)
        ok = bool(out["key"]) and (ctx["keys"] is None or out["key"] in ctx["keys"])
    elif t == "set_ref":
        n = _int(b.get("set_id"), 1, 2**31)
        out["set_id"] = n
        ok = n is not None and (ctx["roots"] is None or n in ctx["roots"])
    elif t == "resource":
        out.update(title=_line(b.get("title")), url=_line(b.get("url"), 2000), note=strip_tokens(_s(b.get("note"), 2000), c))
        ok = out["url"].lower().startswith(("http://", "https://"))
    else:  # context_ref: the page says the live date / format / component from the session
        out["what"] = str(b.get("what") or "")
        if b.get("component"):
            out["component"] = _slug(b.get("component"))
        ok = out["what"] in CONTEXT_REFS
    if not ok:
        problems.append(f"an empty or broken {t} block was dropped")
        return None
    bid = _line(b.get("id"), 40)
    if not bid or bid in ctx["block_ids"]:
        bid = f"b{len(ctx['block_ids']) + 1}"
        while bid in ctx["block_ids"]:
            bid += "x"
    ctx["block_ids"].add(bid)
    return {"id": bid, **out}


def _sections_of(v: Any, ctx: dict[str, Any], problems: list[str]) -> list[dict[str, Any]]:
    out, seen = [], set()
    for n, sec in enumerate((v if isinstance(v, list) else [])[:CAP["sections"]]):
        if not isinstance(sec, dict):
            continue
        sid = _line(sec.get("id"), 40) or f"s{n + 1}"
        if sid in seen:
            sid = f"s{n + 1}-{len(seen)}"
        seen.add(sid)
        blocks = [x for x in (_block(b, ctx, problems) for b in (sec.get("blocks") if isinstance(sec.get("blocks"), list) else [])[:CAP["blocks"]]) if x is not None]
        title = strip_tokens(_line(sec.get("title")), ctx["claims"])
        if not blocks and not title:
            continue
        out.append({"id": sid, "title": title, "blocks": blocks})
    return out


def _roots_in(v: Any, roots: set[int] | None, what: str, problems: list[str]) -> list[int]:
    got = _ids(v, roots) if roots is not None else _ids(v, {n for n in (_int(x, 1, 2**31) for x in (v if isinstance(v, list) else [])) if n})
    if isinstance(v, list) and len(got) < len(v):
        problems.append(f"{what}: a piece that is not in this preparation was dropped")
    return got


def validate_content(ctype: str, content: Any, *, claim_ids: set[int], question_keys: set[str] | None = None, roots: set[int] | None = None) -> tuple[dict[str, Any], list[str]]:
    """Check a piece's ``content`` of this ctype. ``claim_ids``: the session's claims (a citation of another is taken
    out); ``question_keys`` / ``roots``: the question families and the pieces (first-version ids) it may point at (None:
    not checked). Returns (clean, problems). ValueError: an unknown ctype, or content that is not an object."""
    if ctype not in CTYPES:
        raise ValueError(f"ctype is one of {', '.join(CTYPES)}")
    if ctype == "legacy_document":
        return {}, []
    if not isinstance(content, dict):
        raise ValueError("the content is an object")
    problems: list[str] = []
    ctx = {"claims": set(claim_ids), "keys": question_keys, "roots": roots, "block_ids": set()}
    c = ctx["claims"]
    if ctype == "knowledge_module":
        sections = _sections_of(content.get("sections"), ctx, problems)
        if not sections:
            raise ValueError("a module needs at least one section")
        return {"sections": sections, "set_ids": _roots_in(content.get("set_ids"), roots, "set_ids", problems),
                "prerequisites": [strip_tokens(x, c) for x in _strs(content.get("prerequisites"))]}, problems
    if ctype == "question_set":
        keys = [str(k) for k in (content.get("question_keys") if isinstance(content.get("question_keys"), list) else [])]
        kept = [k for k in dict.fromkeys(keys) if question_keys is None or k in question_keys][:CAP["questions"]]
        if len(kept) < len(keys):
            problems.append("a question that is not in this preparation (or named twice) was dropped from the set")
        cfg = content.get("config") if isinstance(content.get("config"), dict) else {}
        return {"intro": strip_tokens(_s(content.get("intro")), c), "question_keys": kept,
                "config": {"minutes": _int(cfg.get("minutes"), 1, 600) if cfg.get("minutes") not in (None, "") else None, "allow_back": bool(cfg.get("allow_back", True))},
                "module_ids": _roots_in(content.get("module_ids"), roots, "module_ids", problems)}, problems
    if ctype == "interview_guide":
        fmt = []
        for f in (content.get("format") if isinstance(content.get("format"), list) else [])[:CAP["items"]]:
            if isinstance(f, dict) and _line(f.get("label")):
                fmt.append({"label": _line(f.get("label")), "value": strip_tokens(_s(f.get("value"), 2000), c),
                            "status": f.get("status") if f.get("status") in STATUSES else "unknown", "claim_ids": _ids(f.get("claim_ids"), c)})
        return {"format": fmt, "sections": _sections_of(content.get("sections"), ctx, problems),
                "set_ids": _roots_in(content.get("set_ids"), roots, "set_ids", problems)}, problems
    if ctype == "checklist":
        items, seen = [], set()
        for n, it in enumerate((content.get("items") if isinstance(content.get("items"), list) else [])[:CAP["items"]]):
            if not isinstance(it, dict) or not _s(it.get("text"), 1000):
                continue
            iid = _line(it.get("id"), 40) or f"i{n + 1}"
            if iid in seen:
                iid = f"i{n + 1}-{len(seen)}"
            seen.add(iid)
            items.append({"id": iid, "text": strip_tokens(_s(it.get("text"), 1000), c), "required": bool(it.get("required")), "claim_ids": _ids(it.get("claim_ids"), c),
                          "group": _line(it.get("group"), 80)})
        if not items:
            raise ValueError("a checklist needs at least one item")
        return {"items": items}, problems
    if ctype == "company_brief":
        sections = _sections_of(content.get("sections"), ctx, problems)
        if not sections:
            raise ValueError("a brief needs at least one section")
        return {"sections": sections}, problems
    url = _line(content.get("url"), 2000)
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("an external resource needs an http(s) address")
    return {"url": url, "title": _line(content.get("title")) or url, "note": strip_tokens(_s(content.get("note"), 2000), c), "kind": _line(content.get("kind"), 40)}, problems


# --- answers and the program's own score ----------------------------------------------------------------------------------

def check_response(qtype: str, payload: dict[str, Any], response: Any) -> dict[str, Any]:
    """The applicant's response to a question of this type, checked and cut to size (what is stored). ValueError: a
    response the question cannot take (an option that is not there, no text)."""
    if not isinstance(response, dict):
        raise ValueError("the response is an object")
    ids = [o.get("id") for o in (payload or {}).get("options") or [] if isinstance(o, dict)]
    if qtype == "single_choice":
        if response.get("choice") not in ids:
            raise ValueError("choose one of the options")
        return {"choice": response["choice"]}
    if qtype == "multiple_choice":
        ch = response.get("choices")
        if not isinstance(ch, list) or not ch or any(x not in ids for x in ch):
            raise ValueError("choose among the options")
        return {"choices": list(dict.fromkeys(ch))}
    if qtype == "ranking" or (qtype == "sjt" and (payload or {}).get("ask") == "rank"):
        if _order(response.get("order"), ids) is None:
            raise ValueError("put every option in order once")
        return {"order": [str(x) for x in response["order"]]}
    if qtype == "sjt":
        most, least = response.get("most"), response.get("least")
        if most not in ids or least not in ids or most == least:
            raise ValueError("choose the most and the least effective answers (two different ones)")
        return {"most": most, "least": least}
    if qtype == "coding":
        lang, code = _line(response.get("language"), 20).lower(), str(response.get("code") or "")[:50000]
        if not code.strip():
            raise ValueError("the code is needed")
        return {"language": lang or ((payload or {}).get("languages") or ["text"])[0], "code": code}
    if qtype == "sql":
        query = str(response.get("query") or "")[:20000]
        if not query.strip():
            raise ValueError("the query is needed")
        return {"query": query}
    text = str(response.get("text") or "")[:30000]
    out: dict[str, Any] = {"text": text}
    star = response.get("star")
    if isinstance(star, dict):
        out["star"] = {k: str(star.get(k) or "")[:8000] for k in ("s", "t", "a", "r")}
        if not text.strip():
            out["text"] = "\n\n".join(v for v in out["star"].values() if v.strip())
    if qtype == "video":
        out["prep_used"], out["answer_used"] = _int(response.get("prep_used"), 0, 3600), _int(response.get("answer_used"), 0, 3600)
        out["aloud"] = bool(response.get("aloud"))      # (answered aloud, not written: kept so a reload shows it as such)
    if not out["text"].strip() and qtype != "video":
        raise ValueError("the answer is needed")
    return out


def answer_text(qtype: str, response: dict[str, Any]) -> str:
    """The response as text (the attempt's ``answer``: what the model reads, what a quote is looked for in)."""
    if qtype == "coding":
        return str(response.get("code") or "")
    if qtype == "sql":
        return str(response.get("query") or "")
    if qtype in SCORED:
        return ""
    return str(response.get("text") or "")


def score(qtype: str, payload: dict[str, Any], solution: dict[str, Any], response: dict[str, Any]) -> dict[str, Any] | None:
    """The program's score of a response: {points, max, correct, detail} for the choice types; None for the types only
    the model can judge. The SJT is scored against the model's reference judgement (2 points: most, least)."""
    solution, response = solution or {}, response or {}
    if qtype == "single_choice":
        ok = response.get("choice") == solution.get("correct")
        return {"points": int(ok), "max": 1, "correct": ok, "detail": {"chosen": response.get("choice"), "expected": solution.get("correct")}}
    if qtype == "multiple_choice":
        want, got = set(solution.get("correct") or []), set(response.get("choices") or [])
        ok = want == got
        return {"points": int(ok), "max": 1, "correct": ok,
                "detail": {"right": sorted(want & got), "wrong": sorted(got - want), "missed": sorted(want - got), "partial": round(len(want & got) / len(want), 2) if want else 0}}
    if qtype == "ranking":
        order, want = list(response.get("order") or []), list(solution.get("order") or [])
        right = [i < len(order) and order[i] == w for i, w in enumerate(want)]
        return {"points": sum(right), "max": len(want), "correct": bool(want) and all(right), "detail": {"positions": right}}
    if qtype == "sjt":
        order = response.get("order")
        most = order[0] if isinstance(order, list) and order else response.get("most")
        least = order[-1] if isinstance(order, list) and order else response.get("least")
        m, le = most == solution.get("most"), least == solution.get("least")
        return {"points": int(m) + int(le), "max": 2, "correct": m and le, "detail": {"most": m, "least": le, "basis": "reference"}}
    return None


# --- what of a question the page gets ----------------------------------------------------------------------------------

def public_question(row: Any) -> dict[str, Any]:
    """A question without its solution: {id, key, version, current, replaces_id, set_id, session_id, qtype, title,
    prompt, payload, difficulty, minutes, competencies, component, provenance, provenance_note, language, created_at}."""
    return {"id": row.id, "key": row.key, "version": row.version, "current": bool(row.current), "replaces_id": row.replaces_id, "set_id": row.set_id,
            "session_id": row.session_id, "qtype": row.qtype, "title": row.title or "", "prompt": row.prompt or "", "payload": dict(row.payload or {}),
            "difficulty": row.difficulty or "", "minutes": row.minutes, "competencies": list(row.competencies or []), "component": row.component or "",
            "provenance": row.provenance or "original", "provenance_note": row.provenance_note or "", "language": row.language or "",
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None}


def question_json(row: Any, *, solution: bool) -> dict[str, Any]:
    """public_question, and ``solution`` when asked for (the program's own use, or a reveal the practice allows)."""
    out = public_question(row)
    if solution:
        out["solution"] = dict(row.solution or {})
    return out
