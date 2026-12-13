"""Extractive content plan shared by the résumé, letter, history and project renderers."""

from __future__ import annotations

import copy
from pathlib import Path
import re

from docx import Document
from docx.text.paragraph import Paragraph

from .material_selection import PLACEHOLDER, W, open_docx, paragraphs, terms


def _tokens(text):
    tokens = terms(text)
    for span in re.findall(r"[\u3400-\u9fff]{2,}", text):
        tokens.update(span[i:i + 2] for i in range(len(span) - 1))
    return tokens


def choose(projects, description, *, capacity=3, locked=(), excluded=()):
    """Cover new requirements first. Never fill spare slots with unrelated claims."""
    by_key = {p["key"]: p for p in projects if p.get("bullets")}
    locked = list(dict.fromkeys(locked))
    denied = set(excluded)
    if len(locked) > capacity or any(k not in by_key or k in denied for k in locked):
        return {"selected": [], "alternatives": [], "reasons": ["locked"]}
    wanted = _tokens(description)
    hits = {key: wanted & _tokens("\n".join([p["title"], *p["bullets"]])) for key, p in by_key.items()}
    selected, covered = [], set()

    def include(key, reason):
        selected.append({**by_key.pop(key), "reason": reason, "hits": sorted(hits[key])})
        covered.update(hits[key])

    for key in locked:
        include(key, "locked")
    while len(selected) < capacity:
        pool = [k for k in by_key if k not in denied and hits[k]]
        if not pool:
            break
        key = max(pool, key=lambda k: (len(hits[k] - covered), len(hits[k])))
        include(key, "coverage" if hits[key] - covered else "similar")
    others = [{"key": k, "title": p["title"], "hits": sorted(hits[k]),
               "reason": "excluded" if k in denied else "unmatched" if not hits[k]
               else "similar" if not hits[k] - covered else "capacity"} for k, p in by_key.items()]
    return {"selected": selected, "alternatives": others, "reasons": [] if selected else ["evidence"]}


def pick(projects, job, *, capacity=3, locked=(), excluded=(), instructions=""):
    """The model reads the posting and the applicant's projects and picks the ones that make the best case. Without a
    model the keyword overlap of ``choose`` decides, and the result says which did (``by``)."""
    from . import llm

    by_key = {p["key"]: p for p in projects if p.get("bullets") and p["key"] not in set(excluded)}
    fixed = [k for k in dict.fromkeys(locked) if k in by_key]
    description = f"{job.title}\n{job.jd_text or job.summary or ''}"
    if by_key and len(fixed) < capacity:
        listing = "\n\n".join(f"[{key}] {p['title']}\n" + "\n".join("- " + b for b in p["bullets"]) for key, p in by_key.items())
        prompt = (f"<job>\nCompany: {job.company}\nTitle: {job.title}\n\n{job.jd_text or job.summary or ''}\n</job>\n\n"
                  f"<projects>\n{listing}\n</projects>\n\n"
                  + (f"<instructions_from_applicant>\n{instructions}\n</instructions_from_applicant>\n\n" if instructions else "")
                  + f"Pick up to {capacity} projects (their ids in brackets) that together make the strongest case for this "
                  "posting, most relevant first, and say in a few words why each fits."
                  + (f" These are already chosen and count toward the limit: {', '.join(fixed)}." if fixed else ""))
        schema = llm.obj({"picks": {"type": "array", "items": llm.obj({"id": {"type": "string"}, "why": {"type": "string"}})}})
        try:
            answer = llm.json(prompt, schema, system="You help an applicant choose which of their own projects to put on a "
                                                     "résumé for one posting. Use only the ids given.")
            wanted = [str(row.get("id", "")).strip("[] ") for row in answer.get("picks") or []]
            keys = list(dict.fromkeys([*fixed, *(k for k in wanted if k in by_key)]))[:capacity]
            if keys:
                why = {str(row.get("id", "")).strip("[] "): str(row.get("why", ""))[:200] for row in answer.get("picks") or []}
                selected = [{**by_key[k], "reason": "locked" if k in fixed else "model", "hits": [], "why": why.get(k, "")}
                            for k in keys]
                others = [{"key": k, "title": p["title"], "hits": [], "reason": "capacity"} for k, p in by_key.items() if k not in keys]
                return {"selected": selected, "alternatives": others, "reasons": [], "by": "model"}
        except (llm.LLMError, ValueError, TypeError, AttributeError):
            pass
    return {**choose(projects, description, capacity=capacity, locked=locked, excluded=excluded), "by": "keywords"}


