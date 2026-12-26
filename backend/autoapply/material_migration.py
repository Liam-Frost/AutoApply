"""Verified takeover of an existing SQLite library, before workers can run."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3

from . import config

WRITER_VERSION = 1
GUARD = "migrated.material_guard.v1"
PROGRESS = "migrated.material_inventory.v1"
BATCH = 64


def register_writer(conn):
    """Old executables do not register this function. Their DML must fail in SQLite itself."""
    conn.create_function("autoapply_writer_v1", 0, lambda: WRITER_VERSION, deterministic=True)


def _tables(db):
    return {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def _guard(db, tables):
    if "settings" not in tables:
        return None
    rows = db.execute("SELECT key,value FROM settings WHERE key LIKE 'migrated.material_guard.v%'").fetchall()
    if not rows:
        return None
    if len(rows) != 1 or rows[0][0] != GUARD:
        raise ValueError("incompatible_material_store")
    record = json.loads(rows[0][1])
    if record.get("writer") != WRITER_VERSION:
        raise ValueError("incompatible_material_store")
    return record


def _read(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))


def can_activate(release_dir: Path) -> bool:
    """Check the actual release without importing or executing any of its code."""
    if not config.DB_PATH.exists():
        return True
    try:
        with _read(config.DB_PATH) as db:
            if not _guard(db, _tables(db)):
                return True
        package = Path(release_dir) / "backend" / "autoapply"
        migration = (package / "material_migration.py").read_text(encoding="utf-8")
        engine = (package / "db.py").read_text(encoding="utf-8")
        return (bool(re.search(rf"^WRITER_VERSION\s*=\s*{WRITER_VERSION}\s*$", migration, re.M))
                and "autoapply_writer_v1" in migration and "material_migration.register_writer(" in engine
                and "material_migration.take_over(" in engine)
    except (OSError, ValueError, sqlite3.Error):
        return False


LIVE = (("tasks", "status='running'"), ("outgoing", "status IN ('sending','unknown')"),
        ("applications", "status IN ('submitting','submit_unknown')"),
        ("delivery_attempts", "state IN ('sending','reserved','unknown')"))
# A copy holds what was going on when it was made as something interrupted: a task that was running is taken up by
# the start's own recovery, and an outcome that is not known stays not known. Only a call that was under way is not
# a state to restore into another place. (A copy made while any task ran - every automatic one may be - could not be
# restored at all.)
SAVED = (("outgoing", "status='sending'"), ("delivery_attempts", "state IN ('sending','reserved')"))


# Work whose one step is to send something. One that was running when the version before stopped, or when a copy was
# made, is not taken up again by the start's recovery as if nothing had happened since: whether it sent is not in this
# database. (A mail task ran again and sent its mail a second time.) Everything else - a scan, a file being written,
# an application, whose own recovery asks what was sent - goes on by itself as before.
OUTWARD = ("submit", "send", "deliver", "mail_reply")
INTERRUPTED = "interrupted"      # what such a task waits for: the applicant's "try them again", nothing else


def _hold_running(db, *, restoring=False) -> list[int]:
    """Hold interrupted sends and, only in a snapshot, applications that could have mailed since."""
    marks = ",".join("?" * len(OUTWARD))
    held = [row[0] for row in db.execute(f"SELECT id FROM tasks WHERE status='running' AND kind IN ({marks})", OUTWARD)]
    if restoring:
        # Email applications can send within apply itself, before a separate send task ever exists.
        held.extend(row[0] for row in db.execute(
            "SELECT t.id FROM tasks t JOIN jobs j ON j.id=json_extract(t.payload,'$.job_id') "
            "WHERE t.kind='apply' AND t.status='running' AND j.channel='email'"))
    for task_id in held:
        db.execute("UPDATE tasks SET status='waiting_human', payload=json_set(COALESCE(payload,'{}'),'$.waits_for',?) WHERE id=?",
                   (INTERRUPTED, task_id))
    return held


def release_held() -> int:
    """Put back in the queue what an upgrade to an earlier build of this version parked without a word: the queued
    tasks it listed as ``held_tasks`` and that still wait with no card to answer. Returns how many went back."""
    from . import db as store
    from .models import Task

    record = store.get_setting(GUARD)
    held = (record or {}).get("held_tasks") if isinstance(record, dict) else None
    if not held:
        return 0
    back = []
    with store.session() as s:
        for task in s.query(Task).filter(Task.id.in_([int(i) for i in held]), Task.status == "waiting_human"):
            if not (task.payload or {}).get("waits_for"):
                task.status, task.error = "queued", ""
                back.append(task.id)
    store.set_setting(GUARD, {**{k: v for k, v in record.items() if k != "held_tasks"}, "released_tasks": back})
    return len(back)


def _active(db, tables, states=LIVE):
    for table, clause in states:
        if table in tables and db.execute(f"SELECT 1 FROM {table} WHERE {clause} LIMIT 1").fetchone():
            raise ValueError(f"verify_before_takeover:{table}")


def _relative(path, roots):
    parts = str(path).replace("\\", "/").split("/")
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] in roots and all(p not in ("", ".", "..") and ":" not in p for p in parts[i:]):
            return Path(*parts[i:])
    return None


def _attachment_path(data, storage, sha, checked):
    """Historical snapshots may have no Document or MaterialVersion of their own."""
    relative = _relative(storage, {"material-versions"})
    if not relative or not (data / relative).is_file():
        raise ValueError("backup_file_missing")
    if relative not in checked:
        with (data / relative).open("rb") as src:
            checked[relative] = hashlib.file_digest(src, "sha256").hexdigest()
    if checked[relative] != sha:
        raise ValueError("backup_file_changed")
    return relative


def _relocate(data, original):
    rel = _relative(original, {"files", "materials", "agent", "material-versions"})
    return str(config.DATA / rel) if rel and (data / rel).is_file() else original


def _relocate_attachments(data, entries, key="path"):
    """Rewrite only storage locations. A move never adds evidence or changes the approved bytes."""
    changed = False
    for entry in entries or []:
        if original := entry.get(key):
            new_path = _relocate(data, original)
            if new_path != original:
                entry[key] = new_path
                changed = True
    return changed


def _relocate_review(saved, did, original, moved):
    """Move a matching record fingerprint only. Never mint approval, clear a press or replace any file hash."""
    from .agent.approval import record_digest

    row = saved.execute(
        "SELECT a.id,j.id,j.apply_url,j.channel,d.answers,d.schema FROM drafts d "
        "JOIN applications a ON a.id=d.application_id JOIN jobs j ON j.id=a.job_id WHERE d.id=?", (did,)
    ).fetchone()
    if not row:
        return
    aid, job_id, url, channel, answers, schema = row
    parts = job_id, url, channel, json.loads(answers)
    old = record_digest(*parts, original)
    new = record_digest(*parts, moved)
    body = json.loads(schema) or {}
    permit = body.get("submission_authorization")
    if permit and permit.get("record") == old:
        permit["record"] = new
        saved.execute("UPDATE drafts SET schema=? WHERE id=?", (json.dumps(body), did))
    recovery = saved.execute("SELECT state FROM verification_recovery WHERE application_id=?", (aid,)).fetchone()
    if recovery:
        state = json.loads(recovery[0])
        snapshot = state.get("snapshot") or {}
        if snapshot.get("draft") == did and snapshot.get("digest") == old:
            snapshot["digest"] = new
            saved.execute("UPDATE verification_recovery SET state=? WHERE application_id=?", (json.dumps(state), aid))


def verify_archive(staging: Path, *, relocating=False):
    """Inspect the restored DB, its version bytes and corresponding permissions before making it live."""
    data = staging / "data"
    with closing(sqlite3.connect(data / "app.db")) as saved:
        register_writer(saved)
        if saved.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("backup_integrity")
        tables = _tables(saved)
        if "settings" not in tables:
            raise ValueError("backup_schema")
        if relocating:
            _active(saved, tables, SAVED)
            if "tasks" in tables:
                _hold_running(saved, restoring="jobs" in tables)
        if _guard(saved, tables) and not {"material_permissions", "material_versions", "delivery_attempts"} <= tables:
            raise ValueError("backup_schema")
        checked, versions = {}, {}
        if "material_versions" in tables:
            rows = saved.execute("SELECT id,storage_key,sha256,evidence_state FROM material_versions").fetchall()
            for vid, storage, sha, state in rows:
                if not saved.execute("SELECT 1 FROM material_permissions WHERE material_version_id=?", (vid,)).fetchone():
                    raise ValueError("backup_permission")
                if not storage and state != "verified":
                    continue
                relative = _attachment_path(data, storage, sha, checked)
                versions[vid] = relative
                if relocating and Path(storage) != config.DATA / relative:
                    saved.execute("UPDATE material_versions SET storage_key=? WHERE id=?", (str(config.DATA / relative), vid))
        if "application_manifests" in tables:
            for mid, raw, body_raw in saved.execute("SELECT id,items_json,body_json FROM application_manifests").fetchall():
                items = json.loads(raw)
                for item in items:
                    storage, sha = item.get("storage_key"), item.get("sha256")
                    if not storage and not sha:
                        # A legacy or portal-only reference cannot acquire new evidence on restore.
                        continue
                    relative = _attachment_path(data, storage, sha, checked)
                    if item.get("version_id") and versions.get(item["version_id"]) != relative:
                        raise ValueError("backup_version_mismatch")
                    if relocating:
                        item["storage_key"] = str(config.DATA / relative)
                if relocating:
                    _relocate_attachments(data, items, "source")
                    if items != json.loads(raw):
                        saved.execute("UPDATE application_manifests SET items_json=? WHERE id=?", (json.dumps(items), mid))
                    body = json.loads(body_raw)
                    if _relocate_attachments(data, body.get("attachments")):
                        saved.execute("UPDATE application_manifests SET body_json=? WHERE id=?", (json.dumps(body), mid))
        if relocating:
            # The editable rows must agree with the observed body and its pinned item sources.
            for table, column in (("outgoing", "attachments"), ("drafts", "materials")):
                if table not in tables:
                    continue
                for row_id, raw in saved.execute(f"SELECT id,{column} FROM {table} WHERE {column} IS NOT NULL").fetchall():
                    attachments = json.loads(raw)
                    if _relocate_attachments(data, attachments):
                        if table == "drafts" and "verification_recovery" in tables:
                            _relocate_review(saved, row_id, json.loads(raw), attachments)
                        saved.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (json.dumps(attachments), row_id))
        if relocating and "documents" in tables:
            for did, path in saved.execute("SELECT id,path FROM documents").fetchall():
                new_path = _relocate(data, path)
                if new_path != path:
                    saved.execute("UPDATE documents SET path=? WHERE id=?", (new_path, did))
            if "meta" in {column[1] for column in saved.execute("PRAGMA table_info(documents)")}:
                for did, raw in saved.execute("SELECT id,meta FROM documents WHERE meta IS NOT NULL").fetchall():
                    meta = json.loads(raw) or {}
                    updated = {key: _relocate(data, val) if key in ("pdf", "docx", "project") and isinstance(val, str)
                               else val for key, val in meta.items()}
                    if updated != meta:
                        saved.execute("UPDATE documents SET meta=? WHERE id=?", (json.dumps(updated), did))
        saved.commit()


def _insert(db, table, row):
    """Reuse an unoccupied local number only. Never evict another row via a primary or unique key."""
    if "id" in row and db.execute(f"SELECT 1 FROM {table} WHERE id=?", (row["id"],)).fetchone():
        row = {k: v for k, v in row.items() if k != "id"}
    names = ",".join(f'"{c}"' for c in row)
    return db.execute(f'INSERT INTO {table} ({names}) VALUES ({",".join("?" * len(row))})', tuple(row.values())).lastrowid


def _update(db, table, key, **changes):
    columns = ",".join(f'"{c}"=?' for c in changes)
    db.execute(f"UPDATE {table} SET {columns} WHERE id=?", (*changes.values(), key))


class _Restore:
    """Import delivery history into a staged export. Every mapping runs from live to staged, even for equal IDs."""

    def __init__(self, live, saved, candidate, told):
        self.live, self.saved, self.data, self.told = live, saved, candidate.parent, told
        self.tables = _tables(live)
        self.jobs, self.apps, self.evidence, self.mail = {}, {}, {}, {}
        self.documents, self.versions, self.inputs, self.files = {}, {}, {}, {}
        self.guard = _guard(saved, _tables(saved))
        self.interrupted = set((self.guard or {}).get("interrupted_mail", []))

    def rows(self, table, clause, *args):
        if table in self.tables:
            for row in self.live.execute(f"SELECT * FROM {table} WHERE {clause}", args):
                yield dict(row)

    def source(self, table, key):
        return next(self.rows(table, "id=?", key), None)

    def one(self, sql, *args):
        return self.saved.execute(sql, args).fetchone()

    def job(self, key):
        if key is None or key in self.jobs:
            return self.jobs.get(key)
        row = self.source("jobs", key)
        if not row:
            return None
        old = self.one("SELECT id FROM jobs WHERE source=? AND source_id=?", row["source"], row["source_id"])
        self.jobs[key] = old[0] if old else _insert(self.saved, "jobs", row)
        if not old and row.get("duplicate_of"):
            _update(self.saved, "jobs", self.jobs[key], duplicate_of=self.job(row["duplicate_of"]))
        return self.jobs[key]

    def application(self, key):
        from .models import SENT, UNKNOWN

        if key is None or key in self.apps:
            return self.apps.get(key)
        row = self.source("applications", key)
        if not row or (job := self.job(row["job_id"])) is None:
            return None
        old = self.one("SELECT * FROM applications WHERE job_id=?", job)
        target = old["id"] if old else _insert(self.saved, "applications", dict(row, job_id=job))
        self.apps[key] = target
        sent = row["submitted_at"] is not None or row["status"] in SENT
        if not old or (not old["submitted_at"] and old["status"] not in SENT and
                       (sent or row["status"] == UNKNOWN and old["status"] != UNKNOWN)):
            if old:
                _update(self.saved, "applications", target, status=row["status"], submitted_at=row["submitted_at"])
            self.evidence[target] = self.proof(row, target)
            self.told["submitted_kept"] += int(sent or row["status"] == UNKNOWN)
        elif sent and not json.loads(old["evidence"]):
            self.evidence[target] = self.proof(row, target)
        return target

    def proof(self, row, target):
        """Relocate the submitted bytes, never a branch's whole working directory or its browser state."""
        from . import applications
        from .agent import run, work

        evidence = json.loads(row["evidence"]) or {}
        folder = work.folder_of(target)
        if evidence.get("folder"):
            evidence["folder"] = str(folder)
        if evidence.get("screenshot"):
            shot = applications.picture(evidence)
            evidence["screenshot"] = ""
            if shot and shot.relative_to(config.DATA.resolve()).parts[0] in ("agent", "runs"):
                copied = self.file(str(shot), destination=folder / shot.name)
                evidence["screenshot"] = Path(copied).relative_to(config.DATA).as_posix()
        uploads = (work.folder_of(row["id"]) / run.UPLOADS).resolve()
        dest = folder / run.UPLOADS
        for item in evidence.get("material_snapshots") or []:
            if item.get("upload"):
                source = (uploads / item["upload"]).resolve()
                item["upload"] = ""
                if source.is_relative_to(uploads) and source.is_file() and source.is_relative_to(config.DATA.resolve() / "agent"):
                    copied = self.file(str(source), destination=dest / source.relative_to(uploads))
                    item["upload"] = Path(copied).relative_to(dest).as_posix()
        return evidence

    def file(self, key, *, destination=None):
        """A filename can belong to different files on two branches. Keep the export's file in place."""
        if not key or (destination is None and key in self.files):
            return self.files.get(key, key)
        source = Path(key)
        if not source.is_absolute() or not source.is_file():
            return key
        try:
            relative = source.resolve().relative_to(config.DATA.resolve())
        except ValueError:
            return key
        if destination is not None:
            relative = destination.relative_to(config.DATA)
        elif relative.parts[0] not in ("files", "materials", "agent", "material-versions"):
            return key
        target = self.data / relative
        if target.exists():
            with source.open("rb") as a, target.open("rb") as b:
                digest = hashlib.file_digest(a, "sha256").hexdigest()
                if digest != hashlib.file_digest(b, "sha256").hexdigest():
                    relative = relative.parent / ("restored-" + digest[:16]) / relative.name
                    target = self.data / relative
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        self.files[key] = str(config.DATA / relative)
        return self.files[key]

    def references(self, item):
        """Translate the IDs embedded in file references, recipes and permission snapshots."""
        if item.get("version_id"):
            item["version_id"] = self.version(item["version_id"])
            if item.get("document_id"):
                item["document_id"] = self.one("SELECT document_id FROM material_versions WHERE id=?", item["version_id"])[0]
        elif item.get("document_id"):
            item["document_id"] = self.document(item["document_id"])
        for name, lookup in (("source_version_id", self.version), ("application_id", self.application),
                             ("input_id", self.material_input)):
            if item.get(name):
                item[name] = lookup(item[name])
        for name in ("versions", "source_version_ids"):
            if item.get(name):
                item[name] = [self.version(v) for v in item[name]]
        if item.get("permissions"):
            item["permissions"] = {str(self.version(int(v))): rev for v, rev in item["permissions"].items()}
        for name in ("storage_key", "path", "source", "pdf", "docx", "project"):
            if isinstance(item.get(name), str):
                item[name] = self.file(item[name])
        return item

    def document(self, key):
        if key in self.documents:
            return self.documents[key]
        row = self.source("documents", key)
        if not row:
            raise ValueError("backup_version_mismatch")
        newest = next(self.rows("material_versions", "document_id=? ORDER BY revision DESC LIMIT 1", key), None)
        if newest and (old := self.existing_version(newest)):
            self.versions[newest["id"]] = old["id"]
            self.documents[key] = old["document_id"]
            return old["document_id"]
        # The mutable document and its newest file travel together. Never replace a sibling's document or
        # change the export's current permissions for a version it already has.
        target = self.documents[key] = _insert(self.saved, "documents", dict(
            row, job_id=self.job(row["job_id"]), path=self.file(row["path"])))
        if newest:
            self.version(newest["id"])
        meta = self.references(json.loads(row["meta"]) or {})
        _update(self.saved, "documents", target, meta=json.dumps(meta))
        return target

    def existing_version(self, row):
        return self.one("SELECT id,document_id FROM material_versions WHERE storage_key=? AND sha256=? "
                        "AND revision=? AND created_at=?", row["storage_key"], row["sha256"], row["revision"], row["created_at"])

    def version(self, key):
        if key in self.versions:
            return self.versions[key]
        row = self.source("material_versions", key)
        if not row:
            raise ValueError("backup_version_mismatch")
        if old := self.existing_version(row):
            self.versions[key] = old["id"]
            return old["id"]
        document = self.document(row["document_id"])
        if key in self.versions:  # the document's newest version may be this very one
            return self.versions[key]
        target = self.versions[key] = _insert(self.saved, "material_versions", dict(
            row, document_id=document, storage_key=self.file(row["storage_key"])))
        for perm in self.rows("material_permissions", "material_version_id=? ORDER BY revision", key):
            _insert(self.saved, "material_permissions", dict(perm, material_version_id=target))
        caps = json.loads(row["capabilities_json"]) or {}
        if recipe := caps.get("assembly"):
            self.references(recipe)
            for source in recipe.get("sources", {}).values():
                if source:
                    self.references(source)
        parent = row["source_version_id"]
        _update(self.saved, "material_versions", target, source_version_id=self.version(parent) if parent else None,
                capabilities_json=json.dumps(caps))
        return target

    def material_input(self, key):
        if not key or key in self.inputs:
            return self.inputs.get(key)
        row = self.source("material_inputs", key)
        if not row:
            return None
        row.update(job_id=self.job(row["job_id"]), application_id=self.application(row["application_id"]))
        old = self.one("SELECT * FROM material_inputs WHERE request_key=?", row["request_key"])
        if old and (old["job_id"], old["application_id"], old["created_at"]) == (
                row["job_id"], row["application_id"], row["created_at"]):
            self.inputs[key] = old["id"]
            return old["id"]
        if old:
            # The same signature can incorporate the same local IDs from two different libraries.
            row["request_key"] = f"restored:{row['job_id']}:{row['created_at']}:{row['request_key']}"
        target = self.inputs[key] = _insert(self.saved, "material_inputs", row)
        refs = [self.references(ref) if isinstance(ref, dict) else self.version(ref)
                for ref in json.loads(row["file_refs_json"])]
        constraints = json.loads(row["constraints_json"])
        if constraints.get("plan_id"):
            constraints["plan_id"] = self.material_input(constraints["plan_id"])
        _update(self.saved, "material_inputs", target, file_refs_json=json.dumps(refs), constraints_json=json.dumps(constraints))
        return target

    def manifests(self, history, target, application):
        mapped = {}
        for row in history:
            mid = row["id"]
            old = self.one("SELECT id FROM application_manifests WHERE application_id IS ? AND outgoing_id IS ? "
                           "AND digest=? AND created_at=?", application, target, row["digest"], row["created_at"])
            if old:
                moved = old["id"]
            else:
                items, body = json.loads(row["items_json"]), json.loads(row["body_json"])
                for entry in [*items, *body.get("attachments", [])]:
                    self.references(entry)
                last = self.one("SELECT MAX(revision) FROM application_manifests WHERE outgoing_id=?", target)[0] or 0
                moved = _insert(self.saved, "application_manifests", dict(
                    row, application_id=application, outgoing_id=target, draft_id=None, previous_id=mapped.get(row["previous_id"]),
                    revision=max(row["revision"], last + 1), input_id=self.material_input(row["input_id"]),
                    items_json=json.dumps(items), body_json=json.dumps(body)))
            mapped[mid] = moved
            for review in self.rows("manifest_reviews", "manifest_id=? ORDER BY id", mid):
                if not self.one("SELECT 1 FROM manifest_reviews WHERE manifest_id=? AND recorded_at=? AND action=? AND actor=?",
                                moved, review["recorded_at"], review["action"], review["actor"]):
                    _insert(self.saved, "manifest_reviews", dict(review, manifest_id=moved))
        return mapped

    def attempts(self, rows, oid, target, application, manifests):
        """Replies are reserved per mail, application sends per application. Rebuild both uniqueness keys."""
        operation = f"application:{application}" if application else f"mail:{target}"
        mapped = {}
        for row in rows:
            state = "unknown" if row["state"] == "sending" else row["state"]
            # Some pre-inventory deliveries have no surviving manifest. Zero is the unversioned
            # reference (delivery_review.resolution), never a claim on a different mail's manifest.
            manifest = manifests.get(row["manifest_id"], 0)
            old = self.one("SELECT id,state FROM delivery_attempts WHERE outgoing_id IS ? AND started_at=? AND channel=? "
                           "AND (outgoing_id IS NOT NULL OR application_id=? OR operation_key=?)",
                           target, row["started_at"], row["channel"], application, operation)
            evidence = f"outgoing:{target}" if row["evidence_ref"] == f"outgoing:{oid}" else row["evidence_ref"]
            if old:
                mapped[row["id"]] = old["id"]
                if old["state"] == "unknown" and state in ("sent", "not_sent"):
                    _update(self.saved, "delivery_attempts", old["id"], state=state, finished_at=row["finished_at"],
                            evidence_ref=evidence)
                    if target is not None:
                        self.saved.execute("UPDATE request_receipts SET status=? WHERE scope=? AND result_ref=? "
                                           "AND status IN ('sending','outcome_unknown')",
                                           ("done" if state == "sent" else state, f"mail:{target}:send", str(old["id"])))
                continue
            # Two branches can each have an unresolved application send. Only one can hold the application's
            # reservation. The other still owns its mail reservation and its manifest names the application.
            owner = application
            if state == "unknown" and application and self.one(
                    "SELECT 1 FROM delivery_attempts WHERE application_id=? AND state IN ('unknown','sending')", application):
                owner = None
            key = operation if owner or target is None else f"mail:{target}"
            ordinal = self.one("SELECT COALESCE(MAX(attempt),0)+1 FROM delivery_attempts WHERE operation_key=?", key)[0]
            mapped[row["id"]] = _insert(self.saved, "delivery_attempts", dict(
                row, application_id=owner, outgoing_id=target, operation_key=key, attempt=ordinal, state=state,
                manifest_id=manifest, evidence_ref=evidence))
        if target is None:
            return
        for receipt in self.rows("request_receipts", "scope=?", f"mail:{oid}:send"):
            scope = f"mail:{target}:send"
            attempt = mapped.get(int(receipt["result_ref"])) if receipt["result_ref"].isdigit() else None
            if attempt and not self.one("SELECT 1 FROM request_receipts WHERE scope=? AND request_id=?", scope, receipt["request_id"]):
                status = "outcome_unknown" if receipt["status"] == "sending" else receipt["status"]
                _insert(self.saved, "request_receipts", dict(receipt, scope=scope, result_ref=str(attempt), status=status))

    def answered(self, oid, application, kind, in_reply_to):
        """Close a replaced draft, never another branch's unresolved delivery."""
        for (old,) in self.saved.execute(
                "SELECT id FROM outgoing WHERE application_id=? AND kind=? AND in_reply_to=? AND id<>? "
                "AND status IN ('draft','failed') AND NOT EXISTS (SELECT 1 FROM delivery_attempts WHERE "
                "outgoing_id=outgoing.id AND state IN ('unknown','sending','sent'))",
                (application, kind, in_reply_to, oid)).fetchall():
            if old not in self.interrupted:
                _update(self.saved, "outgoing", old, status="discarded")
                self.saved.execute("UPDATE todos SET status='done' WHERE kind='mail_out' AND ref=? AND status='open'", (f"mail:{old}",))

    def mail_in(self, row, application, history, attempts):
        """A draft's creation time survives a fork. Reuse only a compatible history of that draft.

        A shorter or divergent live history must keep its own latest version, and two independent
        sends need separate delivery reservations even if both branches sent exactly the same text.
        """
        versions = [(m["digest"], m["created_at"]) for m in history]
        events = {(a["channel"], a["started_at"]) for a in attempts}
        candidates = self.saved.execute(
            "SELECT * FROM outgoing WHERE application_id IS ? AND kind=? AND in_reply_to=? "
            "AND (created_at=? OR (message_id<>'' AND message_id=?))",
            (application, row["kind"], row["in_reply_to"], row["created_at"], row["message_id"]))
        matches = []
        for old in candidates:
            key = old["id"]
            if key in self.mail.values():
                continue
            same_message = bool(old["message_id"] and old["message_id"] == row["message_id"])
            if old["message_id"] and row["message_id"] and not same_message:
                continue
            prior = [tuple(m) for m in self.saved.execute(
                "SELECT digest,created_at FROM application_manifests WHERE outgoing_id=? ORDER BY revision", (key,))]
            if prior != versions[:len(prior)]:
                continue
            deliveries = {tuple(a) for a in self.saved.execute(
                "SELECT channel,started_at FROM delivery_attempts WHERE outgoing_id=?", (key,))}
            if not same_message and not deliveries.issubset(events):
                continue
            if not deliveries and not same_message and (old["message_id"] or old["status"] == "sent") and (
                    row["status"] != "sent" or old["sent_at"] != row["sent_at"]):
                continue
            matches.append(((same_message, bool(deliveries), len(prior), key == row["id"]), old))
        return max(matches, key=lambda match: match[0])[1] if matches else None

    def outgoing(self, row, legacy):
        from .models import SENT, UNKNOWN

        oid, kind, reply = row["id"], row["kind"], row["in_reply_to"]
        application = self.application(row["application_id"])
        if row["application_id"] is not None and application is None:
            return
        attempts = list(self.rows("delivery_attempts", "outgoing_id=? ORDER BY id", oid))
        history = list(self.rows("application_manifests", "outgoing_id=? ORDER BY revision", oid))
        sent = row["status"] == "sent" or row["message_id"]
        pending = not sent and (row["status"] in ("unknown", "sending") or
                                any(a["state"] in ("unknown", "sending") for a in attempts))
        old = self.mail_in(row, application, history, attempts)
        if old and (old["status"] == "sent" or old["message_id"]) and not sent:
            self.mail[oid] = old["id"]
            return
        if pending and kind == "application" and application:
            marks = ",".join("?" * len(SENT))
            self.saved.execute(f"UPDATE applications SET status=? WHERE id=? AND status NOT IN ({marks})",
                               (UNKNOWN, application, *SENT))
        if pending:
            # An ordinary lost confirmation keeps its existing retry/verification path. Very old replies
            # without a manifest have no editable version that would be safe to reopen.
            row["status"] = "unknown" if kind == "reply" and not history else "failed"
            if not attempts:
                legacy = True
                row["status"] = "failed"
        if legacy and not self.guard:
            # Only the first startup of a pre-inventory export can write its takeover checkpoint.
            # Keep the snapshot restorable in the meantime: no transport is actually running.
            row["status"] = "unknown"
        row["application_id"] = application
        if row["todo_id"]:
            card = self.one("SELECT id FROM todos WHERE json_extract(payload,'$.application_id')=? "
                            "AND json_extract(payload,'$.message_id')=? ORDER BY (id=?) DESC LIMIT 1",
                            application, reply, row["todo_id"])
            row["todo_id"] = card[0] if card else None
        row["attachments"] = json.dumps([self.references(item) for item in json.loads(row["attachments"]) or []])
        if old:
            target = old["id"]
            del row["id"]
            _update(self.saved, "outgoing", target, **row)
        else:
            target = _insert(self.saved, "outgoing", row)
        self.mail[oid] = target
        if legacy:
            self.interrupted.add(target)
        if row["todo_id"]:
            self.saved.execute("UPDATE todos SET payload=json_set(payload,'$.outgoing_id',?) WHERE id=?", (target, row["todo_id"]))
        manifests = self.manifests(history, target, application)
        self.attempts(attempts, oid, target, application if kind == "application" else None, manifests)
        self.answered(target, application, kind, reply)
        if not old or (old["status"], old["message_id"]) != (row["status"], row["message_id"]):
            self.told["sent_mail_kept"] += 1

    def web_history(self, key, application):
        attempts = list(self.rows("delivery_attempts", "(application_id=? OR (application_id IS NULL AND operation_key=?)) "
                                  "AND channel='web' AND outgoing_id IS NULL AND state IN ('unknown','sent','sending') "
                                  "ORDER BY id", key, f"application:{key}"))
        if not attempts:
            return
        # Web drafts can still be editable in the export. Preserve the delivery's own immutable history
        # without binding a different draft to its approvals.
        history = {}
        for attempt in attempts:
            mid = attempt["manifest_id"]
            while mid and mid not in history:
                row = self.source("application_manifests", mid)
                if not row or row["application_id"] != key or row["outgoing_id"] is not None:
                    break
                history[mid] = row
                mid = row["previous_id"]
        manifests = self.manifests(sorted(history.values(), key=lambda m: m["revision"]), None, application)
        self.attempts(attempts, None, None, application, manifests)

    def carry(self):
        if {"jobs", "applications"} <= self.tables:
            for app in self.rows("applications", "submitted_at IS NOT NULL OR status IN ('submitted','confirmed','submit_unknown')"):
                self.application(app["id"])
        for key, application in list(self.apps.items()):
            self.web_history(key, application)
        legacy = set((_guard(self.live, self.tables) or {}).get("interrupted_mail", []))
        where = "status IN ('sent','sending','unknown') OR message_id<>''"
        if "delivery_attempts" in self.tables:
            where += " OR id IN (SELECT outgoing_id FROM delivery_attempts WHERE state IN ('sent','unknown','sending'))"
        if legacy:
            where += " OR (status='failed' AND id IN (" + ",".join("?" * len(legacy)) + "))"
        for row in self.rows("outgoing", where + " ORDER BY id", *legacy):
            self.outgoing(row, row["status"] == "failed" and row["id"] in legacy)
        if self.guard and self.interrupted:
            self.guard["interrupted_mail"] = sorted(self.interrupted)
            self.saved.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(self.guard), GUARD))
        # Rewrite only evidence originating in the live library. IDs already in the export are in its namespace.
        for target, evidence in self.evidence.items():
            mail = evidence.get("mail")
            if isinstance(mail, dict) and "outgoing_id" in mail:
                mail["outgoing_id"] = self.mail.get(mail["outgoing_id"])
            _update(self.saved, "applications", target, evidence=json.dumps(evidence))


