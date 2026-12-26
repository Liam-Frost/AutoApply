"""The exact answers and bytes a person reviewed, and the single attempt to deliver them."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import text

from . import db, knowledge, lifecycle
from .models import (
    UNKNOWN, Application, ApplicationManifest, DeliveryAttempt, Document, Draft, Job, ManifestReview,
    MaterialInput, MaterialVersion, Outgoing, ProfileVersion, RequestReceipt, now,
)


class Conflict(RuntimeError):
    """A safe, machine-readable reason for stopping an action."""

    def __init__(self, reason: str, status_code: int = 409):
        super().__init__(reason)
        self.reason, self.status_code = reason, status_code


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def writer(s: Any) -> None:
    """Serialize validation, approval and attempt reservation. Never hold this lock over a network call."""
    s.execute(text("BEGIN IMMEDIATE"))


def request(s: Any, scope: str, seen: dict | None, payload: Any = None) -> RequestReceipt | None:
    """Has this very request been taken already (a button pressed twice, a retried call)? A caller that names its
    request gets the first result again; one that names none is given a name of its own and done - it used to be
    refused with "request_required", which broke every caller that had not been taught the field (chat, the phone
    buttons)."""
    if seen is None:
        return None
    rid = str(seen.get("request_id") or "").strip()
    if not rid:
        import uuid
        rid = seen["request_id"] = "unnamed-" + uuid.uuid4().hex
    if len(rid) > 160:
        raise Conflict("invalid_request", 400)
    signature = digest([seen, payload])
    old = s.query(RequestReceipt).filter_by(scope=scope, request_id=rid).first()
    if old:
        if old.payload_digest != signature:
            raise Conflict("request_reused")
        if old.status != "done":
            raise Conflict(old.status)
        return old
    s.add(RequestReceipt(scope=scope, request_id=rid, payload_digest=signature, status="done"))
    return None


def remember_task(s: Any, scope: str, seen: dict | None, task_id: int) -> int:
    if seen is not None and str(seen.get("request_id") or "").strip():
        s.flush()
        receipt = s.query(RequestReceipt).filter_by(scope=scope, request_id=str(seen["request_id"]).strip()).one()
        receipt.result_ref = str(task_id)
    return task_id


def reference(m: ApplicationManifest) -> dict:
    return {"expected_revision": m.revision, "manifest_id": m.id, "digest": m.digest}


def check(m: ApplicationManifest | None, seen: dict | None) -> None:
    if seen is None:
        return
    if any(seen.get(k) in (None, "") for k in ("expected_revision", "manifest_id", "digest")):
        raise Conflict("version_required", 428)
    if m is None or any(str(seen[k]) != str(v) for k, v in reference(m).items()):
        raise Conflict("version_changed")


def batch_items(body: dict) -> list[dict]:
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise Conflict("version_required", 428)
    if len(items) > 500 or not all(isinstance(item, dict) for item in items):
        raise Conflict("invalid_request", 400)
    return [{**item, "request_id": item.get("request_id") or body.get("request_id")} for item in items]


def _job(app: Application | None) -> str:
    from .material_plans import job_revision

    return job_revision(app.job) if app else ""


def _body(row: Draft | Outgoing) -> dict:
    if isinstance(row, Draft):
        return {"answers": row.answers or [], "unresolved": row.unresolved or [], "extra": (row.schema or {}).get("extra", {}),
                "comments": [c.comment for c in row.comments], "attachments": row.materials or []}
    return {"kind": row.kind, "to": row.to, "cc": row.cc, "subject": row.subject, "body": row.body,
            "in_reply_to": row.in_reply_to, "attachments": row.attachments or []}


def same_body(row: Draft | Outgoing, m: ApplicationManifest) -> bool:
    """Does the record say what this version says? The applicant's notes are instructions to the agent, kept with the
    record and heard by the run at work - not part of the content an approval is of. A note left while the approved
    record is being sent leaves the approval as it was."""
    def fixed(body: dict) -> dict:
        return {k: v for k, v in body.items() if k != "comments"}

    return fixed(_body(row)) == fixed(m.body_json or {})


def _plain(value: Any) -> str:
    return "; ".join(map(str, value)) if isinstance(value, list) else str(value)


def compare_submission(manifest_id: int, answers: list[dict], files: list[dict]) -> list[str]:
    """What the form holds next to what the applicant approved: notes for the agent and the run's record, never a stop.

    The approved record guides the run. A site reformats a list, adds a field, orders its questions differently: the
    agent judges that, and the differences are kept for the applicant to read afterwards. Which file bytes may go out
    is checked where the upload is reserved (``start_web``), not here."""
    with db.session() as s:
        m = s.get(ApplicationManifest, manifest_id)
        if not m or not m.draft_id:
            raise Conflict("approval_required")
        expected = {str(a.get("label") or ""): _plain(a.get("value")) for a in m.body_json["answers"]
                    if a.get("type") != "file" and a.get("value") not in ("", None, [])}
        approved_files = [str(i.get("name") or "") for i in m.items_json]
    actual = {str(a.get("question") or ""): _plain(a.get("entered")) for a in answers or []
              if a.get("entered") not in ("", None, [])}
    notes = []
    for label, value in expected.items():
        if label not in actual:
            notes.append(f'The record says "{value[:200]}" for "{label[:120]}"; the form does not show this field.')
        elif " ".join(actual[label].split()) != " ".join(value.split()):
            notes.append(f'The record says "{value[:200]}" for "{label[:120]}"; the form has "{actual[label][:200]}".')
    for label, value in actual.items():
        if label not in expected:
            notes.append(f'The form also has "{label[:120]}": "{value[:200]}" (not in the approved record).')
    given = [str(f.get("file") or "") for f in files or []]
    for name in approved_files:
        if name not in given:
            notes.append(f"The approved file {name!r} was not given to the form.")
    for name in given:
        if name not in approved_files:
            notes.append(f"The form was given {name!r}, which is not among the approved files.")
    return notes


def _version(s: Any, path: str, entry: dict) -> MaterialVersion | None:
    from . import material_versions

    if entry.get("version_id"):
        return s.get(MaterialVersion, entry["version_id"])
    if path:
        fixed = s.query(MaterialVersion).filter_by(storage_key=path).first()
        if fixed:
            return fixed
    doc = s.get(Document, entry["document_id"]) if entry.get("document_id") else (
        s.query(Document).filter_by(path=path).order_by(Document.id.desc()).first() if path else None)
    return material_versions.ensure(s, doc) if doc else None


def bind_upload(s: Any, entry: dict, source: str) -> None:
    """An upload alias is evidence of the bytes, never a new source of permission."""
    version = _version(s, str(source), {})
    if version:
        with Path(entry["path"]).open("rb") as copy:
            if hashlib.file_digest(copy, "sha256").hexdigest() != version.sha256:
                raise Conflict("material_changed")
        entry.update(version_id=version.id, document_id=version.document_id)


def _sources(s: Any, version: MaterialVersion) -> list[int]:
    """Flatten approved ingredients, so a second merge cannot discard the first merge's permissions."""
    checked = []
    queue = [version.id]
    while queue:
        vid = queue.pop()
        if vid in checked:
            continue
        checked.append(vid)
        original = s.get(MaterialVersion, vid)
        document = s.get(Document, original.document_id) if original else None
        if not document:
            raise Conflict("material_missing")
        recipe = original.capabilities_json.get("assembly")
        queue.extend(recipe["versions"] if recipe else (document.meta or {}).get("source_version_ids") or [])
        if original.source_version_id:
            queue.append(original.source_version_id)
    return checked[1:]


