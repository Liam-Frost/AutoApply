"""Reconcile unfinished application records with their own verifiable upload snapshots."""
from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path

from . import consents, db, delivery_review as review, material_versions, verification_recovery
from .agent import approval, pdf_redaction, run, work
from .models import (Application, ApplicationEvent, DeliveryAttempt, Document, ManifestReview,
                     MaterialInput, MaterialVersion, SENT, Task, UNKNOWN)


def _require(ok, reason="unverified_attachment"):
    if not ok:
        raise review.Conflict(reason)


def _source(s, job, name, sha=None, document_id=None, *, for_redaction=False):
    rows = s.query(MaterialVersion).join(Document, Document.id == MaterialVersion.document_id).filter(
        Document.name == name, (Document.job_id == job.id) | Document.job_id.is_(None))
    if sha:
        rows = rows.filter(MaterialVersion.sha256 == sha)
    if document_id:
        rows = rows.filter(MaterialVersion.document_id == document_id)
    versions = rows.limit(2).all()
    _require(len(versions) == 1, "source_ambiguous")
    v = versions[0]
    _require(material_versions.valid(s, v.id) and material_versions.permitted(s, v.id), "material_revoked")
    review._scope(s, {"version_id": v.id, "name": "" if for_redaction else name}, job, review._web_channel(job), job.application.id)
    return v


def _recipe(s, draft, folder, name, sha, journal):
    """Rebuild a legacy PDF in memory. A description or a matching filename is not proof."""
    from pypdf import PdfReader, PdfWriter

    calls = [e["input"] for e in journal if e.get("tool") == "make_file" and e.get("ok")
             and e.get("input", {}).get("name") == name]
    _require(len(calls) == 1 and calls[0].get("parts"))
    writer = PdfWriter()
    sources = []
    for part in calls[0]["parts"]:
        leaf = part["file"]
        _require(Path(leaf).name == leaf and not pdf_redaction.requirement_path(folder, leaf).exists())
        v = _source(s, draft.application.job, leaf)
        _require(v.format == "pdf" and s.get(Document, v.document_id).kind != "made")
        sources.append(v.id)
        sources.extend(review._sources(s, v))
        reader = PdfReader(v.storage_key)
        for page in run._pages(part.get("pages") or "", len(reader.pages)):
            writer.add_page(reader.pages[page])
    out = io.BytesIO()
    writer.write(out)
    _require(hashlib.sha256(out.getvalue()).hexdigest() == sha, "material_changed")
    return list(dict.fromkeys(sources))


def _recover_item(s, draft, folder, entry, journal):
    name = entry["name"]
    _require(name and name == Path(name).name)
    original = Path(entry["path"]) if entry.get("path") else None
    copies = [p for p in (folder / run.UPLOADS).glob("*/*") if p.name == name and p.is_file()]
    _require(len(copies) == 1)
    copy = copies[0]
    sha = approval.content_digest(copy)
    _require(copy.parent.name == sha and copy.resolve().is_relative_to(folder.resolve()))
    if original:
        _require(original.is_file() and approval.content_digest(original) == sha, "material_changed")
    job = draft.application.job
    if name.startswith("Redacted-"):
        _require(original and original.resolve() == copy.resolve())
        meta = json.loads((folder / "redacted" / name).with_suffix(".json").read_text("utf-8"))
        v = _source(s, job, meta["source"], meta["version"], for_redaction=True)
        _require(meta["output"] == sha)
        item = dict(name=name, slot=entry["slot"], source=str(copy), storage_key=str(copy), sha256=sha,
                    required=True, source_version_ids=[v.id], redaction=meta, application_id=draft.application_id)
    else:
        v = _source(s, job, name, sha, entry.get("document_id"))
        item = review._items(s, [dict(entry, path=str(copy), version_id=v.id)])[0]
        if item.get("unverified_sources"):
            item["source_version_ids"] = _recipe(s, draft, folder, name, sha, journal)
            item["ingredient_names"] = [s.get(Document, s.get(MaterialVersion, i).document_id).name for i in item["source_version_ids"]]
            item["application_id"] = draft.application_id
            item.pop("unverified_sources")
        if not original:
            _require(s.get(Document, v.document_id).kind == "made")
            _require(approval.content_digest(folder / run.MADE / name) == sha)
    item["permissions"] = {str(i): material_versions.permission(s, i).revision
                           for i in [item.get("version_id"), *item["source_version_ids"]] if i}
    item["recovered"] = True
    review._scope(s, item, job, review._web_channel(job), draft.application_id)
    review.data(s, item)
    return item


