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


def _job_in(live, saved, job_id):
    """The export's row for one of today's postings, or None."""
    row = live.execute("SELECT source,source_id FROM jobs WHERE id=?", (job_id,)).fetchone()
    found = saved.execute("SELECT id FROM jobs WHERE source=? AND source_id=?", tuple(row)).fetchone() if row else None
    return found[0] if found else None


def _carry_row(live, saved, table, row_id, **put) -> int:
    """One row of today's data put into the export: under its own number when that is free there, under a new one when
    another row has it. Returns its number in the export."""
    there = {row[1] for row in saved.execute(f'PRAGMA table_info("{table}")')}
    cols = [row[1] for row in live.execute(f'PRAGMA table_info("{table}")') if row[1] in there]
    names = ",".join(f'"{c}"' for c in cols)
    row = {**dict(zip(cols, live.execute(f'SELECT {names} FROM "{table}" WHERE id=?', (row_id,)).fetchone(), strict=True)), **put}
    if saved.execute(f'SELECT 1 FROM "{table}" WHERE id=?', (row_id,)).fetchone():
        del row["id"]
    names = ",".join(f'"{c}"' for c in row)
    return saved.execute(f'INSERT INTO "{table}" ({names}) VALUES ({",".join("?" * len(row))})', tuple(row.values())).lastrowid


def _answered(saved, oid, application, kind, in_reply_to) -> None:
    """A mail that went out closes what the export still holds open in its place - the draft it replaced, which the
    export knew as waiting to be sent - and that draft's card."""
    if application is None:
        return
    for (old,) in saved.execute("SELECT id FROM outgoing WHERE application_id=? AND kind=? AND in_reply_to=? AND id<>? AND status IN ('draft','failed')",
                                (application, kind, in_reply_to, oid)).fetchall():
        saved.execute("UPDATE outgoing SET status='discarded' WHERE id=?", (old,))
        if "todos" in _tables(saved):
            saved.execute("UPDATE todos SET status='done' WHERE kind='mail_out' AND ref=? AND status='open'", (f"mail:{old}",))


def _copy(live, saved, table, where, params) -> list:
    """Rows of today's data written into the export whole, in the columns both have. Returns their ids."""
    if table not in _tables(live) or table not in _tables(saved):
        return []
    there = {row[1] for row in saved.execute(f'PRAGMA table_info("{table}")')}
    cols = [row[1] for row in live.execute(f'PRAGMA table_info("{table}")') if row[1] in there]
    names = ",".join(f'"{c}"' for c in cols)
    ids = []
    for row in live.execute(f'SELECT {names} FROM "{table}" WHERE {where}', params).fetchall():
        saved.execute(f'INSERT OR REPLACE INTO "{table}" ({names}) VALUES ({",".join("?" * len(cols))})', row)
        ids.append(row[cols.index("id")])
    return ids


