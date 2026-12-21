"""Synthetic recruiting decisions spanning both triage formats and the actual entry points."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from autoapply import applications, db, lifecycle, mail, mail_outcomes as outcomes, mail_recruitment, mailbox, notify
from autoapply.models import Application, ApplicationEvent, Job, MailEvent, RecruitmentRound, Todo

AT = datetime(2031, 4, 20, 12, tzinfo=timezone.utc)
TITLE = "Prototype Systems Designer"
COMPANY = "Fictional Robotics"
SUBJECT = "Update on your application for " + TITLE
REJECTION = "After review we will not be proceeding with your application for this role."
SUMMARY = "The employer declined this application."


def fields(**extra):
    return {"category": "rejection", "company": COMPANY, "job_title": TITLE, "summary": SUMMARY, **extra}


def record(s, status="submitted", *, title=TITLE, ref="fixture", submitted=True):
    app = Application(job=Job(source="manual", source_id=ref, company=COMPANY, title=title),
                      status=status, created_at=AT - timedelta(days=20), last_event="Existing progress",
                      submitted_at=AT - timedelta(days=10) if submitted else None)
    s.add(app)
    s.flush()
    return app


def stored(app, *, quote=REJECTION, mid="example", disposition="review", **extra):
    signal = dict(kind="outcome", round_type="", outcome="failed", evidence=quote,
                  disposition=disposition, reason="unidentified_round", **extra)
    return MailEvent(message_id=mid, received_at=AT, subject=SUBJECT, application_id=app.id if app else None,
                     category="rejection", summary=SUMMARY, recruitment_signal=signal, linked_by="user" if app else "")


def inbox(monkeypatch, body=REJECTION, *, triage=None, mid="message"):
    message = mailbox.Message(mid, "staff@example.invalid", SUBJECT, body, AT)
    monkeypatch.setattr(mailbox, "fetch", lambda *a, **kw: [message])
    monkeypatch.setattr(mail, "triage", lambda *a, **kw: triage or fields())
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **kw: sent.append(a))
    return sent


@pytest.mark.parametrize("quote", [
    REJECTION,
    "We regret to inform you that we have decided not to proceed with your application.",
    "You have not been selected for further consideration.",
    "You have not been selected to move forward in our recruitment process.",
    "Nous avons décidé de ne pas retenir votre candidature.",
    "Votre candidature n’a malheureusement pas été retenue.",
    "感谢您的申请。很遗憾，您未能进入下一轮。",
    "You have not been selected to interview for this position.",
    "You have not been selected to move forward to the next stage. Your profile will remain in our talent pool.",
    "We have decided to pursue other candidates. Your portfolio was impressive.",
    "The team has decided to move forward with other qualified candidates. Feedback is welcome.",
    "Votre candidature n’a pas été retenue. Nous conserverons votre dossier.",
    "Vous n'avez pas été sélectionné pour passer à l’étape suivante.",
    "很遗憾，您的申请未能进入下一阶段。欢迎填写问卷。",
    "本轮面试表现很好，但我们不再推进您的申请。",
    "Your application was unsuccessful.\nVotre candidature n’a pas été retenue.",
])
@pytest.mark.parametrize("with_round", [False, True])
def test_direct_decisions_are_independent_of_classifier_shape(quote, with_round):
    t = fields()
    if with_round:
        t["recruitment"] = dict(kind="outcome", evidence=quote, outcome="not_applicable")
    signal = mail_recruitment.extract(t, SUBJECT, quote, [])
    assert signal["scope"] == "application" and not signal["outcome_issue"]
    assert signal["result"] == "rejected"
    assert signal["evidence"] in quote and signal["outcome"] == ""


@pytest.mark.parametrize("body", [
    "We appreciate your application. Only those selected will receive a reply.",
    "Your profile will be kept in our talent pool.",
    "The position has been cancelled.",
    "No interview slots are available right now.",
    "Your interview was cancelled.",
    "Your offer was rescinded.",
    "If your application was unsuccessful, you may try again.",
    "Your application has not been rejected.",
    "You were not rejected for this role.",
    "We never declined your application.",
    "Your application was not unsuccessful.",
    "We will not proceed with your application until a reference arrives.",
    "Disregard our previous message. Your application was unsuccessful.",
    "We have not decided to pursue other candidates.",
    "You may retake the test.",
    "Your application is still under review.",
    "We regret the delay in reviewing your application.",
    "We will not proceed with your application if you do not respond.",
    "You have not been selected yet.",
    "您的申请尚未通过审核。",
    "Si votre candidature n’a pas été retenue, vous pourrez réessayer.",
    "Thank you.\nOn Monday someone wrote:\n" + REJECTION,
    "Bienvenue.\nLe lundi une personne a écrit :\n" + REJECTION,
    "Welcome\n-----Forwarded message-----\n" + REJECTION,
    "Thanks.\n> " + REJECTION,
    REJECTION + " Votre candidature est retenue.",
    REJECTION + " We invite you to an interview.",
    REJECTION + " 现邀请您参加面试。",
])
def test_false_positives_are_blocked_even_when_the_model_insists(body):
    signal = mail_recruitment.extract(fields(decision={"scope": "application", "result": "rejected", "sentence": 2}),
                                      SUBJECT, body, [])
    assert signal["outcome_issue"]


def test_triage_keeps_original_sentence_and_never_uses_a_translated_summary(monkeypatch, app_env):
    got = {}
    body = "Thank you for applying. We cannot progress your candidacy for this role."
    monkeypatch.setattr(mail.llm, "json", lambda prompt, schema, **kw: got.update(text=prompt, schema=schema) or fields(
        category="other", decision={"scope": "application", "result": "rejected", "sentence": 3}))
    result = mail.triage(SUBJECT, "staff@example.invalid", body, AT)
    assert "[3] We cannot progress your candidacy" in got["text"]
    assert "decision" in got["schema"]["properties"]
    signal = mail_recruitment.extract(result, SUBJECT, body, [])
    assert signal["scope"] == "application" and signal["evidence"] == body.split(". ")[1]
    bad = mail_recruitment.extract(fields(summary=REJECTION, recruitment={"kind": "outcome", "evidence": REJECTION}),
                                   SUBJECT, "We will contact you.", [])
    assert bad["outcome_issue"] == "unverified_quote" and bad["evidence"] == ""


@pytest.mark.parametrize("n,with_round,history", [(0, True, False), (0, False, True), (1, False, False), (2, True, True)])
def test_track_ends_only_the_application_and_preserves_past_rounds(app_env, monkeypatch, n, with_round, history):
    with db.session() as s:
        app = record(s, "interview" if n else "submitted")
        app_id = app.id
        for i in range(n):
            s.add(RecruitmentRound(application_id=app_id, type="interview", round_number=i + 1))
        s.add_all([Todo(kind="followup", title="Appointment", ref="meeting", payload={"application_id": app_id}),
                   Todo(kind="note", title="Personal", ref="independent", payload={"application_id": app_id})])
    t = fields(action="Optional survey")
    if with_round:
        t["recruitment"] = {"kind": "outcome", "outcome": "failed", "round_type": "interview", "evidence": REJECTION}
    sent = inbox(monkeypatch, triage=t)
    assert mail.track(history=history)["status_updates"] == 1
    assert mail.track()["new_mail"] == 0
    assert mail.link("message", [app_id]) == 0
    assert len(sent) == (0 if history else 1)
    with db.session() as s:
        app, event = s.get(Application, app_id), s.query(MailEvent).one()
        assert app.status == "rejected" and app.last_event == "rejection: " + SUMMARY
        assert not app.evidence and event.round_id is None
        assert event.recruitment_signal["disposition"] == "applied"
        assert [r.outcome for r in s.query(RecruitmentRound)] == ["unknown"] * n
        assert s.query(ApplicationEvent).filter_by(new="rejected", source="mail").count() == 1
        assert [t.ref for t in s.query(Todo).filter_by(status="open")] == ["independent"]
    detail = applications.detail(app_id)
    assert detail["lifecycle"] == "rejected" and detail["pending_recruitment_count"] == 0
    assert detail["mails"][0]["rejection_correction"]


@pytest.mark.parametrize("status", ["recon", "approved", "executing", "offer", "withdrawn", "returned"])
def test_late_placement_cannot_create_submission_or_override_a_conflict(app_env, status):
    with db.session() as s:
        app = record(s, status, submitted=False)
        app_id = app.id
        s.add(stored(None, disposition="unplaced"))
    assert mail.link("example", [app_id]) == 0
    with db.session() as s:
        app = s.get(Application, app_id)
        assert app.status == status and not app.submitted_at and app.last_event == "Existing progress"
    item = mail.pending_recruitment_signals(app_id)[0]
    assert not item["signal"]["can_reject"]
    with pytest.raises(ValueError):
        mail.resolve_recruitment_signal(app_id, item["id"], {"decision": "reject", "revision": item["signal"]["revision"]})


def test_multi_placement_cannot_reject_or_manufacture_a_round(app_env):
    with db.session() as s:
        ids = [record(s).id, record(s, ref="another").id]
        s.add(stored(None, disposition="unplaced"))
    assert not mail.link("example", ids)
    item = mail.pending_recruitment_signals(ids[0])[0]
    assert item["signal"]["reason"] == "ambiguous_application"
    with pytest.raises(ValueError):
        mail.resolve_recruitment_signal(ids[0], item["id"], {"decision": "create", "round_type": "interview",
                                                            "revision": item["signal"]["revision"]})
    with db.session() as s:
        assert all(a.status == "submitted" for a in s.query(Application))
        assert not s.query(RecruitmentRound).count()


def test_rejection_review_and_undo_are_audited_and_idempotent(app_env):
    from autoapply.api.main import app as api
    with db.session() as s:
        app_id = record(s, submitted=False).id
        s.add(stored(None, quote="", disposition="unplaced"))
    assert mail.link("example", [app_id]) == 0
    client = TestClient(api)
    path = f"/api/applications/{app_id}/recruitment-signals"
    item = client.get(path).json()[0]
    assert item["signal"]["can_reject"]
    url = path + f"/{item['id']}/resolve"
    decision = {"decision": "reject", "revision": item["signal"]["revision"]}
    assert client.post(url, json=decision).status_code == 200
    assert client.post(url, json=decision).status_code == 409
    assert client.get(path).json() == []
    change = applications.detail(app_id)["mails"][0]["rejection_correction"]
    assert change["previous_status"] == "submitted"
    undo = {"decision": "undo_rejection", "revision": change["revision"]}
    assert client.post(url, json=undo).status_code == 200
    assert client.post(url, json=undo).status_code == 409
    with db.session() as s:
        app = s.get(Application, app_id)
        assert app.status == "submitted" and not app.submitted_at and not app.evidence
        assert [(e.new, e.source) for e in s.query(ApplicationEvent)] == [("rejected", "user"), ("submitted", "user")]
        assert not s.query(RecruitmentRound).count()
        assert outcomes.preview(s, s.query(MailEvent).one())["action"] == "preserve"


def test_newer_progress_and_user_corrections_win(app_env):
    with db.session() as s:
        app = record(s)
        app_id = app.id
        s.add(stored(app, quote=""))
        s.add(stored(None, mid="old", disposition="unplaced"))
    item = mail.pending_recruitment_signals(app_id)[0]
    with db.session() as s:
        s.add(MailEvent(message_id="later", application_id=app_id, category="interview", received_at=AT+timedelta(days=1)))
    with pytest.raises(ValueError):
        mail.resolve_recruitment_signal(app_id, item["id"], {"decision": "reject", "revision": item["signal"]["revision"]})
    assert mail.link("old", [app_id]) == 0
    with db.session() as s:
        assert s.query(MailEvent).filter_by(message_id="old").one().recruitment_signal["disposition"] == "stale"
        assert s.get(Application, app_id).last_event == "Existing progress"


def test_historical_preview_is_scoped_rechecked_and_never_replays_notifications(app_env, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: sent.append(a))
    with db.session() as s:
        app = record(s, submitted=False)
        s.add_all([stored(app), stored(app, mid="missing", quote=""), stored(app, mid="ignored", disposition="ignored")])
    with db.session() as s:
        one, missing, ignored = s.query(MailEvent).order_by(MailEvent.id)
        proposed = outcomes.preview(s, one)
        assert proposed["action"] == "reject"
        assert outcomes.preview(s, missing)["action"] == "review"
        assert outcomes.preview(s, missing, REJECTION)["action"] == "reject"
        assert outcomes.preview(s, ignored)["action"] == "preserve"
        assert not s.dirty and not s.new
        s.add(Todo(kind="followup", ref="new", payload={"application_id": one.application_id}, title="Check"))
    with db.session() as s:
        one = s.query(MailEvent).filter_by(message_id="example").one()
        with pytest.raises(ValueError):
            outcomes.apply_preview(s, one, proposed["approval"])
        current = outcomes.preview(s, one)
        assert current["recruitment_actions"] == 1
        outcomes.apply_preview(s, one, current["approval"])
    with db.session() as s:
        assert outcomes.preview(s, s.query(MailEvent).filter_by(message_id="example").one())["action"] == "preserve"
        app = s.query(Application).one()
        assert app.status == "rejected" and not app.submitted_at
        assert not s.query(Todo).filter_by(status="open").count()
    assert not sent


def test_failure_rolls_back_the_message_and_status(app_env, monkeypatch):
    with db.session() as s:
        record(s)
    sent = inbox(monkeypatch)
    real = lifecycle.move

    def fail(*a, **k):
        real(*a, **k)
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(lifecycle, "move", fail)
    with pytest.raises(RuntimeError):
        mail.track()
    with db.session() as s:
        assert s.query(Application).one().status == "submitted"
        assert not s.query(ApplicationEvent).count() and not s.query(MailEvent).count()
    assert not sent


def test_two_matching_cities_need_explicit_confirmation_even_after_a_link(app_env):
    from autoapply import recruitment
    with db.session() as s:
        first = record(s, title=TITLE + " (North)")
        second = record(s, title=TITLE + " (South)", ref="another")
        first_id, second_id = first.id, second.id
        m = stored(first)
        m.placement = {"candidates": [{"application_id": i, "reasons": ["employer", "title"]}
                                      for i in [first_id, second_id]]}
        s.add(m)
        s.flush()
        assert outcomes.preview(s, m)["reason"] == "ambiguous_application"
        row = RecruitmentRound(application_id=first.id, type="interview")
        s.add(row)
        s.flush()
        with pytest.raises(ValueError):
            recruitment.reassign(s, row, mail_ids=[m.message_id])
    review = mail.pending_recruitment_signals(first_id)[0]
    mail.resolve_recruitment_signal(first_id, review["id"], {"decision": "reject", "revision": review["signal"]["revision"]})
    assert applications.detail(first_id)["status"] == "rejected"
    assert applications.detail(second_id)["status"] == "submitted"


@pytest.mark.parametrize("reason", ["manual", "vendor", "two_roles", "terms", "technology", "missing_at", "offer"])
def test_ambiguous_or_out_of_order_former_decisions_stay_for_review(app_env, reason):
    with db.session() as s:
        app = record(s, title="C++ Designer Winter 2031")
        item = stored(app)
        s.add(item)
        if reason == "manual":
            s.add(ApplicationEvent(application_id=app.id, source="user", old="rejected", new="submitted", at=AT + timedelta(hours=1)))
        if reason == "vendor":
            item.facts = {"sender_role": "vendor"}
        if reason == "two_roles":
            item.facts = {"job_titles": [TITLE, "Other Team"]}
        if reason == "terms":
            item.recruitment_signal["job_title"] = "C++ Designer Summer 2031"
        if reason == "technology":
            item.recruitment_signal["job_title"] = "C# Designer Winter 2031"
        if reason == "missing_at":
            item.received_at = None
        if reason == "offer":
            app.recruitment_end = "accepted"
        s.flush()
        assert outcomes.preview(s, item)["action"] == "review"


def test_legacy_rejection_without_a_signal_never_uses_its_summary_as_proof(app_env):
    with db.session() as s:
        app_id = record(s).id
        s.add(MailEvent(message_id="unknown", subject=SUBJECT, category="rejection", summary=REJECTION, received_at=AT))
    assert mail.link("unknown", [app_id]) == 0
    assert applications.detail(app_id)["status"] == "submitted"
    item = mail.pending_recruitment_signals(app_id)[0]
    assert item["signal"]["evidence"] == ""
    mail.resolve_recruitment_signal(app_id, item["id"], {"decision": "ignore", "revision": item["signal"]["revision"]})
    assert not mail.link("unknown", [app_id])
    assert not mail.pending_recruitment_signals(app_id)


def test_after_manual_correction_undo_cannot_replace_a_newer_decision(app_env, monkeypatch):
    with db.session() as s:
        app_id = record(s).id
    inbox(monkeypatch)
    assert mail.track()["status_updates"] == 1
    proposal = applications.detail(app_id)["mails"][0]["rejection_correction"]
    applications.correct(app_id, status="offer")
    with pytest.raises(ValueError):
        mail.resolve_recruitment_signal(app_id, proposal["id"], {"decision": "undo_rejection", "revision": proposal["revision"]})
    assert applications.detail(app_id)["status"] == "offer"


def test_round_only_manual_resolution_and_late_assignment(app_env):
    with db.session() as s:
        app = record(s)
        row = RecruitmentRound(application_id=app.id, type="interview")
        s.add(row)
        s.flush()
        app_id, row_id = app.id, row.id
        s.add(stored(None, quote="The interview was unsuccessful. You can retake the test.", disposition="unplaced"))
    assert not mail.link("example", [app_id])
    item = mail.pending_recruitment_signals(app_id)[0]
    assert item["signal"]["scope"] == "round" and not item["signal"]["can_reject"]
    mail.resolve_recruitment_signal(app_id, item["id"], dict(decision="link", round_id=row_id, revision=item["signal"]["revision"]))
    with db.session() as s:
        assert s.get(RecruitmentRound, row_id).outcome == "failed"
        assert s.get(Application, app_id).status == "submitted"
        assert not s.query(ApplicationEvent).count()


@pytest.mark.parametrize("history", [False, True])
def test_a_newer_invitation_in_the_same_batch_keeps_an_older_decision_historical(app_env, monkeypatch, history):
    with db.session() as s:
        app_id = record(s).id
    messages = [
        mailbox.Message("newer", "staff@example.invalid", SUBJECT, "Please book your interview.", AT + timedelta(days=1)),
        mailbox.Message("earlier", "staff@example.invalid", SUBJECT, REJECTION, AT),
    ]
    called, sent = [], []

    def classify(subject, sender, body, at):
        called.append(body)
        if body == REJECTION:
            return fields()
        return fields(category="interview", summary="Choose an interview time.",
                      recruitment={"kind": "invitation", "round_type": "interview", "evidence": body})

    monkeypatch.setattr(mailbox, "fetch", lambda *a, **kw: messages)
    monkeypatch.setattr(mail, "triage", classify)
    monkeypatch.setattr(notify, "send", lambda *a, **kw: sent.append(kw.get("tag")))
    mail.track(history=history)
    assert len(called) == 2 and "rejection" not in sent
    with db.session() as s:
        application = s.get(Application, app_id)
        assert application.status == "interview"
        assert "Choose an interview time" in application.last_event
        assert s.query(MailEvent).filter_by(message_id="earlier").one().recruitment_signal["disposition"] == "stale"
        assert not s.query(ApplicationEvent).filter_by(application_id=app_id, new="rejected").count()


def test_original_role_cannot_come_from_a_forward_or_a_translated_summary(app_env):
    from autoapply import mail_cases
    body = REJECTION + "\n----- Forwarded message -----\n" + TITLE
    signal = mail_recruitment.extract(fields(), "Update", body, [])
    assert signal["job_title"] == ""
    item = MailEvent(message_id="summary", category="rejection", subject="Update", summary=TITLE, recruitment_signal=signal)
    assert TITLE not in mail_cases.MailInput.from_event(item).text


@pytest.mark.parametrize("body", [
    "Your application may be rejected for missing documents.",
    "Your application could be declined.",
    "What happens when your application is unsuccessful?",
    "We haven't decided to move forward with other candidates.",
    "You can accept or decline the offer.",
    "We regret that you have decided to decline our offer.",
    "We will not proceed with your application while your documents are pending.",
    "Your application was unsuccessful. We are still considering your application.",
    "Votre candidature n'a pas été retenue. You have been shortlisted for an interview.",
    "您的申请可能被拒，请补齐材料。",
    "您的申请未能进入下一阶段。现通知您进入下一轮面试。",
])
def test_predictions_questions_and_contradictions_do_not_count_as_employer_decisions(body):
    signal = mail_recruitment.extract(fields(decision={"scope": "application", "result": "rejected", "sentence": 2}),
                                      SUBJECT, body, [])
    assert signal["outcome_issue"]


@pytest.mark.parametrize("text", ["Your interview is tomorrow.", "Your assessment will be graded soon.",
                                  "You passed the assessment.", "You did not fail the interview."])
def test_a_label_and_a_reference_to_an_activity_do_not_establish_failure(text):
    result = mail_recruitment.extract(fields(category="assessment", recruitment={
        "kind": "outcome", "round_type": "online_assessment", "outcome": "failed", "evidence": text,
    }), SUBJECT, text, [])
    assert result["outcome_issue"] and not result["outcome"]


def test_a_revised_decision_cannot_be_unlinked_or_accepted_from_the_previous_review(app_env):
    from autoapply.api.main import app as api

    with db.session() as s:
        app_id = record(s).id
        entry = stored(s.get(Application, app_id), quote="")
        s.add(entry)
        s.flush()
        mid = entry.id
    client = TestClient(api)
    path = f"/api/applications/{app_id}"
    stale = applications.detail(app_id)["mails"][0]["review"]
    initial = client.get(path + "/recruitment-signals").json()[0]["signal"]
    assert stale["reason"] == initial["reason"] == "unverified_quote"
    assert stale["revision"] == initial["revision"]
    with db.session() as s:
        m = s.get(MailEvent, mid)
        m.recruitment_signal = {**m.recruitment_signal, "evidence": REJECTION}
    rejected = client.post(path + f"/recruitment-signals/{mid}/resolve", json={"decision": "reject", "revision": stale["revision"]})
    assert rejected.status_code == 409
    assert client.post(path + "/mails/unlink", json={"message_id": "example", "revision": stale["revision"]}).status_code == 409
    fresh = applications.detail(app_id)["mails"][0]["review"]
    assert fresh["reason"] == "confirm_rejection"
    assert client.post(path + "/mails/unlink", json={"message_id": "example", "revision": fresh["revision"]}).status_code == 200
    assert applications.detail(app_id)["status"] == "submitted"
    assert not mail.pending_recruitment_signals(app_id)


def test_legacy_existing_rejection_is_inspected_without_treating_its_summary_as_evidence(app_env):
    with db.session() as s:
        app = record(s, "rejected")
        m = MailEvent(application_id=app.id, message_id="legacy", category="rejection", summary=REJECTION)
        s.add(m)
        s.flush()
        check = outcomes.preview(s, m)
        assert check["action"] == "inspect_existing" and check["basis"] == "missing"
        assert check["reason"] == "insufficient_evidence" and "approval" not in check
        assert not s.dirty and not s.new


def test_stale_placement_cannot_move_an_applied_decision_to_a_second_application(app_env):
    with db.session() as s:
        first = record(s).id
        second = record(s, ref="second", title="Another Designer").id
        s.add(stored(None, disposition="unplaced"))
    assert mail.link("example", [first]) == 1
    assert mail.link("example", [second]) == 0
    assert applications.detail(first)["mails"][0]["rejection_correction"]
    assert applications.detail(second)["status"] == "submitted"
    assert not applications.detail(second)["mails"]


@pytest.mark.parametrize("body", [
    "We are unable to proceed with your application without your transcript. Please upload a copy.",
    "Please do not assume your application was unsuccessful.",
    "After two weeks please assume your application was unsuccessful.",
    "Please don't think your application was rejected.",
    "We have decided to move forward with another candidate. You are still being considered for this position.",
    "You were not selected for an interview. Nous vous invitons à passer un entretien.",
    "We will not proceed with your application. Your interview is now scheduled.",
    "We have reconsidered our decision. Your application was not selected.",
    "Your application was rejected because you withdrew your application.",
    "Your request to withdraw your application was rejected.",
    "Your application was not selected for this training event.",
    "Votre candidature n'a pas été retenue. Nous souhaitons vous rencontrer en entretien.",
    "请勿认为你的申请被拒，我们仍在评估。",
    "如未在两周内收到通知，请视为您的申请未通过。",
    "我们并没有决定不再推进您的申请。",
    "你可以选择不再推进你的申请。",
    "您的申请未通过自动检查，请上传缺失的附件。",
])
def test_employer_decision_must_be_final_and_about_this_application(body):
    result = mail_recruitment.extract(fields(decision={"scope": "application", "result": "rejected", "sentence": 2}),
                                      SUBJECT, body, [])
    assert result["outcome_issue"] and result["result"] == "unclear"


@pytest.mark.parametrize("title", ["Product Finance Analyst", "Systems Engineer (East)"])
def test_prior_placement_is_not_permission_to_ignore_a_conflicting_job_title(app_env, title):
    with db.session() as s:
        a = record(s, title="Systems Engineer (West)")
        m = stored(a, job_title=title)
        s.add(m)
        s.flush()
        assert outcomes.preview(s, m)["reason"] == "ambiguous_application"
        assert a.status == "submitted"


@pytest.mark.parametrize("body", [
    "您的申请未通过本轮测试，可再次参加。",
    "您的申请材料未通过审核，请补交成绩单。",
    "您的申请未通过初步审核，请补齐材料后重新提交。",
    "Your application was not selected for this placement. This was a mistake. We would like to invite you for a technical interview.",
    "Your application was rejected. That decision has been reversed.",
    "Your application was unsuccessful. Please ignore the previous sentence.",
    "Your application was rejected. Please resubmit your missing documents.",
    "Votre candidature n'a pas été retenue. Cette décision était une erreur.",
    "您的申请被拒。上一条消息有误，请忽略。",
])
def test_mistakes_remedies_and_round_claims_cannot_end_an_application(app_env, monkeypatch, body):
    with db.session() as s:
        app_id = record(s).id
        s.add(Todo(kind="followup", title="Preparation", ref="keep", payload={"application_id": app_id}))
    sent = inbox(monkeypatch, body, triage=fields(decision={"scope": "application", "result": "rejected", "sentence": 2}))
    mail.track()
    with db.session() as s:
        assert s.get(Application, app_id).status == "submitted"
        assert s.query(Todo).filter_by(ref="keep").one().status == "open"
        assert s.query(MailEvent).one().recruitment_signal["disposition"] == "review"
        assert not sent


def test_a_retryable_round_is_not_an_application_decision():
    body = "您的申请未通过本轮测试，可再次参加。"
    t = fields(category="assessment", recruitment={"kind": "outcome", "round_type": "online_assessment",
                                                  "outcome": "failed", "evidence": body},
               decision={"scope": "round", "result": "failed", "sentence": 2})
    signal = mail_recruitment.extract(t, SUBJECT, body, [])
    assert signal["scope"] == "round" and signal["outcome"] == "failed"
    assert not signal["outcome_issue"]
    disputed = mail_recruitment.extract(t, SUBJECT, REJECTION, [])
    assert disputed["scope"] != "application" and disputed["outcome_issue"]


@pytest.mark.parametrize("prefix", [
    '<div class="gmail_quote">On Monday someone wrote:<blockquote>',
    '<blockquote type="cite">',
    "<div id='divRplyFwdMsg'>",
    '<div>On Monday someone wrote: ',
    '<div>Le lundi une personne a écrit : ',
    '<div>----- Original Message ----- ',
])
def test_html_history_is_neither_a_new_result_nor_an_application_identifier(app_env, monkeypatch, prefix):
    import base64
    html = '<div>Thanks &amp; see you. <a href="https://example.invalid/?one=1&amp;two=2">Details</a></div>' + prefix + TITLE + ". " + REJECTION
    body = mail._body({"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(html.encode()).decode()}})
    current = mail_recruitment.current_body(body)
    assert "https://example.invalid/?one=1&two=2" in current
    assert TITLE not in current and REJECTION not in current
    assert REJECTION not in mail_recruitment.current_body("Thank you. On Monday someone wrote: " + REJECTION)
    with db.session() as s:
        app_id = record(s).id
    sent = inbox(monkeypatch, body, triage=fields(recruitment={"kind": "outcome", "evidence": REJECTION}))
    mail.track()
    assert not sent
    assert applications.detail(app_id)["status"] == "submitted"
    assert mail.pending_recruitment_signals(app_id)[0]["signal"]["evidence"] == ""


@pytest.mark.parametrize("reveal,as_round", [(False, False), (True, True), (False, True)])
def test_a_title_hint_with_a_different_location_cannot_set_any_result(app_env, monkeypatch, reveal, as_round):
    with db.session() as s:
        app_id = record(s, status="assessment", title=TITLE + " (West)").id
        row = RecruitmentRound(application_id=app_id, type="online_assessment", round_number=1)
        s.add(row)
        s.flush()
        s.add(Todo(kind="followup", title="Assessment", ref="keep", round_id=row.id, payload={"application_id": app_id}))
    title = TITLE + " (East)"
    body = "You failed assessment 1." if as_round else REJECTION
    msg = mailbox.Message("eastern", "staff@example.invalid", "Update on your application for " + title, body, AT)
    t = fields(job_title=title if reveal else "")
    if as_round:
        t.update(category="assessment", decision={"scope": "round", "result": "failed", "sentence": 2},
                 recruitment={"kind": "outcome", "round_type": "online_assessment", "round_number": 1,
                              "outcome": "failed", "evidence": body})
    monkeypatch.setattr(mailbox, "fetch", lambda *a, **kw: [msg])
    monkeypatch.setattr(mail, "triage", lambda *a: t)
    mail.track(history=True)
    with db.session() as s:
        assert s.get(Application, app_id).status == "assessment"
        assert s.query(RecruitmentRound).one().outcome == "unknown"
        assert s.query(Todo).filter_by(ref="keep").one().status == "open"
        assert s.query(MailEvent).one().recruitment_signal["reason"] == "ambiguous_application"


@pytest.mark.parametrize("mode", ["same_week", "next_week", "incomplete", "interrupted", "complete"])
def test_backfill_defers_closures_until_the_whole_span_is_known(app_env, monkeypatch, mode):
    with db.session() as s:
        app_id = record(s).id
        s.add(Todo(kind="followup", title="Preparation", ref="keep", payload={"application_id": app_id}))
    earlier = mailbox.Message("declined", "staff@example.invalid", SUBJECT, REJECTION, AT)
    later = mailbox.Message("later", "staff@example.invalid", SUBJECT, "Please book your interview.", AT + timedelta(days=1))
    called, sent = [], []

    def fetch(start, *args, until, **kw):
        if mode == "interrupted" and start > AT:
            raise TimeoutError("Simulated interruption")
        records = [earlier] if mode in {"incomplete", "complete"} else [earlier, later]
        return [m for m in records if start <= m.date < until and not kw["skip"](m.id)]

    def classify(subject, sender, body, at):
        called.append(body)
        if body == REJECTION:
            return fields()
        return fields(category="interview", summary="Choose an interview time.",
                      recruitment={"kind": "invitation", "round_type": "interview", "evidence": body})

    monkeypatch.setattr(mailbox, "fetch", fetch)
    monkeypatch.setattr(mail, "triage", classify)
    monkeypatch.setattr(notify, "send", lambda *a, **kw: sent.append(a))
    if mode == "incomplete":
        monkeypatch.setattr(mail, "BACK_LIMIT", 1)
    start, end = AT - timedelta(days=2 if mode == "same_week" else 6), AT + timedelta(days=3)
    if mode == "interrupted":
        with pytest.raises(TimeoutError):
            mail.read_back(start, end)
    else:
        result = mail.read_back(start, end)
        assert result["whole"] == (mode != "incomplete")
    assert not sent and called.count(REJECTION) == 1
    with db.session() as s:
        expected = {"complete": "rejected", "incomplete": "submitted", "interrupted": "submitted"}.get(mode, "interview")
        assert s.get(Application, app_id).status == expected
        assert s.query(Todo).filter_by(ref="keep").one().status == ("done" if mode == "complete" else "open")
        if mode in {"same_week", "next_week"}:
            assert len(called) == 2
            assert s.query(MailEvent).filter_by(message_id="declined").one().recruitment_signal["disposition"] == "stale"
        if mode == "incomplete":
            assert s.query(MailEvent).filter_by(message_id="declined").one().recruitment_signal["disposition"] == "review"



def test_requested_originals_include_legacy_reviews_and_skip_manual_decisions(app_env, monkeypatch, capsys):
    import json
    import runpy
    import sys
    from pathlib import Path

    with db.session() as s:
        app = record(s)
        legacy = MailEvent(message_id="legacy", subject=SUBJECT, sender="", category="rejection", received_at=AT,
                           application_id=app.id, linked_by="user")
        review = stored(app, quote="")
        ignored = stored(app, mid="ignored", disposition="ignored")
        s.add_all([legacy, review, ignored])
        s.flush()
        keys = [legacy.id, review.id, ignored.id]
    calls = []

    def original(mid, *, preview):
        calls.append((mid, preview))
        return {"subject": SUBJECT, "from": "", "body": REJECTION}

    monkeypatch.setattr(mail, "original", original)
    cli = str(Path(__file__).resolve().parents[1] / "scripts" / "mail_outcomes.py")
    monkeypatch.setattr(sys, "argv", [cli, *[f"--original={x}" for x in keys]])
    runpy.run_path(cli, run_name="__main__")
    output = capsys.readouterr()
    assert calls == [("legacy", True), ("example", True)]
    results = [json.loads(line) for line in output.out.splitlines() if line.startswith("{")]
    assert [entry.get("mail") for entry in results if entry.get("basis") == "current"] == keys[:2]
    assert str(keys[2]) in output.err and REJECTION not in output.out + output.err
    with db.session() as s:
        assert s.query(Application).one().status == "submitted"
        assert s.get(MailEvent, keys[0]).recruitment_signal is None
        assert not s.query(ApplicationEvent).count()


def test_same_number_of_actions_cannot_obscure_a_changed_preview(app_env):
    with db.session() as s:
        app = record(s)
        m = stored(app)
        s.add(m)
        first, second, third = [Todo(kind="followup", title="Private task", ref=k, payload={"application_id": app.id})
                                for k in ["one", "two", "three"]]
        s.add_all([first, second])
        s.flush()
        original = outcomes.preview(s, m)
        first.status = "done"
        s.add(third)
        s.flush()
        current = outcomes.preview(s, m)
        assert original["recruitment_actions"] == current["recruitment_actions"] == 2
        assert original["recruitment_action_ids"] == [first.id, second.id]
        assert current["recruitment_action_ids"] == [second.id, third.id]
        assert "Private task" not in repr(current)
        with pytest.raises(ValueError):
            outcomes.apply_preview(s, m, original["approval"])



@pytest.mark.parametrize("body", [
    "We have decided not to proceed with your application at this time because you have not completed your interview. You are invited to retake it.",
    "We cannot proceed with your application because your transcript is missing. Please send it by Friday.",
    "We cannot proceed with your application at this stage as we are missing your transcript.",
    "The portal may show ‘your application was rejected’ in error. Rest assured we are reviewing it.",
    "Your application was not selected. We are pleased to move you to the next round.",
    "Your application was not selected. We would like you to schedule the next round of interviews.",
    "Your application was not selected. Correction: we would like to move forward.",
    "Your application was rejected. That email was sent by mistake.",
    "Your application was unsuccessful. You have been invited to the next round.",
    "We decided to pursue other candidates for other positions. We are happy to offer you the position.",
    "We cannot proceed with your application at this time. Recruitment is currently on hold.",
    "We cannot proceed with your application. The role is currently on hold.",
    "Your application was unsuccessful for the scholarship, but this does not affect your job application.",
    "Your application was not selected for this role. Your application for the other role is active.",
    "Your application was rejected. This decision has now been overturned.",
    "Your application was rejected. The rejection was sent accidentally.",
    "Congratulations, we'd like to make you an offer! From: staff@example.invalid Sent: Monday Subject: Your application was rejected.",
    "您的申请被拒是系统错误，请放心。",
    "您的申请未通过。您可在三天内重试。",
    "您的申请未被选中参加说明会。",
    "您的申请未入选本轮测试，可申请重考。",
    "您的申请被拒。恭喜您进入面试环节！",
    "Votre candidature n'a pas été retenue. Vous êtes invité à passer un entretien.",
    "Votre candidature n'a pas été retenue. Le poste est actuellement suspendu.",
    "Votre candidature n'a pas été retenue. Merci de ne pas tenir compte de ce courriel.",
    "Votre candidature n'a pas été retenue. Nous vous proposons un entretien.",
    "Votre candidature n'a pas été retenue. Nous sommes heureux de vous faire une offre.",
    "Votre candidature n'a pas été retenue. Vous pouvez réessayer.",
])
def test_a_current_correction_or_continuation_outweighs_a_rejection_label(body):
    result = mail_recruitment.extract_result(fields(decision={"scope": "application", "result": "rejected", "sentence": 2}),
                                             SUBJECT, body)
    assert result["outcome_issue"] and result["result"] == "unclear"


@pytest.mark.parametrize("body", [
    "After careful consideration, we have decided not to move forward with your application at this time. "
    "We will keep your details on file and contact you if a suitable role opens up.",
    "Unfortunately, your application was unsuccessful. The posting stays open until Friday for other candidates.",
    "We were impressed by your background, yet we have decided not to move forward with your application.",
    "Your application has not been selected for further consideration. Any pending assessments have been cancelled.",
    "The position has been filled and we will not be moving forward with your application.",
    "We cannot proceed with your application. The position is no longer available.",
    "Unfortunately, we will not be proceeding with your application.\n\nJoin our careers webinar next month to learn about future openings.",
    "If you have questions, please reach out; we regret to inform you that we have decided not to proceed with your application.",
    "Unfortunately, we will not be proceeding with your application.\n\n" + "We received many strong applications and reviewed each one carefully. " * 12,
])
def test_a_plain_rejection_with_ordinary_words_elsewhere_is_a_decision(body):
    for t in (fields(), fields(decision={"scope": "application", "result": "rejected", "sentence": 2})):
        result = mail_recruitment.extract(t, SUBJECT, body, [])
        assert result["scope"] == "application" and not result["outcome_issue"] and result["result"] == "rejected"


def test_inviting_future_applications_does_not_overturn_a_final_decision():
    body = "Your application was rejected. Keep practicing and try again next year."
    result = mail_recruitment.extract_result(fields(), SUBJECT, body)
    assert result["result"] == "rejected"


def test_requested_original_must_be_verified_even_if_there_is_a_usable_old_quote(app_env, monkeypatch, capsys):
    import json
    import runpy
    import sys
    from pathlib import Path

    with db.session() as s:
        entry = stored(record(s))
        s.add(entry)
        s.flush()
        key = entry.id
        approval = outcomes.preview(s, entry)["approval"]
    monkeypatch.setattr(mail, "original", lambda *args, **kwargs: None)
    cli = str(Path(__file__).resolve().parents[1] / "scripts" / "mail_outcomes.py")
    monkeypatch.setattr(sys, "argv", [cli, "--original", str(key), "--apply", approval])
    with pytest.raises(SystemExit, match="Nothing written"):
        runpy.run_path(cli, run_name="__main__")
    output = capsys.readouterr()
    rows = [json.loads(line) for line in output.out.splitlines() if line.startswith("{")]
    assert rows[0]["reason"] == "original_unavailable" and "approval" not in rows[0]
    with db.session() as s:
        assert s.query(Application).one().status == "submitted"
        assert not s.query(ApplicationEvent).count()



@pytest.mark.parametrize("as_round", [False, True])
@pytest.mark.parametrize("source", ["role", "facts", "both", "missing"])
def test_location_in_current_body_is_checked_before_applying_any_result(app_env, monkeypatch, source, as_round):
    with db.session() as s:
        app_id = record(s, status="assessment", title=TITLE + " (West)").id
        row = RecruitmentRound(application_id=app_id, type="online_assessment", round_number=1)
        s.add(row)
        s.flush()
        s.add(Todo(kind="followup", title="Assessment", ref="keep", round_id=row.id, payload={"application_id": app_id}))
    result = "You failed assessment 1." if as_round else REJECTION
    body = f"Regarding {TITLE} (East). " + result
    msg = mailbox.Message("eastern", "staff@example.invalid", "Update on your application", body, AT)
    classification = fields(job_title=TITLE if source in {"role", "both"} else "",
                            facts={"job_titles": [TITLE] if source in {"facts", "both"} else []})
    if as_round:
        classification.update(category="assessment", decision={"scope": "round", "result": "failed", "sentence": 3},
                              recruitment={"kind": "outcome", "round_type": "online_assessment", "round_number": 1,
                                           "outcome": "failed", "evidence": result})
    monkeypatch.setattr(mailbox, "fetch", lambda *a, **kw: [msg])
    monkeypatch.setattr(mail, "triage", lambda *a: classification)
    mail.track(history=True)
    with db.session() as s:
        assert s.get(Application, app_id).status == "assessment"
        assert s.query(RecruitmentRound).one().outcome == "unknown"
        assert s.query(Todo).filter_by(ref="keep").one().status == "open"
        assert s.query(MailEvent).one().recruitment_signal["reason"] == "ambiguous_application"


@pytest.mark.parametrize("denial", [
    "This does not mean your application was unsuccessful.",
    "It doesn't necessarily imply that your application was rejected.",
    "This is not an indication that your application was unsuccessful.",
    "Cela ne signifie pas que votre candidature n'a pas été retenue.",
    "这并不意味着您的申请被拒。",
])
def test_denied_application_failure_cannot_override_round_evidence(app_env, denial):
    quote = "Your assessment was unsuccessful."
    body = f"{quote} {denial}"
    with db.session() as s:
        app = record(s, status="assessment")
        message = stored(app, quote=quote)
        message.category = "assessment"
        s.add(message)
        s.flush()
        checked = outcomes.prepare(message, body)
        assert (checked["scope"], checked["outcome"], checked["evidence"]) == ("round", "failed", quote)
        assert outcomes.preview(s, message, body)["action"] == "round"
        assert app.status == "assessment"
    # The same denial cannot supply a fresh rejection even if the model selected it.
    signal = mail_recruitment.extract_result(fields(decision={"result": "rejected", "scope": "application", "sentence": 1}), "", denial)
    assert signal["outcome_issue"] and signal["result"] == "unclear"


@pytest.mark.parametrize("disposition", ["applied", "associated"])
def test_legacy_round_evidence_can_still_be_reassigned(app_env, disposition):
    from autoapply import recruitment

    with db.session() as s:
        app = record(s, status="assessment")
        first, second = [RecruitmentRound(application_id=app.id, type="online_assessment", round_number=i) for i in (1, 2)]
        s.add_all([first, second])
        s.flush()
        app_id, target = app.id, second.id
        message = stored(app, quote="You passed the assessment.", disposition=disposition)
        message.category, message.round_id = "assessment", first.id
        message.recruitment_signal = {**message.recruitment_signal, "outcome": "passed"}
        s.add(message)
    assert applications.detail(app_id)["mails"][0]["can_reassign_to_round"]
    with db.session() as s:
        recruitment.reassign(s, s.get(RecruitmentRound, target), mail_ids=["example"])
        assert s.query(MailEvent).one().round_id == target
        assert s.get(Application, app_id).status == "assessment"


@pytest.mark.parametrize("quote", [REJECTION, "", "You passed the assessment. " + "x" * 300])
def test_legacy_reassignment_still_requires_a_verified_round_result(quote):
    message = stored(None, quote=quote, disposition="applied")
    message.recruitment_signal = {**message.recruitment_signal, "outcome": "passed"}
    assert not outcomes.can_reassign_to_round(message)


def test_a_plain_rejection_with_if_and_until_closes_its_application_and_can_be_undone(app_env, monkeypatch):
    from autoapply.api.main import app as api
    body = ("Thank you for applying. Unfortunately, we will not be moving forward with your application. "
            "The posting stays open until Friday. If you have questions, reply to this message.")
    with db.session() as s:
        app_id = record(s).id
    sent = inbox(monkeypatch, body)
    assert mail.track()["status_updates"] == 1
    assert len(sent) == 1                                           # the owner is told
    assert applications.detail(app_id)["status"] == "rejected"
    assert not mail.pending_recruitment_signals(app_id)
    change = applications.detail(app_id)["mails"][0]["rejection_correction"]
    client = TestClient(api)
    undo = client.post(f"/api/applications/{app_id}/recruitment-signals/{change['id']}/resolve",
                       json={"decision": "undo_rejection", "revision": change["revision"]})
    assert undo.status_code == 200, undo.text
    assert applications.detail(app_id)["status"] == "submitted"


def test_a_later_program_event_does_not_hold_a_rejection(app_env, monkeypatch):
    with db.session() as s:
        app = record(s)
        s.add(ApplicationEvent(application_id=app.id, source="site", old="submitted", new="confirmed", at=AT + timedelta(hours=2)))
        app_id = app.id
    inbox(monkeypatch)
    assert mail.track()["status_updates"] == 1
    assert applications.detail(app_id)["status"] == "rejected"


@pytest.mark.parametrize("signal", [False, True])
def test_an_interview_after_a_rejection_is_recorded_announced_and_reopens(app_env, monkeypatch, signal):
    with db.session() as s:
        app_id = record(s).id
    later = "We would like to invite you to an interview for the role. Please choose a time."
    messages = [mailbox.Message("first", "staff@example.invalid", SUBJECT, REJECTION, AT),
                mailbox.Message("second", "staff@example.invalid", SUBJECT, later, AT + timedelta(days=3))]

    def classify(subject, sender, body, at):
        if body == REJECTION:
            return fields()
        extra = {"recruitment": {"kind": "invitation", "round_type": "interview", "evidence": later}} if signal else {}
        return fields(category="interview", summary="Choose an interview time.", **extra)

    monkeypatch.setattr(mail, "triage", classify)
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **kw: sent.append(kw.get("tag")))
    for message in messages:        # the rejection is read first; the invitation comes days later
        monkeypatch.setattr(mailbox, "fetch", lambda *a, m=message, **kw: [m])
        mail.track()
    assert applications.detail(app_id)["status"] == "interview"
    assert sent == ["rejection", "interview"]
    with db.session() as s:
        application = s.get(Application, app_id)
        assert application.status == "interview" and "Choose an interview time" in application.last_event
        assert s.query(MailEvent).filter_by(message_id="second").one().application_id == app_id
        assert [e.new for e in s.query(ApplicationEvent).filter_by(application_id=app_id).order_by(ApplicationEvent.id)] == ["rejected", "interview"]


@pytest.mark.parametrize("kind,body", [
    ("assessment_expired", "Your assessment has expired."),
    ("reminder", "This is a reminder to complete your online assessment."),
])
def test_a_late_assessment_notice_after_a_rejection_is_announced_but_does_not_reopen(app_env, monkeypatch, kind, body):
    """Only a new invitation or an explicit continuation says the process goes on. An expiry notice or a reminder of an
    assessment that comes after the rejection is on record and announced; the application stays closed."""
    with db.session() as s:
        app_id = record(s).id
    messages = [mailbox.Message("first", "staff@example.invalid", SUBJECT, REJECTION, AT),
                mailbox.Message("second", "staff@example.invalid", SUBJECT, body, AT + timedelta(days=3))]

    def classify(subject, sender, text, at):
        if text == REJECTION:
            return fields()
        return fields(category="assessment", summary="About your assessment.",
                      recruitment={"kind": kind, "round_type": "online_assessment", "evidence": body})

    monkeypatch.setattr(mail, "triage", classify)
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **kw: sent.append(kw.get("tag")))
    for message in messages:
        monkeypatch.setattr(mailbox, "fetch", lambda *a, m=message, **kw: [m])
        mail.track()
    with db.session() as s:
        assert s.get(Application, app_id).status == "rejected"
    assert len(sent) == 2 and sent[0] == "rejection"       # the later mail is announced too
    with db.session() as s:
        assert s.query(MailEvent).filter_by(message_id="second").one().application_id == app_id
        assert [e.new for e in s.query(ApplicationEvent).filter_by(application_id=app_id)] == ["rejected"]


def test_mail_after_a_rejection_the_owner_ended_is_announced_but_does_not_reopen(app_env, monkeypatch):
    with db.session() as s:
        app = record(s, "rejected")
        app.recruitment_end = "closed"
        app_id = app.id
    sent = inbox(monkeypatch, "Your interview is booked for Monday.", triage=fields(category="interview", summary="Interview booked."))
    mail.track()
    assert sent
    with db.session() as s:
        application = s.get(Application, app_id)
        assert application.status == "rejected" and "Interview booked" in application.last_event


def test_undoing_an_automatic_rejection_restores_what_closing_it_stopped(app_env, monkeypatch):
    from autoapply.api.main import app as api
    from autoapply.models import PrepSession, Task
    with db.session() as s:
        app = record(s, "interview")
        row = RecruitmentRound(application_id=app.id, type="interview", round_number=1)
        s.add(row)
        s.flush()
        reminder = Todo(kind="followup", title="Interview", ref="meeting", round_id=row.id, due_at=AT + timedelta(days=5),
                        payload={"application_id": app.id})
        prep = PrepSession(key="fictional-round", application_id=app.id, round_id=row.id, company=COMPANY, role=TITLE)
        s.add_all([reminder, prep])
        s.flush()
        research = Task(kind="prep_research", ref=f"prep:{prep.id}", payload={"session_id": prep.id, "recruitment_auto": True})
        s.add(research)
        s.flush()
        prep.research = {"task_id": research.id, "state": "queued"}
        app_id, todo_id, task_id, prep_id = app.id, reminder.id, research.id, prep.id
    inbox(monkeypatch)
    mail.track()
    with db.session() as s:
        assert s.get(Application, app_id).status == "rejected"
        assert s.get(Todo, todo_id).status == "done" and s.get(Task, task_id).status == "cancelled"
    change = applications.detail(app_id)["mails"][0]["rejection_correction"]
    undo = TestClient(api).post(f"/api/applications/{app_id}/recruitment-signals/{change['id']}/resolve",
                                json={"decision": "undo_rejection", "revision": change["revision"]})
    assert undo.status_code == 200, undo.text
    with db.session() as s:
        assert s.get(Application, app_id).status == "interview"
        todo = s.get(Todo, todo_id)
        assert todo.status == "open" and not (todo.payload or {}).get("recruitment_inactive")
        assert s.get(Task, task_id).status == "queued" and s.get(PrepSession, prep_id).research["state"] == "queued"


@pytest.mark.parametrize("others", [0, 1])
def test_a_decision_that_names_no_posting_closes_the_only_application_it_can_be_about(app_env, monkeypatch, others):
    """"We will not proceed with your application", with the employer's name and no title - most refusals. With one
    application at the employer it is that one's (it stayed "submitted" and nobody was told); with two, the applicant
    says which."""
    with db.session() as s:
        app_id = record(s).id
        for i in range(others):
            record(s, title="Field Operations Planner", ref=f"other{i}")
    message = mailbox.Message("plain", "staff@example.invalid", "Your application to " + COMPANY, "Thank you for your interest in "
                              + COMPANY + ". " + "After review we will not be proceeding with your application.", AT)
    monkeypatch.setattr(mailbox, "fetch", lambda *a, **kw: [message])
    monkeypatch.setattr(mail, "triage", lambda *a, **kw: fields(job_title=""))
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **kw: sent.append(a))
    mail.track()
    with db.session() as s:
        assert s.get(Application, app_id).status == ("submitted" if others else "rejected")
    assert len(sent) == 1      # (told of the decision - or, with two, asked which application it is about)


def test_the_mail_forwarded_or_answered_is_read_with_the_sender_s_words_and_is_not_theirs_to_cite(monkeypatch, app_env):
    """A recruiter forwarding the manager's invitation ("please see below") reached the model as that one line, and
    the interview was filed as "other" with no date. What stands below is read as context; a decision is still only
    one the sender wrote themselves."""
    got = {}
    monkeypatch.setattr(mail.llm, "json", lambda prompt, schema, **kw: got.update(text=prompt) or fields(category="other"))
    body = ("Please see the details below and confirm.\n\n---------- Forwarded message ---------\n"
            "From: Dana <dana@example.invalid>\n> Your interview is on 12 May at 10:00.\n> " + REJECTION)
    mail.triage("Fwd: Interview", "staff@example.invalid", body, AT)
    numbered, _, below = got["text"].partition("Below the message")
    assert "[1] Please see the details below and confirm." in numbered and "[2]" not in numbered
    assert "Your interview is on 12 May at 10:00." in below and "> " not in below
    assert mail_recruitment.sentences("Fwd: Interview", body) == ["Please see the details below and confirm."]
    signal = mail_recruitment.extract(fields(recruitment={"kind": "outcome", "evidence": REJECTION}), "Fwd: Interview", body, [])
    assert signal["evidence"] == ""      # (a refusal inside the forwarded mail is not this sender's decision)
    mail.triage(SUBJECT, "staff@example.invalid", "Thank you for applying.", AT)
    assert "Below the message" not in got["text"]


def test_an_invitation_read_back_from_before_the_applicant_closed_it_does_not_open_it_again(app_env):
    """Refused by mail, invited after all, then closed by the applicant: the invitation, read back later, is older
    than their word. (Only the refusal mail's time was looked at: it opened the application again.)"""
    with db.session() as s:
        app = record(s, "rejected")
        s.add(stored(app, mid="refusal", disposition="applied"))                       # the refusal mail, at AT
        s.add(ApplicationEvent(application_id=app.id, old="submitted", new="rejected", source="mail", at=AT + timedelta(days=30)))
        s.flush()
        invited = AT + timedelta(days=3)
        # (a refusal recorded from a mail counts as the mail's time, not as the day the mail was read)
        assert mail.reopen_after_rejection(s, app, "interview", invited) is True
        app.status = "rejected"
        s.add(ApplicationEvent(application_id=app.id, old="interview", new="rejected", source="user", at=AT + timedelta(days=9)))
        s.flush()
        assert mail.reopen_after_rejection(s, app, "interview", invited) is False
        assert mail.reopen_after_rejection(s, app, "interview", AT + timedelta(days=12)) is True


@pytest.mark.parametrize("mark", ["Begin forwarded message:", "On Mon, 5 May 2031, Dana Lee <dana@acme.example> wrote:"])
def test_a_forwarded_invitation_keeps_what_it_says_and_an_answered_one_does_not(mark):
    """The time and the sentence copied from a forwarded invitation were checked against the forwarder's own line,
    and dropped. The mail passed on is what a forward tells; a mail quoted below a reply was told before."""
    from autoapply import mail_recruitment as m

    said = "We would like to invite you to an interview on 12 May 2031 at 10:00 PDT."
    body = f"Please see below and confirm.\n\n{mark}\n> From: Dana Lee <dana@acme.example>\n> {said}"
    facts = {"category": "interview", "due_text": "12 May 2031 at 10:00 PDT",
             "recruitment": {"kind": "invitation", "round_type": "interview", "evidence": said}}
    for subject, kept in (("Fwd: Interview with Acme", True), ("Re: Interview with Acme", mark.startswith("Begin"))):
        got = m.extract(facts, subject, body, [])
        assert (got["evidence"] == said and got["time_quoted"]) is kept, (subject, got)
    # a decision is still the sender's own sentence only
    assert "regret" not in " ".join(m.sentences("Fwd: Update", "FYI\n\nBegin forwarded message:\n> We regret to inform you."))


def test_forwarded_deadline_does_not_start_again_on_receipt(app_env):
    from datetime import datetime, timezone
    from autoapply import mail_recruitment as m

    received = datetime(2031, 5, 4, tzinfo=timezone.utc)
    asks = dict(due_from="period", due_text="within 7 days of this e-mail")
    message = "Please complete within 7 days of this e-mail"
    body = "See below.\n---------- Forwarded message ---------\nDate: May 1, 2031\n" + message
    assert "due" not in m.dated_asks(asks, "Fwd: Assessment", body, received)
    assert m.dated_asks(asks, "Assessment", message, received)["due"]
    assert message in m.stated("Fwd: Assessment", body)
    assert message not in m.stated("Re: Fwd: Assessment", "Thanks\nOn Monday someone wrote:\n" + body)
