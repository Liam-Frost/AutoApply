"""Forks can reuse every local number. Restore must preserve both records and their original bytes."""
from datetime import timedelta
from pathlib import Path

import pytest

from autoapply import backup, chain, config, db, delivery_review as review, mail, material_migration, material_versions, outbox
from autoapply.models import (
    Application, ApplicationManifest, Base, DeliveryAttempt, Document, Job, ManifestReview, MaterialInput,
    MaterialPermission, MaterialVersion, Outgoing, RequestReceipt, Setting, Todo, now,
)


def _empty_branch(root):
    db.reset_engine()
    config.DB_PATH.rename(root / "archived.db")
    db.init_db()


def _application(s, name, *, submitted=True):
    job = Job(source="manual", source_id=name, channel="email")
    s.add(job)
    s.flush()
    app = Application(job_id=job.id, status="submitted" if submitted else "executing", submitted_at=now() if submitted else None)
    s.add(app)
    s.flush()
    return app


def _branch(name, oid, *, sent):
    path = config.FILES / "shared.txt"
    path.write_text(name, encoding="utf-8")
    with db.session() as s:
        app = _application(s, name)
        doc = Document(kind="source", name=path.name, path=str(path), job_id=app.job_id)
        s.add(doc)
        material_versions.ensure(s, doc)
        outgoing = Outgoing(id=oid, application_id=app.id, kind="application" if sent else "reply",
                            in_reply_to="" if sent else name, to="team@example.invalid", subject=name, body="first",
                            attachments=[{"path": str(path), "name": path.name}], created_at=now() - timedelta(days=1))
        s.add(outgoing)
        s.flush()
        review.record(s, outgoing)
        outgoing.body = "final"
        manifest = review.record(s, outgoing)
        review.review(s, manifest, "approved")
        attempt = review.reserve(s, manifest, "mail")
        review.finish(s, attempt, "sent" if sent else "unknown", f"outgoing:{oid}" if sent else "")
        s.add(RequestReceipt(scope=f"mail:{oid}:send", request_id="one", result_ref=str(attempt),
                             status="done" if sent else "outcome_unknown"))
        if sent:
            outgoing.status, outgoing.message_id = "sent", name
            app.evidence = {"mail": {"outgoing_id": oid, "message_id": name}}
        else:
            outgoing.status = "failed"
        return manifest.digest


@pytest.mark.parametrize("archived_id,live_id", [(1, 1), (9, 1)])
def test_forked_history_is_owned_by_the_mail_not_any_local_number(app_env, archived_id, live_id, monkeypatch):
    original = _branch("archived", archived_id, sent=False)
    archive = backup.export()["path"]
    _empty_branch(app_env)
    newer = _branch("newer", live_id, sent=True)
    monkeypatch.setattr(mail, "send_message", lambda **kw: pytest.fail("sent twice"))
    for _ in range(2):
        db.reset_engine()
        backup.restore(archive)
        db.init_db()
        assert review.recover_attempts() == 0
        chain.mend()
        with db.session() as s:
            assert s.query(Outgoing).count() == s.query(DeliveryAttempt).count() == s.query(Document).count() == 2
            assert s.query(ManifestReview).count() == s.query(ApplicationManifest).count() == 4
            assert s.query(MaterialVersion).count() == s.query(MaterialPermission).count() == 2
            for name, digest in (("archived", original), ("newer", newer)):
                app = s.query(Job).filter_by(source_id=name).one().application
                msg = s.query(Outgoing).filter_by(application_id=app.id).one()
                attempt = s.query(DeliveryAttempt).filter_by(outgoing_id=msg.id).one()
                receipt = s.query(RequestReceipt).filter_by(scope=f"mail:{msg.id}:send").one()
                assert receipt.result_ref == str(attempt.id)
                if name == "newer":
                    assert msg.id == (2 if archived_id == live_id else 1)
                    assert app.evidence["mail"]["outgoing_id"] == msg.id
                    assert attempt.operation_key == f"application:{app.id}" and attempt.application_id == app.id
                    assert attempt.evidence_ref == f"outgoing:{msg.id}" and attempt.state == "sent"
                    assert outbox.send(msg.id)["status"] == "sent"
                else:
                    assert msg.id == archived_id
                    assert attempt.operation_key == f"mail:{msg.id}" and attempt.application_id is None
                    assert attempt.state == "unknown"
                    with pytest.raises(review.Conflict, match="outcome_unknown"):
                        outbox.send(msg.id)
                manifest = review.latest(s, msg)
                assert manifest.id == attempt.manifest_id and manifest.application_id == app.id and manifest.digest == digest
                previous = s.get(ApplicationManifest, manifest.previous_id)
                assert previous.outgoing_id == msg.id and previous.body_json["body"] == "first"
                assert s.query(ManifestReview).filter_by(manifest_id=manifest.id).one().action == "approved"
                item, = manifest.items_json
                inputs = s.get(MaterialInput, manifest.input_id)
                assert inputs.application_id == app.id and inputs.job_id == app.job_id
                assert inputs.file_refs_json == [item["version_id"]]
                assert item["permissions"] == {str(item["version_id"]): 1}
                doc = s.get(Document, item["document_id"])
                assert doc.job_id == app.job_id and material_versions.valid(s, item["version_id"])
                assert Path(doc.path).read_bytes() == outbox.attachment(msg.id, "shared.txt", seen=review.reference(manifest)) == name.encode()
        assert backup.export()["path"]


