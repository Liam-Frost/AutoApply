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


def test_an_export_restores_over_a_library_that_was_used_since_and_keeps_what_went_out(app_env):
    """Going back to an export is the applicant's choice; what is replaced is kept beside it. A consent changed, a
    file stopped, an attempt recorded since the export does not refuse it. What went out since is carried into the
    restored data: the mail the export holds as a draft is sent, the application it holds as open is submitted."""
    from autoapply import backup, db, material_versions
    from autoapply.models import Application, DeliveryAttempt, Document, Job, Outgoing, now

    did, vid, _ = _source()
    with db.session() as s:
        job = Job(source="manual", source_id="restore", title="Position", company="Acme", apply_url="mailto:jobs@acme.example", channel="email")
        s.add(job)
        s.flush()
        app = Application(job_id=job.id, status="needs_human")
        s.add(app)
        s.flush()
        mail = Outgoing(application_id=app.id, to="jobs@acme.example", subject="Position", body="Dear team", status="draft")
        later = Job(source="manual", source_id="later", title="Other", company="Acme", apply_url="mailto:hr@acme.example", channel="email")
        lost = Job(source="manual", source_id="lost", title="Third", company="Acme", apply_url="mailto:it@acme.example", channel="email")
        s.add_all([mail, later, lost])
        s.flush()
        waiting = Application(job_id=lost.id, status="needs_human")
        s.add(waiting)
        s.flush()
        unanswered = Outgoing(application_id=waiting.id, to="it@acme.example", subject="Third", body="Dear team", status="draft")
        s.add(unanswered)
        s.flush()
        aid, oid, later_id, waiting_id, unanswered_id = app.id, mail.id, later.id, waiting.id, unanswered.id
    exported = backup.export()
    with db.session() as s:
        material_versions.update(s, s.get(Document, did), {"state": "revoked"})
        mail, app = s.get(Outgoing, oid), s.get(Application, aid)
        # the draft the export knew was edited, then sent
        mail.status, mail.message_id, mail.sent_at, mail.body = "sent", "m-1", now(), "Dear team, as sent"
        app.status, app.submitted_at = "submitted", now()
        s.add(DeliveryAttempt(operation_key="mail:1", outgoing_id=oid, manifest_id=12, channel="mail", attempt=1, state="sent"))
        # an application the export does not hold yet (its posting was only queued then): made, mailed and sent since
        new = Application(job_id=later_id, status="submitted", submitted_at=now())
        s.add(new)
        s.flush()
        second = Outgoing(application_id=new.id, to="hr@acme.example", subject="Other", body="Sent after the export", status="sent", message_id="m-2", sent_at=now())
        s.add(second)
        s.flush()
        new_id, second_id = new.id, second.id
        # ... with a file made after the export
        from autoapply import config
        from autoapply.models import ApplicationManifest
        from autoapply.models import MaterialVersion
        made = config.FILES / "made-later.txt"
        made.write_bytes(b"made after the export")
        project = config.MATERIALS / "made-later-project.zip"
        project.parent.mkdir(parents=True, exist_ok=True)
        project.write_bytes(b"its source project")
        letter = Document(kind="source", path=str(made), name=made.name, meta={"project": str(project), "project_sha256": "x"})
        s.add(letter)
        version = material_versions.ensure(s, letter)
        later_version = version.id
        s.add(ApplicationManifest(application_id=new.id, outgoing_id=second.id, revision=1, body_json={"kind": "application"},
                                  items_json=[{"name": "Letter.txt", "storage_key": version.storage_key, "sha256": version.sha256,
                                               "version_id": version.id, "document_id": letter.id, "source_version_ids": []}]))
        # a mail handed to the mailbox with no answer: it may be out
        s.get(Outgoing, unanswered_id).status = "failed"
        s.get(Application, waiting_id).status = "submit_unknown"
        s.add(DeliveryAttempt(operation_key="mail:3", application_id=waiting_id, outgoing_id=unanswered_id, manifest_id=13, channel="mail", attempt=1, state="unknown"))
    db.reset_engine()
    told = backup.restore(exported["path"])
    assert told["sent_mail_kept"] == 3 and told["submitted_kept"] == 3 and told["previous_kept_at"]
    assert told["newer_than_export"] == {"delivery_attempts": 2, "material_permissions": 2, "outgoing": 1, "applications": 1, "documents": 1}
    db.init_db()
    with db.session() as s:
        first = s.get(Outgoing, oid)
        assert (first.status, first.message_id, first.body) == ("sent", "m-1", "Dear team, as sent")      # (as it was sent)
        assert s.get(Application, aid).status == "submitted" and s.get(Application, aid).submitted_at
        # (the queued work for the later posting finds its application sent, and its mail on record)
        assert s.get(Application, new_id).job_id == later_id and s.get(Application, new_id).status == "submitted"
        assert s.get(Outgoing, second_id).message_id == "m-2"
        assert [a.state for a in s.query(DeliveryAttempt).order_by(DeliveryAttempt.id)] == ["sent", "unknown"]
        assert s.get(Application, waiting_id).status == "submit_unknown" and s.get(Outgoing, unanswered_id).status == "failed"
        item, = s.query(ApplicationManifest).filter_by(outgoing_id=second_id).one().items_json
        assert Path(item["storage_key"]).read_bytes() == b"made after the export"      # (the file the mail carried is there)
        assert s.get(MaterialVersion, later_version).sha256 == item["sha256"]             # (with the stored version it names)
        # (its document is as it is today, file and newest version agreeing: it can still be used)
        newest = material_versions.current(s, s.get(MaterialVersion, later_version).document_id)
        assert newest.id == later_version and material_versions.valid(s, newest.id)
        assert Path(s.get(Document, newest.document_id).meta["project"]).read_bytes() == b"its source project"
    assert backup.export()["path"]      # (and the restored data can be exported again: every manifest finds its versions)
    with db.session() as s:
        assert material_versions.permitted(s, vid)      # (the export's own state for everything that can be taken back)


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
        row = s.get(VerificationRecovery, aid)
        assert row.phase == "paused" and row.generation == 4
        if changed:
            assert row.state == state
            assert row.state["snapshot"] != recovery.signature(draft.application)
            with pytest.raises(review.Conflict, match="version_changed"):
                review.require_approved(s, draft, mid)
        else:
            assert approval.unchanged(draft)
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


