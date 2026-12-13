"""Exercise the same grant paths as the wizard and a returning user."""
from fastapi.testclient import TestClient
import pytest

from autoapply import consents, db, mail, outbox, tasks
from autoapply.agent import work
from autoapply.api.main import app
from autoapply.delivery_review import Conflict
from autoapply.models import Application, DeliveryAttempt, Job, Task


def choose(c, action, choice, rid):
    old = c.get("/api/consents").json()["actions"][action]
    request = {"choice": choice, "request_id": rid, "expected_revision": old["revision"]}
    updated = c.put(f"/api/consents/{action}", json=request)
    assert updated.status_code == 200, updated.text
    assert c.put(f"/api/consents/{action}", json=request).json() == updated.json()
    return updated.json()["actions"][action]["revision"]


def test_explicit_settings_and_manual_company_survive_restarting_setup(app_env):
    c = TestClient(app)
    assert work.policy() == "approve" and outbox.policy() == "review"
    assert not any(consents.enabled(a) for a in ("schedule", "prepare", "scan"))
    assert c.put("/api/consents/web", json={"choice": "auto", "request_id": "old"}).status_code == 428
    db.set_setting("policy.manual_companies", ["manual firm"])
    for choice in ("auto", "hand_over", "approve"):
        choose(c, "web", choice, choice)
        assert work.policy("Normal firm") == choice
        assert work.policy("Manual Firm Ltd") == "hand_over"
        assert outbox.policy() == "review"
    assert c.put("/api/consents/web", json={"request_id": "stale", "choice": "auto", "expected_revision": 0}).status_code == 409
    assert c.put("/api/consents/web", json={"request_id": "approve", "choice": "auto", "expected_revision": 2}).status_code == 409
    db.set_setting("submit.policy", "auto", preference_only=True)
    assert work.policy() == "approve"


def test_once_is_consumed_with_the_job_and_never_grants_automatic_work(app_env):
    c = TestClient(app)
    rev = choose(c, "scan", "once", "enable-once")
    request = {"scan_revision": rev, "request_id": "consume"}
    tid = consents.scan_once(request)
    assert consents.scan_once(request) == tid
    assert not any(consents.enabled(a) for a in consents.CHOICES)
    with db.session() as s:
        assert s.query(Task).filter_by(kind="discover").one().id == tid


def test_revoked_task_cannot_inherit_a_new_grant(app_env):
    c = TestClient(app)
    choose(c, "web", "auto", "original")
    tid = tasks.enqueue("apply", ref="job:1", payload={"job_id": 1})
    with db.session() as s:
        payload = s.get(Task, tid).payload
    assert consents.still_valid(payload, "web")
    choose(c, "web", "approve", "off")
    choose(c, "web", "auto", "again")
    assert not consents.still_valid(payload, "web")


@pytest.mark.parametrize("web,auto_mail", [(False, True), (True, False), (True, True)])
def test_application_email_requires_both_permissions_and_delivers_once(app_env, monkeypatch, web, auto_mail):
    c = TestClient(app)
    if web:
        choose(c, "web", "auto", "web")
    if auto_mail:
        choose(c, "mail", "auto", "mail")
    with db.session() as s:
        job = Job(source="manual", source_id="solo", title="Review", online=1, channel="email", apply_url="https://example.invalid/")
        s.add(job)
        s.flush()
        row = Application(job_id=job.id, status="draft_ready", channel="email")
        s.add(row)
        s.flush()
        aid = row.id
    sent = []

    def fake_mail(**kwargs):
        kwargs["before_send"]()
        sent.append(True)
        return {"id": "local-confirmation", "thread_id": "local", "from": ""}

    monkeypatch.setattr(mail, "send_message", fake_mail)
    oid = outbox.compose(aid, kind="application", to="office@example.invalid", subject="Application", body="Please consider my application.")
    if web and auto_mail:
        assert outbox.send(oid, by="auto")["status"] == "sent"
        outbox.send(oid, by="auto")
        assert sent == [True]
        with db.session() as s:
            assert s.query(DeliveryAttempt).one().state == "sent"
    else:
        with pytest.raises(Conflict, match="consent_changed"):
            outbox.send(oid, by="auto")
        assert sent == []