def ingredient(path: Path, grants: dict[str, int]) -> tuple[Path, list[int]]:
    """Make composites from pinned source files. Carry the ingredients' permissions to the output."""
    with db.session() as s:
        version = _version(s, str(path), {})
        if version:
            item = _items(s, [{"name": path.name, "version_id": version.id}])[0]
            data(s, item)
            for key, revision in item["permissions"].items():
                # Repeated ingredients must retain their earliest permission.
                grants.setdefault(key, revision)
            return Path(version.storage_key), [version.id, *item["source_version_ids"]]
        return path, []


def _items(s: Any, attachments: list[dict], *, legacy: bool = False) -> list[dict]:
    result = []
    for entry in attachments:
        name, path = str(entry.get("name") or ""), str(entry.get("path") or "")
        item = {"name": name, "slot": entry.get("slot", ""), "required": bool(entry.get("required")),
                "source": path, "sha256": "", "storage_key": "", "version_id": None}
        result.append(item)
        if legacy:
            # A file that happens to be there now is no evidence of what went out before.
            item["legacy"] = True
            continue
        if not path and not entry.get("document_id") and not entry.get("version_id"):
            continue
        from . import material_versions

        version = _version(s, path, entry)
        if version:
            item.update(version_id=version.id, document_id=version.document_id, storage_key=version.storage_key, sha256=version.sha256)
            doc = s.get(Document, version.document_id)
            item["input_id"] = (doc.meta or {}).get("input_id") if doc else None
            item["source_version_ids"] = _sources(s, version)
            if doc and doc.kind == "made" and not item["source_version_ids"]:
                item["unverified_sources"] = True
        elif path and Path(path).is_file():
            item["storage_key"], item["sha256"] = material_versions.snapshot(Path(path))
        item["permissions"] = {str(v): material_versions.permission(s, v).revision for v in
                               [item.get("version_id"), *item.get("source_version_ids", [])] if v}
    return result


def _check_assembly(s: Any, version: MaterialVersion, item: dict) -> bool:
    """Verify every redaction against the application without exposing raw sources to an approved run."""
    recipe = version.capabilities_json.get("assembly")
    if not recipe:
        return False
    from . import material_versions
    from .agent import pdf_redaction as pdf, work

    folder = work.folder_of(recipe["application_id"])
    versions = item.get("source_version_ids", [])
    if recipe["output"] != version.sha256 or not recipe["versions"] or not set(recipe["versions"]).issubset(versions):
        raise Conflict("unverified_attachment")
    if any(not material_versions.grant_intact(s, source_id, recipe["permissions"][str(source_id)])
           for source_id in recipe["versions"]):
        raise Conflict("material_revoked")
    masked = False
    for name, meta in recipe["sources"].items():
        if pdf.requirement_path(folder, name).exists():
            raise Conflict("material_changed")
        if not meta:
            continue
        if not isinstance(meta, dict) or meta.get("version_id") not in versions or Path(name).name != name:
            raise Conflict("unverified_attachment")
        original = s.get(MaterialVersion, meta["version_id"])
        try:
            proof = pdf.verified_source(folder, {meta["source"]: original.storage_key}, name)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise Conflict("material_changed") from exc
        if proof != meta:
            raise Conflict("material_changed")
        masked = True
    return masked