@pytest.mark.parametrize("legacy_marker", [True, False])
def test_restore_over_pre_inventory_export_does_not_requeue_a_lost_reply(app_env, monkeypatch, legacy_marker):
    db.reset_engine()
    config.DB_PATH.rename(app_env / "initial.db")
    later = {"material_versions", "material_permissions", "application_manifests", "material_inputs",
             "manifest_reviews", "delivery_attempts", "request_receipts"}
    Base.metadata.create_all(db.get_engine(), tables=[t for t in Base.metadata.sorted_tables if t.name not in later])
    with db.session() as s:
        app = _application(s, "mail")
        s.add(Todo(kind="followup", payload={"application_id": app.id, "message_id": "in"}))
        s.add(Outgoing(kind="reply", application_id=app.id, in_reply_to="another", status="draft"))
        s.add(Setting(key="ui.lang", value='"en"'))
    archive = backup.export()["path"]
    _empty_branch(app_env)
    with db.session() as s:
        _application(s, "different")
        app = _application(s, "mail")
        msg = Outgoing(application_id=app.id, kind="reply", in_reply_to="in", status="failed", body="reply",
                       to="team@example.invalid", subject="reply", created_at=now() - timedelta(days=1))
        s.add(msg)
        s.flush()
        manifest = review.record(s, msg)
        if not legacy_marker:
            review.finish(s, review.reserve(s, manifest, "mail"), "unknown")
        oid = msg.id
    if legacy_marker:
        db.set_setting(material_migration.GUARD, {**db.get_setting(material_migration.GUARD), "interrupted_mail": [oid]})
    monkeypatch.setattr(mail, "original", lambda *args: pytest.fail("rewriting a reply that might be out"))
    for _ in range(2):
        db.reset_engine()
        backup.restore(archive)
        db.init_db()
        db.reset_engine()
        db.init_db()
        review.recover_attempts()
        chain.mend()
        with db.session() as s:
            card = s.query(Todo).filter_by(kind="followup").one()
            msg = s.query(Outgoing).filter_by(in_reply_to="in").one()
            assert msg.id != oid and msg.application_id == card.payload["application_id"]
            assert s.get(Outgoing, oid).status == "draft"
            if legacy_marker:
                assert msg.id in db.get_setting(material_migration.GUARD)["interrupted_mail"]
            else:
                attempt = s.query(DeliveryAttempt).one()
                assert attempt.outgoing_id == msg.id and attempt.state == "unknown"
                assert attempt.manifest_id == review.latest(s, msg).id
            if legacy_marker:
                assert outbox.draft_reply(card.id) == {"skipped": "outcome_unknown"}
            else:
                with pytest.raises(review.Conflict, match="outcome_unknown"):
                    outbox.draft_reply(card.id)


def test_same_mail_can_reuse_an_exported_version_and_accept_explicit_resolution(app_env):
    path = config.FILES / "source.txt"
    path.write_bytes(b"stable")
    with db.session() as s:
        app = _application(s, "known", submitted=False)
        doc = Document(kind="source", path=str(path), name=path.name)
        s.add(doc)
        version = material_versions.ensure(s, doc)
        msg = Outgoing(application_id=app.id, attachments=[{"name": path.name, "path": str(path)}])
        s.add(msg)
        s.flush()
        manifest = review.record(s, msg)
        oid, vid, aid = msg.id, version.id, app.id
    archive = backup.export()["path"]
    with db.session() as s:
        msg = s.get(Outgoing, oid)
        msg.body = "edited"
        manifest = review.record(s, msg)
        review.finish(s, review.reserve(s, manifest, "mail"), "unknown")
        msg.status = "failed"
        s.get(Application, aid).status = "submit_unknown"
    db.reset_engine()
    backup.restore(archive)
    db.init_db()
    with db.session() as s:
        msg = s.get(Outgoing, oid)
        assert s.query(Document).count() == s.query(MaterialVersion).count() == 1
        assert review.latest(s, msg).items_json[0]["version_id"] == vid
        assert msg.status == "failed"
        with pytest.raises(review.Conflict, match="outcome_unknown"):
            review.ensure_idle(s, msg)
        seen = review.resolution(s, s.get(Application, aid))
        review.resolve_unknown(s, aid, seen={**seen, "not_submitted": True, "request_id": "checked"})
        s.flush()
        review.ensure_idle(s, msg)


