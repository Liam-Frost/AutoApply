"""A document an application asks for, written by the model from the applicant's own material and typeset as a PDF.

The agent writes it (a work-history sheet, a portfolio summary, a statement): from the applicant's whole profile, their
résumé, the experience they saved and the posting. What the applicant typed is an instruction to the writer - what to
stress, how long - and may be empty. A second model pass notes what the material does not support; its notes are kept
with the document, which stays usable (as with the cover letter, materials.check_letter). A document only its issuer can
produce (a transcript, a proof of enrolment, a reference letter) is never written here."""
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import config, db, delivery_review as review, llm, material_versions as versions, supplements as sup
from .models import Application, Document, MaterialVersion, SupplementSheet

WRITTEN = ("history", "portfolio", "other")      # never "official" / "proof": only their issuer can produce them

WRITE_SYSTEM = """You write one document a job application asks for, in the applicant's name, from their own material.
The label says which document: a work-history sheet (every position the material lists, newest first: employer, title,
dates, place, and what they did there), a portfolio summary (the projects, what each one shows, the tools and links the
material names; when original files are appended, a short entry for each of them, in their order), or the document the
label names (a statement, a summary sheet). Write the whole document: an empty instruction still means a complete one.
The applicant's instruction, when there is one, says what to stress, what to leave out, how long; follow it.
Every statement about the applicant comes from the profile, the résumé, the stories or the saved experience: choose,
order, combine and rephrase as a good writer would, but never add an employer, a date, a number, a tool or an outcome
that the material does not state. Where the material lacks something the document would normally hold, leave it out.
Write in the language of the posting. Plain text: headings on their own line, short paragraphs, "- " for list items;
no Markdown emphasis. `title` is the document's own title as it appears at its top."""

WRITE_SCHEMA = llm.obj({
    "title": {"type": "string", "description": "the document's title, as printed at its top"},
    "text": {"type": "string", "description": "the whole document, plain text"},
})

CHECK_SYSTEM = """Check a document written for a job application against the applicant's own material (profile, résumé,
stories, saved experience). List every statement about the applicant that the material does not support, and every
part the document's label clearly calls for that is missing. Rewording, combining and summarising what the material says
is supported; a new fact is not."""

CHECK_SCHEMA = llm.obj({
    "unsupported_claims": {"type": "array", "items": {"type": "string"}},
    "missing": {"type": "array", "items": {"type": "string"}},
})

TITLES = {"history": "Work History", "portfolio": "Portfolio"}


def _material(app_id: int) -> dict:
    """What the writer reads: the applicant's whole profile and stories, the experience they saved (what they
    excluded aside, no grant first), their résumé and the posting."""
    from . import fact_review, materials

    with db.session() as s:
        app = s.get(Application, app_id)
        job = app.job
        req = {"channel": sup.channel(app), "direction": sup.material_plans._direction(s, job)}
        profile, stories = fact_review.application_context(s, app.id, req)
        posting = (f"Company: {job.company}\nTitle: {job.title}\n"
                   f"Documents asked for: {job.docs_required or ''}\n\n{job.jd_text or job.summary or ''}")
        try:
            resume = materials.resume_text(job)
        except Exception:  # noqa: BLE001 - no résumé on file: the profile and stories still are
            resume = ""
    return {"profile": profile, "stories": stories, "resume": resume, "posting": posting}


def _prompt(material: dict, label: str, instruction: str, appended: list[str]) -> str:
    return (f"<resume>\n{material['resume'] or '(none on file)'}\n</resume>\n\n<profile>\n{material['profile']}\n</profile>\n\n"
            f"<stories>\n{material['stories'] or '(none)'}\n</stories>\n\n<job>\n{material['posting']}\n</job>\n\n"
            f"<document_asked_for>\n{label}\n</document_asked_for>\n"
            + (f"\n<original_files_appended_in_order>\n" + "\n".join(appended) + "\n</original_files_appended_in_order>\n" if appended else "")
            + f"\n<instruction_from_applicant>\n{instruction or '(none: write the complete document from the material)'}\n</instruction_from_applicant>\n")


def write(app_id: int, item: dict, instruction: str, appended: list[str]) -> dict:
    """The model writes the document; a second pass notes its doubts. Returns {title, text, doubts}."""
    if item["kind"] not in WRITTEN:
        raise review.Conflict("unverified_attachment")
    material = _material(app_id)
    got = llm.json(_prompt(material, item["label"], instruction, appended), WRITE_SCHEMA, system=WRITE_SYSTEM)
    title = " ".join(str(got.get("title") or "").split())[:160] or TITLES.get(item["kind"], item["label"])
    text = str(got.get("text") or "").strip()
    if not text:
        raise llm.LLMError("the model wrote an empty document")
    doubts: list[str] = []
    try:
        checked = llm.json(f"<resume>\n{material['resume']}\n</resume>\n<profile>\n{material['profile']}\n</profile>\n"
                           f"<stories>\n{material['stories']}\n</stories>\n<document_asked_for>\n{item['label']}\n</document_asked_for>\n"
                           f"<document>\n{title}\n\n{text}\n</document>\n", CHECK_SCHEMA, system=CHECK_SYSTEM, small=True)
        doubts = ([f"unsupported: {c}" for c in checked.get("unsupported_claims") or []]
                  + [f"missing: {c}" for c in checked.get("missing") or []])
    except llm.LLMError:      # (the check is a note on the document, never a condition of it)
        doubts = []
    return {"title": title, "text": text, "doubts": [str(d)[:400] for d in doubts][:20]}