def data(s: Any, item: dict, *, historical: bool = False) -> bytes:
    """Return the same bytes that passed verification, without reopening the source at transport time."""
    from . import material_versions

    if not item.get("sha256") or not item.get("storage_key"):
        raise Conflict("unverified_attachment")
    vid = item.get("version_id")
    if not historical:
        if item.get("redaction") or item.get("ingredient_names"):
            from .agent import pdf_redaction, work

            folder = work.folder_of(item["application_id"])
            if any(pdf_redaction.requirement_path(folder, name).exists() for name in item.get("ingredient_names", [])):
                raise Conflict("material_changed")
            if meta := item.get("redaction"):
                original = s.get(MaterialVersion, item["source_version_ids"][0])
                try:
                    proof = pdf_redaction.verified_source(folder, {meta["source"]: original.storage_key}, item["name"])
                except (OSError, KeyError, TypeError, ValueError) as exc:
                    raise Conflict("material_changed") from exc
                if proof != meta:
                    raise Conflict("material_changed")
        if item.get("unverified_sources"):
            raise Conflict("unverified_attachment")
        for source_id in item.get("source_version_ids", []):
            if not material_versions.permitted(s, source_id):
                raise Conflict("material_revoked")
            if not material_versions.valid(s, source_id):
                raise Conflict("material_changed")
            _check_assembly(s, s.get(MaterialVersion, source_id), item)
        for key, revision in item.get("permissions", {}).items():
            if not material_versions.grant_intact(s, int(key), revision):
                raise Conflict("material_revoked")
    if not historical and vid:
        if not material_versions.permitted(s, vid):
            raise Conflict("material_revoked")
        if not material_versions.valid(s, vid):
            raise Conflict("material_changed")
        version = s.get(MaterialVersion, vid)
        masked = _check_assembly(s, version, item)
        # A PDF produced by the verified local redaction process is not an arbitrary
        # image upload. Its exception is application-local and never grants a library role.
        local_copy = (masked and version.capabilities_json.get("reasons") == ["image_only"]
                      and material_versions.permission(s, vid).roles_json == ["scan"])
        if not local_copy and not material_versions.sendable(s, vid):
            raise Conflict("unverified_attachment")
    try:
        blob = Path(item["storage_key"]).read_bytes()
        if not historical and item.get("source") and not vid:
            if Path(item["source"]).read_bytes() != blob:
                raise Conflict("material_changed")
    except OSError as e:
        raise Conflict("material_missing") from e
    if not blob or hashlib.sha256(blob).hexdigest() != item["sha256"]:
        raise Conflict("material_changed")
    return blob


def files(s: Any, m: ApplicationManifest) -> dict[str, str]:
    """Only manifest members may be given to tools. A portal-only reference has no local upload capability."""
    result = {}
    for item in m.items_json:
        if not item.get("storage_key") and not item.get("source") and not item.get("required"):
            continue
        data(s, item)
        name = item["name"]
        if name in result and item["storage_key"] != result[name]:
            raise Conflict("ambiguous_attachment")
        result[name] = item["storage_key"]
    return result


def _scope(s: Any, item: dict, job: Job | None, channel: str, application_id: int | None) -> None:
    from . import material_plans, material_versions

    if application_id:
        from .agent import pdf_redaction, work

        if pdf_redaction.requirement_path(work.folder_of(application_id), item["name"]).exists():
            raise Conflict("material_changed")
    for vid in [item.get("version_id"), *item.get("source_version_ids", [])]:
        if not vid:
            continue
        version = s.get(MaterialVersion, vid)
        recipe = version.capabilities_json.get("assembly") if version else None
        if recipe and recipe["application_id"] != application_id:
            raise Conflict("unverified_attachment")
        permission = material_versions.permission(s, vid)
        allowed = permission.allowed_for_json if permission else {}
        if allowed.get("channels") and channel not in allowed["channels"]:
            raise Conflict("material_revoked")
        if allowed.get("directions") and (not job or material_plans._direction(s, job) not in allowed["directions"]):
            raise Conflict("material_revoked")
    if item.get("input_id"):
        plan = s.get(MaterialInput, item["input_id"])
        if not job or not plan or plan.application_id not in (None, application_id) or plan_problems(s, job, plan):
            raise Conflict("material_changed")
        version = s.get(MaterialVersion, item["version_id"]) if item.get("version_id") else None
        if version and material_plans.output_problems(job, plan.constraints_json, version.format, version.size_bytes, channel):
            raise Conflict("unverified_attachment")


def _web_channel(job: Job | None) -> str:
    return "portal" if job and (job.channel == "PD Portal" or job.ats == "pdportal") else "web"


def prepare_upload(job_id: int, name: str, source: str, path: str, *, alias: str = "") -> str:
    from . import material_inputs

    with db.session() as s:
        material_inputs.check_task(s)
        app = s.query(Application).filter_by(job_id=job_id).first()
        if not app:
            raise Conflict("application_closed")
        _available(app)
        prior = latest(s, app.drafts[-1]) if app.drafts else None
        item = next((i for i in prior.items_json if i.get("recovered") and i["name"] == name
                     and i["storage_key"] == source), None) if prior else None
        if not item:
            item = _items(s, [{"name": name, "path": source}])[0]
        if not item.get("version_id") and not item.get("redaction"):
            raise Conflict("unverified_attachment")
        _scope(s, item, app.job, _web_channel(app.job), app.id)
        blob = data(s, item)
    return _upload_copy(item, alias or name, path, blob)


def upload(manifest_id: int, name: str, path: str, *, alias: str = "", source: str = "") -> str:
    """Check the browser's actual upload copy after snapshotting and before giving it to the site. A file that is not
    among the approved ones (made or chosen by the run when the site needed it) is checked as any prepared upload is:
    it must be one of the applicant's sendable versions."""
    from . import material_inputs

    with db.session() as s:
        m = s.get(ApplicationManifest, manifest_id)
        if not m or not m.draft_id:
            raise Conflict("approval_required")
        material_inputs.check_task(s)
        require_approved(s, s.get(Draft, m.draft_id), manifest_id)
        item = next((i for i in m.items_json if i["name"] == name), None)
        job_id = s.get(Application, m.application_id).job_id if m.application_id else None
        if item:
            blob = data(s, item)
    if not item:
        if not source or not job_id:
            raise Conflict("unverified_attachment")
        return prepare_upload(job_id, name, source, path, alias=alias)
    return _upload_copy(item, alias or name, path, blob)