def test_broken_live_snapshot_aborts_before_the_export_can_replace_the_library(app_env):
    archive = backup.export()["path"]
    _branch("current", 1, sent=True)
    with db.session() as s:
        Path(s.query(MaterialVersion).one().storage_key).write_bytes(b"changed")
    db.reset_engine()
    with pytest.raises(ValueError, match="backup_file_changed"):
        backup.restore(archive)
    with db.session() as s:
        assert s.query(Outgoing).one().message_id == "current"
        assert s.query(DeliveryAttempt).one().state == "sent"


def test_two_forks_can_have_different_unknown_sends_for_one_application(app_env):
    def unanswered(subject):
        with db.session() as s:
            app = _application(s, "same", submitted=False)
            msg = Outgoing(application_id=app.id, subject=subject, status="failed")
            s.add(msg)
            s.flush()
            manifest = review.record(s, msg)
            review.finish(s, review.reserve(s, manifest, "mail"), "unknown")
            app.status = "submit_unknown"

    unanswered("first")
    archive = backup.export()["path"]
    _empty_branch(app_env)
    unanswered("second")
    db.reset_engine()
    backup.restore(archive)
    db.init_db()
    with db.session() as s:
        app = s.query(Application).one()
        assert {o.subject for o in s.query(Outgoing)} == {"first", "second"}
        assert s.query(DeliveryAttempt).filter_by(state="unknown").count() == 2
        with pytest.raises(review.Conflict, match="outcome_unknown"):
            review.ensure_idle(s, s.query(Outgoing).first())
        seen = review.resolution(s, app)
        review.resolve_unknown(s, app.id, seen={**seen, "not_submitted": True, "request_id": "checked"})
        s.flush()
        assert s.query(DeliveryAttempt).filter_by(state="not_sent").count() == 2
        review.ensure_idle(s, s.query(Outgoing).first())


@pytest.mark.parametrize("archived_state,live_state,edited", [
    ("unknown", "unknown", True), ("unknown", "unknown", False), (None, "sent", True), ("sent", "unknown", True),
])
def test_forked_draft_keeps_each_send_and_its_manifest(app_env, archived_state, live_state, edited):
    import shutil

    with db.session() as s:
        app = _application(s, "one", submitted=False)
        msg = Outgoing(application_id=app.id, subject="same", body="original", to="team@example.invalid")
        s.add(msg)
        s.flush()
        review.record(s, msg)
    db.reset_engine()
    original = app_env / "original.db"
    shutil.copyfile(config.DB_PATH, original)

    def branch(body, state, name):
        with db.session() as s:
            msg = s.query(Outgoing).one()
            msg.body = body
            manifest = review.record(s, msg)
            if not state:
                return
            review.review(s, manifest, "approved")
            attempt = review.reserve(s, manifest, "mail")
            review.finish(s, attempt, state)
            sent = state == "sent"
            msg.status = "sent" if sent else "failed"
            app = s.get(Application, msg.application_id)
            app.status = "submitted" if sent else "submit_unknown"
            if sent:
                msg.message_id, app.submitted_at = name, now()
                app.evidence = {"mail": {"outgoing_id": msg.id, "message_id": name}}
            s.add(RequestReceipt(scope=f"mail:{msg.id}:send", request_id=name, result_ref=str(attempt),
                                 status="done" if sent else "outcome_unknown"))

    branch("archive-edit" if edited else "original", archived_state, "archive")
    archive = backup.export()["path"]
    db.reset_engine()
    shutil.copyfile(original, config.DB_PATH)
    db.init_db()
    branch("original", live_state, "live")
    for _ in range(2):
        db.reset_engine()
        backup.restore(archive)
        db.init_db()
        with db.session() as s:
            assert s.query(Outgoing).count() == 2
            assert s.query(DeliveryAttempt).count() == s.query(RequestReceipt).count() == (2 if archived_state else 1)
            if not archived_state:
                assert s.query(Outgoing).filter_by(body="archive-edit").one().status == "discarded"
            for receipt in s.query(RequestReceipt):
                attempt = s.get(DeliveryAttempt, int(receipt.result_ref))
                msg = s.get(Outgoing, attempt.outgoing_id)
                assert receipt.scope == f"mail:{msg.id}:send"
                assert attempt.state == (archived_state if receipt.request_id == "archive" else live_state)
                assert msg.body == ("archive-edit" if edited and receipt.request_id == "archive" else "original")
                manifest = review.latest(s, msg)
                assert manifest.id == attempt.manifest_id and review.same_body(msg, manifest)
                assert s.query(ManifestReview).filter_by(manifest_id=manifest.id, action="approved").count() == 1
                if msg.status == "sent":
                    assert s.query(Application).one().evidence["mail"]["outgoing_id"] == msg.id


