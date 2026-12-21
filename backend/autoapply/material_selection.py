"""Local capability checks and deterministic choice among permitted file versions."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

from docx import Document as Docx
from pypdf import PdfReader

ROLES = {"finished", "source", "template", "example", "scan", "reviewed"}
RESUMES = {"resume_site", "resume_portal", "resume_docx", "tailored_resume"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Unfilled template tokens only ("{{name}}", "[Your Name]", "<Insert company>", "Lorem ipsum"). Ordinary words such as
# "TBD", "TODO" or "placeholder" in a résumé's text are the applicant's words, not a sign of a template.
PLACEHOLDER = re.compile(
    r"\{\{[^{}]{1,100}\}\}|\[\s*(?:your |insert |name\s*\]|company\s*\]|date\s*\]|position\s*\]|email\s*\])"
    r"|<\s*(?:your |insert )|\blorem ipsum\b", re.I)


def safe_link(value: str) -> bool:
    try:
        url = urlsplit(value)
        if not value or re.search(r"[\s\\\x00-\x1f]|%0[ad]", value, re.I):
            return False
        if url.scheme == "mailto":
            local, _, domain = url.path.partition("@")
            return bool(local and domain and "@" not in domain and not url.query and not url.fragment)
        return bool(url.scheme in ("https", "http") and url.hostname and url.username is None)
    except ValueError:
        return False


def docx_parts(doc):
    """Inspect existing parts only. Access through section.header would create empty headers."""
    yield "body", doc.element.body
    for part in doc.part.package.parts:
        if re.fullmatch(r"/word/(?:header|footer)\d+\.xml", str(part.partname)):
            yield str(part.partname), part.element


def paragraphs(doc):
    for part, root in docx_parts(doc):
        for index, p in enumerate(root.iter(W + "p")):
            text = "".join(t.text or "" for t in p.iter(W + "t")
                           if next(t.iterancestors(W + "p")) is p)
            yield f"{part}:{index}", p, text


def open_docx(path):
    with ZipFile(path) as archive:
        files = archive.infolist()
        if len(files) > 2048 or sum(f.file_size for f in files) > 64 * 1024 * 1024:
            raise ValueError("too_large")
        if any("vbaproject" in f.filename.lower() for f in files):
            raise ValueError("unsafe_document")
    doc = Docx(str(path))
    for part in doc.part.package.parts:
        for rel in part.rels.values():
            if rel.is_external and (not rel.reltype.endswith("/hyperlink") or not safe_link(rel.target_ref)):
                raise ValueError("unsafe_link")
    for _, root in docx_parts(doc):
        if any(re.search(r"\b(?:DDE|DDEAUTO|INCLUDETEXT|INCLUDEPICTURE|LINK)\b", field.text or "", re.I)
               for field in root.iter(W + "instrText")):
            raise ValueError("unsafe_document")
    return doc


def read_text(path: Path) -> str:
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".pdf":
        return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    if ext == ".docx":
        return "\n".join(text for _, _, text in paragraphs(open_docx(path)))
    if ext in {".md", ".txt", ".tex"}:
        return path.read_text(encoding="utf-8-sig")
    return ""


def _outline(doc) -> dict:
    fields, layout = [], dict(table=0, textbox=0, list=0, manual=0, paragraph=0, heading=0)
    for key, p, text in paragraphs(doc):
        style = p.find(W + "pPr/" + W + "pStyle")
        name = (style.get(W + "val") or "").lower() if style is not None else ""
        if next(p.iterancestors(W + "txbxContent"), None) is not None:
            kind = "textbox"
        elif next(p.iterancestors(W + "tc"), None) is not None:
            kind = "table"
        elif name.startswith("list") or p.find(W + "pPr/" + W + "numPr") is not None:
            kind = "list"
        elif re.match(r"^\s*[•●▪·*-]\s+", text):
            kind = "manual"
        elif name.startswith("heading") or text.isupper():
            kind = "heading"
        else:
            kind = "paragraph"
        layout[kind] += 1
        marker = re.fullmatch(r"\s*\{\{(name|contact|projects|experience|education|summary|body|recipient|date|signature)\}\}\s*", text, re.I)
        if key.startswith("body:") and kind != "textbox" and len(fields) < 300:
            fields.append({"key": key, "kind": kind, "field": marker.group(1).lower() if marker else "",
                           "label": text[:100], "locked": p.find(".//" + W + "drawing") is not None
                           or p.find(".//" + W + "sectPr") is not None or p.find(".//" + W + "hyperlink") is not None})
    return {"fields": fields, "layout": layout}


def inspect_file(path: Path, kind: str, role: str = "") -> dict:
    """Diagnose bytes independently of authorisation. A requested role cannot turn a blank into a finished file."""
    path = Path(path)
    fmt = path.suffix.lower().lstrip(".")
    role = role or {"cl_template": "template", "cl_example": "example", "source": "source",
                    "resume_docx": "source"}.get(kind, "finished")
    out = dict(format=fmt, role=role, can_send=False, can_read=False, can_edit=False,
               can_reference=False, reasons=[], fields=[])
    reasons = out["reasons"]
    if role not in ROLES:
        reasons.append("role")
        return out
    try:
        if not path.is_file() or not path.stat().st_size:
            reasons.append("empty")
            return out
        if fmt == "doc":
            reasons.append("legacy_doc")
            return out
        if fmt in {"zip", "tex"}:
            out.update(role=role if role in ("source", "template", "example") else "source", project=True)
            reasons.append("project")
            return out
        if fmt == "docx":
            doc = open_docx(path)
            text = "\n".join(t for _, _, t in paragraphs(doc))
            out.update(_outline(doc))
            out["can_edit"] = role != "example" and kind != "cl_example"
        elif fmt == "pdf":
            pdf = PdfReader(str(path))
            if (pdf.is_encrypted and not pdf.decrypt("")) or not pdf.pages or any(page.mediabox.width <= 0 or page.mediabox.height <= 0 for page in pdf.pages):
                reasons.append("unreadable")
                return out
            out["pages"] = len(pdf.pages)
            text = "\n".join(p.extract_text() or "" for p in pdf.pages)
            if not text.strip() and any(len(p.images) for p in pdf.pages):
                # A scan has no text to read. One the applicant keeps in their library is sendable as it is
                # (material_versions.sendable); a copy made for one application is not by this alone.
                out["role"] = "reviewed" if role == "reviewed" else "scan"
                reasons.append("image_only")
                return out
            for page in pdf.pages:
                for annot in page.get("/Annots", []):
                    action = annot.get_object().get("/A")
                    if action:
                        action = action.get_object()
                        if action.get("/S") not in {"/URI", "/GoTo"} or ("/URI" in action and not safe_link(str(action["/URI"]))):
                            reasons.append("unsafe_link")
                            return out
        elif fmt in {"md", "txt"}:
            text = read_text(path)
        else:
            reasons.append("format")
            return out
    except Exception as exc:  # malformed caller-supplied PDF and OOXML have many parser-specific failures
        reasons.append(str(exc) if str(exc) in ("unsafe_link", "unsafe_document", "too_large") else "unreadable")
        return out
    out["can_read"] = bool(text.strip())
    if not text.strip() or (kind in RESUMES and all(
        re.fullmatch(r"résumé|resume|cv|curriculum vitae|name|contact(?: information)?|education|skills|projects?|experience",
                     line.strip(), re.I) for line in text.splitlines() if line.strip()
    )):
        reasons.append("empty")
        if fmt == "docx" and role != "example":
            out["role"] = "template"
    elif PLACEHOLDER.search(text):
        # A real unfilled token ("{{name}}", "[Your Name]"): a layout to fill, said as a note on the file.
        reasons.append("placeholder")
        if fmt == "docx" and role != "example":
            out["role"] = "template"
    elif role == "example" or kind == "cl_example":
        out.update(role="example", can_reference=True)
        reasons.append("example")
    elif kind in {"cl_template", "source"} or (role not in {"finished", "reviewed"} and not (kind in RESUMES and role == "source")):
        reasons.append("role")
    elif fmt not in {"docx", "pdf"}:
        reasons.append("format")
    else:
        out["can_send"] = True
    return out


def terms(text):
    words = (w.strip(".-") for w in re.findall(r"[\w][\w+#.-]*", (text or "").casefold()))
    return {w for w in words if len(w) > 1
            and w not in {"the", "for", "with", "and", "our", "you", "your", "to", "in", "of", "an", "on", "as",
                          "de", "et", "les", "la", "le", "des", "du", "un", "une", "pour", "en", "dans"}}


def _blocked(c, req):
    if c.get("state") != "active" or not c.get("permitted"):
        return "permission"
    if not c.get("valid"):
        return "changed"
    if req.get("kinds") and c["kind"] not in req["kinds"]:
        return "kind"
    if req.get("method", "direct") == "direct":
        # (a library scan, image only, is the applicant's file and eligible as it is)
        if not c.get("can_send") and c.get("reasons") != ["image_only"]:
            return next(iter(c.get("reasons") or []), "role")
        if req.get("original") and (c.get("derived") or c["role"] == "reviewed"):
            return "original"
        if req.get("reviewed") and not (c.get("reviewed") and c["role"] == "reviewed"):
            return "reviewed"
    elif c["role"] not in {"source", "template", "finished"} or not c.get("can_edit"):
        return "role"
    if reason := scope_problem(c, req):
        return reason
    if req.get("language") and req["language"] != c.get("language"):
        return "language"
    if req.get("formats") and c.get("format") not in req["formats"]:
        return "format"
    if req.get("max_bytes") and c.get("size_bytes", 0) > req["max_bytes"]:
        return "too_large"
    if c.get("expires"):
        try:
            if date.fromisoformat(c["expires"]) < date.today():
                return "expired"
        except ValueError:
            return "expired"
    return ""


def scope_problem(options, requirements):
    for key in ("channel", "direction"):
        if options.get(key + "s") and requirements.get(key) not in options[key + "s"]:
            return key
    return ""


def select(candidates: list[dict], requirements: dict) -> dict:
    """Eligibility precedes ranking. Several eligible files never stop the choice: the pinned one, then the one the
    applicant scoped to this posting, then their default, then - for a file sent as it is - the one made to be sent
    (a PDF before the Word file it is written in), then the best match, then the newest - and the result says which
    reason decided. (A résumé kept as a PDF and as Word, the Word one uploaded later, went out as the .docx.)"""
    pinned = requirements.get("version_id")
    ranked, alternatives = [], []
    wants = terms(requirements.get("description"))
    for c in candidates:
        why = _blocked(c, requirements)
        if not why and c["version_id"] in requirements.get("excluded_versions", []):
            why = "excluded"
        row = {"version_id": c["version_id"], "name": c.get("name", ""), "reason": why}
        alternatives.append(row)
        if why:
            continue
        hits = sorted(terms(c.get("text")) & wants)
        # (a PDF with its text: a scan has none, and the file chosen here is also the one postings are scored by -
        # a scan put before the readable Word file left every posting without a score)
        finished = requirements.get("method", "direct") == "direct" and c.get("format") == "pdf" and c.get("can_read", True)
        rank = (int(c["version_id"] == pinned), int(bool(c.get("directions"))),
                int(bool(c.get("channels"))), int(bool(c.get("default"))), int(finished), len(hits))
        row["hits"] = hits
        row["reason"] = next((key for key, yes in zip(("pinned", "preferred_direction", "preferred_channel", "default", "finished", "coverage"), rank) if yes), "eligible")
        ranked.append(((*rank, c.get("document_id") or 0, c["version_id"]), row))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    result = {"selected": None, "reasons": [], "alternatives": alternatives}
    if pinned is not None and (not ranked or not ranked[0][0][0]):
        result["reasons"] = ["invalid_pin"]
    elif not ranked:
        result["reasons"] = ["optional" if requirements.get("optional") else "missing"]
    else:
        top = ranked[0]
        reason = top[1]["reason"]
        if len(ranked) > 1 and ranked[1][0][:6] == top[0][:6]:
            reason = "newest"      # as good a match as another one: the newer file
        result.update(selected=top[1]["version_id"], reasons=[reason])
    return result