def prepare_restore(candidate: Path) -> dict:
    """Upgrade only the staged copy, then preserve deliveries the export cannot undo. Normal startup still owns
    legacy inventory and takeover. A failure here leaves the active library and the original archive untouched."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool
    from . import db, models

    told = {"sent_mail_kept": 0, "submitted_kept": 0, "newer_than_export": {}}
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(candidate), poolclass=NullPool)
    with engine.begin() as c:
        saved = c.connection.driver_connection
        register_writer(saved)
        c.exec_driver_sql("BEGIN IMMEDIATE")
        models.Base.metadata.create_all(c)
        db._add_missing_columns(c)
        if not config.DB_PATH.is_file():
            return told
        saved.row_factory = sqlite3.Row
        with _read(config.DB_PATH) as live:
            live.row_factory = sqlite3.Row
            live.execute("BEGIN")
            restore = _Restore(live, saved, candidate, told)
            for table in ("delivery_attempts", "action_consents", "manifest_reviews", "material_permissions", "fact_revisions",
                          "outgoing", "applications", "documents", "drafts"):
                if table in restore.tables:
                    here = live.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    there = saved.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    if here > there:
                        told["newer_than_export"][table] = here - there
            restore.carry()
    return told


def check_capacity(db):
    """Check space before a legacy tray lets go, and again under the migration lock."""
    from . import backup

    needed = (db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
              + sum(path.stat().st_size for path, _ in backup.contents()))
    if shutil.disk_usage(config.DATA).free < needed * 3:
        raise ValueError("insufficient_backup_space")


def preflight(c):
    """Return None on restart. Never apply the legacy writer check to normal worker recovery."""
    db = c.connection.driver_connection
    tables = _tables(db)
    if _guard(db, tables):
        return None
    if not tables:
        return {}
    from . import backup

    # (What the version before left unfinished is not refused: it is settled with the takeover, below. The program
    # did not start at all on a library with one task cut off, or one application whose outcome was not known - an
    # ordinary state there, and nothing in the program could clear it.)
    directory = config.DATA / "upgrade-backups"
    directory.mkdir(exist_ok=True)
    check_capacity(db)
    path = directory / f"before-materials-{datetime.now():%Y%m%d-%H%M%S-%f}.zip"
    count = backup.archive(path, migration=True)
    with path.open("rb") as f:
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
    previous = config.DATA / "run" / "active-release"
    return {"archive": path.name, "files": count, "sha256": checksum,
            "previous_release": previous.read_text(encoding="utf-8").strip() if previous.is_file() else ""}


def take_over(c, checkpoint):
    """Commit the compatibility boundary, old queue hold and checkpoint reference together."""
    db = c.connection.driver_connection
    guards = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    for table in sorted(_tables(db)):
        quoted = table.replace('"', '""')
        for op in ("INSERT", "UPDATE", "DELETE"):
            key = f"material_guard_v1_{op}_{quoted}"
            if key not in guards:
                db.execute(f'CREATE TRIGGER IF NOT EXISTS "{key}" BEFORE {op} ON "{quoted}" '
                           "WHEN autoapply_writer_v1() IS NOT 1 BEGIN SELECT RAISE(ABORT,'incompatible_writer'); END")
    if checkpoint is None:
        return
    # What waited in the queue goes on waiting in the queue: nothing of it has run, so nothing of it can have gone
    # out twice, and an upgrade does not take the applicant's automation away. (It used to be parked as "waiting for
    # you" with no card and nothing to press - release_held puts back what an earlier start parked.) Only work that
    # was cut off in the middle of sending is held, with its reason.
    record = {**checkpoint, "writer": WRITER_VERSION, "interrupted_tasks": _hold_running(db),
              "interrupted_mail": _interrupted_mail(db)}
    db.execute("INSERT INTO settings(key,value) VALUES (?,?)", (GUARD, json.dumps(record)))


def _interrupted_mail(db):
    """A mail the version before was sending when it stopped: whether it went is not known, and nothing sends it
    again by itself. It is shown as failed with that said, and an application it was the sending of is one whose
    outcome is not known - the state this version asks the applicant about. (A task that was running needs nothing
    here: the start's recovery takes it up, as after any interruption.)"""
    from .models import SENT, UNKNOWN
    from .say import say

    said = str(say("server.materialMigration.mailInterrupted"))      # (kept as the program's sentence: shown in the page's language)
    rows = db.execute("SELECT id,application_id,kind FROM outgoing WHERE status='sending' OR "
                      "(status='unknown' AND NOT EXISTS (SELECT 1 FROM delivery_attempts WHERE outgoing_id=outgoing.id))").fetchall()
    for mail_id, app_id, kind in rows:
        db.execute("UPDATE outgoing SET status='failed', error=? WHERE id=?", (said, mail_id))
        if app_id and kind == "application":
            marks = ",".join("?" * len(SENT))
            db.execute(f"UPDATE applications SET status=? WHERE id=? AND status NOT IN ({marks})", (UNKNOWN, app_id, *SENT))
    return [row[0] for row in rows]


def resume():
    """Each batch and its cursor commit together. Never promote a legacy approval to an active review."""
    from . import db, delivery_review, material_versions, materials
    from .models import Document, Draft, Outgoing, Setting

    if (db.get_setting(PROGRESS) or {}).get("complete"):
        return
    interrupted_mail = set((db.get_setting(GUARD) or {}).get("interrupted_mail", []))
    materials.mark_overwritten()
    for model in (Document, Draft, Outgoing):
        key = model.__tablename__
        while True:
            with db.session() as s:
                delivery_review.writer(s)
                progress = s.get(Setting, PROGRESS)
                if progress is None:
                    progress = Setting(key=PROGRESS, value="{}")
                    s.add(progress)
                stats = db._loads(progress.value)
                if stats.get("complete"):
                    return
                rows = s.query(model).filter(model.id > stats.get(key, 0)).order_by(model.id).limit(BATCH).all()
                for row in rows:
                    if model == Document:
                        version = material_versions.ensure(s, row)
                        if (not material_versions.permission(s, version.id) or
                                version.evidence_state == "verified" and not material_versions.valid(s, version.id)):
                            raise ValueError("material_inventory_changed")
                        state = version.evidence_state
                        stats[state] = stats.get(state, 0) + 1
                    else:
                        manifest = delivery_review.current(s, row)
                        if model == Outgoing and row.id in interrupted_mail:
                            delivery_review.interrupted_mail(s, manifest)
                    stats[key] = row.id
                progress.value = db._dumps(stats)
            if len(rows) < BATCH:
                break
    with db.session() as s:
        delivery_review.writer(s)
        progress = s.get(Setting, PROGRESS)
        progress.value = db._dumps({**db._loads(progress.value), "complete": True})