def lines(projects):
    return [text for project in projects for text in (project["title"], *project["bullets"]) if text]


def validate_claims(projects, originals):
    """Do not allow a renderer or model to move facts between projects."""
    source = {p["key"]: p for p in originals}
    if len(set(p["key"] for p in projects)) != len(projects):
        raise ValueError("duplicate")
    for project in projects:
        original = source.get(project["key"])
        if (not original or original["title"] != project["title"]
                or original["bullets"] != project["bullets"] or project.get("ref") != original.get("ref")):
            raise ValueError("claim")


def _replace(doc, node, values):
    if any(node.find(".//" + W + key) is not None for key in
           ("sectPr", "drawing", "hyperlink", "fldChar", "instrText", "object", "txbxContent")):
        raise ValueError("locked")
    original = copy.deepcopy(node)
    for index, value in enumerate(values):
        if index:
            prior = node
            node = copy.deepcopy(original)
            prior.addnext(node)
        paragraph = Paragraph(node, doc)
        style = paragraph.runs[0]._r.rPr if paragraph.runs else None
        paragraph.clear()
        run = paragraph.add_run(value)
        if style is not None:
            run._r.insert(0, copy.deepcopy(style))


def compose(plan: dict, template: Path | None = None, fields=None):
    """Build a new DOCX in memory. Only explicitly mapped paragraphs are writable."""
    projects, name = plan.get("selected", []), plan.get("name", "").strip()
    if not projects:
        raise ValueError("evidence")
    if template is None:
        doc = Document()
        if name:
            doc.add_heading(name, level=0)
        if plan.get("contact"):
            doc.add_paragraph(plan["contact"])
        for p in projects:
            doc.add_heading(p["title"], level=2)
            for bullet in p["bullets"]:
                doc.add_paragraph(bullet, style="List Bullet")
    else:
        doc = open_docx(template)
        values = {"name": [name], "contact": [plan.get("contact")], "projects": lines(projects)}
        fields = dict(fields or {})
        nodes = list(paragraphs(doc))
        if set(fields) - {key for key, _, _ in nodes if key.startswith("body:")}:
            raise ValueError("mapping")
        used = set()
        for key, node, text in nodes:
            marker = re.fullmatch(r"\s*\{\{(\w+)\}\}\s*", text)
            field = fields.get(key) or (marker.group(1).lower() if marker and key.startswith("body:") else "")
            if not field:
                continue
            if field not in values or (field != "name" and not all(values[field])) or field in used:
                raise ValueError("mapping")
            _replace(doc, node, values[field])
            used.add(field)
        if "projects" not in used:
            raise ValueError("mapping")
    text = "\n".join(t for _, _, t in paragraphs(doc))
    if PLACEHOLDER.search(text) or any(t not in text for t in [name, *lines(projects)] if t):
        raise ValueError("placeholder")
    return doc


def pdf_problems(path, required):
    """Check the actual conversion, including locked lines, without relying on a successful exit."""
    from pypdf import PdfReader

    text = "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    return text_problems(text, required)


def text_problems(text, required):
    """Keep numbers and punctuation intact when checking the text actually drawn in the PDF."""
    def plain(value):
        return re.sub(r"\s+", "", value).replace("\u00ad", "")

    if PLACEHOLDER.search(text) or "\ufffd" in text or not text.strip():
        return ["placeholder"]
    extracted = plain(text)
    return ["missing_text"] if any(plain(t) not in extracted for t in required if t) else []