def test_a_restore_carries_what_went_out_by_posting_not_by_row_number(app_env):
    """An export is older than today's data, and its rows are not numbered alike: a posting found since has the number
    another has in the export. What went out is carried to the same posting - the receipt is not written onto the
    posting that has the number - and a posting the export does not hold yet comes with its application and its mail,
    so that the next scan does not apply to it by mail again. A draft the export holds, replaced since by a mail that
    was sent, is not left open to be sent as well."""
    from sqlalchemy import text
    from autoapply import backup, db
    from autoapply.models import Application, DeliveryAttempt, Job, Outgoing, now

    with db.session() as s:
        kept = Job(source="manual", source_id="kept", title="Kept", company="Acme", apply_url="mailto:a@acme.example", channel="email")
        early = Job(source="manual", source_id="early", title="Early", company="Acme", apply_url="https://acme.example/jobs/1")
        s.add_all([kept, early])
        s.flush()
        answering = Application(job_id=kept.id, status="submitted", submitted_at=now())
        open_one = Application(job_id=early.id, status="draft_ready")
        s.add_all([answering, open_one])
        s.flush()
        draft = Outgoing(application_id=answering.id, kind="reply", in_reply_to="m-in", to="a@acme.example", subject="Re", body="First wording", status="draft")
        s.add(draft)
        s.flush()
        early_id, open_id, answering_id, draft_id = early.id, open_one.id, answering.id, draft.id
    exported = backup.export()
    with db.session() as s:
        # the posting the export knows under this number is gone; another one, found since, has the number now
        s.execute(text("DELETE FROM applications WHERE id=:a"), {"a": open_id})
        s.execute(text("DELETE FROM jobs WHERE id=:j"), {"j": early_id})
        s.flush()
        late = Job(id=early_id, source="manual", source_id="late", title="Late", company="Acme", apply_url="mailto:b@acme.example", channel="email")
        s.add(late)
        s.flush()
        sent_app = Application(id=open_id, job_id=late.id, status="submitted", submitted_at=now(), channel="email")
        s.add(sent_app)
        s.flush()
        s.add(Outgoing(application_id=sent_app.id, to="b@acme.example", subject="Late", body="Application", status="sent", message_id="m-late", sent_at=now()))
        # ... and a reply to it handed to the mailbox with no answer: it may be out
        maybe = Outgoing(application_id=sent_app.id, kind="reply", in_reply_to="m-q", to="b@acme.example", subject="Re: Late", body="Answer", status="failed")
        s.add(maybe)
        s.flush()
        s.add(DeliveryAttempt(operation_key="mail:9", application_id=sent_app.id, outgoing_id=maybe.id, manifest_id=99, channel="mail", attempt=1, state="unknown"))
        # the reply the export holds as a draft was replaced, and the new one sent
        s.get(Outgoing, draft_id).status = "discarded"
        s.add(Outgoing(application_id=answering_id, kind="reply", in_reply_to="m-in", to="a@acme.example", subject="Re", body="Second wording",
                       status="sent", message_id="m-reply", sent_at=now()))
    db.reset_engine()
    backup.restore(exported["path"])
    db.init_db()
    with db.session() as s:
        old = s.query(Job).filter_by(source_id="early").one()
        assert old.application.status == "draft_ready" and old.application.submitted_at is None      # (not the other posting's receipt)
        late = s.query(Job).filter_by(source_id="late").one()
        assert late.application.status == "submitted"
        mail = s.query(Outgoing).filter_by(message_id="m-late").one()
        assert mail.application_id == late.application.id and mail.status == "sent"
        maybe = s.query(Outgoing).filter_by(in_reply_to="m-q").one()
        assert maybe.application_id == late.application.id and maybe.status not in ("draft", "failed")      # (not to be sent again)
        assert s.get(Outgoing, draft_id).status == "discarded"
        assert s.query(Outgoing).filter_by(message_id="m-reply").one().status == "sent"


