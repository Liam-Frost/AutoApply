"""Immutable document bytes and separately revocable permissions for their use."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from . import config, material_selection
from .models import ApplicationManifest, Document, Draft, MaterialInput, MaterialPermission, MaterialVersion, Outgoing, Task


def snapshot(path: Path) -> tuple[str, str]:
    """Use private, unique paths. Even two identical uploads can be withdrawn independently."""
    directory = config.DATA / "material-versions" / uuid4().hex
    directory.mkdir(parents=True, exist_ok=False)
    dest = directory / path.name
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source, dest.open("xb") as copy:
            while chunk := source.read(1024 * 1024):
                copy.write(chunk)
                digest.update(chunk)
        with dest.open("rb") as check_copy:
            if hashlib.file_digest(check_copy, "sha256").digest() != digest.digest():
                raise OSError("incomplete_snapshot")
    except OSError:
        dest.unlink(missing_ok=True)
        raise
    return str(dest.resolve()), digest.hexdigest()


def permission(s, version_id: int) -> MaterialPermission:
    return s.query(MaterialPermission).filter_by(material_version_id=version_id).order_by(MaterialPermission.revision.desc()).first()


def grant_intact(s, version_id: int, revision: int) -> bool:
    """Default-only changes are prospective. A revoke/restore cycle still breaks approval."""
    grants = s.query(MaterialPermission).filter(MaterialPermission.material_version_id == version_id,
                                                MaterialPermission.revision >= revision).order_by(MaterialPermission.revision).all()
    if not grants or grants[0].revision != revision:
        return False

    def scope(grant):
        # Renderer-specific choices are checked against the pinned per-entry mapping by verify_input.
        preferences = {"default", "entry", "entries", "engine", "fields"}
        return grant.state, grant.roles_json, {k: v for k, v in grant.allowed_for_json.items() if k not in preferences}

    return all(scope(g) == scope(grants[0]) for g in grants[1:])


def ensure(s, doc: Document, *, replace=False) -> MaterialVersion:
    if not doc.id:
        s.flush()
    prev = s.query(MaterialVersion).filter_by(document_id=doc.id).order_by(MaterialVersion.revision.desc()).first()
    if prev and not replace:
        return prev
    # A GET can be the first reader of an old file. Serialize that first import
    # with concurrent readers and uploads, then repeat the lookup under the lock.
    if not s.connection().connection.driver_connection.in_transaction:
        from .delivery_review import writer

        writer(s)
        s.refresh(doc)
        prev = s.query(MaterialVersion).filter_by(document_id=doc.id).order_by(MaterialVersion.revision.desc()).first()
        if prev and not replace:
            return prev
    path = Path(doc.path)
    meta = doc.meta or {}
    key, sha, size, state = "", "", 0, "missing"
    if meta.get("overwritten_by"):
        state = "unverified"
    elif path.is_file():
        key, sha = snapshot(path)
        size = Path(key).stat().st_size
        state = "verified" if size else "unverified"
    caps = material_selection.inspect_file(Path(key) if key else path, doc.kind) if key else {"role": "source", "reasons": [state], "can_send": False}
    fmt = path.suffix.lower().lstrip(".")
    project = {}
    if key and fmt in ("tex", "zip"):
        from . import latex_project

        project = latex_project.inspect(Path(key))
        caps.update(project=True, reasons=project.get("errors", []), can_edit=bool(project.get("entries")))
    row = MaterialVersion(document_id=doc.id, revision=(prev.revision + 1 if prev else 1),
                          storage_key=key, sha256=sha, size_bytes=size, format=fmt, evidence_state=state,
                          project_json=project, capabilities_json=caps, source_version_id=meta.get("source_version_id"))
    s.add(row)
    s.flush()
    # What the applicant chose for the document goes with it to its new file: that it is the one used by default, and
    # where it is used. What was said of the old file's content (reviewed, its fields, until when it is valid) does
    # not. (A replaced file began with nothing: the default résumé, replaced, was no longer the default, and the
    # older résumé beside it was the one sent.)
    before = permission(s, prev.id).allowed_for_json if prev else {}
    carried = {k: before[k] for k in ("default", "channels", "directions", "language") if before.get(k)}
    s.add(MaterialPermission(material_version_id=row.id, revision=1, roles_json=[caps["role"]],
                             allowed_for_json=carried, state="archived" if meta.get("archived") else "active" if doc.active else "inactive"))
    s.flush()
    return row


def current(s, doc_id: int) -> MaterialVersion | None:
    doc = s.get(Document, doc_id)
    return ensure(s, doc) if doc else None


def valid(s, version_id: int) -> bool:
    v = s.get(MaterialVersion, version_id)
    if not v or v.evidence_state != "verified" or not v.storage_key:
        return False
    doc = s.get(Document, v.document_id)
    if not doc:
        return False
    paths = [Path(v.storage_key)]
    if current(s, doc.id).id == v.id:
        paths.append(Path(doc.path))
    try:
        for p in paths:
            with p.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != v.sha256:
                    return False
        return True
    except OSError:
        return False


def permitted(s, version_id: int) -> bool:
    perm = permission(s, version_id)
    if not perm or perm.state != "active":
        return False
    expiry = perm.allowed_for_json.get("expires")
    return not expiry or expiry >= date.today().isoformat()


def sendable(s, version_id: int) -> bool:
    if not permitted(s, version_id) or not valid(s, version_id):
        return False
    v, perm = s.get(MaterialVersion, version_id), permission(s, version_id)
    doc = s.get(Document, v.document_id)
    if doc.kind in ("cl_example", "cl_template", "source") or v.format in ("zip", "tex"):
        return False
    # A letter carries the check's objections as notes and stays usable; a tailored résumé that missed its page
    # target or failed is not the one in use.
    if doc.kind != "cover_letter" and ((doc.meta or {}).get("problems") or ((doc.meta or {}).get("tailor") or {}).get("problems")):
        return False
    role = perm.roles_json[0]
    caps = v.capabilities_json
    if caps.get("role") != role or (v.format == "pdf" and caps.get("reasons") == ["unreadable"]):
        caps = material_selection.inspect_file(Path(v.storage_key), doc.kind, role)
    library = doc.job_id is None and doc.kind not in ("made", "cover_letter", "tailored_resume")
    if library and caps.get("reasons") == ["image_only"] and role in ("scan", "reviewed", "finished"):
        return True      # a scan the applicant keeps active in the library is theirs to send as it is
    if library and doc.kind in material_selection.RESUMES and role == "source" and v.format in ("pdf", "docx"):
        # A Word résumé the applicant keeps active in the library is theirs to send as it is.
        caps = material_selection.inspect_file(Path(v.storage_key), doc.kind, "finished")
    return bool(caps.get("can_send")) and role in ("finished", "reviewed", "source")


def describe(s, doc: Document) -> dict:
    v = ensure(s, doc)
    perm = permission(s, v.id)
    opts = perm.allowed_for_json
    role = perm.roles_json[0]
    caps = v.capabilities_json
    if caps.get("project"):
        caps = {**caps, "role": role, "can_edit": bool(v.project_json.get("entries")) and role in ("source", "template")}
    elif v.storage_key and (role != caps.get("role") or (v.format == "pdf" and caps.get("reasons") == ["unreadable"])):
        caps = material_selection.inspect_file(Path(v.storage_key), doc.kind, role)
    rev = hashlib.sha256(json.dumps([doc.id, doc.kind, doc.name, doc.active, v.id, v.sha256, perm.revision,
                                     (doc.meta or {}).get("archived", False)], ensure_ascii=False).encode()).hexdigest()
    project = v.project_json
    if (doc.meta or {}).get("project_sha256"):
        project = {"generated": True, "entry": doc.meta.get("entry"), "changes": doc.meta.get("changes", []),
                   "affected": doc.meta.get("affected", {}), "sha256": doc.meta["project_sha256"]}
    return {**opts, "role": role, "state": perm.state, "permission_revision": perm.revision, "revision": rev,
            "version_id": v.id, "sha256": v.sha256, "capabilities": caps, "project": project,
            "evidence_state": v.evidence_state, "channels": opts.get("channels", []), "directions": opts.get("directions", [])}


def check(s, doc: Document, expected):
    """A caller that says which version of the file it read is refused when the file has changed since. One that
    says nothing is served: an edit of a file is the applicant's own and can be undone, and a caller that had not
    been taught the field (chat, a message button) used to be turned away with "revision_required"."""
    if not expected:
        return
    if expected != describe(s, doc)["revision"]:
        raise HTTPException(409, "document_changed")


def revoke_older(s, doc: Document, version_id: int, seen_permission: int) -> None:
    version = s.get(MaterialVersion, version_id)
    if not version or version.document_id != doc.id or version.id == current(s, doc.id).id:
        raise HTTPException(409, "document_changed")
    old = permission(s, version.id)
    if seen_permission is None:
        raise HTTPException(428, "revision_required")
    if type(seen_permission) is not int or seen_permission != old.revision:
        raise HTTPException(409, "document_changed")
    if old.state != "revoked":
        s.add(MaterialPermission(material_version_id=version.id, revision=old.revision + 1, state="revoked",
                                 roles_json=old.roles_json, allowed_for_json=old.allowed_for_json))
        s.flush()


def update(s, doc: Document, body: dict) -> None:
    v = ensure(s, doc)
    old = permission(s, v.id)
    role = body.get("role", old.roles_json[0])
    state = body.get("state", old.state)
    if "active" in body:
        state = "active" if body["active"] else "revoked"
    if state not in ("revoked", "active", "archived", "inactive") or role not in material_selection.ROLES:
        raise HTTPException(422, "invalid_material_permission")
    opts = {**old.allowed_for_json}
    for k in ("entry", "fields", "channels", "directions", "language", "reviewed", "expires", "default", "engine"):
        if k in body:
            opts[k] = body[k]
    if any(not isinstance(opts.get(k, []), list) or not all(isinstance(x, str) for x in opts[k]) for k in ("channels", "directions") if k in opts):
        raise HTTPException(422, "invalid_material_scope")
    if any(type(opts[k]) is not bool for k in ("reviewed", "default") if k in opts):
        raise HTTPException(422, "invalid_material_choice")
    if opts.get("expires"):
        try:
            opts["expires"] = date.fromisoformat(opts["expires"]).isoformat()
        except (TypeError, ValueError):
            raise HTTPException(422, "invalid_expiry") from None
    if opts.get("engine", "") not in ("", "pdflatex", "xelatex", "lualatex"):
        raise HTTPException(422, "latex_engine_missing")
    if "fields" in opts and not isinstance(opts["fields"], dict):
        raise HTTPException(422, "mapping")
    if v.format in ("tex", "zip") and ("fields" in body or "entry" in body):
        mapping = opts.get("fields", {})
        region = next((r for r in v.project_json.get("regions", []) if r["id"] == mapping.get("body") and opts.get("entry") in r["entries"]), None)
        if not region or type(mapping.get("identity", False)) is not bool:
            raise HTTPException(422, "mapping")
        if "lines" in mapping:
            lines = mapping["lines"]
            if (not isinstance(lines, list) or len(lines) != 2 or any(type(n) is not int for n in lines)
                    or not region["from_line"] <= lines[0] <= lines[1] <= region["to_line"]):
                raise HTTPException(422, "mapping")
        entries = dict(opts.get("entries", {}))
        if previous := old.allowed_for_json.get("entry"):
            entries.setdefault(previous, {k: old.allowed_for_json.get(k) for k in ("engine", "fields")})
        entries[opts["entry"]] = {"engine": opts.get("engine", ""), "fields": mapping}
        opts["entries"] = entries
    if opts.get("entry") and opts["entry"] not in v.project_json.get("entries", []):
        raise HTTPException(422, "invalid_entry")
    if state == "active" and old.state != state and not valid(s, v.id):
        raise HTTPException(409, "document_changed")
    if ("default" in body and bool(body["default"]) != bool(old.allowed_for_json.get("default"))
            and (doc.meta or {}).get("default_by")):
        # (whoever changes the default here chose it: it is no longer the mark the newest upload carries. A form
        # saved with the box as it was - the language changed, an expiry set - chose nothing.)
        doc.meta = {k: v for k, v in doc.meta.items() if k != "default_by"}
    if old.state != state or opts != old.allowed_for_json or [role] != old.roles_json or "kind" in body:
        s.add(MaterialPermission(material_version_id=v.id, revision=old.revision + 1, state=state,
                                 roles_json=[role], allowed_for_json=opts))
        doc.active = int(state == "active")
        doc.meta = {**(doc.meta or {}), "archived": state == "archived"}
        s.flush()


def referenced(s, doc: Document) -> bool:
    from .models import FactRevision

    versions = {v.id for v in s.query(MaterialVersion).filter_by(document_id=doc.id)}
    if s.query(FactRevision).filter(FactRevision.source_kind == "document", FactRevision.source_ref.in_([str(i) for i in versions])).first():
        return True
    def points(item):
        if isinstance(item, int):
            return item in versions
        return isinstance(item, dict) and (item.get("document_id") == doc.id or item.get("version_id") in versions
                or item.get("doc_id") == doc.id or (item.get("path") and Path(item["path"]) == Path(doc.path)))
    for column in (Draft.materials, Outgoing.attachments, ApplicationManifest.items_json, MaterialInput.file_refs_json):
        if any(points(item) for (items,) in s.query(column) for item in items or []):
            return True
    if any(versions.intersection((meta or {}).get("source_version_ids", [])) for (meta,) in s.query(Document.meta).filter(Document.id != doc.id)):
        return True
    if s.query(MaterialVersion).filter(MaterialVersion.source_version_id.in_(versions)).first():
        return True
    return any((p or {}).get("version_id") in versions for (p,) in s.query(Task.payload).filter(Task.status.in_(("running", "queued", "held"))))


def remove(s, doc: Document) -> set[Path]:
    if referenced(s, doc):
        raise HTTPException(409, "document_referenced")
    paths = set()
    for v in s.query(MaterialVersion).filter_by(document_id=doc.id):
        if v.storage_key:
            paths.add(Path(v.storage_key))
        s.query(MaterialPermission).filter_by(material_version_id=v.id).delete()
        s.delete(v)
    if not s.query(Document).filter(Document.path == doc.path, Document.id != doc.id).first():
        paths.add(Path(doc.path))
    s.delete(doc)
    return {p for p in paths if config.DATA.resolve() in p.resolve().parents}
