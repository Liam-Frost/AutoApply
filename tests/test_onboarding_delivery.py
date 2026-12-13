"""Synthetic uploads and a mailbox probe, including ambiguous completion and cross-channel races."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from docx import Document as Word

from autoapply import consents, db, delivery_review as review, drafts, lifecycle, mail, material_versions, outbox
from autoapply.agent import run, work
from autoapply.models import UNKNOWN, Application, DeliveryAttempt, Document, Draft, Job, Outgoing, RequestReceipt


def _app():
    with db.session() as s:
        j = Job(source="manual", source_id="sample", title="Position", apply_url="https://example.invalid/job", online=1)
        s.add(j)
        s.flush()
        a = Application(job_id=j.id, status="draft_ready")
        s.add(a)
        s.flush()
        return a.id


def _doc(path, words="A verified document"):
    doc = Word()
    doc.add_paragraph(words)
    doc.save(path)
    with db.session() as s:
        d = Document(name=path.name, path=str(path), active=1, kind="resume_site")
        s.add(d)
        v = material_versions.ensure(s, d)
        return d.id, v.id


def _record(aid, path=None):
    listed = [{"file": path.name, "field": "Resume"}] if path else []
    did = work.keep_record(aid, {"files": listed}, {path.name: str(path)} if path else {}, "https://example.invalid/job")
    drafts.approve(did)
    with db.session() as s:
        return review.require_approved(s, s.get(Draft, did)).id


def _email(aid, path=None):
    return outbox.compose(aid, kind="application", to="intake@example.invalid", subject="Application", body="Attached.",
                          attachments=[{"name": path.name, "path": str(path)}] if path else [])


def _seen(oid, request_id="send"):
    o = outbox.get(oid)
    return {"request_id": request_id, "manifest_id": o["manifest_id"], "digest": o["digest"], "expected_revision": o["revision"]}


def _grant(action, value):
    consents.choose(action, {"request_id": f"{action}-{value}", "choice": value, "expected_revision": consents.revision(action)})


@pytest.mark.parametrize("channel", ["web", "mail"])
def test_owner_restart_blocks_interrupted_delivery(app_env, channel):
    aid = _app()
    if channel == "web":
        review.start_web(aid, _record(aid))
    else:
        oid = _email(aid)
        seen = _seen(oid)
        with db.session() as s:
            row = s.get(Outgoing, oid)
            scope = f"mail:{oid}:send"
            review.request(s, scope, seen, "user")
            rid = review.reserve(s, review.current(s, row), "mail")
            row.status = "sending"
            receipt = s.query(RequestReceipt).filter_by(scope=scope).one()
            receipt.result_ref, receipt.status = str(rid), "sending"
    assert review.recover_attempts() == 1
    assert review.recover_attempts() == 0
    with db.session() as s:
        assert s.get(Application, aid).status == UNKNOWN
        assert s.query(DeliveryAttempt).one().state == "unknown"
    if channel == "mail":
        with pytest.raises(review.Conflict, match="outcome_unknown"):
            outbox.send(oid, seen=seen)
    with pytest.raises(review.Conflict, match="outcome_unknown"):
        _email(aid)


@pytest.mark.parametrize("stage", ["profile", "original", "send", "lookup_after_send"])
def test_reply_preparation_failures_remain_retryable_but_delivery_loss_does_not(app_env, monkeypatch, stage):
    from types import SimpleNamespace

    oid = outbox.compose(_app(), kind="reply", to="inbox@example.invalid", subject="Schedule", body="June.",
                         in_reply_to="incoming")
    calls = []

    def operation(name, result):
        def execute():
            calls.append(name)
            if name == "lookup_after_send":
                raise mail.MailNotConfigured("No access during lookup")
            if name == stage or name == "send" and stage == "lookup_after_send":
                raise TimeoutError()
            return result
        return SimpleNamespace(execute=execute)

    service = SimpleNamespace(users=lambda: service, messages=lambda: service,
                              getProfile=lambda **kw: operation("profile", {"emailAddress": "me@example.invalid"}),
                              send=lambda **kw: operation("send", {"id": "delivered"}),
                              list=lambda **kw: operation("lookup_after_send" if stage == "lookup_after_send" else "lookup", {}))
    monkeypatch.setattr(mail, "can_send", lambda: True)
    monkeypatch.setattr(mail.time, "sleep", lambda _: None)
    monkeypatch.setattr(mail, "_service", lambda: service)
    monkeypatch.setattr(mail, "original", lambda _: operation("original", {"thread_id": "test"}).execute())
    first = _seen(oid, "reply")
    if stage in ("profile", "original"):
        with pytest.raises(outbox.NotNow):
            outbox.send(oid, seen=first)
        assert calls.count("send") == 0
        with db.session() as s:
            assert s.query(DeliveryAttempt).one().state == "not_sent"
        assert outbox.get(oid)["can_act"]
        stage = "recovered"
        assert outbox.send(oid, seen=_seen(oid, "retry"))["status"] == "sent"
    else:
        with pytest.raises(review.Conflict, match="outcome_unknown"):
            outbox.send(oid, seen=first)
        with pytest.raises(review.Conflict, match="outcome_unknown"):
            outbox.send(oid, seen=_seen(oid, "retry"))
        with db.session() as s:
            assert s.query(DeliveryAttempt).one().state == "unknown"
    assert calls.count("send") == 1


@pytest.mark.parametrize("interrupted", [True, False])
def test_web_confirmation_and_attempt_commit_together(app_env, monkeypatch, tmp_path, interrupted):
    aid = _app()
    mid = _record(aid)
    reservation = review.start_web(aid, mid)
    with db.session() as s:
        jid = s.get(Application, aid).job_id
    confirmation = {"url": "https://example.invalid/done", "words": "Received", "ties_to_posting": "Position"}
    result = run.Result("submitted", {"confirmation": confirmation})

    def settle():
        work.settle(aid, jid, "Position", "test", "send", result, tmp_path, attempt_id=reservation)

    if interrupted:
        def stop(*args, **kwargs):
            raise RuntimeError("interrupted before recording evidence")

        with monkeypatch.context() as patch:
            patch.setattr(lifecycle, "move", stop)
            with pytest.raises(RuntimeError, match="interrupted"):
                settle()
        assert review.recover_attempts() == 1
        with db.session() as s:
            assert s.get(Application, aid).status == UNKNOWN
            assert s.query(DeliveryAttempt).one().state == "unknown"
        with pytest.raises(review.Conflict, match="outcome_unknown"):
            review.start_web(aid, mid)
    else:
        settle()
        assert review.recover_attempts() == 0
        with db.session() as s:
            app = s.get(Application, aid)
            assert app.status == "submitted" and app.evidence["url"] == confirmation["url"]
            attempt = s.query(DeliveryAttempt).one()
            assert attempt.state == "sent" and attempt.evidence_ref == review.digest(confirmation)


def test_history_answer_stays_dependent_on_the_whole_profile(app_env):
    from autoapply import knowledge

    knowledge.write("profile", "- Start: June\n")
    aid = _app()
    answers = [{"question": "All employment", "entered": "Example", "from": "Employer list", "complete_history": True}]
    did = work.keep_record(aid, {"answers": answers}, {}, "")
    assert drafts.get(did)["answers"][0]["complete_history"] is True
    knowledge.write("profile", "- Start: June\n- Other employer: Example two\n")
    assert not drafts.get(did)["can_act"]


def test_verified_unsent_mail_does_not_start_a_web_application(app_env):
    from autoapply.models import Task

    aid = _app()
    oid = _email(aid)
    with db.session() as s:
        m = review.current(s, s.get(Outgoing, oid))
        reservation = review.reserve(s, m, "mail")
        mid = m.id
        assert reservation
    review.recover_attempts()
    with db.session() as s:
        app = s.get(Application, aid)
        seen = {**review.resolution(s, app), "request_id": "not-sent", "not_submitted": True}
        review.resolve_unknown(s, aid, seen=seen)
        lifecycle.move(app, "recon", source="user", not_sent=True)
        assert work.resume_verified(s, app, mid, 30) == 0
        assert not s.query(Task).filter_by(kind="apply", status="queued").count()


def test_web_report_requires_the_address_of_the_confirmation_page(app_env, tmp_path):
    from types import SimpleNamespace
    from autoapply.agent.hands import Hands

    desk = run.Desk(tmp_path, Hands(SimpleNamespace(url="https://example.invalid")), site="test", mode="auto")
    with pytest.raises(ValueError, match="confirmation"):
        desk.report("submitted", "Sent", confirmation={"words": "Received", "ties_to_posting": "Position"})
    assert desk.reported is None


def test_settle_pins_files_from_this_run_even_if_library_now_has_same_name(app_env, tmp_path):
    aid = _app()
    with db.session() as s:
        jid = s.get(Application, aid).job_id
    path = tmp_path / "resume.docx"
    _, vid = _doc(path)
    newer = tmp_path / "other"
    newer.mkdir()
    _doc(newer / path.name, "Another résumé")
    result = run.Result("ready", {"files": [{"file": path.name, "field": "Resume"}]})
    settled = work.settle(aid, jid, "Position", "test", "prepare", result, tmp_path, used_files={path.name: str(path)})
    with db.session() as s:
        manifest = review.current(s, s.get(Draft, settled["draft_id"]))
        assert manifest.items_json[0]["version_id"] == vid


def test_old_negative_confirmation_cannot_release_a_later_attempt_of_same_manifest(app_env):
    aid = _app()
    mid = _record(aid)
    review.start_web(aid, mid)
    review.recover_attempts()
    with db.session() as s:
        app = s.get(Application, aid)
        first = review.resolution(s, app)
        review.resolve_unknown(s, aid, seen={**first, "request_id": "confirmed-first", "not_submitted": True})
        lifecycle.move(app, "approved", source="user", not_sent=True)
    review.start_web(aid, mid)
    review.recover_attempts()
    with pytest.raises(review.Conflict, match="version_changed"), db.session() as s:
        review.resolve_unknown(s, aid, seen={**first, "request_id": "late", "not_submitted": True})
    with db.session() as s:
        assert s.get(Application, aid).status == UNKNOWN
        assert s.query(DeliveryAttempt).filter_by(state="unknown").one().attempt == 2


def test_unverified_legacy_outcome_requires_explicit_confirmation(app_env):
    aid = _app()
    with db.session() as s:
        s.get(Application, aid).status = UNKNOWN
    with db.session() as s:
        seen = {**review.resolution(s, s.get(Application, aid)), "request_id": "legacy"}
        with pytest.raises(review.Conflict, match="confirmation_required"):
            review.resolve_unknown(s, aid, seen=seen)
        review.resolve_unknown(s, aid, seen={**seen, "not_submitted": True})
        assert not s.query(DeliveryAttempt).count()


def test_confirmation_endpoint_rejects_bare_and_stale_requests(app_env):
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    aid = _app()
    review.start_web(aid, _record(aid))
    review.recover_attempts()
    client = TestClient(app)
    url = f"/api/applications/{aid}"
    seen = client.get(url).json()["seen"]
    endpoint = url + "/not-submitted"
    assert client.post(endpoint, json={}).status_code == 428
    request = {**seen, "request_id": "confirm-attempt", "not_submitted": True}
    assert client.post(endpoint, json={**request, "digest": "earlier"}).status_code == 409
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().state == "unknown"
        assert s.get(Application, aid).status == UNKNOWN
    response = client.post(endpoint, json=request)
    assert response.status_code == 200 and response.json()["task_id"]
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().state == "not_sent"
        assert s.get(Application, aid).status == "approved"


def test_same_name_after_approval_uses_first_bytes_and_checks_actual_upload(app_env, tmp_path):
    original = tmp_path / "resume.docx"
    _, vid = _doc(original)
    aid = _app()
    mid = _record(aid, original)
    saved = original.read_bytes()
    other = tmp_path / "another"
    other.mkdir()
    _doc(other / original.name, "A replacement with identical filename")
    with db.session() as s:
        manifest = s.get(review.ApplicationManifest, mid)
        files = review.files(s, manifest)
        assert manifest.items_json[0]["version_id"] == vid
    snapshot = run.snapshot_upload(tmp_path / "browser", files[original.name])
    assert Path(review.upload(mid, original.name, snapshot)).read_bytes() == saved
    with pytest.raises(review.Conflict, match="unverified_attachment"):
        review.start_web(aid, mid, uploaded={})
    with pytest.raises(review.Conflict, match="material_changed"):
        review.start_web(aid, mid, uploaded={original.name: str(other / original.name)})
    tid = review.start_web(aid, mid, uploaded={original.name: snapshot})
    with db.session() as s:
        review.finish(s, tid, "unknown")
    db.reset_engine()
    with pytest.raises(review.Conflict, match="outcome_unknown"):
        review.start_web(aid, mid, uploaded={original.name: snapshot})


def test_revocation_blocks_upload_and_delivery_and_disk_mutation_cannot_replace_a_file(app_env, tmp_path):
    cv = tmp_path / "resume.docx"
    did, _ = _doc(cv)
    aid = _app()
    mid = _record(aid, cv)
    oid = _email(aid, cv)
    first = cv.read_bytes()
    cv.write_bytes(b"replacement")
    with pytest.raises(review.Conflict, match="material_changed"):
        review.upload(mid, cv.name, str(cv))
    with pytest.raises(review.Conflict, match="material_changed"):
        outbox.send(oid)
    cv.write_bytes(first)
    with db.session() as s:
        material_versions.update(s, s.get(Document, did), {"state": "revoked"})
    with pytest.raises(review.Conflict, match="material_revoked"):
        review.start_web(aid, mid, uploaded={cv.name: str(cv)})
    with pytest.raises(review.Conflict, match="material_revoked"):
        outbox.send(oid)
    with db.session() as s:
        assert s.query(DeliveryAttempt).count() == 0


def test_mail_replacement_and_stale_recipient_are_not_accepted(app_env, monkeypatch, tmp_path):
    aid = _app()
    cv = tmp_path / "resume.docx"
    _doc(cv)
    saved = cv.read_bytes()
    oid = _email(aid, cv)
    initial = _seen(oid, "edit")
    outbox.edit(oid, {"to": "changed@example.invalid"}, seen=initial)
    with pytest.raises(review.Conflict, match="version_changed"):
        outbox.attachment(oid, cv.name, seen=initial)
    with pytest.raises(review.Conflict, match="version_changed"):
        outbox.send(oid, seen=initial)
    current = _seen(oid)
    accepted = []

    def delayed(**kw):
        kw["before_send"]()
        cv.write_bytes(b"replaced after final validation")
        a = kw["attachments"][0]
        accepted.append((kw["to"], a["name"], a["data"], Path(a["path"]).read_bytes()))
        return {"id": "fake-confirmation"}

    monkeypatch.setattr(mail, "send_message", delayed)
    assert outbox.send(oid, seen=current)["status"] == "sent"
    outbox.send(oid, seen=current)
    assert accepted == [("changed@example.invalid", cv.name, saved, saved)]
    assert outbox.attachment(oid, cv.name, seen=current) == saved
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().state == "sent"
        assert s.get(Application, aid).evidence["mail"]["message_id"] == "fake-confirmation"


def test_mail_endpoint_uses_reviewed_version_for_download_and_send(app_env, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    cv = tmp_path / "resume.docx"
    _doc(cv)
    original = cv.read_bytes()
    aid = _app()
    oid = _email(aid, cv)
    client = TestClient(app)
    url = f"/api/mail/out/{oid}"
    link = f"{url}/attachment/{cv.name}"
    outgoing = []

    def deliver(**kwargs):
        kwargs["before_send"]()
        outgoing.append((kwargs["to"], kwargs["attachments"][0]["data"]))
        return {"id": "synthetic"}

    monkeypatch.setattr(mail, "send_message", deliver)
    monkeypatch.setattr(mail, "can_send", lambda: True)
    stale = _seen(oid, "first")
    assert client.post(url + "/send", json={}).status_code == 428
    assert client.get(link).status_code == 428
    assert client.get(link, params=stale).content == original
    assert client.patch(url, json={**stale, "to": "new@example.invalid"}).status_code == 200
    assert client.get(link, params=stale).status_code == 409
    assert client.post(url + "/send", json=stale).status_code == 409 and not outgoing
    current = _seen(oid, "second")
    assert client.post(url + "/send", json=current).status_code == 200
    assert client.post(url + "/send", json=current).status_code == 200
    assert outgoing == [("new@example.invalid", original)]
    cv.write_bytes(b"not the reviewed copy")
    assert client.get(link, params=current).content == original
    shown = client.get(f"/api/applications/{aid}").json()["materials"][0]
    assert shown["outgoing_id"] == oid and shown["reference"]["manifest_id"] == current["manifest_id"]


def test_web_and_email_are_mutually_exclusive_during_a_network_call(app_env, monkeypatch):
    aid = _app()
    mid, oid = _record(aid), _email(aid)
    request = _seen(oid)
    entered, release = Event(), Event()

    def delayed(**kw):
        entered.set()
        assert release.wait(10)
        return {"id": "receipt"}

    monkeypatch.setattr(mail, "send_message", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(outbox.send, oid, seen=request)
        try:
            assert entered.wait(10)
            with pytest.raises(review.Conflict, match="sending"):
                review.start_web(aid, mid)
            with pytest.raises(review.Conflict, match="sending"):
                outbox.send(oid, seen=request)
        finally:
            release.set()
        assert result.result()["status"] == "sent"
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().channel == "mail"


@pytest.mark.parametrize("outcome", ["lost", "no_id"])
def test_mail_without_confirmation_is_never_automatically_retried(app_env, monkeypatch, outcome):
    aid = _app()
    oid = _email(aid)
    accepted = []

    def unknown(**kw):
        accepted.append(kw["subject"])
        if outcome == "lost":
            raise TimeoutError()
        return {"id": ""}

    monkeypatch.setattr(mail, "send_message", unknown)
    request = _seen(oid)
    with pytest.raises(review.Conflict, match="outcome_unknown"):
        outbox.send(oid, seen=request)
    db.reset_engine()
    with pytest.raises(review.Conflict, match="outcome_unknown"):
        outbox.send(oid, seen=request)
    with pytest.raises(review.Conflict, match="outcome_unknown"):
        outbox.send(oid, seen=_seen(oid, "retry"))
    assert accepted == ["Application"]
    with db.session() as s:
        assert s.get(Application, aid).status == UNKNOWN
        assert s.query(DeliveryAttempt).one().state == "unknown"


def test_mail_rechecks_permission_after_mailbox_preparation(app_env, monkeypatch):
    _grant("web", "auto")
    _grant("mail", "auto")
    oid = _email(_app())
    sent = []

    def revoked(**kw):
        _grant("mail", "review")
        kw["before_send"]()
        sent.append(True)
        return {"id": "unexpected"}

    monkeypatch.setattr(mail, "send_message", revoked)
    with pytest.raises(review.Conflict, match="consent_changed"):
        outbox.send(oid, by="auto")
    assert not sent
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().state == "not_sent"


def test_changed_answers_and_extra_gestures_cannot_reuse_a_submission(app_env, tmp_path):
    from types import SimpleNamespace
    from autoapply import llm
    from autoapply.agent.hands import Hands

    aid = _app()
    answers = [{"question": "Start", "entered": "June", "from": "Profile"}]
    did = work.keep_record(aid, {"answers": answers}, {}, "")
    drafts.approve(did)
    with db.session() as s:
        mid = review.require_approved(s, s.get(Draft, did)).id
    gestures = []

    def before(desk):
        assert desk.reported["answers"] == answers
        review.start_web(aid, mid, uploaded=desk.hands.uploaded)

    def browser():
        hands = Hands(SimpleNamespace(url="https://example.invalid"))
        hands.manifest_id = mid
        desk = run.Desk(tmp_path, hands, site="test", mode="send")
        desk.before_send = before
        return desk, desk.guard([llm.Tool("click", "", {}, lambda: gestures.append(1))])[0].fn

    blocked, click = browser()
    with pytest.raises(review.Conflict, match="answer_changed"):
        blocked.sending("Submit", [{**answers[0], "entered": "May"}], [])
    with pytest.raises(RuntimeError, match="verify"):
        click()
    current, click = browser()
    current.sending("Submit", answers, [])
    click()
    with pytest.raises(RuntimeError, match="verify"):
        click()
    assert gestures == [1]


def test_source_permission_is_rechecked_for_derivatives(app_env, tmp_path):
    source, output = tmp_path / "original.docx", tmp_path / "derived.docx"
    source_doc, source_version = _doc(source)
    derivative, _ = _doc(output, "A prepared derivative")
    aid = _app()
    with db.session() as s:
        s.get(Document, derivative).meta = {"source_version_ids": [source_version]}
        job = s.get(Application, aid).job_id
    snapshot = run.snapshot_upload(tmp_path, str(output))
    assert review.prepare_upload(job, output.name, str(output), snapshot) == snapshot
    mid, oid = _record(aid, output), _email(aid, output)
    with db.session() as s:
        material_versions.update(s, s.get(Document, source_doc), {"state": "revoked"})
    with pytest.raises(review.Conflict, match="material_revoked"):
        review.upload(mid, output.name, snapshot)
    with pytest.raises(review.Conflict, match="material_revoked"):
        review.prepare_upload(job, output.name, str(output), snapshot)
    with pytest.raises(review.Conflict, match="material_revoked"):
        outbox.send(oid)


def test_recheck_between_reservation_and_click_blocks_a_revoked_version(app_env, tmp_path):
    path = tmp_path / "resume.docx"
    document_id, _ = _doc(path)
    aid = _app()
    mid = _record(aid, path)
    reservation = review.start_web(aid, mid, uploaded={path.name: str(path)})
    with db.session() as s:
        review.verify_attempt(s, reservation)
        material_versions.update(s, s.get(Document, document_id), {"state": "revoked"})
    with db.session() as s, pytest.raises(review.Conflict, match="material_revoked"):
        review.verify_attempt(s, reservation)


def test_guard_can_read_confirmation_after_the_last_click_even_when_access_changes(app_env, tmp_path):
    from types import SimpleNamespace
    from autoapply import llm
    from autoapply.agent.hands import Hands

    desk = run.Desk(tmp_path, Hands(SimpleNamespace(url="https://example.invalid")), site="test", mode="auto")
    desk.before_send = lambda desk: None
    desk.sending("Submit", [], [])
    click, read = desk.guard([llm.Tool("click", "", {}, lambda: ""), llm.Tool("read", "", {}, lambda: "Confirmed")])
    click.fn()

    def revoked():
        raise review.Conflict("consent_changed")

    desk.check_access = revoked
    assert read.fn() == "Confirmed"
    with pytest.raises(review.Conflict, match="consent_changed"):
        click.fn()


@pytest.mark.parametrize("outcome,state", [("submitted", "sent"), ("ready", "not_sent"), ("cannot", "unknown")])
def test_site_evidence_settles_only_the_attempt_it_verifies(app_env, tmp_path, outcome, state):
    aid = _app()
    mid = _record(aid)
    review.start_web(aid, mid)
    review.recover_attempts()
    with db.session() as s:
        job = s.get(Application, aid).job_id
    url = "https://example.invalid/job"
    record = {"url": url, "confirmation": {"url": url, "words": "Confirmed", "ties_to_posting": "position"}} if outcome == "submitted" else {
        "not_sent": "The application is listed under drafts.", "url": url}
    work.settle(aid, job, "Position", "example.invalid", "verify", run.Result(outcome, record), tmp_path)
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().state == state


def test_concurrent_approval_replays_same_nonzero_task(app_env):
    from autoapply.models import Task

    aid = _app()
    did = work.keep_record(aid, {"answers": []}, {}, "")
    with db.session() as s:
        seen = {**review.reference(review.latest(s, s.get(Draft, did))), "request_id": "same-approval"}
    with ThreadPoolExecutor(2) as pool:
        first, second = list(pool.map(lambda _: drafts.approve(did, seen=seen), range(2)))
    assert first == second and first > 0
    with db.session() as s:
        assert s.query(Task).filter_by(kind="apply").one().id == first


@pytest.mark.parametrize("prior_key,prior_input", [(None, None), ("current", 3), ("earlier", 4)])
def test_selected_input_does_not_reuse_another_letter_or_switch_resume(app_env, tmp_path, monkeypatch, prior_key, prior_input):
    from types import SimpleNamespace
    from autoapply import material_inputs, materials, tasks
    from autoapply.agent.hands import Hands

    aid = _app()
    with db.session() as s:
        job = s.get(Application, aid).job_id
    requests = []
    monkeypatch.setattr(material_inputs, "active_input", lambda: 4)
    monkeypatch.setattr(materials, "letter_request_key", lambda job, text, *, input_id: "current" if input_id == 4 else "wrong")
    monkeypatch.setattr(materials, "existing_cover_letter", lambda job: {
        "name": "letter.pdf", "path": "previous.pdf", "input_id": prior_input, "request_key": prior_key})
    monkeypatch.setattr(tasks, "enqueue", lambda kind, **kw: requests.append(kw["payload"]) or 1)
    hands = Hands(SimpleNamespace(url="https://example.invalid"))
    desk = run.Desk(tmp_path, hands, site="test", mode="prepare", job_id=job)
    desk.cover_letter("Use a formal tone.")
    assert requests == [{"job_id": job, "request_key": "current", "instructions": "Use a formal tone.", "input_id": 4}]
    assert "letter.pdf" not in hands.files
    assert "Keep the selected" in desk.tailor_resume()


def _reply_card(aid):
    from autoapply.models import Todo

    with db.session() as s:
        todo = Todo(kind="followup", payload={"application_id": aid, "message_id": "incoming"})
        s.add(todo)
        s.flush()
        return todo.id


def _reply_probes(monkeypatch):
    from autoapply import llm

    prompts = []
    monkeypatch.setattr(mail, "original", lambda mid: {"from": "inbox@example.invalid", "reply_to": "",
                                                      "subject": "What can you share?", "body": "Any projects?"})
    monkeypatch.setattr(llm, "json", lambda prompt, *args, **kwargs: prompts.append(prompt) or
                        {"subject": "Re: Projects", "body": "Reply.", "missing": []})
    return prompts


def _project_answer(app_env, scope):
    from autoapply import fact_review

    aid = _app()
    source = app_env / "evidence.md"
    source.write_text("## Projects\n### Project\n- Verified project contribution", encoding="utf-8")
    with db.session() as s:
        doc = Document(kind="source", name=source.name, path=str(source))
        s.add(doc)
        material_versions.update(s, doc, {"channels": ["web"] if scope == "web" else ["web", "mail"]})
        snap = fact_review._snapshot(s)
        fact_review.review(s, {"expected_revision": snap["revision"],
                               "items": [{**row, "scope": "applications"} for row in snap["items"]]})
    answers = [{"question": "Question with private text", "entered": "Verified project contribution"},
               {"question": "Other", "entered": "Unmapped historical free text"}]
    did = work.keep_record(aid, {"answers": answers}, {}, "")
    drafts.approve(did)
    return aid


def _revoke_project():
    from autoapply import fact_review

    with db.session() as s:
        snap = fact_review._snapshot(s)
        fact_review.review(s, {"expected_revision": snap["revision"],
                               "items": [{**row, "scope": "revoke"} for row in snap["items"]]})


@pytest.mark.parametrize("scope", ["web", "revoked", "allowed"])
def test_reply_never_imports_unapproved_historical_answers(app_env, monkeypatch, scope):
    aid = _project_answer(app_env, scope)
    if scope == "revoked":
        _revoke_project()
    prompts = _reply_probes(monkeypatch)
    assert not outbox.draft_reply(_reply_card(aid))["sent"]
    assert len(prompts) == 1
    assert "Unmapped historical free text" not in prompts[0] and "Question with private text" not in prompts[0]
    assert ("Verified project contribution" in prompts[0]) == (scope == "allowed")
    assert ("# What they answered" in prompts[0]) == (scope == "allowed")


def test_unknown_automatic_reply_blocks_new_generation_and_delivery(app_env, monkeypatch):
    prompts = _reply_probes(monkeypatch)
    todo = _reply_card(_app())
    _grant("mail", "auto")
    received = []

    def lost(**what):
        what["before_send"]()
        received.append(what["subject"])
        raise TimeoutError()

    monkeypatch.setattr(mail, "can_send", lambda: True)
    monkeypatch.setattr(mail, "send_message", lost)
    for _ in range(2):
        with pytest.raises(review.Conflict, match="outcome_unknown"):
            outbox.draft_reply(todo)
    assert len(prompts) == len(received) == 1
    with db.session() as s:
        assert s.query(Outgoing).one().status == "failed"
        assert s.query(DeliveryAttempt).one().state == "unknown"


@pytest.mark.parametrize("during", ["mailbox", "generation"])
def test_reply_rechecks_evidence_after_slow_calls(app_env, monkeypatch, during):
    from autoapply import llm

    todo = _reply_card(_project_answer(app_env, "allowed"))
    prompts = _reply_probes(monkeypatch)
    module, name = (mail, "original") if during == "mailbox" else (llm, "json")
    original = getattr(module, name)

    def revoke_after(*args, **kwargs):
        result = original(*args, **kwargs)
        _revoke_project()
        return result

    monkeypatch.setattr(module, name, revoke_after)
    with pytest.raises(review.Conflict, match="version_changed"):
        outbox.draft_reply(todo)
    assert len(prompts) == (0 if during == "mailbox" else 1)
    with db.session() as s:
        assert not s.query(Outgoing).count()
        assert not s.query(DeliveryAttempt).count()


def test_unknown_reply_has_priority_over_later_evidence_changes(app_env, monkeypatch):
    aid = _project_answer(app_env, "allowed")
    _reply_probes(monkeypatch)
    oid = outbox.draft_reply(_reply_card(aid))["outgoing_id"]

    def lost(**what):
        what["before_send"]()
        raise TimeoutError()

    monkeypatch.setattr(mail, "send_message", lost)
    with pytest.raises(review.Conflict, match="outcome_unknown"):
        outbox.send(oid, seen=_seen(oid))
    _revoke_project()
    with db.session() as s:
        row = s.get(Outgoing, oid)
        with pytest.raises(review.Conflict, match="facts_changed"):
            review.validate(s, row, review.current(s, row))
    shown = outbox.get(oid)
    assert not shown["can_act"] and shown["reasons"][0] == "outcome_unknown"


def test_profile_confirmation_binds_the_saved_mail_and_current_local_profile(app_env, monkeypatch):
    from fastapi.testclient import TestClient
    from autoapply import config, llm
    from autoapply.api.main import app
    from autoapply.models import ManifestReview

    monkeypatch.setattr(llm, "json", lambda *a, **kw: pytest.fail("local review must not call AI"))
    monkeypatch.setattr(mail, "send_message", lambda **kw: pytest.fail("review must not send"))
    config.PROFILE_MD.write_text("## Availability\n- Saturday", encoding="utf8")
    aid = _app()
    oid = outbox.compose(aid, kind="application", to="test@example.invalid", subject="Position", body="Saturday")
    client = TestClient(app)
    url = f"/api/mail/out/{oid}"
    assert "profile_review" not in client.get(url).json()
    config.PROFILE_MD.write_text("## Availability\n- Monday", encoding="utf8")
    shown = client.get(url).json()
    assert "Monday" in shown["profile_review"]["text"]
    assert "profile_review" not in outbox.of_application(aid)[0]
    confirm = {"profile_reviewed": True, "profile_digest": shown["profile_review"]["digest"]}
    request = {**_seen(oid, "confirm"), **confirm}
    assert client.patch(url, json={**request, "body": "Monday"}).status_code == 400
    assert client.patch(url, json={**request, "profile_reviewed": "true"}).status_code == 400
    assert client.patch(url, json={**request, "profile_digest": ""}).status_code == 428
    assert client.patch(url, json={**confirm, "request_id": "noversion"}).status_code == 428
    saved = client.patch(url, json={**_seen(oid, "edit"), "body": "Monday"}).json()
    assert saved["reasons"] == ["profile_changed"] and not saved["can_act"]
    assert client.patch(url, json=request).status_code == 409
    request = {**_seen(oid, "second"), **confirm}
    config.PROFILE_MD.write_text("## Availability\n- Tuesday", encoding="utf8")
    assert client.patch(url, json=request).status_code == 409
    assert client.get(url).json()["manifest_id"] == saved["manifest_id"]

    current = client.patch(url, json={**_seen(oid, "correct"), "body": "Tuesday"}).json()
    request = {**_seen(oid, "third"), "profile_reviewed": True, "profile_digest": current["profile_review"]["digest"]}
    confirmed = client.patch(url, json=request).json()
    assert confirmed["can_act"] and "profile_review" not in confirmed and confirmed["status"] == "draft"
    assert confirmed["body"] == "Tuesday" and confirmed["revision"] == current["revision"] + 1
    assert client.patch(url, json=request).json()["manifest_id"] == confirmed["manifest_id"]
    with db.session() as s:
        event = s.query(ManifestReview).filter_by(action="profile_reviewed").one()
        assert event.actor == "user" and event.manifest_id == confirmed["manifest_id"]
        assert not s.query(DeliveryAttempt).count() and not s.query(ManifestReview).filter_by(action="approved").count()
    config.PROFILE_MD.write_text("## Availability\n- Friday", encoding="utf8")
    assert client.get(url).json()["reasons"] == ["profile_changed"]


@pytest.mark.parametrize("reason", ["material_revoked", "facts_changed", "outcome_unknown", "posting_changed",
                                    "posting_unavailable", "version_changed"])
def test_profile_confirmation_never_clears_other_blocks(app_env, tmp_path, reason):
    from autoapply import config
    from autoapply.models import ManifestReview

    config.PROFILE_MD.write_text("## Availability\n- Saturday", encoding="utf8")
    aid = _project_answer(app_env, "allowed") if reason == "facts_changed" else _app()
    if reason == "posting_unavailable":
        with db.session() as s:
            s.get(Application, aid).job.deadline = "2000-01-01"
    if reason == "material_revoked":
        path = tmp_path / "application.docx"
        did, _ = _doc(path)
        oid = _email(aid, path)
    else:
        oid = _email(aid)
    config.PROFILE_MD.write_text("## Availability\n- Monday", encoding="utf8")
    seen = _seen(oid, "confirm")
    confirmation = {"profile_reviewed": True, "profile_digest": review.digest(config.PROFILE_MD.read_text(encoding="utf8"))}
    if reason == "facts_changed":
        _revoke_project()
    with db.session() as s:
        row = s.get(Outgoing, oid)
        if reason == "material_revoked":
            material_versions.update(s, s.get(Document, did), {"state": "revoked"})
        if reason == "outcome_unknown":
            attempt = review.reserve(s, review.current(s, row), "mail")
            review.finish(s, attempt, "unknown")
        if reason == "posting_changed":
            s.get(Application, aid).job.title = "Changed"
        if reason == "version_changed":
            row.body = "Concurrent edit with an unchanged manifest"
    with pytest.raises(review.Conflict, match=reason):
        outbox.edit(oid, confirmation, seen=seen)
    assert "profile_review" not in outbox.get(oid)
    with db.session() as s:
        assert review.current(s, s.get(Outgoing, oid)).id == seen["manifest_id"]
        assert not s.query(ManifestReview).filter_by(action="profile_reviewed").count()


def test_matching_profile_review_never_restarts_automation_or_a_stale_task(app_env, monkeypatch):
    from fastapi import HTTPException
    from autoapply import config, material_inputs
    from autoapply.models import ManifestReview, MaterialInput, Task

    monkeypatch.setattr(mail, "send_message", lambda **kw: pytest.fail("automatic transport after a manual check"))
    _grant("web", "auto")
    _grant("mail", "auto")
    config.PROFILE_MD.write_text("## Availability\n- Saturday", encoding="utf8")
    oid = _email(_app())
    with db.session() as s:
        old = review.current(s, s.get(Outgoing, oid))
        previous = s.get(MaterialInput, old.input_id)
        task = Task(kind="apply", status="running", attempts=1, payload={"profile_revision": material_inputs.profile_revision()})
        s.add(task)
    config.PROFILE_MD.write_text("## Availability\n- Tuesday", encoding="utf8")
    seen = _seen(oid, "manual-check")
    confirm = {"profile_reviewed": True, "profile_digest": outbox.get(oid)["profile_review"]["digest"]}
    with material_inputs.running(task), pytest.raises(HTTPException) as stale:
        outbox.edit(oid, confirm, seen=seen)
    assert stale.value.status_code == 409 and stale.value.detail == "profile_changed"
    assert outbox.get(oid)["manifest_id"] == old.id
    outbox.edit(oid, confirm, seen=seen)
    with pytest.raises(review.Conflict, match="consent_changed"):
        outbox.send(oid, by="auto")
    with db.session() as s:
        latest = review.current(s, s.get(Outgoing, oid))
        current = s.get(MaterialInput, latest.input_id)
        assert latest.previous_id == old.id and current.consent_ids_json == previous.consent_ids_json
        assert current.constraints_json["profile_digest"] == confirm["profile_digest"]
        assert not s.query(DeliveryAttempt).count() and s.query(ManifestReview).filter_by(action="profile_reviewed").count() == 1


def test_upload_alias_retains_exact_version_and_its_revocation(app_env, tmp_path):
    aid = _app()
    path = tmp_path / "long-resume-name.docx"
    doc_id, vid = _doc(path)
    folder = work.folder_of(aid)
    alias = Path(run.snapshot_upload(folder, str(path), "r.docx"))
    record = {"files": [{"file": path.name, "field": "Resume"}],
              "material_snapshots": [{"name": path.name, "upload": alias.relative_to(folder / run.UPLOADS).as_posix()}]}
    did = work.keep_record(aid, record, {path.name: str(path)}, "https://example.invalid/job")
    with db.session() as s:
        draft = s.get(Draft, did)
        item = review.latest(s, draft).items_json[0]
        assert Path(draft.materials[0]["path"]) == alias
        assert item["version_id"] == vid and item["document_id"] == doc_id
        assert review.data(s, item) == path.read_bytes()
        material_versions.permission(s, vid).state = "revoked"
    with pytest.raises(review.Conflict, match="material_revoked"):
        drafts.approve(did)
    alias.write_bytes(b"wrong upload")
    with pytest.raises(review.Conflict, match="material_changed"):
        work.keep_record(aid, record, {path.name: str(path)}, "https://example.invalid/job")


def test_preflight_and_reservation_fail_together_then_allow_one_confirmed_retry(app_env, monkeypatch):
    from types import SimpleNamespace
    from autoapply.agent import approval
    from autoapply.models import VerificationRecovery

    aid = _app()
    mid = _record(aid)
    with db.session() as s:
        did = s.get(Application, aid).drafts[-1].id
    token = (aid, did, "approved")
    page = SimpleNamespace(url="https://example.invalid/job", evaluate=lambda script: [["New answer", "No", True]])
    previous = work._initial_draft.set(token)
    try:
        with pytest.raises(ValueError, match="required field"):
            review.start_web(aid, mid, preflight=page)
        page.evaluate = lambda script: []
        with monkeypatch.context() as patch:
            def fail(*args):
                raise review.Conflict("outcome_unknown")
            patch.setattr(review, "reserve", fail)
            with pytest.raises(review.Conflict, match="outcome_unknown"):
                review.start_web(aid, mid, preflight=page)
        with db.session() as s:
            assert not s.get(Draft, did).schema["submission_authorization"]["pressed"]
            assert not s.query(DeliveryAttempt).count()
        first = review.start_web(aid, mid, preflight=page)
        approval.reserve(token, {}, page=page)
        review.recover_attempts()
        with db.session() as s:
            app = s.get(Application, aid)
            seen = {**review.resolution(s, app), "request_id": "confirm-first", "not_submitted": True}
            assert work.mode_for(app.status, app.drafts[-1]) == "verify"
            assert s.get(DeliveryAttempt, first).state == "unknown"
        with pytest.raises(review.Conflict, match="outcome_unknown"), db.session() as s:
            s.add(VerificationRecovery(application_id=aid, generation=1, phase="paused", state={}))
            s.flush()
            review.resolve_unknown(s, aid, seen=seen)
        with db.session() as s:
            review.resolve_unknown(s, aid, seen=seen)
            app = s.get(Application, aid)
            lifecycle.move(app, "approved", source="user", not_sent=True)
            assert work.mode_for(app.status, app.drafts[-1]) == "send"
        second = review.start_web(aid, mid, preflight=page)
        assert second != first
        review.recover_attempts()
        with pytest.raises(review.Conflict, match="version_changed"), db.session() as s:
            review.resolve_unknown(s, aid, seen={**seen, "request_id": "late"})
        with db.session() as s:
            assert s.get(Draft, did).schema["submission_authorization"]["pressed"]
            assert s.get(DeliveryAttempt, second).state == "unknown"
    finally:
        work._initial_draft.reset(previous)


@pytest.fixture
def delivery_flow(app_env, monkeypatch):
    from contextlib import nullcontext
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from autoapply import browser, material_inputs, verification_recovery as recovery
    from autoapply.models import Task

    clock = [datetime(2030, 1, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(recovery, "now", lambda: clock[0])
    db.set_setting("agent.keep_window_minutes", 0)
    db.set_setting("browser.nodriver_enabled", True)
    aid = _app()
    work.folder_of(aid).mkdir(parents=True, exist_ok=True)
    mid = _record(aid)
    with db.session() as s:
        app = s.get(Application, aid)
        did = app.drafts[-1].id
        jid = app.job_id
        page = SimpleNamespace(url=app.job.apply_url, evaluate=lambda script: [])
        seen = {**review.reference(review.latest(s, app.drafts[-1])), "request_id": "next"}
    monkeypatch.setattr(browser, "open_page", lambda *args, **kwargs: nullcontext(page))

    def perform(action):
        with db.session() as session:
            task = session.query(Task).filter_by(kind="apply", status="queued").one()
            task.status = "running"
            session.flush()
            session.expunge(task)
        monkeypatch.setattr(run, "apply", action)
        with material_inputs.running(task):
            result = work.work(jid, task_id=task.id)
        with db.session() as session:
            session.get(Task, task.id).status = "done"
        return result

    return SimpleNamespace(clock=clock, aid=aid, did=did, mid=mid, seen=seen, perform=perform)


@pytest.mark.parametrize("signal", ["rejected", "mixed", "wrong_receipt"])
def test_interrupted_delivery_keeps_attempt_and_recovery_together(delivery_flow, signal):
    from datetime import timedelta
    from types import SimpleNamespace
    from autoapply import verification_recovery as recovery
    from autoapply.models import VerificationRecovery, Task

    flow = delivery_flow
    if signal == "wrong_receipt":
        with db.session() as s:
            task = s.query(Task).filter_by(kind="apply").one()
            app = s.get(Application, flow.aid)
            row = VerificationRecovery(application_id=app.id, generation=0, phase="idle", state={})
            s.add(row)
            recovery.transition(s, app, row, "network", owner=task.id, snapshot=recovery.signature(app))

    def site(page, *args, **kwargs):
        assert kwargs["mode"] == "send"
        mid, reserve, check = run._guards.get()
        assert mid == flow.mid
        reserve(SimpleNamespace(hands=SimpleNamespace(uploaded={}, page=page)))
        check()
        if signal == "wrong_receipt":
            url = "https://elsewhere.invalid/done"
            return run.Result("submitted", {"url": url, "confirmation": {
                "words": "Received", "url": url, "ties_to_posting": "Position"}})
        writes = [dict(role="possible_submission", state="finished", reason="verification", status=401,
                       error_code="CAPTCHA_FAILED", retry_after=4500)]
        if signal == "mixed":
            writes.append(dict(role="possible_submission", state="pending"))
        recovery.current.get()["diagnostic"] = dict(click_seen=True, writes=writes)
        return run.Result("needs_you", {})

    result = flow.perform(site)
    with db.session() as s:
        app = s.get(Application, flow.aid)
        attempt = s.query(DeliveryAttempt).one()
        row = s.get(VerificationRecovery, app.id)
        if signal != "rejected":
            assert app.status == UNKNOWN and attempt.state == row.phase == "unknown"
            assert review.resolution(s, app)["manifest_id"] == flow.mid
            assert not recovery.action(app.id, row.generation, "continue")
            return
        assert attempt.state == "not_sent" and result["status"] == row.phase == "rejected"
        assert row.state["due"] == (flow.clock[0] + timedelta(seconds=4500)).isoformat()
        assert app.drafts[-1].schema["submission_authorization"]["pressed"]
        generation = row.generation
    assert not recovery.action(flow.aid, generation, "continue")
    flow.clock[0] += timedelta(seconds=4500)
    assert "skipped" in flow.perform(site)
    assert recovery.action(flow.aid, generation + 1, "continue")
    with db.session() as s:
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert task.payload["manifest_id"] == flow.mid and task.payload["approved_draft"] == flow.did
        assert not s.get(Draft, flow.did).schema["submission_authorization"]["pressed"]


@pytest.mark.parametrize("action", ["comment", "reanswer", "changed_form"])
def test_review_rebuild_uses_only_preparation_and_obeys_recovery_deadline(delivery_flow, action):
    from datetime import timedelta
    from autoapply import verification_recovery as recovery
    from autoapply.models import Task, VerificationRecovery

    flow = delivery_flow
    if action == "changed_form":
        result = flow.perform(lambda *a, **kw: run.Result("needs_you", {"review_change": True}))
        assert result["status"] == "drifted"
        from autoapply.api.main import execute_again
        tid = drafts.execute(flow.did, seen=flow.seen)
        assert execute_again(flow.did, flow.seen) == {"task_id": tid}
    else:
        with db.session() as s:
            app = s.get(Application, flow.aid)
            original = s.query(Task).filter_by(kind="apply", status="queued").one()
            row = VerificationRecovery(application_id=app.id, generation=0, phase="idle", state={})
            s.add(row)
            earliest = flow.clock[0] + timedelta(seconds=3600)
            recovery.transition(s, app, row, "cooldown", 3600, owner=original.id, earliest=earliest.isoformat(),
                                snapshot=recovery.signature(app))
        assert recovery.action(flow.aid, 1, "pause")
        tid = (drafts.comment(flow.did, "Please revise.", seen=flow.seen) if action == "comment"
               else drafts.reanswer(flow.did, seen=flow.seen))
    with db.session() as s:
        task = s.get(Task, tid)
        draft = s.get(Draft, flow.did)
        assert draft.review_status == "pending" and "submission_authorization" not in draft.schema
        assert task.payload["review_only"] and "approved_draft" not in task.payload
        assert task.payload["manifest_id"] == review.latest(s, draft).id
        if action != "changed_form":
            row = s.get(VerificationRecovery, flow.aid)
            assert task.payload["_recovery"] == row.generation
            assert row.state["due"] == earliest.isoformat()
            flow.clock[0] = earliest

    def prepare(*args, **kwargs):
        assert kwargs["mode"] == "prepare"
        return run.Result("ready", {"mode": "prepare", "files": [], "url": "https://example.invalid/job"})

    result = flow.perform(prepare)
    assert result["status"] == "ready" and result["draft_id"] != flow.did
    with db.session() as s:
        assert s.get(Draft, result["draft_id"]).review_status == "pending"
        assert not s.query(DeliveryAttempt).count()


def test_browser_change_consumes_recovery_once_and_preserves_approval(delivery_flow):
    from autoapply import verification_recovery as recovery
    from autoapply.models import Task, VerificationRecovery

    flow = delivery_flow
    with db.session() as s:
        app = s.get(Application, flow.aid)
        original = s.query(Task).filter_by(kind="apply", status="queued").one()
        grants = original.payload["consent_ids"]
        row = VerificationRecovery(application_id=app.id, generation=0, phase="idle", state={})
        s.add(row)
        recovery.transition(s, app, row, "network", owner=original.id, snapshot=recovery.signature(app))
    result = flow.perform(lambda *a, **kw: run.Result("other_browser", {"browser": "playwright"}))
    assert result["status"] == "other_browser"
    with db.session() as s:
        assert s.get(VerificationRecovery, flow.aid).phase == "idle"
        next_task = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert "_recovery" not in next_task.payload and next_task.payload["consent_ids"] == grants
        assert next_task.payload["manifest_id"] == flow.mid
    assert flow.perform(lambda *a, **kw: run.Result("ready", {}))["status"] == "approved"


@pytest.mark.parametrize("nested", [False, True])
def test_only_the_verified_redaction_can_travel_with_its_own_application(app_env, nested):
    import json
    from types import SimpleNamespace
    from autoapply import config
    from test_pdf_redaction import transcript

    aid = _app()
    folder = work.folder_of(aid)
    folder.mkdir(parents=True, exist_ok=True)
    source = config.FILES / "sample.pdf"
    transcript(source)
    with db.session() as s:
        doc = Document(name=source.name, path=str(source), kind="transcript", active=1)
        s.add(doc)
        original = material_versions.ensure(s, doc)
        vid, location = original.id, original.storage_key
        jid = s.get(Application, aid).job_id
    desk = run.Desk(folder, SimpleNamespace(files={source.name: location}), job_id=jid, site="local", mode="prepare")
    fields = ["student_id"]
    info = json.loads(desk.inspect_pdf(source.name, fields, False, True, True))
    assert info["ready"]
    desk.redact_pdf(source.name, info["version"], fields, [h["id"] for h in info["regions"]])
    copy = next((folder / "redacted").glob("*.pdf"))
    if nested:
        desk.make_file("one", [{"file": copy.name}])
        desk.make_file("two", [{"file": "one.pdf", "pages": "1"}])
        copy = folder / run.MADE / "two.pdf"
    stored = run.snapshot_upload(folder, str(copy))
    assert review.prepare_upload(jid, copy.name, str(copy), stored) == stored
    with pytest.raises(review.Conflict, match="material_changed"):
        review.prepare_upload(jid, source.name, location, run.snapshot_upload(folder, location))
    # Byte-identical, user-uploaded scans have no application-local evidence.
    scan = config.FILES / "scan.pdf"
    scan.write_bytes(copy.read_bytes())
    with db.session() as s:
        bare = Document(name=scan.name, path=str(scan), kind="transcript", active=1)
        s.add(bare)
        assert not material_versions.sendable(s, material_versions.ensure(s, bare).id)
    with pytest.raises(review.Conflict, match="unverified_attachment"):
        review.prepare_upload(jid, scan.name, str(scan), run.snapshot_upload(folder, str(scan)))
    mid = _record(aid, copy)
    with db.session() as s:
        draft = s.get(Application, aid).drafts[-1]
        m = review.require_approved(s, draft, mid)
        assert list(review.files(s, m)) == [copy.name]
        item = m.items_json[0]
        assert vid in item["source_version_ids"]
        assert not material_versions.sendable(s, item["version_id"])
        with pytest.raises(review.Conflict, match="unverified_attachment"):
            review._scope(s, item, None, "web", aid + 1)
    assert review.upload(mid, copy.name, stored) == stored
    with db.session() as s:
        material_versions.permission(s, vid).state = "revoked"
    with pytest.raises(review.Conflict, match="material_revoked"):
        review.upload(mid, copy.name, stored)
    with db.session() as s:
        material_versions.permission(s, vid).state = "active"
    desk.inspect_pdf(source.name, ["student_id", "graduation_date"], False, True, True)
    with pytest.raises(review.Conflict, match="material_changed"):
        review.start_web(aid, mid, uploaded={copy.name: stored})


@pytest.mark.parametrize("change,reason", [("role", "material_revoked"), ("new_requirement", "material_changed")])
def test_redaction_of_merged_original_checks_every_source_before_and_after_review(app_env, change, reason):
    import json
    from types import SimpleNamespace
    from autoapply import config
    from test_pdf_redaction import transcript

    aid = _app()
    folder = work.folder_of(aid)
    folder.mkdir(parents=True, exist_ok=True)
    source = config.FILES / "sample.pdf"
    transcript(source)
    with db.session() as s:
        doc = Document(name=source.name, path=str(source), kind="transcript", active=1)
        s.add(doc)
        original = material_versions.ensure(s, doc)
        source_id, location = doc.id, original.storage_key
        jid = s.get(Application, aid).job_id
    desk = run.Desk(folder, SimpleNamespace(files={source.name: location}), job_id=jid, site="local", mode="prepare")
    desk.make_file("combined", [{"file": source.name}])
    fields = ["student_id"]
    info = json.loads(desk.inspect_pdf("combined.pdf", fields, False, True, True))
    desk.redact_pdf("combined.pdf", info["version"], fields, [h["id"] for h in info["regions"]])
    copy = next((folder / "redacted").glob("*.pdf"))
    stored = run.snapshot_upload(folder, str(copy))
    assert review.prepare_upload(jid, copy.name, str(copy), stored) == stored
    mid = _record(aid, copy)
    assert review.upload(mid, copy.name, stored) == stored
    if change == "role":
        with db.session() as s:
            material_versions.update(s, s.get(Document, source_id), {"role": "example"})
    else:
        desk.inspect_pdf(source.name, ["graduation_date"], False, True, True)
    with pytest.raises(review.Conflict, match=reason):
        review.prepare_upload(jid, copy.name, str(copy), stored)
    with pytest.raises(review.Conflict, match=reason):
        review.upload(mid, copy.name, stored)
    with pytest.raises(review.Conflict, match=reason):
        review.start_web(aid, mid, uploaded={copy.name: stored})
    with db.session() as s:
        assert not s.query(DeliveryAttempt).count()


@pytest.mark.parametrize("checkpoint", [True, False])
def test_worker_consumes_recovery_before_model_retry_or_upgrade(delivery_flow, checkpoint, monkeypatch):
    from autoapply import tasks, verification_recovery as recovery
    from autoapply.models import Task, VerificationRecovery

    flow = delivery_flow
    with db.session() as s:
        app = s.get(Application, flow.aid)
        original = s.query(Task).filter_by(kind="apply", status="queued").one()
        row = VerificationRecovery(application_id=app.id, generation=0, phase="idle", state={})
        s.add(row)
        recovery.transition(s, app, row, "network", owner=original.id, snapshot=recovery.signature(app))
        jid = app.job_id

    def invoke(task):
        return work.work(jid, task_id=task.id)

    monkeypatch.setitem(tasks._handlers, "apply", invoke)
    first = run.Result("upgrade_checkpoint") if checkpoint else run.Result(stopped="LLMUnavailable: service offline")
    monkeypatch.setattr(run, "apply", lambda *a, **kw: first)
    with db.session() as s:
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        task.status = "running"
        s.flush()
        s.expunge(task)
    tasks._run_one(task)
    with db.session() as s:
        follow = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert "_recovery" not in follow.payload
        assert follow.payload["manifest_id"] == flow.mid
        assert (follow.id == task.id) if checkpoint else follow.payload["_model_retries"] == 1
    assert flow.perform(lambda *a, **kw: run.Result("ready", {}))["status"] == "approved"


@pytest.mark.parametrize("receipt", ["matched", "mismatched", "absent"])
def test_mail_confirmation_retains_only_compatible_receipts(delivery_flow, receipt):
    from types import SimpleNamespace
    from autoapply import verification_recovery as recovery
    from autoapply.models import Task, VerificationRecovery

    flow = delivery_flow
    if receipt == "mismatched":
        with db.session() as s:
            app = s.get(Application, flow.aid)
            task = s.query(Task).filter_by(kind="apply").one()
            row = VerificationRecovery(application_id=app.id, generation=0, phase="idle", state={})
            s.add(row)
            recovery.transition(s, app, row, "network", owner=task.id, snapshot=recovery.signature(app))
    conf = {"url": "https://example.invalid/success", "words": "Received", "ties_to_posting": "Position"}

    def site(page, *args, **kwargs):
        mid, reserve, check = run._guards.get()
        reserve(SimpleNamespace(hands=SimpleNamespace(uploaded={}, page=page)))
        check()
        lifecycle.move(flow.aid, "confirmed", source="mail", evidence={"mail_id": "confirmation"})
        if receipt == "absent":
            return run.Result("needs_you")
        if receipt == "mismatched":
            return run.Result("submitted", {"confirmation": {**conf, "url": "https://elsewhere.invalid/done"}})
        return run.Result("submitted", {"confirmation": conf})

    assert flow.perform(site) == {"already_applied": True}
    with db.session() as s:
        app = s.get(Application, flow.aid)
        assert app.status == "confirmed"
        assert app.evidence["mail_id"] == "confirmation"
        attempt = s.query(DeliveryAttempt).one()
        assert attempt.state == "sent"
        if receipt == "matched":
            assert app.evidence["url"] == conf["url"] and attempt.evidence_ref == review.digest(conf)
        else:
            assert "url" not in app.evidence and attempt.evidence_ref == "already_confirmed"
    assert review.recover_attempts() == 0


@pytest.mark.parametrize("approved", [True, False])
def test_retry_with_shorter_upload_name_rechecks_revocation(app_env, tmp_path, monkeypatch, approved):
    from autoapply.agent import upload_recovery
    from autoapply.agent.hands import Hands

    aid = _app()
    target = tmp_path / ("Resume" + "x" * 45 + ".docx")
    document_id, _ = _doc(target)
    hands = Hands(object(), files={target.name: str(target)})
    if approved:
        hands.manifest_id = _record(aid, target)
    with db.session() as s:
        hands.job_id = s.get(Application, aid).job_id
    hands.snapshot_upload = lambda path, alias="": run.snapshot_upload(tmp_path, path, alias)
    sent = []

    def upload(at, path):
        sent.append(path)
        with db.session() as s:
            material_versions.update(s, s.get(Document, document_id), {"state": "revoked"})

    monkeypatch.setattr(hands, "_give_file", upload)
    monkeypatch.setattr(hands, "_at", lambda *a: {"ref": "1"})
    monkeypatch.setattr(hands, "_pages", lambda: [])
    monkeypatch.setattr(hands, "_settle", lambda *a: "")
    monkeypatch.setattr(upload_recovery, "listen", lambda *a: lambda: None)
    monkeypatch.setattr(upload_recovery, "attachment_state", lambda *a, **kw: {"occupied": False, "pending": False})
    monkeypatch.setattr(upload_recovery, "name_limit", lambda *a: 44)
    with pytest.raises(review.Conflict, match="material_revoked"):
        hands.upload(target.name, "1")
    assert len(sent) == 1 and not hands.uploaded