def _carry_file(key, candidate, *, replace=False) -> None:
    """A stored file of today's data, copied to its place in the staged export (the export's folders replace today's)."""
    source = Path(str(key or ""))
    try:
        inside = source.resolve().relative_to(config.DATA.resolve())
    except (ValueError, OSError):
        return
    target = Path(candidate).parent / inside
    if source.is_file() and (replace or not target.exists()):
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def prepare_restore(candidate: Path) -> dict:
    """Going back to an export is the applicant's own choice, and what is replaced is kept beside it (backup.restore):
    it is not refused because the library was used since - a consent changed, a file added, an application approved.
    The one thing a copy cannot take back is what already went out. So the copy is told of it before it becomes the
    data: an application submitted since is submitted in it - also one the export does not hold yet, whose posting it
    has and whose queued work would otherwise send it again - and a mail sent since is in it as it was sent, with the
    record of what it carried (its text, its files, its attempt), not as the draft the export knew. A send whose
    outcome is not known is kept as not known, for the same reason: it may be out. Returns what was carried over and how much of today's data the export does not hold, for the applicant
    to read. (Every such difference used to refuse the restore with a bare code, so that an export was good only until
    the library was next touched.)"""
    told = {"sent_mail_kept": 0, "submitted_kept": 0, "newer_than_export": {}}
    if not config.DB_PATH.is_file():
        return told
    with _read(config.DB_PATH) as live, closing(sqlite3.connect(candidate)) as saved:
        saved.create_function("autoapply_writer_v1", 0, lambda: 1)
        tables, available = _tables(live), _tables(saved)
        for table in ("delivery_attempts", "action_consents", "manifest_reviews", "material_permissions", "fact_revisions",
                      "outgoing", "applications", "documents", "drafts"):
            if table in tables:
                here = live.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                there = saved.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if table in available else 0
                if here > there:
                    told["newer_than_export"][table] = here - there
        # A row of today's data and a row of the export are the same thing when they are the same posting - where it
        # was found and under which number there - not when they carry the same row number: an export from before
        # another restore numbers what came after it differently, and a receipt was written onto the posting that
        # happened to have the number.
        apps: dict[int, int] = {}      # today's application -> the export's

        def application_in(aid: int, *, bring: bool) -> int | None:
            if aid in apps:
                return apps[aid]
            found = live.execute("SELECT job_id FROM applications WHERE id=?", (aid,)).fetchone()
            job = _job_in(live, saved, found[0]) if found else None
            if job is None and found and bring:
                # (the export does not hold the posting yet: the next scan finds it again and it is applied to again
                # - by mail, a second mail. What went out goes with its posting.)
                job = _carry_row(live, saved, "jobs", found[0])
            old = saved.execute("SELECT id FROM applications WHERE job_id=?", (job,)).fetchone() if job is not None else None
            if old is None and job is not None and bring:
                old = (_carry_row(live, saved, "applications", aid, job_id=job),)
            if old is not None:
                apps[aid] = old[0]
            return apps.get(aid)

        if "applications" in tables and "applications" in available and "jobs" in tables and "jobs" in available:
            for aid, status, submitted_at, evidence in live.execute(
                    "SELECT id,status,submitted_at,evidence FROM applications "
                    "WHERE submitted_at IS NOT NULL OR status IN ('submitted','confirmed','submit_unknown')").fetchall():
                known = application_in(aid, bring=False)
                if known is None:
                    application_in(aid, bring=True)
                else:
                    old = saved.execute("SELECT status,submitted_at FROM applications WHERE id=?", (known,)).fetchone()
                    if old[1] is not None or old[0] in ("submitted", "confirmed") or old[0] == status:
                        continue
                    saved.execute("UPDATE applications SET status=?,submitted_at=?,evidence=? WHERE id=?", (status, submitted_at, evidence, known))
                told["submitted_kept"] += 1
        if "outgoing" in tables and "outgoing" in available:
            out = "1=0"
            if "delivery_attempts" in tables:      # (also a mail handed to the mailbox with no answer: it may be out)
                out = "id IN (SELECT outgoing_id FROM delivery_attempts WHERE state IN ('sent','unknown','sending') AND outgoing_id IS NOT NULL)"
            placed: set[int] = set()      # numbers in the export given to mails carried under another number
            for oid, app_id, kind, in_reply_to, status, message_id, written in live.execute(
                    f"SELECT id,application_id,kind,in_reply_to,status,message_id,created_at FROM outgoing WHERE status IN ('sent','sending','unknown') OR message_id<>'' OR {out}").fetchall():
                old = saved.execute("SELECT application_id,status,message_id,created_at FROM outgoing WHERE id=?", (oid,)).fetchone()
                attempts = [r[0] for r in live.execute("SELECT state FROM delivery_attempts WHERE outgoing_id=? ORDER BY id", (oid,))] if "delivery_attempts" in tables else []
                known = [r[0] for r in saved.execute("SELECT state FROM delivery_attempts WHERE outgoing_id=? ORDER BY id", (oid,))] if "delivery_attempts" in available else []
                # (a mail that may be out goes with its application, also one the export does not hold yet: it used
                # to be left behind, and the restored data wrote and sent it again)
                target = application_in(app_id, bring=True) if app_id is not None and "jobs" in tables and "jobs" in available else app_id
                # (the same mail: of the same application and written at the same time - not a mail that was just
                # put under this number, nor another mail of the application that has the number in the export)
                same = old is not None and old[0] == target and old[3] == written and oid not in placed
                if same and (old[1], old[2]) == (status, message_id) and attempts == known:
                    continue
                if app_id is not None and target is None:
                    continue      # (its application is in neither: nothing in the export can write to it again)
                # An export from before attempts were kept has nowhere to hold "handed to the mailbox, no answer": the
                # mail itself says so, in the state such an export knows as not to be sent again.
                open_end = bool(attempts) and attempts[-1] in ("unknown", "sending")
                held = {"status": "sending"} if open_end and "delivery_attempts" not in available else {}
                if old is not None and not same or target != app_id:
                    # (its attempts are numbered by today's rows too and stay behind with that record: a send with no
                    # answer is then said by the mail itself - "failed" alone could be sent again)
                    held = {"status": "sending"} if open_end else {}
                    # Another mail has this number in the export, or the application has another number there: the
                    # mail is put in as a mail that went out. The record of what it carried is numbered by today's
                    # rows and stays in the copy kept beside the restore.
                    there = _carry_row(live, saved, "outgoing", oid, application_id=target, **held) if old is not None and not same else None
                    if there is not None:
                        placed.add(there)
                    if there is None:
                        _copy(live, saved, "outgoing", "id=?", (oid,))
                        saved.execute("UPDATE outgoing SET application_id=? WHERE id=?", (target, oid))
                        there = oid
                        if held:
                            saved.execute("UPDATE outgoing SET status='sending' WHERE id=?", (oid,))
                    _answered(saved, there, target, kind, in_reply_to)
                    told["sent_mail_kept"] += 1
                    continue
                _copy(live, saved, "outgoing", "id=?", (oid,))
                if held:
                    saved.execute("UPDATE outgoing SET status='sending' WHERE id=?", (oid,))
                _answered(saved, oid, target, kind, in_reply_to)
                manifests = _copy(live, saved, "application_manifests", "outgoing_id=?", (oid,))
                for mid in manifests:
                    _copy(live, saved, "manifest_reviews", "manifest_id=?", (mid,))
                    # the files the mail carried, as they were stored: the export's folders replace today's
                    for (items,) in live.execute("SELECT items_json FROM application_manifests WHERE id=?", (mid,)):
                        for item in json.loads(items or "[]"):
                            # (and the stored versions it names, with what they may be used for: the next export
                            # checks every manifest against them)
                            for vid in [item.get("version_id"), *(item.get("source_version_ids") or [])]:
                                if vid is not None and not saved.execute("SELECT 1 FROM material_versions WHERE id=?", (vid,)).fetchone():
                                    _copy(live, saved, "material_versions", "id=?", (vid,))
                                    _copy(live, saved, "material_permissions", "material_version_id=?", (vid,))
                                    for key, document in live.execute("SELECT storage_key,document_id FROM material_versions WHERE id=?", (vid,)).fetchall():
                                        _carry_file(key, candidate)
                                        if document is None:
                                            continue
                                        # The file's document is carried as it is today, with its own file: the
                                        # version just written is its newest, and a document is valid only when
                                        # its newest version and its file agree (material_versions.valid).
                                        newest = live.execute("SELECT MAX(revision) FROM material_versions WHERE document_id=?", (document,)).fetchone()[0]
                                        _copy(live, saved, "material_versions", "document_id=? AND revision=?", (document, newest))
                                        for (latest,) in live.execute("SELECT id FROM material_versions WHERE document_id=? AND revision=?", (document, newest)).fetchall():
                                            _copy(live, saved, "material_permissions", "material_version_id=?", (latest,))
                                        for (stored,) in live.execute("SELECT storage_key FROM material_versions WHERE document_id=? AND revision=?", (document, newest)).fetchall():
                                            _carry_file(stored, candidate)
                                        _copy(live, saved, "documents", "id=?", (document,))
                                        for path, meta in live.execute("SELECT path,meta FROM documents WHERE id=?", (document,)).fetchall():
                                            _carry_file(path, candidate, replace=True)
                                            # (and what its record names beside it: a generated document's source project)
                                            try:
                                                named = json.loads(meta) if isinstance(meta, str) else (meta or {})
                                            except ValueError:
                                                named = {}
                                            for value in (named.values() if isinstance(named, dict) else []):
                                                if isinstance(value, str) and value:
                                                    _carry_file(value, candidate, replace=True)
                            _carry_file(item.get("storage_key"), candidate)
                _copy(live, saved, "delivery_attempts", "outgoing_id=?", (oid,))
                told["sent_mail_kept"] += 1
        saved.commit()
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
    rows = db.execute("SELECT id,application_id,kind FROM outgoing WHERE status='sending'").fetchall()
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