def _upload_copy(item: dict, name: str, path: str, blob: bytes) -> str:
    if not name or Path(name).name != name:
        raise Conflict("unverified_attachment")
    try:
        source = Path(path)
        if source.read_bytes() != blob:
            raise Conflict("material_changed")
        if source.name != name:
            # snapshot_upload keeps an application-owned directory per content digest.
            if source.parent.name != item["sha256"]:
                raise Conflict("unverified_attachment")
            destination = source.with_name(name)
            try:
                with destination.open("xb") as handle:
                    handle.write(blob)
            except FileExistsError:
                if destination.read_bytes() != blob:
                    raise Conflict("material_changed") from None
            return str(destination)
        return path
    except OSError as exc:
        raise Conflict("material_missing") from exc


def latest(s: Any, row: Draft | Outgoing) -> ApplicationManifest | None:
    key = ApplicationManifest.draft_id if isinstance(row, Draft) else ApplicationManifest.outgoing_id
    return s.query(ApplicationManifest).filter(key == row.id).order_by(ApplicationManifest.revision.desc()).first()


def plan_id(s: Any, manifest: ApplicationManifest | None) -> int | None:
    inputs = s.get(MaterialInput, manifest.input_id) if manifest and manifest.input_id else None
    return inputs.constraints_json.get("plan_id") if inputs else None


def _used_facts(s, app, channel, plan):
    from . import fact_review, material_plans

    if not app:
        return []
    req = {"channel": channel, "direction": material_plans._direction(s, app.job)}
    keys = plan.constraints_json.get("projects") if plan else None
    return [p["ref"] for p in fact_review.usable(s, app.id, req)
            if keys is None or p["kind"] == "history" or p["key"] in keys]


def _create(s: Any, app: Application | None, body: dict, items: list, *, draft_id: int | None = None,
            outgoing_id: int | None = None, prev: ApplicationManifest | None = None, conflicts: dict | None = None,
            reviewed_profile: str | None = None) -> ApplicationManifest:
    from . import consents, material_inputs

    job_digest = _job(app)
    profile = digest(knowledge.read())
    if reviewed_profile is not None and reviewed_profile != profile:
        raise Conflict("profile_changed")
    version = s.query(ProfileVersion).filter_by(doc="profile").order_by(ProfileVersion.id.desc()).first()
    constraints = {"profile_digest": profile, "profile_id": version.id if version and digest(version.content) == profile else None,
                   "conflicts": conflicts or {}}
    versions = [vid for item in items for vid in [item.get("version_id"), *item.get("source_version_ids", [])] if vid]
    old = s.get(MaterialInput, prev.input_id) if prev and prev.input_id else None
    if old:
        # A mail whose text the applicant rewrote is their word on it as the profile now reads: it is held again only
        # by a later change of a line that text rests on. Changing only its address or subject says nothing about
        # the text: it stays bound to the profile it was written from.
        job_digest = old.job_digest
        if outgoing_id and reviewed_profile is None and body.get("body") == prev.body_json.get("body"):
            for key in ("profile_digest", "profile_id"):
                constraints[key] = old.constraints_json[key]
    selected = plan_id(s, prev) if prev else material_inputs.active_input()
    plan = s.get(MaterialInput, selected) if selected else None
    if plan:
        constraints.update(plan_id=plan.id, complete_history=bool(plan.constraints_json.get("complete_history")))
    channel = "mail" if outgoing_id else _web_channel(app.job if app else None)
    # Edited text still derives from the original read set. Never renew a revoked grant while saving edits.
    facts = old.fact_refs_json if old else _used_facts(s, app, channel, plan)
    grants = material_inputs.active_grants()
    consent = dict(grants)
    for key in (("web", "mail") if outgoing_id else ("web",)):
        if key not in consent:
            consent[key] = consents.revision(key)
    if old and old.consent_ids_json:
        consent = old.consent_ids_json[0]
    elif app and not grants:
        consent = consents.bind(s, "apply", "", {"job_id": app.job_id})["consent_ids"]
    signature = digest([app.id if app else None, draft_id, outgoing_id, job_digest, body, items, constraints, consent, facts])
    key = f"delivery:{signature}"
    inputs = s.query(MaterialInput).filter_by(request_key=key).first() if app else None
    if app and not inputs:
        inputs = MaterialInput(request_key=key, job_id=app.job_id, application_id=app.id, job_digest=job_digest,
                               file_refs_json=versions, fact_refs_json=facts, constraints_json=constraints, consent_ids_json=[consent])
        s.add(inputs)
        s.flush()
    m = ApplicationManifest(application_id=app.id if app else None, draft_id=draft_id, outgoing_id=outgoing_id,
                            input_id=inputs.id if inputs else None, revision=prev.revision + 1 if prev else 1,
                            body_json=body, items_json=items, digest=signature, previous_id=prev.id if prev else None)
    s.add(m)
    s.flush()
    return m


def review(s: Any, m: ApplicationManifest, action: str, *, actor: str = "user", reason: str = "") -> None:
    from . import consents

    if action == "approved" and m.draft_id and m.application_id:
        app = s.get(Application, m.application_id)
        if consents.bind(s, "apply", "", {"job_id": app.job_id})["consent_ids"]["web"] == -1:
            reason = "manual_only"
    s.add(ManifestReview(manifest_id=m.id, action=action, actor=actor, reason_code=reason,
                         consent_revision=consents.revision("mail" if m.outgoing_id else "web")))


