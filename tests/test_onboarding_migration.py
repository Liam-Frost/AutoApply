"""Isolated legacy databases. No releases or user files are modified."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3

import pytest


@pytest.fixture
def legacy(app_env, monkeypatch):
    from autoapply import config, db
    from autoapply.models import Application, Base, Document, Draft, Job, Outgoing, Setting, Task, now

    db.reset_engine()
    folder = app_env / "legacy"
    folder.mkdir()
    monkeypatch.setattr(config, "DB_PATH", folder / "app.db")
    additions = {"preference_revisions", "action_consents", "job_direction_matches", "material_versions",
                 "material_permissions", "fact_revisions", "material_inputs", "application_manifests",
                 "manifest_reviews", "delivery_attempts", "request_receipts"}
    Base.metadata.create_all(db.get_engine(), tables=[table for table in Base.metadata.sorted_tables
                                                      if table.name not in additions])
    shared = config.MATERIALS / "same.txt"
    shared.write_bytes(b"newer file")
    with db.session() as s:
        job = Job(id=16, source="manual", source_id="legacy", title="API")
        s.add(job)
        s.flush()
        s.add(Application(id=18, job_id=job.id, status="submitted", submitted_at=now()))
        s.flush()
        s.add_all([Document(id=i, kind="cover_letter", active=int(i == 3),
                            name=shared.name, path=str(shared), job_id=job.id) for i in (2, 3)])
        s.add(Document(id=8, kind="source", name="missing.txt", path=str(config.FILES / "missing.txt")))
        s.add(Draft(id=24, application_id=18, review_status="approved", approved_at=now(),
                    materials=[{"name": shared.name, "path": str(shared), "document_id": 2}]))
        s.add(Outgoing(id=42, application_id=18, status="sent", message_id="received",
                       attachments=[{"name": shared.name, "path": str(shared)}]))
        s.add(Task(id=9, kind="apply", ref="job:16", payload={"job_id": job.id}))
        s.add(Setting(key="ui.lang", value='"fr"'))
    db.reset_engine()
    return config.DB_PATH


def test_upgrade_twice_keeps_identifiers_and_does_not_certify_yesterdays_file(legacy):
    from autoapply import config, db, material_migration as migration
    from autoapply.models import ApplicationManifest, DeliveryAttempt, Draft, MaterialPermission, MaterialVersion, Outgoing, Task

    db.init_db()
    checkpoint = db.get_setting(migration.GUARD)
    assert "held_tasks" not in checkpoint and checkpoint["sha256"]
    assert (config.DATA / "upgrade-backups" / checkpoint["archive"]).is_file()
    db.reset_engine()
    db.init_db()
    assert db.get_setting("ui.lang") == "fr"
    assert db.get_setting(migration.GUARD) == checkpoint and db.get_setting(migration.PROGRESS)["complete"]
    with db.session() as s:
        versions = {v.document_id: v for v in s.query(MaterialVersion)}
        assert set(versions) == {2, 3, 8} and s.query(MaterialPermission).count() == 3
        assert versions[2].evidence_state == "unverified" and not versions[2].sha256
        assert versions[8].evidence_state == "missing"
        assert Path(versions[3].storage_key).read_bytes() == b"newer file"
        assert s.get(Draft, 24).review_status == "approved"
        assert s.get(Outgoing, 42).status == "sent" and s.get(Task, 9).status == "queued"      # (what waited in the queue still does)
        assert not s.query(DeliveryAttempt).count()
        records = s.query(ApplicationManifest).all()
        assert len(records) == 2 and all(m.items_json[0]["legacy"] and not m.items_json[0]["sha256"] for m in records)


def test_preflight_failure_keeps_old_database_writable(legacy, monkeypatch):
    from autoapply import backup, db

    def fault(*args, **kwargs):
        raise OSError("no space")
    monkeypatch.setattr(backup, "unpack", fault)
    with pytest.raises(OSError, match="no space"):
        db.init_db()
    db.reset_engine()
    with closing(sqlite3.connect(legacy)) as old:
        assert not old.execute("SELECT 1 FROM sqlite_master WHERE name='material_versions'").fetchone()
        assert old.execute("UPDATE settings SET value='1' WHERE key='ui.lang'").rowcount == 1
        assert old.execute("SELECT status FROM tasks WHERE id=9").fetchone() == ("queued",)


def test_interrupted_inventory_resumes_after_last_committed_batch(legacy, monkeypatch):
    from autoapply import db, material_migration as migration, material_versions
    from autoapply.models import MaterialVersion

    original = material_versions.ensure
    def fault(s, doc, **kw):
        if doc.id == 3:
            raise RuntimeError("interrupted")
        return original(s, doc, **kw)
    monkeypatch.setattr(migration, "BATCH", 1)
    monkeypatch.setattr(material_versions, "ensure", fault)
    with pytest.raises(RuntimeError, match="interrupted"):
        db.init_db()
    assert db.get_setting(migration.PROGRESS)["documents"] == 2
    assert not db.get_setting(migration.PROGRESS).get("complete")
    db.reset_engine()
    with closing(sqlite3.connect(legacy)) as old, pytest.raises(sqlite3.OperationalError, match="autoapply_writer"):
        old.execute("UPDATE settings SET value='1' WHERE key='ui.lang'")
    monkeypatch.setattr(material_versions, "ensure", original)
    db.init_db()
    with db.session() as s:
        assert s.query(MaterialVersion).count() == 3 and s.query(MaterialVersion).filter_by(document_id=2).count() == 1


@pytest.mark.parametrize("table,status,after", [("tasks", "running", "running"), ("outgoing", "sending", "failed"),
                                                ("applications", "submit_unknown", "submit_unknown")])
def test_what_the_version_before_left_unfinished_is_taken_over(legacy, table, status, after):
    """The program did not start on a library with one task cut off or one outcome not known - ordinary states of
    the version before. They are taken over: the task is left for the start's recovery, the outcome
    stays not known, and a mail cut off in the sending is shown as failed, never sent again by itself."""
    from autoapply import db

    with closing(sqlite3.connect(legacy)) as old:
        old.execute(f"UPDATE {table} SET status=?", (status,))
        old.commit()
    db.init_db()
    with closing(sqlite3.connect(legacy)) as new:
        assert new.execute(f"SELECT status FROM {table}").fetchone() == (after,)
        if table == "outgoing":
            from autoapply import say
            kept = new.execute("SELECT error FROM outgoing").fetchone()[0]
            # (the program's own sentence: said in the language of the page that shows it)
            said = say.recognise(kept)      # (as the outbox reads it for the page)
            assert "Sent folder" in say.render(said, "en") and "Envoyés" in say.render(said, "fr") and "已发送" in say.render(said, "zh")
    assert db.get_setting("migrated.material_guard.v1")["interrupted_mail"] == ([42] if table == "outgoing" else [])
    held = db.get_setting("migrated.material_guard.v1")["interrupted_tasks"]
    with closing(sqlite3.connect(legacy)) as new:
        waits = [json.loads(p or "{}").get("waits_for") for (p,) in new.execute("SELECT payload FROM tasks WHERE status='waiting_human'")]
    assert held == [] and "interrupted" not in waits      # (a scan, a file being written: taken up by the start's recovery)


def test_a_task_that_was_sending_when_the_version_before_stopped_waits_for_the_applicant(legacy):
    """Run again by the start's recovery, it sent its mail a second time."""
    from autoapply import db

    with closing(sqlite3.connect(legacy)) as old:
        old.execute("UPDATE tasks SET status='running', kind='mail_reply'")
        old.commit()
    db.init_db()
    with closing(sqlite3.connect(legacy)) as new:
        rows = new.execute("SELECT id, status, payload FROM tasks").fetchall()
    assert rows and all(status == "waiting_human" and json.loads(p)["waits_for"] == "interrupted" for _, status, p in rows)
    assert db.get_setting("migrated.material_guard.v1")["interrupted_tasks"] == [i for i, _, _ in rows]


