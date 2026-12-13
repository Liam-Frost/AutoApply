from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from autoapply import db, verification_recovery as recovery
from autoapply.models import Application, Job, Task, VerificationRecovery


def test_reminder_setting_is_validated_before_other_settings_are_written(app_env, monkeypatch):
    from autoapply.api import main

    monkeypatch.setattr(main.tasks, "reschedule", lambda: None)
    db.set_setting("agent.keep_window_minutes", 10)
    client = TestClient(main.app)
    key = "recovery.reminder_minutes"
    assert client.get("/api/settings").json()["settings"][key] == 60
    for value in [None, 0, -3, True, 1.5, "30", 10081]:
        response = client.put("/api/settings", json={"settings": {"agent.keep_window_minutes": 12, key: value}})
        assert response.status_code == 400
        assert db.get_setting("agent.keep_window_minutes") == 10
        assert db.get_setting(key) == 60
    for value in [1, 10080, 15]:
        assert client.put("/api/settings", json={"settings": {key: value}}).status_code == 200
        assert client.get("/api/settings").json()["settings"][key] == value


def test_manual_delay_is_frozen_at_click_and_never_resubmits(app_env, monkeypatch):
    start = datetime(2030, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(recovery, "now", lambda: start)
    db.set_setting("recovery.reminder_minutes", 17)
    with db.session() as s:
        app = Application(job=Job(source="manual", source_id="example"), status="needs_human")
        s.add(app)
        s.flush()
        row = VerificationRecovery(application_id=app.id, phase="paused", state={"snapshot": recovery.signature(app)})
        s.add(row)
        s.flush()
        assert recovery.view(s, app)["reminder_minutes"] == 17
        app_id, generation = app.id, row.generation
    assert recovery.action(app_id, generation, "remind")
    assert not recovery.action(app_id, generation, "remind")
    db.set_setting("recovery.reminder_minutes", 2)
    db.reset_engine()
    ctx = {}
    token = recovery.current.set(ctx)
    try:
        with db.session() as s:
            app = s.get(Application, app_id)
            view = recovery.view(s, app)
            due = start + timedelta(minutes=17)
            assert view["due"] == due.isoformat()
            task = s.query(Task).filter_by(kind="apply", status="queued").one()
            assert not recovery.claim(s, app, task, "send")
            monkeypatch.setattr(recovery, "now", lambda: due)
            assert not recovery.claim(s, app, task, "send")
            assert ctx["alert"] == "paused"
            assert recovery.view(s, app)["phase"] == "paused"
            assert recovery.view(s, app)["reminder_minutes"] == 2
    finally:
        recovery.current.reset(token)
