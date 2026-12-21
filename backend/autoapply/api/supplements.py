"""Versioned actions on one application's supplementary documents."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from .. import db, delivery_review as review, drafts, lifecycle, material_plans, material_selection, supplement_build, supplements as sup, tasks
from ..models import Application, Document, SupplementSheet, Task

router = APIRouter(prefix="/api")


class Command(BaseModel):
    action: Literal["add", "convert", "choose", "skip", "link", "generate", "continue", "clear", "correct"]
    request_id: str
    expected_revision: str
    item: str = ""
    question: str = ""
    label: str = Field("", max_length=400)
    kind: str = ""
    level: str = ""
    input_id: int | None = Field(None, gt=0)
    version_id: int = 0
    text: str = Field("", max_length=24000)
    sources: list[int | str] = Field(default_factory=list, max_length=40)
    originals: list[int] = Field(default_factory=list, max_length=20)
    confirmed: bool = False


def current(s, aid):
    app = s.get(Application, aid)
    if not app:
        raise HTTPException(404, "not_found")
    d = app.drafts[-1] if app.drafts else None
    sheet = s.get(SupplementSheet, aid)
    # (the posting's own text being read again does not make what the applicant sees out of date: where it is applied at does)
    token = review.digest([aid, [app.job.apply_url, app.job.channel], sheet.revision if sheet else 0,
                           review.reference(review.current(s, d)) if d else None])
    return app, d, sheet, token


def view(s, aid):
    app, d, sheet, token = current(s, aid)
    items = deepcopy(sheet.items) if sheet else []
    phase = sheet.phase if sheet and sheet.phase != "returned" else "empty"
    if sheet and phase == "queued":
        task = s.get(Task, sheet.task_id)
        if not task or task.status not in ("queued", "running", "held", "waiting_human"):
            phase = "check"
    locked = bool(lifecycle.closed_to_work(app) or not d or drafts.locked(d))
    if phase == "empty":
        items = []
    docs = [] if locked or phase == "queued" or not items else s.query(Document).filter(Document.active == 1, Document.job_id.is_(None)).order_by(Document.id.desc()).all()
    if docs and any(sup.resume_request(i) for i in items):
        from ..agent import work
        folder = work.folder_of(aid) / "redacted"
        copies = s.query(Document).filter_by(job_id=app.job_id, active=1, kind="made")
        docs = [doc for doc in copies if Path(doc.path).parent == folder] + docs
    available = [(doc, sup.versions.current(s, doc.id)) for doc in docs]
    for item in items:
        if sup.resume_request(item):
            item["kind"] = "resume"
        item["candidates"] = []
        if item.get("building"):
            t = s.get(Task, item["building"])
            item["failed"] = not t or t.status not in ("running", "queued", "held")
        for doc, v in available:
            if doc.job_id and item["kind"] != "resume":
                continue
            try:
                sup.candidate(s, app, item, v.id)
                reason = ""
            except review.Conflict as exc:
                if doc.job_id:
                    continue
                reason = exc.reason
            item["candidates"].append({"name": doc.name, "kind": doc.kind, "id": doc.id, "version_id": v.id,
                                       "format": v.format, "revision": v.revision, "reason": reason})
        for field in ("choice", "preview"):
            if item.get(field) and not locked and phase != "queued":
                try:
                    sup.checked(s, app, item, item[field])
                except review.Conflict as exc:
                    item["error"] = exc.reason
    return {"items": items, "revision": token, "phase": phase, "locked": locked, "closed": bool(lifecycle.closed_to_work(app)),
            "events": sheet.events if sheet else [], "channel": sup.channel(app),
            "target": app.job.apply_url,
            "history": sup.history(s, app) if not locked and any(i["kind"] == "history" for i in items) else [],
            "questions": d.unresolved if d else [], "posting_changed": False}


@router.get("/applications/{aid}/supplements")
def get(aid: int):
    with db.session() as s:
        return view(s, aid)


@router.get("/documents/{did}/supplements")
def matches(did: int):
    with db.session() as s:
        doc = s.get(Document, did)
        if not doc or doc.job_id:
            return []
        v = sup.versions.current(s, did)
        result = []
        for sheet, app in s.query(SupplementSheet, Application).join(Application, Application.id == SupplementSheet.application_id):
            if sheet.phase != "waiting" or lifecycle.closed_to_work(app):
                continue
            for item in sheet.items:
                if item["kind"] == "link" or item.get("choice") or item.get("skip"):
                    continue
                try:
                    sup.candidate(s, app, item, v.id)
                except review.Conflict:
                    continue
                result.append({"aid": app.id, "item": item["id"], "label": item["label"], "version_id": v.id,
                               "job": f"{app.job.company} · {app.job.title}", "match": item["kind"] in {doc.kind, sup.classify(doc.name)}
                               or doc.kind == "certificate" and item["kind"] in ("official", "proof")})
        return sorted(result, key=lambda x: not x["match"])


def change(s, app, d, sheet, cmd, upload):
    if cmd.action in ("add", "convert"):
        row = next((u for u in d.unresolved if u["id"] == cmd.question and not u.get("pdf")), None)
        if cmd.action == "convert" and not row:
            raise review.Conflict("version_changed")
        question = row["label"] if row and cmd.action == "convert" else ""
        item = sup.requirement(cmd.label or question, "draft" if question else "manual",
                               kind=cmd.kind, level=cmd.level, question=question)
        if question:
            original = sup.classify(question)
            if original in ("proof", "official", "link"):
                item["kind"] = original
            item["original"] = deepcopy(row)
        if sheet and any(i["label"].casefold() == item["label"].casefold() for i in sheet.items):
            raise review.Conflict("duplicate")
        if question:
            d.unresolved = [u for u in d.unresolved if u["id"] != cmd.question]
            d.answers = [u for u in d.answers if u["id"] != cmd.question]
        return sup.attach(s, app, [item])
    if not sheet:
        raise review.Conflict("version_changed")
    items = deepcopy(sheet.items)
    item = next((r for r in items if r["id"] == cmd.item), None)
    if not item:
        raise review.Conflict("version_changed")
    if cmd.action == "correct":
        item.setdefault("original_label", item["label"])
        item["corrected"] = True
        revised = sup.requirement(cmd.label or item["label"], item["source"], level=cmd.level, kind=cmd.kind)
        if item["kind"] in ("official", "proof", "link"):
            revised["kind"] = item["kind"]
        item.update({k: revised[k] for k in ("label", "level", "kind", "formats", "limit")})
        item.pop("recipe", None)
        item.pop("target", None)
        item.pop("control", None)
    if cmd.action == "generate" and item.get("building"):
        task = s.get(Task, item["building"])
        if task and task.status in ("queued", "running", "held"):
            raise review.Conflict("material_pending")
    for key in ("choice", "skip", "url", "building", "evidence", "anchor"):
        item.pop(key, None)
    if cmd.action == "choose":
        if item["kind"] == "link":
            raise review.Conflict("invalid_format")
        vid = cmd.version_id
        if upload:
            name, data, library = upload
            vid = supplement_build.register(s, app, item, name, data, library=library).id
        ref = sup.candidate(s, app, item, vid)
        doc = s.get(Document, ref["document_id"])
        if sup.versions.current(s, doc.id).id != vid:
            raise review.Conflict("version_changed")
        if (doc.meta or {}).get("supplement") and (doc.meta or {}).get("generated") and item.get("preview") != ref:
            raise review.Conflict("version_changed")
        sup.checked(s, app, item, ref)
        item["choice"] = ref
    elif cmd.action == "skip":
        if item["level"] not in ("conditional", "optional") or not cmd.confirmed:
            raise review.Conflict("material_missing")
        item["skip"] = True
    elif cmd.action == "link":
        if item["kind"] != "link" or not cmd.text.startswith("https://") or not material_selection.safe_link(cmd.text):
            raise review.Conflict("invalid_format")
        item["url"] = cmd.text
    elif cmd.action == "generate":
        # The agent writes the document (supplement_build): what the applicant typed is an instruction and may be empty.
        # A document only its issuer can produce is never written.
        if item["kind"] not in supplement_build.WRITTEN or not cmd.confirmed or (item["formats"] and "pdf" not in item["formats"]):
            raise review.Conflict("unverified_attachment")
        prior = item.get("recipe", {})
        sources = sup.history_keys(s, cmd.sources)     # (an integer is a reference from before the upgrade)
        if prior.get("history") and prior["text"] == cmd.text.strip() and not set(sup.history_keys(s, prior["history"])) <= set(sources):
            raise review.Conflict("facts_changed")
        if sources and (item["kind"] != "history" or not set(sources) <= {x["id"] for x in sup.history(s, app)}):
            raise review.Conflict("facts_changed")
        if item["kind"] == "history" and cmd.originals:
            raise review.Conflict("material_missing")
        refs = [sup.candidate(s, app, item, vid, ingredient=True) for vid in cmd.originals]
        item["recipe"] = {"history": sources, "refs": refs, "text": cmd.text.strip()}
        item["building"] = tasks.enqueue("supplement", ref=f"supplement:{app.id}:{item['id']}:{sheet.revision}",
                                         payload={"application_id": app.id}, session=s)
    item.pop("preview", None)
    sup.update(sheet, items, "waiting", cmd.action, item["id"])
    return sheet


def apply(aid, cmd, upload=None, *, prepare_only=False):
    scope = f"supplements:{aid}"
    with db.session() as s:
        review.writer(s)
        if review.request(s, scope, cmd.model_dump(), [upload[0], sha256(upload[1]).hexdigest(), upload[2]] if upload else None):
            return view(s, aid)
        app, d, sheet, token = current(s, aid)
        if token != cmd.expected_revision or not d:
            raise review.Conflict("version_changed")
        review._available(app)
        if sheet and sheet.phase == "queued":
            running = s.get(Task, sheet.task_id)
            if running and running.status in ("queued", "running", "held", "waiting_human"):
                raise review.Conflict("material_pending")
        if drafts.locked(d):
            raise review.Conflict("application_closed")
        review.ensure_idle(s, d)
        if cmd.action == "continue":
            if not sheet or d.unresolved:      # (documents already in place: the applicant may still have the agent go on)
                raise review.Conflict("material_missing")
            sup.ready(s, app, sheet)
            # The documents are the applicant's own choice: the run goes on in the mode they set (in "auto" it
            # finishes and sends; an approved record stays approved) - not a forced preparation and a new approval.
            m = drafts._changed(s, d, "documents_chosen", requeue=False)
            s.flush()
            from ..agent import work
            approved = d.review_status == "approved"
            if prepare_only and approved:
                raise review.Conflict("version_changed")
            prepare = prepare_only or (not approved and work.policy(app.job.company) != "auto")
            tid = drafts._again(app.job_id, tasks.deadline_priority(app.job.deadline), m, cmd.model_dump(),
                                review_only=prepare, continuation=not prepare and not approved, session=s, scope=scope)
            task = s.get(Task, tid)
            if not task or task.payload.get("manifest_id") != m.id:
                raise review.Conflict("version_changed")
            sheet.task_id = tid
            sup.update(sheet, sheet.items, "queued", "queued")
        else:
            if sheet:
                sheet.posting = material_plans.job_revision(app.job)
            sheet = change(s, app, d, sheet, cmd, upload)
            drafts._changed(s, d, "documents_chosen", requeue=False)
            if d.review_status != "approved":
                lifecycle.move(app, "needs_input", source="draft")
        sup.sync_card(s, d, sheet)
        s.flush()
        return view(s, aid)


@router.post("/applications/{aid}/supplements")
def post(aid: int, body: Command):
    return apply(aid, body)


@router.post("/applications/{aid}/supplements/upload")
def upload(aid: int, file: UploadFile = File(...), item: str = Form(...), expected_revision: str = Form(...),
           request_id: str = Form(...), library: bool = Form(False)):
    from .. import latex_project

    name = file.filename or ""
    if (not name or Path(name).name != name or ":" in name or len(name) > 180 or "/" in name or latex_project.CONTROL.search(name)
            or latex_project.is_device_name(name) or Path(name).suffix.lower() not in (".pdf", ".docx")):
        raise HTTPException(422, "invalid_document_name")
    data = file.file.read(64*1024*1024 + 1)
    if not data or len(data) > 64*1024*1024:
        raise HTTPException(422, "invalid_format")
    cmd = Command(action="choose", item=item, request_id=request_id, expected_revision=expected_revision)
    return apply(aid, cmd, (name, data, library))
