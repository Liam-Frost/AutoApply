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
