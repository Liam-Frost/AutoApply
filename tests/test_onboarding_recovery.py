"""Recovery can never grant permission or erase evidence of a delivery."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

import pytest


def _source():
    from autoapply import config, db, material_versions
    from autoapply.models import Document

    original = config.FILES / "test.txt"
    original.write_bytes(b"stable")
    with db.session() as s:
        doc = Document(kind="source", path=str(original), name=original.name)
        s.add(doc)
        version = material_versions.ensure(s, doc)
        return doc.id, version.id, Path(version.storage_key)


def test_verified_restore_covers_permission_and_version_bytes(app_env):
    from autoapply import backup, db, material_versions

    _, vid, path = _source()
    exported = backup.export()
    path.write_bytes(b"changed")
    db.reset_engine()
    restored = backup.restore(exported["path"])
    assert any((Path(root) / "material-versions").is_dir() for root in restored["previous_kept_at"])
    db.init_db()
    with db.session() as s:
        assert material_versions.valid(s, vid) and material_versions.permitted(s, vid)
    assert path.read_bytes() == b"stable"


def test_restore_to_new_directory_reads_old_and_snapshot_only_attachments(app_env, monkeypatch):
    from autoapply import backup, config, db, delivery_review, material_versions
    from autoapply.models import ApplicationManifest, Document, Outgoing

    did, vid, source = _source()
    extra = config.MATERIALS / "attachment.txt"
    extra.write_bytes(b"separate snapshot")
    with db.session() as s:
        original = s.get(Document, did)
        original.meta = {"docx": str(extra)}
        outgoing = Outgoing(kind="reply", attachments=[{"name": "test.txt", "path": original.path},
                                                       {"name": extra.name, "path": str(extra)}])
        s.add(outgoing)
        s.flush()
        first = delivery_review.record(s, outgoing)
        outgoing.subject = "Revision"
        next_version = delivery_review.record(s, outgoing)
        before = [(m.id, m.digest) for m in (first, next_version)]
        assert first.items_json[0]["version_id"] == vid and not first.items_json[1]["version_id"]
        bare = Path(first.items_json[1]["storage_key"])
    archive = backup.export()
    db.reset_engine()
    for old in (source, extra, bare):
        old.write_bytes(b"different bytes in previous directory")
    target = app_env / "relocated"
    target.mkdir()
    for key, path in {"DATA": target, "FILES": target / "files", "MATERIALS": target / "materials",
                      "DB_PATH": target / "app.db", "KNOWLEDGE": app_env / "relocated-notes",
                      "PLAYBOOKS": app_env / "relocated-notes/playbooks"}.items():
        monkeypatch.setattr(config, key, path)
    backup.restore(archive["path"])
    db.init_db()
    with db.session() as s:
        assert material_versions.valid(s, vid)
        assert Path(s.get(Document, did).meta["docx"]).read_bytes() == b"separate snapshot"
        for mid, digest in before:
            manifest = s.get(ApplicationManifest, mid)
            assert manifest.digest == digest
            assert all(Path(i["storage_key"]).is_relative_to(target) for i in manifest.items_json)
            assert [delivery_review.data(s, i, historical=True) for i in manifest.items_json] == [b"stable", b"separate snapshot"]
            assert delivery_review.data(s, manifest.items_json[1]) == b"separate snapshot"


def test_independent_snapshot_is_verified_before_restore(app_env):
    from autoapply import backup, config, db, delivery_review
    from autoapply.models import Outgoing

    extra = config.MATERIALS / "extra.txt"
    extra.write_bytes(b"content")
    with db.session() as s:
        outgoing = Outgoing(kind="reply", attachments=[{"name": extra.name, "path": str(extra)}])
        s.add(outgoing)
        s.flush()
        manifest = delivery_review.record(s, outgoing)
        item = manifest.items_json[0]
        assert not item["version_id"]
    Path(item["storage_key"]).write_bytes(b"wrong")
    with pytest.raises(ValueError, match="backup_file_changed"):
        backup.export()


def test_corrupt_backup_does_not_touch_current_library(app_env):
    from autoapply import backup, db

    _, _, path = _source()
    exported = backup.export()
    corrupt = app_env / "corrupt.zip"
    with zipfile.ZipFile(exported["path"]) as z, zipfile.ZipFile(corrupt, "w") as bad:
        for name in z.namelist():
            bad.writestr(name, b"changed" if name.startswith("data/material-versions/") else z.read(name))
    db.reset_engine()
    with pytest.raises(ValueError, match="backup_checksum"):
        backup.restore(corrupt)
    assert path.read_bytes() == b"stable"


@pytest.mark.parametrize("operation", ["revoke", "sent", "unknown"])
def test_older_export_never_overwrites_delivery_or_revocation(app_env, operation):
    from autoapply import backup, db, material_versions
    from autoapply.models import DeliveryAttempt, Document

    did, vid, _ = _source()
    exported = backup.export()
    with db.session() as s:
        if operation == "revoke":
            material_versions.update(s, s.get(Document, did), {"state": "revoked"})
        else:
            s.add(DeliveryAttempt(operation_key="mail:1", manifest_id=12, channel="mail", attempt=1, state=operation))
    db.reset_engine()
    with pytest.raises(ValueError, match="restore_would_lose|verify_before_takeover"):
        backup.restore(exported["path"])
    db.init_db()
    with db.session() as s:
        if operation == "revoke":
            assert not material_versions.permitted(s, vid)
        else:
            assert [a.state for a in s.query(DeliveryAttempt)] == [operation]


def test_only_compatible_release_may_restart_and_unregistered_legacy_dml_is_rejected(app_env):
    from autoapply import config, db, material_migration

    old = app_env / "old"
    (old / "backend" / "autoapply").mkdir(parents=True)
    assert material_migration.can_activate(config.ROOT)
    assert not material_migration.can_activate(old)
    db.set_setting("kept", "after")
    db.reset_engine()
    code = """
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
for sql in ("UPDATE settings SET value='1' WHERE key='kept'", "DELETE FROM settings", "INSERT INTO settings VALUES('old', '1')"):
    try:
        conn.execute(sql)
    except sqlite3.OperationalError as exc:
        assert 'autoapply_writer_v1' in str(exc)
    else:
        raise AssertionError('old writer accepted')