def conflicts(s: Any, m: ApplicationManifest | None) -> dict:
    inputs = s.get(MaterialInput, m.input_id) if m and m.input_id else None
    return dict(inputs.constraints_json.get("conflicts") or {}) if inputs else {}


def record(s: Any, row: Draft | Outgoing, *, reason: str = "", affected: dict | None = None,
           legacy: bool = False, by_owner: bool = False) -> ApplicationManifest:
    """Pin at creation. Editing reuses existing references, even when a new file has taken the old one's name.

    ``by_owner``: the change is the applicant's own word (an answer, a correction, a note). An approval they gave stays:
    the new version is approved by them as well. A change the program makes (a profile line an answer rests on
    changed) takes the approval back."""
    prev = latest(s, row)
    app = s.get(Application, row.application_id) if row.application_id else None
    body = _body(row)
    items = _items(s, body["attachments"], legacy=legacy) if not prev else list(prev.items_json)
    if not prev and not legacy and isinstance(row, Draft) and app and items:
        # A new preparation can reuse the last reviewed upload, but never inherit its approval.
        older = s.query(Draft).filter_by(application_id=app.id).filter(Draft.id < row.id).order_by(Draft.id.desc()).first()
        prior = latest(s, older) if older else None
        recovered = {(i["name"], i["sha256"]): i for i in prior.items_json if i.get("recovered")} if prior else {}
        for index, item in enumerate(items):
            original = recovered.get((item["name"], item["sha256"]))
            if original and (not item.get("version_id") or item["version_id"] == original.get("version_id")):
                _scope(s, original, app.job, _web_channel(app.job), app.id)
                data(s, original)
                items[index] = dict(original, slot=item["slot"], source=item["source"],
                                    required=item["required"] or original["required"])
    if prev and body["attachments"] != prev.body_json["attachments"]:
        items = [item for entry in body["attachments"] for item in prev.items_json
                 if item["name"] == entry.get("name") and item["source"] == entry.get("path", "")]
        if len(items) != len(body["attachments"]):
            raise Conflict("material_changed")
    if not reason and prev and body == prev.body_json:
        return prev
    if prev:
        review(s, prev, "paused", reason=reason or "content_changed")
    draft = isinstance(row, Draft)
    keeps = bool(by_owner and prev and draft and row.review_status == "approved" and not row.unresolved)
    if prev and draft and row.review_status == "approved" and not keeps:
        row.review_status, row.approved_at = "pending", None
        lifecycle.move(app, "needs_input" if row.unresolved else "draft_ready", source="draft")
    m = _create(s, app, body, items, draft_id=row.id if draft else None, outgoing_id=None if draft else row.id,
                prev=prev, conflicts=conflicts(s, prev) if affected is None else affected)
    if reason:
        review(s, m, "paused", reason=reason)
    if keeps:
        # Their own edit is their word on the record: the approval carries over to the version it made.
        review(s, m, "approved", reason="owner_edit")
    return m


def current(s: Any, row: Draft | Outgoing) -> ApplicationManifest:
    return latest(s, row) or record(s, row, legacy=True)


def _available(app: Application) -> None:
    j = app.job
    if lifecycle.closed_to_work(app):
        raise Conflict("outcome_unknown" if app.status == UNKNOWN else "application_closed")
    if j.duplicate_of or not j.online or j.archived_at or j.status == "skipped":
        raise Conflict("posting_unavailable")


def plan_problems(s: Any, job: Job | None, plan: MaterialInput | None) -> list[str]:
    """What stands against a material selection. The posting's own text (its description, deadline, place) changing
    is not one of them: the selection and its files are the same."""
    from . import material_plans

    return [r for r in material_plans.verify_input(s, job, plan) if r != "job"]


def _profile_affected(s: Any, m: ApplicationManifest, inputs: MaterialInput) -> bool:
    """Does a change of the profile since this version was made touch what it says? Only a changed or removed line
    that an answer (or a mail's text) rests on counts; an edit elsewhere in the profile does not. When the profile the
    version was made from is not on record, nothing shows a change: the version stands."""
    from . import facts

    current_profile = knowledge.read()
    context = inputs.constraints_json
    if context["profile_digest"] == digest(current_profile):
        return False
    version = s.get(ProfileVersion, context["profile_id"]) if context.get("profile_id") else None
    if not version or digest(version.content) != context["profile_digest"]:
        return False
    answers = m.body_json.get("answers", [])
    if not m.outgoing_id and (context.get("complete_history")
                              or any(a.get("complete_history") or a.get("full_context") for a in answers)):
        return True      # (an answer that lists all of something rests on every line, an added one too)
    changes = facts.changes(version.content, current_profile)
    if not changes:
        return False
    if m.outgoing_id:
        text_of_mail = {"value": " ".join(str(m.body_json.get(k) or "") for k in ("subject", "body")), "basis": ""}
        return any(facts._touches(text_of_mail, c) for c in changes)
    return any(facts._touches(a, c) for a in answers for c in changes)


