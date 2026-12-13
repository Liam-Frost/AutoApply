"""Local, deterministic generation from references and the applicant's confirmed wording."""
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import config, db, delivery_review as review, material_versions as versions, supplements as sup
from .models import Application, Document, MaterialVersion, SupplementSheet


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
        if not set(recipe["history"]) <= allowed:
            raise review.Conflict("facts_changed")
        paths, grants = ingredients(s, app, item, recipe["refs"])
        return sheet, app, items, item, recipe, paths, grants

    with db.session() as s:
        state = context(s)
        if not state:
            return {"superseded": True}
        _, _, _, item, recipe, paths, _ = state
        title = ("Co-op Work History" if "co-op" in item["label"].lower() else "Work History") if item["kind"] == "history" else "Portfolio" if item["kind"] == "portfolio" else item["label"]
        content = recipe["text"]
        if paths and item["kind"] == "portfolio":
            content = "\n".join(f"{n}.  {p.name}" for n, p in enumerate(paths, 1))
    _, blob = render(title, content, paths)
    with db.session() as s:
        review.writer(s)
        state = context(s)
        if not state or state[4] != recipe:
            return {"superseded": True}
        sheet, app, items, item, _, _, grants = state
        meta = {"history_refs": recipe["history"], "source_version_ids": [r["version_id"] for r in recipe["refs"]],
                "ingredient_grants": grants, "generated": True}
        name = {"history": "Work-History", "portfolio": "Portfolio"}.get(item["kind"], "Supplement")
        v = register(s, app, item, f"{name}-{item['id'][:8]}.pdf", blob, meta=meta)
        item["preview"] = sup.candidate(s, app, item, v.id)
        del item["building"]
        sup.update(sheet, items, "waiting", "generated", item["id"])
        return {"version_id": v.id}