def test_legacy_mail_interrupted_in_transit_cannot_be_cleared_by_a_site(legacy):
    from autoapply import db, delivery_review as review
    from autoapply.models import Application, DeliveryAttempt, UNKNOWN

    with closing(sqlite3.connect(legacy)) as old:
        old.execute("UPDATE jobs SET channel='email'")
        old.execute("UPDATE applications SET status='executing', submitted_at=NULL")
        old.execute("UPDATE outgoing SET status='sending', message_id=''")
        old.execute("UPDATE tasks SET status='running'")
        old.commit()
    db.init_db()
    db.init_db()
    with db.session() as s:
        app = s.get(Application, 18)
        attempt = s.query(DeliveryAttempt).one()
        assert app.status == UNKNOWN
        assert (attempt.application_id, attempt.outgoing_id, attempt.channel, attempt.state) == (18, 42, "mail", "unknown")
        assert not review.site_outcome(s, app, {"url": "https://example.org", "not_sent": "draft"}, sent=False)
        seen = {**review.resolution(s, app), "not_submitted": True, "request_id": "check-mail"}
        review.resolve_unknown(s, app.id, seen=seen)
        assert attempt.state == "not_sent"


def test_manual_retry_of_legacy_profile_binds_only_a_missing_revision(legacy):
    from autoapply import db, material_inputs, tasks
    from autoapply.models import Task

    with closing(sqlite3.connect(legacy)) as old:
        old.execute("UPDATE tasks SET kind='profile_init', ref='profile', payload=?, status='failed'",
                    (json.dumps({"notes": "keep"}),))
        old.commit()
    db.init_db()
    tasks.retry(9)
    with db.session() as s:
        t = s.get(Task, 9)
        assert t.status == "queued" and t.payload["notes"] == "keep"
        material_inputs.check_profile(t.payload)
        t.status, t.payload = "failed", {"expected_revision": "previous"}
    tasks.retry(9)
    with db.session() as s:
        assert s.get(Task, 9).payload["expected_revision"] == "previous"


def test_what_an_earlier_upgrade_parked_goes_back_in_the_queue(legacy):
    """An upgrade to an earlier build parked every queued task as "waiting for you", with no card and no reason. At
    the next start they are queued again; a task that waits for something the applicant can answer stays."""
    from autoapply import db, material_migration as migration
    from autoapply.models import Task

    db.init_db()
    with db.session() as s:
        s.get(Task, 9).status = "waiting_human"
        s.add(Task(id=10, kind="apply", ref="job:16", status="waiting_human", payload={"job_id": 16, "waits_for": "draft:1"}))
    db.set_setting(migration.GUARD, {**db.get_setting(migration.GUARD), "held_tasks": [9, 10]})
    assert migration.release_held() == 1
    with db.session() as s:
        assert s.get(Task, 9).status == "queued" and s.get(Task, 10).status == "waiting_human"
    assert "held_tasks" not in db.get_setting(migration.GUARD) and migration.release_held() == 0