def _verify(s: Any, m: ApplicationManifest, *, final: bool = False) -> None:
    app = s.get(Application, m.application_id) if m.application_id else None
    inp = s.get(MaterialInput, m.input_id) if m.input_id else None
    if app and m.body_json.get("kind", "application") == "application":
        _available(app)
        from . import supplements
        supplements.verify(s, app, m)
        if m.outgoing_id:
            from . import stages

            if stages._past(app.job.deadline):
                raise Conflict("posting_unavailable")
        if not inp:
            raise Conflict("posting_changed")
    # The posting's text changing (a rescan rewrote its description, deadline or place), an edit of the profile that
    # no answer rests on, a fact's permission being revised: none of these changes what the record says. Only a
    # change that touches the record's own answers or attachments does.
    if inp and not m.outgoing_id and _profile_affected(s, m, inp):
        raise Conflict("profile_changed")
    if inp and inp.constraints_json.get("conflicts"):
        raise Conflict("facts_changed")
    if inp and app:
        pid = inp.constraints_json.get("plan_id")
        plan = s.get(MaterialInput, pid) if pid else None
        if pid and (not plan or plan.application_id not in (None, app.id) or plan_problems(s, app.job, plan)):
            raise Conflict("material_changed")
    if m.body_json.get("unresolved") or any(a.get("required") and a.get("value") in (None, "", []) for a in m.body_json.get("answers", [])):
        raise Conflict("unanswered")
    for item in m.items_json:
        if not item.get("name") or Path(item["name"]).suffix.lower() in {".tex", ".zip", ".sty", ".cls", ".aux", ".bib"}:
            raise Conflict("unverified_attachment")
        if not final and not item.get("required") and not item.get("source") and not item.get("version_id"):
            continue
        job = app.job if app else None
        _scope(s, item, job, "mail" if m.outgoing_id else _web_channel(job), m.application_id)
        data(s, item)
    # Only offer a manual mail check if no other problem would block this version.
    if inp and m.outgoing_id and _profile_affected(s, m, inp):
        raise Conflict("profile_changed")


def validate(s: Any, row: Draft | Outgoing, m: ApplicationManifest, *, final: bool = False) -> None:
    if row.application_id != m.application_id or not same_body(row, m) or latest(s, row).id != m.id:
        raise Conflict("version_changed")
    if isinstance(row, Draft) and (row.review_status not in ("pending", "approved") or row.application.drafts[-1].id != row.id):
        raise Conflict("version_changed")
    _verify(s, m, final=final)


def confirm_mail_profile(s: Any, row: Outgoing, previous: ApplicationManifest, profile_digest: str) -> ApplicationManifest:
    """Rebind only the profile of the exact saved message. This never grants approval or sends mail."""
    try:
        validate(s, row, previous, final=True)
    except Conflict as blocked:
        if blocked.reason != "profile_changed":
            raise
    else:
        raise Conflict("version_changed")
    revised = _create(s, s.get(Application, row.application_id), previous.body_json, previous.items_json,
                      outgoing_id=row.id, prev=previous, reviewed_profile=profile_digest)
    review(s, previous, "paused", reason="profile_changed")
    review(s, revised, "profile_reviewed")
    return revised


def describe(s: Any, row: Draft | Outgoing) -> dict:
    m = current(s, row)
    reasons = []
    try:
        if isinstance(row, Outgoing) and row.status not in ("draft", "failed", "unknown"):
            raise Conflict("mail_closed")
        # The applicant must reconcile a lost confirmation before revising stale evidence.
        ensure_idle(s, row)
        validate(s, row, m)
    except Conflict as e:
        reasons.append(e.reason)
    return {"revision": m.revision, "manifest_id": m.id, "digest": m.digest, "can_act": not reasons,
            "reasons": reasons, "affected_questions": list(conflicts(s, m))}


def require_approved(s: Any, d: Draft, manifest_id: int | None = None) -> ApplicationManifest:
    """The applicant approved this version. Their approval is of the record: a revision of the sending setting that
    leaves sending allowed takes nothing back (who presses the last button is checked where the press is made)."""
    m = latest(s, d)
    if not m or (manifest_id is not None and m.id != manifest_id):
        raise Conflict("version_changed")
    # Whether the applicant approved the record is said in one place, on the draft (``review_status``): every change
    # to the record goes through ``record``, which takes the approval back unless the change is their own, and
    # ``validate`` below holds the draft to this version. The reviews written beside each version are its history
    # (who, when, under which sending setting); they were read here as a second approval, and a draft approved
    # without one - by a build before there were versions - could never be sent.
    if d.review_status != "approved":
        raise Conflict("approval_required")
    validate(s, d, m)
    ensure_idle(s, d)
    return m


def auto_manifest(s: Any, app_id: int, record: dict, files: dict[str, str]) -> ApplicationManifest:
    from .agent import work

    app = s.get(Application, app_id)
    answers, unanswered, materials = work.rows_of(record, files)
    body = {"answers": answers, "unresolved": unanswered, "attachments": materials}
    if work.policy(app.job.company) != "auto":
        raise Conflict("consent_changed")
    if app.drafts and conflicts(s, latest(s, app.drafts[-1])):
        raise Conflict("facts_changed")
    m = _create(s, app, body, _items(s, materials))
    _verify(s, m, final=True)
    review(s, m, "approved", actor="auto")
    return m


def _deliveries(s: Any, application_id: int | None, outgoing_id: int | None = None):
    if application_id:
        # Forks may each have an unanswered send for the same application. SQLite admits only one
        # pending application owner. Restored siblings retain their mail or web operation identity.
        mails = s.query(Outgoing.id).filter_by(application_id=application_id, kind="application")
        sibling = DeliveryAttempt.outgoing_id.in_(mails) | (
            DeliveryAttempt.outgoing_id.is_(None) & (DeliveryAttempt.operation_key == f"application:{application_id}"))
        owner = (DeliveryAttempt.application_id == application_id) | (DeliveryAttempt.application_id.is_(None) & sibling)
    else:
        owner = DeliveryAttempt.outgoing_id == outgoing_id
    return s.query(DeliveryAttempt).filter(owner, DeliveryAttempt.state.in_(("sending", "unknown", "sent"))).order_by(DeliveryAttempt.id)