"""
    subprocess.run([sys.executable, "-c", code, str(config.DB_PATH)], check=True, cwd=old,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert db.get_setting("kept") == "after"
    with closing(sqlite3.connect(config.DB_PATH)) as old_db:
        assert old_db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


@pytest.mark.parametrize("keep", ["library", "pinned"])
def test_relocated_draft_and_mail_remain_editable_with_pinned_attachments(app_env, monkeypatch, keep):
    from autoapply import backup, config, db, delivery_review as review, drafts, material_versions, outbox
    from autoapply.agent import work
    from autoapply.models import Application, ApplicationManifest, Document, Draft, Job, Outgoing
    from test_onboarding_journeys import _pdf

    library, extra = config.FILES / "resume.pdf", config.MATERIALS / "note.pdf"
    _pdf(library)
    _pdf(extra)
    library_bytes = library.read_bytes()
    extra.write_bytes(extra.read_bytes() + b"\n% Independent snapshot")
    pinned_bytes = extra.read_bytes()
    with db.session() as s:
        job = Job(source="manual", source_id="move", title="Role", online=1, apply_url="https://example.invalid/form")
        s.add(job)
        s.flush()
        app = Application(job_id=job.id, status="draft_ready")
        s.add(app)
        s.flush()
        aid, url = app.id, job.apply_url
        doc = Document(kind="resume_site", name=library.name, path=str(library))
        s.add(doc)
        vid = material_versions.ensure(s, doc).id
    attachments = [{"name": library.name, "path": str(library)}, {"name": extra.name, "path": str(extra)}]
    oid = outbox.compose(None, kind="reply", to="team@example.invalid", subject="Update", body="Attached.", attachments=attachments)
    did = work.keep_record(aid, {"files": [{"field": "Document", "file": extra.name}],
                                 "answers": [{"question": "Start", "entered": "June"}]},
                           {extra.name: str(extra)}, url)
    with db.session() as s:
        original = review.current(s, s.get(Outgoing, oid))
        seen = review.reference(original)
        draft_ref = review.reference(review.current(s, s.get(Draft, did)))
        original_hashes = [item["sha256"] for item in original.items_json]
    archive = backup.export()
    db.reset_engine()
    library.unlink()
    extra.unlink()
    target = app_env / "relocated"
    target.mkdir()
    for key, location in {"DATA": target, "FILES": target / "files", "MATERIALS": target / "materials",
                          "DB_PATH": target / "app.db", "KNOWLEDGE": app_env / "relocated-notes",
                          "PLAYBOOKS": app_env / "relocated-notes/playbooks"}.items():
        monkeypatch.setattr(config, key, location)
    backup.restore(archive["path"])
    db.init_db()
    drop, stayed = (extra.name, library.name) if keep == "library" else (library.name, extra.name)
    updated = outbox.edit(oid, {"remove_attachment": drop}, seen={**seen, "request_id": "remove-one"})
    assert updated["attachments"] == [{"name": stayed, "there": True}]
    assert updated["revision"] == seen["expected_revision"] + 1
    with db.session() as s:
        original = s.get(ApplicationManifest, seen["manifest_id"])
        assert review.reference(original) == seen
        assert [item["sha256"] for item in original.items_json] == original_hashes
        assert [item["path"] for item in original.body_json["attachments"]] == [item["source"] for item in original.items_json]
        current = review.current(s, s.get(Outgoing, oid))
        assert current.items_json == [item for item in original.items_json if item["name"] == stayed]
        assert current.items_json[0]["version_id"] == (vid if keep == "library" else None)
        assert review.data(s, current.items_json[0]) == (library_bytes if keep == "library" else pinned_bytes)
        draft = s.get(Draft, did)
        manifest = review.current(s, draft)
        assert review.reference(manifest) == draft_ref
        assert draft.materials == manifest.body_json["attachments"]
        assert Path(draft.materials[0]["path"]) == target / "materials" / extra.name
        assert manifest.items_json[0]["source"] == draft.materials[0]["path"]
        review.validate(s, draft, manifest)
    drafts.edit_answer(did, "a1", "July", seen={**draft_ref, "request_id": "correct-date"})
    assert drafts.get(did)["can_act"]
    (target / "materials" / extra.name).write_bytes(b"different")
    assert "material_changed" in drafts.get(did)["reasons"]


@pytest.mark.parametrize("changed", [False, True])
def test_relocated_approval_preserves_only_matching_review_and_recovery(app_env, monkeypatch, changed):
    from autoapply import backup, config, db, delivery_review as review, verification_recovery as recovery
    from autoapply.agent import approval
    from autoapply.models import Application, Draft, VerificationRecovery
    from test_onboarding_delivery import _app, _doc, _record

    path = config.FILES / "record.docx"
    _doc(path)
    aid = _app()
    mid = _record(aid, path)
    with db.session() as s:
        app = s.get(Application, aid)
        draft = app.drafts[-1]
        did = draft.id
        permit = draft.schema["submission_authorization"]
        before = review.reference(review.require_approved(s, draft))
        state = {"snapshot": recovery.signature(app)}
        s.add(VerificationRecovery(application_id=aid, generation=4, phase="paused", state=state))
        if changed:
            draft.answers = [{"label": "Changed later", "value": "Yes"}]

    archive = backup.export()
    db.reset_engine()
    path.unlink()
    target = app_env / "restored"
    target.mkdir()
    for key, location in {"DATA": target, "FILES": target / "files", "MATERIALS": target / "materials",
                          "DB_PATH": target / "app.db", "KNOWLEDGE": app_env / "restored-notes",
                          "PLAYBOOKS": app_env / "restored-notes/playbooks"}.items():
        monkeypatch.setattr(config, key, location)
    backup.restore(archive["path"])
    db.init_db()
    with db.session() as s:
        draft = s.get(Draft, did)
        restored = draft.schema["submission_authorization"]
        row = s.get(VerificationRecovery, aid)
        assert row.phase == "paused" and row.generation == 4
        assert restored["files"] == permit["files"] and not restored["pressed"]
        if changed:
            assert restored == permit and row.state == state
            assert approval.reviewed(draft) != restored["record"]
            assert row.state["snapshot"] != recovery.signature(draft.application)
            with pytest.raises(review.Conflict, match="version_changed"):
                review.require_approved(s, draft, mid)
        else:
            assert restored == approval.authorization(draft)
            assert row.state["snapshot"] == recovery.signature(draft.application)
            assert review.reference(review.require_approved(s, draft, mid)) == before


def test_a_copy_made_while_a_task_ran_is_restored(app_env):
    """A copy made while any task was running - every automatic one may be - was refused at the restore
    ("verify_before_takeover:tasks"). The task comes back as one that was interrupted."""
    from autoapply import backup, db
    from autoapply.models import Task

    _source()
    with db.session() as s:
        s.add(Task(kind="mail", ref="check", status="running"))
        s.add(Task(kind="mail_reply", ref="todo:7", status="running", payload={"todo_id": 7}))
    exported = backup.export()
    with db.session() as s:
        s.query(Task).delete()      # (the task ended long ago in the library that is running)
    db.reset_engine()
    backup.restore(exported["path"])
    db.init_db()
    with db.session() as s:
        # reading the mailbox is taken up by the start's recovery; one that writes and sends a reply waits for the
        # applicant's word (what it did after the copy was made is not in the copy: run again, it sent a second reply)
        assert {t.kind: (t.status, (t.payload or {}).get("waits_for")) for t in s.query(Task)} == {
            "mail": ("running", None), "mail_reply": ("waiting_human", "interrupted")}


def test_restore_does_not_resend_an_email_application_that_was_running_in_the_copy(app_env):
    from autoapply import backup, db, tasks
    from autoapply.models import Job, Task

    with db.session() as s:
        for channel in ("email", "web"):
            job = Job(source="manual", source_id=channel, channel=channel)
            s.add(job)
            s.flush()
            s.add(Task(kind="apply", ref=f"job:{job.id}", status="running", payload={"job_id": job.id}))
    exported = backup.export()
    with db.session() as s:
        s.query(Task).update({"status": "done"})
    db.reset_engine()
    backup.restore(exported["path"])
    db.init_db()
    tasks.recover()
    with db.session() as s:
        assert {s.get(Job, t.payload["job_id"]).channel: (t.status, t.payload.get("waits_for"))
                for t in s.query(Task).filter_by(kind="apply")} == {
                    "email": ("waiting_human", "interrupted"), "web": ("queued", None)}