def register(s, app, item, name, blob, *, meta=None, library=False):
    dest = config.FILES / "other" / uuid4().hex / name
    dest.parent.mkdir(parents=True, exist_ok=False)
    from sqlalchemy import event

    # Roll back the two newly allocated private files along with rejected requests.
    created = [dest]
    @event.listens_for(s, "after_rollback", once=True)
    def discard(_):
        for path in created:
            path.unlink(missing_ok=True)
            path.parent.rmdir()

    dest.write_bytes(blob)
    doc = Document(name=name, kind="other", path=str(dest), job_id=None if library else app.job_id,
                   meta={**(meta or {}), **({} if library else {"supplement": item["id"]})})
    s.add(doc)
    s.flush()
    version = versions.ensure(s, doc)
    created.append(Path(version.storage_key))
    return version


def ingredients(s, app, item, refs):
    paths, grants = [], {}
    for ref in refs:
        v = s.get(MaterialVersion, ref["version_id"])
        check = sup.candidate(s, app, item, ref["version_id"], ingredient=True)
        if v.format != "pdf" or check != ref:
            raise review.Conflict("material_changed")
        paths.append(Path(v.storage_key))
        grants.update(ref["permissions"])
    return paths, grants


def render(title, content, paths):
    from playwright.sync_api import sync_playwright
    from pypdf import PdfWriter

    with TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "page.pdf"
        if content:
            with sync_playwright() as p:
                options = {} if Path(p.chromium.executable_path).is_file() else {"channel": "chrome"}
                browser = p.chromium.launch(headless=True, **options)
                try:
                    page = browser.new_page(offline=True)
                    page.set_content("<style>body{margin:18mm;color:#142749;font:12pt/1.6 Arial,sans-serif;"
                                     "white-space:pre-wrap;overflow-wrap:anywhere}h1{font-size:21pt;border-bottom:1px solid}</style>"
                                     f"<h1>{escape(title)}</h1>{escape(content)}")
                    page.pdf(path=pdf, format="Letter")
                finally:
                    browser.close()
        if not paths:
            return pdf.name, pdf.read_bytes()
        out = PdfWriter()
        if content:
            out.append(pdf)
        for path in paths:
            out.append(path)
        combined = Path(tmp) / "collection.pdf"
        out.write(combined)
        return combined.name, combined.read_bytes()


def generate(task):
    from copy import deepcopy

    def context(s):
        sheet = s.get(SupplementSheet, task.payload["application_id"])
        if not sheet or sheet.phase != "waiting":
            return None
        items = deepcopy(sheet.items)
        item = next((i for i in items if i.get("building") == task.id), None)
        if not item:
            return None
        app = s.get(Application, sheet.application_id)
        review._available(app)
        recipe = item["recipe"]
        allowed = {r["id"] for r in sup.history(s, app)} if recipe["history"] else set()
        if not set(sup.history_keys(s, recipe["history"])) <= allowed:
            raise review.Conflict("facts_changed")
        paths, grants = ingredients(s, app, item, recipe["refs"])
        return sheet, app, items, item, recipe, paths, grants

    with db.session() as s:
        state = context(s)
        if not state:
            return {"superseded": True}
        _, app, _, item, recipe, paths, _ = state
        app_id, item = app.id, deepcopy(item)
        chosen = set(sup.history_keys(s, recipe["history"]))
        stress = [r["text"] for r in sup.history(s, app) if r["id"] in chosen] if chosen else []
    instruction = recipe["text"] + ("\n\nExperience the applicant chose to put first:\n" + "\n\n".join(stress) if stress else "")
    # (the model is called outside any database session: it takes a while)
    written = write(app_id, item, instruction.strip(), [p.name for p in paths])
    title, content = written["title"], written["text"]
    if paths:
        content += "\n\n" + "\n".join(f"{n}.  {p.name}" for n, p in enumerate(paths, 1))
    _, blob = render(title, content, paths)
    with db.session() as s:
        review.writer(s)
        state = context(s)
        if not state or state[4] != recipe:
            return {"superseded": True}
        sheet, app, items, item, _, _, grants = state
        meta = {"history_refs": recipe["history"], "source_version_ids": [r["version_id"] for r in recipe["refs"]],
                "ingredient_grants": grants, "generated": True, "written_by": "model", "doubts": written["doubts"]}
        item["doubts"] = written["doubts"]
        name = {"history": "Work-History", "portfolio": "Portfolio"}.get(item["kind"], "Supplement")
        v = register(s, app, item, f"{name}-{item['id'][:8]}.pdf", blob, meta=meta)
        item["preview"] = sup.candidate(s, app, item, v.id)
        del item["building"]
        sup.update(sheet, items, "waiting", "generated", item["id"])
        return {"version_id": v.id}