def test_web_evidence_moves_to_its_application_across_forks(app_env):
    from autoapply import applications
    from autoapply.agent import run, work

    def branch(name):
        with db.session() as s:
            app = _application(s, name)
            app.job.channel = "web"
            m = ApplicationManifest(application_id=app.id, revision=1, body_json={"attachments": []}, digest=name)
            s.add(m)
            s.flush()
            review.review(s, m, "approved", actor="auto")
            review.finish(s, review.reserve(s, m, "web"), "sent", name)
            folder = work.folder_of(app.id)
            path = config.FILES / "test.txt"
            path.write_bytes(name.encode())
            snapshot = Path(run.snapshot_upload(folder, str(path)))
            picture = folder / "confirmation.png"
            picture.write_bytes(name.encode())
            app.evidence = {"folder": str(folder), "screenshot": work._in_data(str(picture)),
                            "material_snapshots": [{"name": path.name, "upload": snapshot.relative_to(folder / run.UPLOADS).as_posix()}]}

    branch("archive")
    archive = backup.export()["path"]
    _empty_branch(app_env)
    branch("newer")
    for _ in range(2):
        db.reset_engine()
        backup.restore(archive)
        db.init_db()
        with db.session() as s:
            assert s.query(DeliveryAttempt).count() == s.query(ManifestReview).count() == 2
            for app in s.query(Application):
                assert Path(app.evidence["folder"]) == work.folder_of(app.id)
                image = applications.picture(app.evidence)
                assert image.parent == work.folder_of(app.id)
                assert image.read_bytes() == applications.submitted_material(app, 0).read_bytes() == app.job.source_id.encode()
                attempt = s.query(DeliveryAttempt).filter_by(application_id=app.id).one()
                m = s.get(ApplicationManifest, attempt.manifest_id)
                assert m.application_id == app.id and m.digest == attempt.evidence_ref == app.job.source_id
                assert s.query(ManifestReview).filter_by(manifest_id=m.id).one().actor == "auto"
        assert backup.export()["path"]


def test_a_later_confirmation_of_the_same_send_settles_its_receipt(app_env):
    _branch("shared", 1, sent=False)
    archive = backup.export()["path"]
    with db.session() as s:
        msg = s.query(Outgoing).one()
        review.finish(s, s.query(DeliveryAttempt).one().id, "sent", f"outgoing:{msg.id}")
        msg.status, msg.message_id = "sent", "confirmed"
        s.query(RequestReceipt).one().status = "done"
    db.reset_engine()
    backup.restore(archive)
    db.init_db()
    with db.session() as s:
        msg = s.query(Outgoing).one()
        attempt = s.query(DeliveryAttempt).one()
        receipt = s.query(RequestReceipt).one()
        assert msg.message_id == "confirmed" and attempt.state == "sent"
        assert receipt.status == "done" and receipt.result_ref == str(attempt.id)


def test_every_restored_web_attempt_belongs_to_the_posting_across_exports(app_env):
    def unanswered(name):
        with db.session() as s:
            app = _application(s, "shared", submitted=False)
            app.job.channel = "web"
            m = ApplicationManifest(application_id=app.id, revision=1, body_json={}, digest=name)
            s.add(m)
            s.flush()
            review.finish(s, review.reserve(s, m, "web"), "unknown")
            app.status = "submit_unknown"

    unanswered("original")
    archive = backup.export()["path"]
    _empty_branch(app_env)
    unanswered("fork")
    for _ in range(2):
        db.reset_engine()
        backup.restore(archive)
        db.init_db()
        with db.session() as s:
            app = s.query(Application).one()
            assert s.query(DeliveryAttempt).count() == 2
            assert review._deliveries(s, app.id).count() == 2
    with db.session() as s:
        app = s.query(Application).one()
        assert review.site_outcome(s, app, {"url": "https://ats.example/status", "not_sent": "Draft"}, sent=False)
        s.flush()
        assert s.query(DeliveryAttempt).filter_by(state="not_sent").count() == 2
