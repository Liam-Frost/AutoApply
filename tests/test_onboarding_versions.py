"""Replacements, revocation and publication are bound to what was actually seen."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from autoapply import db, material_inputs, material_versions
from autoapply.api.main import app
from autoapply.models import Document, MaterialPermission, MaterialVersion, Task


def put(c, rid, data, **extra):
    return c.post("/api/documents", data={"kind": "source", "profile_init": "off", "request_id": rid, **extra},
                  files={"file": ("same.txt", data, "text/plain")})


def test_first_concurrent_listing_creates_one_snapshot(app_env, tmp_path):
    legacy = tmp_path / "sample.txt"
    legacy.write_text("One edition", encoding="utf8")
    with db.session() as s:
        s.add(Document(name=legacy.name, path=str(legacy), kind="source"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        views = list(pool.map(lambda _: TestClient(app).get("/api/documents").json()[0], range(6)))
    assert len({v["version_id"] for v in views}) == 1
    with db.session() as s:
        assert s.query(MaterialVersion).count() == s.query(MaterialPermission).count() == 1


def test_same_name_idempotent_replace_and_revoke_exact_bytes(app_env):
    c = TestClient(app)
    a = put(c, "one", b"original").json()
    assert put(c, "one", b"original").json()["id"] == a["id"]
    assert put(c, "one", b"other").status_code == 409
    assert put(c, "two", b"new", replace_id=a["id"]).status_code == 428
    b = put(c, "two", b"new", replace_id=a["id"], expected_revision=a["revision"]).json()
    assert a["id"] == b["id"] and a["version_id"] != b["version_id"]
    assert put(c, "three", b"stale", replace_id=a["id"], expected_revision=a["revision"]).status_code == 409
    for version, raw in [(a, b"original"), (b, b"new")]:
        assert c.get(f"/api/documents/{a['id']}/versions/{version['version_id']}/file").content == raw
    with db.session() as s:
        current = s.get(Document, a["id"])
        Path(current.path).write_bytes(b"edited on disk")
        assert not material_versions.valid(s, b["version_id"])
        assert material_versions.valid(s, a["version_id"])
    assert c.get(f"/api/documents/{a['id']}/file").status_code == 409
    history = c.get(f"/api/documents/{a['id']}/versions").json()
    request = {"version_id": a["version_id"], "expected_revision": b["revision"], "request_id": "withdraw-one", "state": "revoked"}
    path = f"/api/documents/{a['id']}"
    assert c.patch(path, json=request).status_code == 428
    assert c.patch(path, json={**request, "permission_revision": 0}).status_code == 409
    assert c.patch(path, json={**request, "permission_revision": history[-1]["permission_revision"]}).status_code == 200
    with db.session() as s:
        assert not material_versions.permitted(s, a["version_id"])
        assert material_versions.permitted(s, b["version_id"])


def test_stale_worker_cannot_publish_or_overwrite_profile(app_env):
    with db.session() as s:
        t = Task(kind="tailor", status="running", attempts=1, payload={"profile_revision": material_inputs.profile_revision()})
        s.add(t)
        s.flush()
    with material_inputs.running(t):
        with db.session() as s:
            material_inputs.check_task(s)
            s.get(Task, t.id).attempts += 1
        with db.session() as s, pytest.raises(HTTPException) as exc:
            material_inputs.check_task(s)
        assert exc.value.detail == "task_superseded"
    t.payload = {"profile_revision": "before"}
    t.attempts = 2
    with material_inputs.running(t), db.session() as s, pytest.raises(HTTPException) as exc:
        material_inputs.check_task(s)
    assert exc.value.detail == "profile_changed"


def test_job_actions_reject_stale_pages_and_an_overlapping_plan(app_env):
    from autoapply.models import Job

    with db.session() as s:
        job = Job(source="manual", source_id="overlap", title="Position", apply_url="https://example.invalid/job")
        s.add(job)
        s.flush()
        jid = job.id
    client = TestClient(app)
    path = f"/api/jobs/{jid}"
    request = {"request_id": "initial", "expected_revision": client.get(path).json()["material_revision"]}
    assert client.post(path + "/draft", json={}).status_code == 428
    assert client.post(path + "/draft", json={**request, "expected_revision": "stale"}).status_code == 409
    accepted = client.post(path + "/draft", json=request)
    assert accepted.status_code == 200
    with db.session() as s:
        s.get(Task, accepted.json()["task_id"]).status = "running"
    assert client.post(path + "/draft", json=request).json() == accepted.json()
    assert client.post(path + "/draft", json={**request, "request_id": "another"}).status_code == 409
    with db.session() as s:
        assert s.query(Task).filter_by(kind="apply").count() == 1


def test_default_change_only_is_prospective_but_reactivation_needs_new_approval(app_env, tmp_path):
    from autoapply import delivery_review
    from autoapply.models import ApplicationManifest
    from test_onboarding_delivery import _doc, _app, _record

    path = tmp_path / "pinned.docx"
    did, _ = _doc(path)
    aid = _app()
    with db.session() as s:
        material_versions.update(s, s.get(Document, did), {"default": True})
    mid = _record(aid, path)
    with db.session() as s:
        doc = s.get(Document, did)
        material_versions.update(s, doc, {"default": False})
        manifest = s.get(ApplicationManifest, mid)
        delivery_review._verify(s, manifest, final=True)
        material_versions.update(s, doc, {"active": False})
        material_versions.update(s, doc, {"active": True})
        with pytest.raises(delivery_review.Conflict, match="material_revoked"):
            delivery_review._verify(s, manifest, final=True)


def test_fact_revocation_blocks_an_in_flight_form_and_approved_body(app_env):
    from autoapply import config, delivery_review, fact_review, knowledge
    from autoapply.agent import brief, work
    from autoapply.models import Application, Draft
    from test_onboarding_facts import _review
    from test_onboarding_delivery import _app

    config.STORIES_MD.write_text(knowledge.EMPTY_STORIES + "\n## Storage intern\n\nI maintained a queue.\n", encoding="utf8")
    aid = _app()
    snapshot = _review(fact_review.snapshot(), "once", aid)
    with db.session() as s:
        job_id = s.get(Application, aid).job_id
        task = Task(kind="apply", status="running", attempts=1, payload={"job_id": job_id})
        s.add(task)
        s.flush()
    did = work.keep_record(aid, {"answers": [{"question": "Example", "entered": "I maintained a queue.", "from": "story"}]},
                           {}, "https://example.invalid/job")
    with material_inputs.running(task):
        assert "maintained a queue" in brief.applicant_on_file("web", job_id=job_id).stories
        _review(snapshot, "revoke", aid, rid="revoke")
        with db.session() as s:
            with pytest.raises(HTTPException, match="facts_changed"):
                material_inputs.check_task(s)
            with pytest.raises(delivery_review.Conflict, match="facts_changed"):
                delivery_review._verify(s, delivery_review.current(s, s.get(Draft, did)))


def test_company_exception_can_only_be_changed_from_the_seen_list(app_env):
    from autoapply import consents
    c = TestClient(app)
    request = {"settings": {"policy.manual_companies": ["Example"]}}
    original = c.get("/api/settings").json()["company_revision"]
    assert c.put("/api/settings", json=request).status_code == 428
    change = {**request, "request_id": "manual", "expected_revision": original}
    assert c.put("/api/settings", json=change).status_code == 200
    assert c.put("/api/settings", json=change).status_code == 200
    stale = {"settings": {"policy.manual_companies": []}, "request_id": "restore", "expected_revision": original}
    assert c.put("/api/settings", json=stale).status_code == 409
    assert consents.company_revision(["Example"]) == c.get("/api/settings").json()["company_revision"]


def test_approval_while_company_is_manual_cannot_later_reserve_a_web_send(app_env):
    from autoapply import delivery_review, drafts
    from autoapply.agent import work
    from autoapply.models import Application, Draft
    from test_onboarding_delivery import _app

    aid = _app()
    with db.session() as s:
        s.get(Application, aid).job.company = "Example"
    did = work.keep_record(aid, {"answers": []}, {}, "https://example.invalid/job")
    db.set_setting("policy.manual_companies", ["Example"])
    drafts.approve(did)
    with db.session() as s:
        mid = delivery_review.current(s, s.get(Draft, did)).id
    db.set_setting("policy.manual_companies", [])
    with pytest.raises(delivery_review.Conflict, match="manual_only"):
        delivery_review.start_web(aid, mid)


def test_editing_subject_does_not_certify_previous_availability(app_env, monkeypatch):
    from autoapply import config, delivery_review, outbox, mail
    from test_onboarding_delivery import _app, _seen

    config.PROFILE_MD.write_text("## Availability\n- Saturday", encoding="utf8")
    oid = outbox.compose(_app(), kind="application", to="test@example.invalid",
                         subject="Position", body="Available every Saturday")
    config.PROFILE_MD.write_text("## Availability\n- Monday", encoding="utf8")
    assert "profile_changed" in outbox.get(oid)["reasons"]
    monkeypatch.setattr(mail, "send_message", lambda **kwargs: pytest.fail("stale body delivered"))
    for index, updates in enumerate(({"subject": "Updated"}, {"to": "new@example.invalid"},
                                     {"body": "Hello. Available every Saturday"})):
        outbox.edit(oid, updates, seen=_seen(oid, f"edit-{index}"))
        assert "profile_changed" in outbox.get(oid)["reasons"]
        with pytest.raises(delivery_review.Conflict, match="profile_changed"):
            outbox.send(oid, seen=_seen(oid, f"send-{index}"))
    updated = outbox.edit(oid, {"body": "Available on Monday"}, seen=_seen(oid, "new-body"))
    assert not updated["can_act"] and "profile_changed" in updated["reasons"]
    profile = outbox.get(oid)["profile_review"]
    assert "Monday" in profile["text"]
    updated = outbox.edit(oid, {"profile_reviewed": True, "profile_digest": profile["digest"]},
                          seen=_seen(oid, "reconcile"))
    assert updated["can_act"]


def test_budget_and_handoff_resume_preserve_the_selection_and_grant(app_env):
    from autoapply.api.main import _resume_application
    from autoapply.models import Application
    from test_onboarding_delivery import _app

    aid = _app()
    with db.session() as s:
        jid = s.get(Application, aid).job_id
        s.add(Task(kind="apply", status="failed", ref=f"job:{jid}",
                   payload={"job_id": jid, "input_id": 29, "consent_ids": {"web": -1}, "browser_backend": "playwright"}))
    tid = _resume_application(jid, 20, instructions="Original only")
    with db.session() as s:
        pending = s.get(Task, tid).payload
        assert pending["input_id"] == 29 and pending["consent_ids"] == {"web": -1}
        assert pending["browser_backend"] == "playwright" and pending["instructions"] == "Original only"