def test_a_mail_carried_under_another_number_is_not_written_over_by_the_next(app_env, tmp_path):
    """Two replies of one application went out, numbered 1 and 2. In the export number 1 is another application's
    mail: the first reply is put in under a free number - 2 - and the second, whose own number that is, must not be
    taken for it and written over it. Both are in the restored data."""
    import shutil
    import sqlite3
    from autoapply import config, db, material_migration
    from autoapply.models import Application, Job, Outgoing, now

    with db.session() as s:
        ours = Job(source="manual", source_id="ours", title="Ours", company="Acme", apply_url="mailto:a@acme.example", channel="email")
        other = Job(source="manual", source_id="other", title="Other", company="Acme", apply_url="mailto:b@acme.example", channel="email")
        s.add_all([ours, other])
        s.flush()
        mine, theirs = Application(job_id=ours.id, status="submitted", submitted_at=now()), Application(job_id=other.id, status="draft_ready")
        s.add_all([mine, theirs])
        s.flush()
        for n in (1, 2):
            s.add(Outgoing(id=n, application_id=mine.id, kind="reply", in_reply_to=f"in-{n}", to="a@acme.example", subject=f"Re {n}", body="x",
                           status="sent", message_id=f"out-{n}", sent_at=now()))
        mine_id, theirs_id = mine.id, theirs.id
    db.reset_engine()
    candidate = tmp_path / "stage" / "app.db"
    candidate.parent.mkdir()
    shutil.copy2(config.DB_PATH, candidate)
    with sqlite3.connect(candidate) as c:      # the export: neither reply yet, and number 1 is the other application's draft
        c.create_function("autoapply_writer_v1", 0, lambda: 1)
        c.execute("DELETE FROM outgoing")
        c.execute("INSERT INTO outgoing (id,application_id,kind,\"to\",cc,subject,body,attachments,in_reply_to,status,error,message_id,thread_id,sent_from,sent_by,created_at) "
                  "VALUES (1,?,'application','b@acme.example','','Other','x','[]','','draft','','','','','','2026-01-01 00:00:00')", (theirs_id,))
    assert material_migration.prepare_restore(candidate)["sent_mail_kept"] == 2
    with sqlite3.connect(candidate) as c:
        assert sorted(r[0] for r in c.execute("SELECT message_id FROM outgoing WHERE application_id=?", (mine_id,))) == ["out-1", "out-2"]
        assert c.execute("SELECT application_id,status FROM outgoing WHERE id=1").fetchone() == (theirs_id, "draft")