def _pending(s: Any, application_id: int | None, outgoing_id: int | None = None) -> DeliveryAttempt | None:
    return _deliveries(s, application_id, outgoing_id).first()


def ensure_idle(s: Any, row: Draft | Outgoing) -> None:
    app_id = row.application_id if isinstance(row, Draft) or row.kind == "application" else None
    if active := _pending(s, app_id, row.id if isinstance(row, Outgoing) else None):
        raise Conflict({"unknown": "outcome_unknown", "sent": "already_sent", "sending": "sending"}[active.state])


def reserve(s: Any, m: ApplicationManifest, channel: str) -> int:
    app_id = m.application_id if m.body_json.get("kind", "application") == "application" else None
    if _pending(s, app_id, m.outgoing_id):
        raise Conflict("outcome_unknown")
    key = f"application:{app_id}" if app_id else f"mail:{m.outgoing_id}"
    attempt = DeliveryAttempt(operation_key=key, application_id=app_id, outgoing_id=m.outgoing_id, manifest_id=m.id,
                              channel=channel, attempt=s.query(DeliveryAttempt).filter_by(operation_key=key).count() + 1, state="sending")
    s.add(attempt)
    s.flush()
    return attempt.id


def interrupted_mail(s: Any, m: ApplicationManifest) -> None:
    """Preserve the channel for legacy application mail. A site check cannot settle a mailbox send."""
    if not m.application_id or m.body_json.get("kind") != "application":
        return
    app = s.get(Application, m.application_id)
    if app and app.status == UNKNOWN and not _pending(s, app.id):
        finish(s, reserve(s, m, "mail"), "unknown", "recovery")


def _sendable_copy(s: Any, name: str, version: MaterialVersion) -> bool:
    try:
        data(s, _items(s, [{"name": name, "version_id": version.id}])[0])
    except Conflict:
        return False
    return True


def check_uploads(s: Any, m: ApplicationManifest, uploaded: dict[str, str]) -> list[str]:
    """The one check on what goes out with an approved record: a file given under an approved file's name is that
    very version - no other bytes under its name. A file the run made or chose besides (another format the site wanted,
    a letter written for it) must be one of the applicant's sendable versions; it is a substitution, returned as a note
    for the run's record. An approved file the site did not take is a note as well."""
    notes, approved = [], {item["name"]: item for item in m.items_json}
    for name, where in uploaded.items():
        try:
            digest_of = hashlib.sha256(Path(where).read_bytes()).hexdigest()
        except OSError as exc:
            raise Conflict("material_missing") from exc
        if name in approved:
            if digest_of != approved[name]["sha256"]:
                raise Conflict("material_changed")
            continue
        if not any(_sendable_copy(s, name, v) for v in s.query(MaterialVersion).filter_by(sha256=digest_of)):
            raise Conflict("unverified_attachment")
        notes.append(f"{name!r} was given to the form besides the approved files (made or chosen by this run).")
    notes += [f"The approved file {name!r} was not given to the form." for name in approved if name not in uploaded]
    return notes


def start_web(app_id: int, manifest_id: int, *, uploaded: dict[str, str] | None = None, preflight=None,
              notes: list[str] | None = None) -> int:
    from .agent import work

    with db.session() as s:
        writer(s)
        from . import material_inputs
        material_inputs.check_task(s)
        m = s.get(ApplicationManifest, manifest_id)
        if not m or m.application_id != app_id or m.outgoing_id:
            raise Conflict("version_changed")
        app = s.get(Application, app_id)
        policy = work.policy(app.job.company)
        inputs = s.get(MaterialInput, m.input_id) if m.input_id else None
        if (policy == "hand_over" or material_inputs.active_grants().get("web") == -1
                or inputs and inputs.consent_ids_json and inputs.consent_ids_json[0].get("web") == -1):
            raise Conflict("manual_only")
        if m.draft_id:
            require_approved(s, s.get(Draft, m.draft_id), manifest_id)
            # (an approval given while this employer's applications were theirs to send is of the record, not of the
            # program sending it: said in the approval's history, it holds also after the setting was changed)
            last = s.query(ManifestReview).filter_by(manifest_id=m.id).order_by(ManifestReview.id.desc()).first()
            if last and last.action == "approved" and last.reason_code == "manual_only":
                raise Conflict("manual_only")
        else:
            # (sent without a draft: the run's own record, approved by the sending setting - its review is the only
            # place that says so)
            last = s.query(ManifestReview).filter_by(manifest_id=m.id).order_by(ManifestReview.id.desc()).first()
            if policy != "auto" or not last or last.actor != "auto":
                raise Conflict("consent_changed")
        _verify(s, m, final=True)
        found = check_uploads(s, m, uploaded or {})
        if notes is not None:
            notes += found
        # The live form check and the single delivery reservation must either both commit or both roll back.
        attempt = reserve(s, m, "web")
        if preflight is not None:
            from .agent import approval

            token = work._initial_draft.get()
            if not token or token[0] != app_id or (m.draft_id and token[1] != m.draft_id):
                raise Conflict("approval_required")
            found = approval.reserve(token, uploaded or {}, preflight=preflight, session=s, attempt=attempt)
            if notes is not None:
                notes += found or []
        return attempt