def _approved(s, draft, prior, items, journal):
    """Check the original user action, answer digest and pre-approval attachment evidence."""
    auth = draft.schema.get("submission_authorization") or {}
    _require(draft.approved_at and auth.get("record") == approval.reviewed(draft)
             and auth.get("pressed") is False and not draft.schema.get("prior_submission"), "approval_changed")
    _require(s.query(ApplicationEvent.id).filter_by(application_id=draft.application_id, new="approved",
             source="user").filter(ApplicationEvent.at >= draft.approved_at).first(), "approval_missing")
    consent = s.get(MaterialInput, prior.input_id).consent_ids_json
    _require(consent and consent[0].get("web") == consents.revision("web"), "consent_changed")
    digests = {i["name"]: i["sha256"] for i in items}
    _require(set(auth["files"]) == set(digests) and len(items) == len(digests), "approval_changed")
    for item, old in zip(items, draft.materials, strict=True):
        name = item["name"]
        saved = auth["files"][name]
        if saved is not None:
            _require(saved == item["sha256"], "material_changed")
            continue
        # A pathless historical composite needs both the original, verified upload and a byte-exact rebuild.
        _require(not old.get("path") and item.get("source_version_ids") and item.get("version_id"))
        cutoff = draft.created_at.replace(tzinfo=timezone.utc).timestamp()
        _require(Path(item["source"]).stat().st_mtime <= cutoff)
        actions = [e["tool"] for e in journal if e.get("ok") and e.get("input", {}).get("file") == name
                   and datetime.fromisoformat(e["at"]).timestamp() <= cutoff]
        _require("upload" in actions and "verify_attachment" in actions[actions.index("upload")+1:])
    return dict(auth, files=digests)


def repair(s, app):
    if (app.status in (*SENT, UNKNOWN, "withdrawn") or app.submitted_at or app.archived_at
            or not app.drafts or app.status in ("executing", "recon")):
        return "no_change"
    draft = app.drafts[-1]
    prior = review.latest(s, draft)
    if not prior or not any(i.get("legacy") for i in prior.items_json):
        return "no_legacy_files"
    _require(draft.review_status in ("pending", "approved") and not draft.schema.get("rebuild_required")
             and prior.body_json == review._body(draft) and not prior.previous_id, "version_changed")
    _require(not s.query(ManifestReview.id).filter_by(manifest_id=prior.id).first(), "review_changed")
    previous_input = s.get(MaterialInput, prior.input_id) if prior.input_id else None
    _require(previous_input and previous_input.constraints_json.get("profile_digest")
             and not review._profile_affected(s, prior, previous_input), "profile_changed")
    folder = work.folder_of(app.id)
    _require(not verification_recovery.history(folder)
             and not s.query(DeliveryAttempt.id).filter_by(application_id=app.id).first(), "check_result")
    _require(not s.query(Task.id).filter_by(kind="apply", ref=f"job:{app.job_id}").filter(
        Task.status.in_(("queued", "running", "waiting_human"))).first(), "busy")
    journal = [json.loads(line) for line in (folder / "journal.jsonl").read_text("utf-8").splitlines()]
    items = [_recover_item(s, draft, folder, entry, journal) for entry in draft.materials]
    approved = draft.review_status == "approved"
    if approved:
        permit = _approved(s, draft, prior, items, journal)
    m = review._create(s, app, prior.body_json, items, draft_id=draft.id, prev=prior,
                       conflicts=review.conflicts(s, prior))
    if approved:
        review.validate(s, draft, m, final=True)
        draft.schema = dict(draft.schema, submission_authorization=permit)
        review.review(s, m, "approved", reason="restored_user_approval")
        s.flush()
        review.require_approved(s, draft, m.id)
    return "approved_restored" if approved else "attachments_restored"


def reconcile(*, apply=False):
    with db.session() as s:
        ids = [a for a, in s.query(Application.id).filter(~Application.status.in_((*SENT, "withdrawn")))]
    for app_id in ids:
        try:
            with db.session() as s:
                review.writer(s)
                result = repair(s, s.get(Application, app_id))
                if not apply:
                    s.rollback()
        except review.Conflict as exc:
            result = exc.reason
        except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
            result = type(exc).__name__
        yield app_id, result


def restored_attachments(s, draft, manifest_id):
    m = review.latest(s, draft) if draft else None
    _require(m and m.id == manifest_id and m.body_json == review._body(draft)
             and all(i.get("recovered") for i in m.items_json), "version_changed")
    job = draft.application.job
    for i in m.items_json:
        review._scope(s, i, job, review._web_channel(job), draft.application_id)
    return review.files(s, m)