def verify_attempt(s: Any, attempt_id: int) -> None:
    """Recheck the reserved web operation immediately before the actual click, without reserving a second one."""
    from .agent import work

    attempt = s.get(DeliveryAttempt, attempt_id)
    if not attempt or attempt.channel != "web" or attempt.state != "sending":
        raise Conflict("attempt_closed")
    m = s.get(ApplicationManifest, attempt.manifest_id)
    choice = work.policy(s.get(Application, m.application_id).job.company)
    if m.draft_id:
        draft = s.get(Draft, m.draft_id)
        if choice == "hand_over" or draft.review_status != "approved":
            raise Conflict("approval_required")
        validate(s, draft, m, final=True)
    else:
        grant = s.query(ManifestReview).filter_by(manifest_id=m.id).order_by(ManifestReview.id.desc()).first()
        if not grant or grant.action != "approved" or grant.actor != "auto" or choice != "auto":
            raise Conflict("consent_changed")
        _verify(s, m, final=True)


def finish(s: Any, attempt_id: int, state: str, evidence_ref: str = "") -> None:
    attempt = s.get(DeliveryAttempt, attempt_id)
    if state not in {"sent", "unknown", "not_sent"} or attempt.state not in ("sending", "unknown"):
        raise Conflict("attempt_closed")
    attempt.state, attempt.finished_at, attempt.evidence_ref = state, now(), evidence_ref
    if state == "not_sent" and attempt.outgoing_id:
        mail = s.get(Outgoing, attempt.outgoing_id)
        if mail and mail.status == "unknown":
            mail.status = "failed"


def resolution(s: Any, app: Application) -> dict:
    """Bind the user's negative confirmation to this occurrence, including retries of the same manifest."""
    if app.status != UNKNOWN:
        return {}
    pending = _deliveries(s, app.id).all()
    if pending:
        if any(a.state != "unknown" for a in pending):
            return {}
        attempt = pending[0]
        # An explicit application-level correction applies to the exact set of unresolved sends the
        # applicant saw. A newly restored branch invalidates an earlier confirmation.
        occurrences = [[a.id, a.manifest_id, a.started_at.isoformat()] for a in pending]
        return {"manifest_id": attempt.manifest_id, "expected_revision": attempt.attempt,
                "digest": digest([app.id, *occurrences[0]]) if len(pending) == 1 else digest([app.id, occurrences])}
    return {"manifest_id": 0, "expected_revision": 0, "digest": digest([app.id, app.status, app.updated_at.isoformat()])}


def resolve_unknown(s: Any, application_id: int, *, seen: dict) -> None:
    if seen.get("not_submitted") is not True:
        raise Conflict("confirmation_required", 428)
    if request(s, f"resolve:{application_id}", seen):
        raise Conflict("attempt_closed")
    from . import verification_recovery

    app = s.get(Application, application_id)
    if verification_recovery.view(s, app):
        raise Conflict("outcome_unknown")
    expected = resolution(s, app)
    if not expected:
        raise Conflict("attempt_closed")
    if any(k not in seen for k in expected):
        raise Conflict("version_required", 428)
    if any(expected[k] != seen[k] for k in expected):
        raise Conflict("version_changed")
    for attempt in _deliveries(s, application_id).all():
        if attempt.channel == "web" and app.drafts:
            draft = app.drafts[-1]
            if draft.review_status == "approved" and (draft.schema or {}).get("submission_authorization"):
                from .agent import approval

                manifest = latest(s, draft)
                # (their "it was not sent" is said of the approved record the attempt was opened for)
                if not manifest or manifest.id != attempt.manifest_id or not approval.unchanged(draft):
                    raise Conflict("version_changed")
        finish(s, attempt.id, "not_sent", "user_verified")


def site_outcome(s: Any, app: Application, record: dict, *, sent: bool, began: Any = None) -> bool:
    """A fresh verification of a web delivery can settle that attempt. A web draft says nothing about a mailbox."""
    if app.status != UNKNOWN:
        return False
    attempts = _deliveries(s, app.id).all()
    if not attempts:
        return True
    if any(a.state != "unknown" or a.channel != "web" for a in attempts):
        return False
    # SQLite strips the UTC offset when a datetime is read back from the database.
    if began and any(a.started_at.replace(tzinfo=None) > began.replace(tzinfo=None) for a in attempts):
        return False
    if sent:
        evidence = record.get("confirmation") or {}
        if not all(str(evidence.get(key) or "").strip() for key in ("url", "words", "ties_to_posting")):
            return False
    else:
        evidence = {"url": record.get("url"), "not_sent": record.get("not_sent")}
        if not all(str(value or "").strip() for value in evidence.values()):
            return False
    for attempt in attempts:
        finish(s, attempt.id, "sent" if sent else "not_sent", digest(evidence))
    return True


def recover_attempts() -> int:
    """Run once after acquiring instance ownership. An interrupted call has no automatic retry."""
    from .say import say as T

    with db.session() as s:
        writer(s)
        interrupted = s.query(DeliveryAttempt).filter_by(state="sending").all()
        for attempt in interrupted:
            app = s.get(Application, attempt.application_id) if attempt.application_id else None
            mail = s.get(Outgoing, attempt.outgoing_id) if attempt.outgoing_id else None
            sent = bool(mail.status == "sent" and mail.message_id) if mail else lifecycle.is_sent(app)
            finish(s, attempt.id, "sent" if sent else "unknown", "recovery")
            if app and not sent and not lifecycle.is_sent(app):
                lifecycle.move(app, UNKNOWN, source="recover")
            if mail:
                if not sent:
                    mail.status, mail.error = "failed", T("server.outbox.theConnectionToThe")
                for receipt in s.query(RequestReceipt).filter_by(
                    scope=f"mail:{mail.id}:send", result_ref=str(attempt.id), status="sending"
                ):
                    receipt.status = "done" if sent else "outcome_unknown"
        return len(interrupted)
