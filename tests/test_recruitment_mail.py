"""Recruitment mail is evidence for one round, with replay-safe calendar writes."""
from datetime import datetime, timedelta, timezone

from autoapply import db, mail, mailbox
from autoapply.models import Application, Job, MailEvent, RecruitmentRound, Todo


def _world(monkeypatch, *, started=None):
    db.set_setting("time.zone", "UTC")
    started = started or datetime.now(timezone.utc).replace(second=0, microsecond=0)
    with db.session() as s:
        job = Job(source="manual", source_id="mail-rounds", company="Fictional Employer", title="Prototype Designer",
                  apply_url="https://example.invalid/job")
        s.add(job)
        s.flush()
        application = Application(job_id=job.id, status="submitted", submitted_at=started - timedelta(days=10),
                                  created_at=started - timedelta(days=11))
        s.add(application)
        s.flush()
        app_id = application.id
    box: list[mailbox.Message] = []
    read: dict[str, dict] = {}
    monkeypatch.setattr(mailbox, "fetch", lambda *args, **kwargs: list(box))
    monkeypatch.setattr(mail, "triage", lambda subject, *args: read[subject])

    def submit(mid, subject, kind, *, type_="technical_interview", thread="", offset=0,
               category="interview", external_id="", schedule_id="", number=0, due="", outcome="", scope="",
               timing="appointment", event="new", due_from="", due_text="", due_zone="UTC", application_pause="",
               extension_evidence="", extension_link=""):
        body = "\n".join((subject, external_id, schedule_id, due_text, application_pause, extension_evidence, extension_link))
        read[subject] = {"category": category, "company": "Fictional Employer", "job_title": "Prototype Designer",
                         "summary": subject, "event": event, "due": due, "due_zone": due_zone, "due_from": due_from, "due_text": due_text,
                         "links": [{"url": extension_link, "what": "Review extension"}] if extension_link else [],
                         "recruitment": {"kind": kind, "round_type": type_, "round_number": number,
                                         "external_id": external_id, "schedule_id": schedule_id, "timing": timing,
                                         "application_pause": application_pause, "extension_evidence": extension_evidence,
                                         "extension_link": extension_link,
                                         "outcome": outcome, "cancellation_scope": scope, "evidence": subject}}
        box.append(mailbox.Message(mid, "recruitment@example.invalid", subject, body, started + timedelta(minutes=offset), thread))
        return mail.track()["new_mail"]

    return app_id, started, submit


def test_assessment_reminders_and_a_second_assessment_have_stable_round_ids(app_env, monkeypatch):
    app_id, started, submit = _world(monkeypatch)
    due = (started + timedelta(days=10)).date().isoformat()
    kwargs = {"category": "assessment", "type_": "online_assessment", "timing": "deadline", "due": due}
    assert submit("oa-a", "Round 1 Coding Assessment", "invitation", external_id="assessment-provider-A", number=1,
                  thread="coding", **kwargs) == 1
    for idx in range(3):
        assert submit(f"reminder-{idx}", f"Assessment reminder {idx}", "reminder", external_id="assessment-provider-A",
                      offset=idx + 1, event="reminder", **kwargs) == 1
    assert submit("oa-b", "Round 2 Work Simulation", "next_round", external_id="assessment-provider-B", number=2,
                  thread="coding", offset=5, **kwargs) == 1
    assert submit("oa-done", "Round 1 coding assessment was submitted", "completion", number=1, offset=6, **kwargs) == 1
    assert submit("oa-b", "Round 2 Work Simulation", "next_round", external_id="assessment-provider-B", number=2,
                  thread="coding", offset=5, **kwargs) == 0

    with db.session() as s:
        rounds = s.query(RecruitmentRound).filter_by(application_id=app_id).order_by(RecruitmentRound.round_number).all()
        assert [(r.round_number, r.execution_status, r.outcome) for r in rounds] == [
            (1, "completed", "pending_feedback"), (2, "pending", "unknown"),
        ]
        assert s.query(MailEvent).filter_by(round_id=rounds[0].id).count() == 5
        assert s.query(MailEvent).filter_by(round_id=rounds[1].id).count() == 1
        assert [(t.round_id, t.status) for t in s.query(Todo).filter_by(kind="followup").order_by(Todo.id)] == [
            (rounds[0].id, "done"), (rounds[1].id, "open"),
        ]


def test_reschedules_keep_the_round_and_event_and_an_old_mail_cannot_replace_a_manual_date(app_env, monkeypatch):
    from autoapply import reminders

    app_id, started, submit = _world(monkeypatch)
    when = (started + timedelta(days=7)).replace(tzinfo=None)
    original, moved, manual = when, when + timedelta(days=2), when + timedelta(days=3)
    assert submit("initial", "Technical Interview", "invitation", thread="interview", due=original.isoformat()) == 1
    assert submit("move", "Interview has moved to a new time", "reschedule", thread="interview", due=moved.isoformat(),
                  offset=5, event="changed") == 1
    with db.session() as s:
        row = s.query(RecruitmentRound).filter_by(application_id=app_id).one()
        event = s.query(Todo).filter_by(round_id=row.id, kind="followup").one()
        assert event.due_at == moved
        round_id, event_id = row.id, event.id
    reminders.set_due(event_id, manual)
    assert submit("old-move", "Older interview schedule", "reschedule", thread="interview", due=original.isoformat(),
                  offset=3, event="changed") == 1
    assert submit("conflict", "Different interview schedule", "reschedule", thread="interview", due=original.isoformat(),
                  offset=8, event="changed") == 1
    with db.session() as s:
        assert s.query(RecruitmentRound).count() == 1
        assert s.query(Todo).filter_by(round_id=round_id, kind="followup").count() == 1
        assert s.get(Todo, event_id).due_at == manual
        assert s.query(MailEvent).filter_by(message_id="old-move").one().recruitment_signal["disposition"] == "stale"
    review = mail.pending_recruitment_signals(app_id)
    assert [row["signal"]["reason"] for row in review] == ["manual_conflict"]
    result = mail.resolve_recruitment_signal(app_id, review[0]["id"], {"decision": "link", "round_id": round_id})
    assert result["round_id"] == round_id and result["signal"]["disposition"] == "applied"
    with db.session() as s:
        assert s.get(Todo, event_id).due_at == original


def test_round_outcome_does_not_reject_the_application_and_an_ambiguous_mail_can_be_resolved(app_env, monkeypatch):
    app_id, _, submit = _world(monkeypatch)
    assert submit("first", "Technical Interview", "invitation", thread="round-one") == 1
    assert submit("new", "Please join another Technical Interview", "next_round", thread="round-two", offset=1) == 1
    assert submit("said-no", "The technical interview was unsuccessful", "outcome", category="rejection",
                  thread="round-one", offset=2, outcome="failed") == 1
    assert submit("ambiguity", "Please confirm the interview time", "schedule_confirmation", offset=3, event="changed") == 1
    with db.session() as s:
        rows = s.query(RecruitmentRound).filter_by(application_id=app_id).order_by(RecruitmentRound.id).all()
        assert len(rows) == 2
        assert (rows[0].execution_status, rows[0].outcome, rows[1].outcome) == ("invited", "failed", "unknown")
        assert s.get(Application, app_id).status == "interview"
        selected = rows[1].id
    review = mail.pending_recruitment_signals(app_id)
    assert [row["signal"]["reason"] for row in review] == ["unidentified_round"]
    assert mail.resolve_recruitment_signal(app_id, review[0]["id"], {"decision": "link", "round_id": selected})["round_id"] == selected
    assert mail.pending_recruitment_signals(app_id) == []

def test_cancelling_one_calendar_event_does_not_cancel_a_multi_event_round(app_env, monkeypatch):
    app_id, started, submit = _world(monkeypatch)
    scheduled = (started + timedelta(days=9)).replace(tzinfo=None)
    assert submit("segment-1", "Round 1 technical panel schedule", "invitation", number=1, thread="panel",
                  schedule_id="meeting-segment-1", external_id="panel-123", due=scheduled.isoformat()) == 1
    assert submit("segment-2", "Round 1 technical panel additional session", "schedule_confirmation", number=1, thread="panel",
                  schedule_id="meeting-segment-2", external_id="panel-123", offset=1,
                  due=(scheduled + timedelta(hours=2)).isoformat(), event="changed") == 1
    assert submit("segment-cancel", "The first panel meeting has been cancelled, other meetings remain scheduled", "cancellation",
                  scope="event", schedule_id="meeting-segment-1", external_id="panel-123", thread="panel",
                  offset=2, event="cancelled") == 1
    with db.session() as s:
        row = s.query(RecruitmentRound).filter_by(application_id=app_id).one()
        assert row.execution_status == "scheduled" and row.outcome == "unknown"
        items = s.query(Todo).filter_by(round_id=row.id, kind="followup").order_by(Todo.id).all()
        assert [(item.status, bool(item.payload.get("cancelled"))) for item in items] == [("done", True), ("open", False)]


def test_background_and_reference_requests_keep_separate_rounds_and_pending_actions(app_env, monkeypatch):
    app_id, _, submit = _world(monkeypatch)
    assert submit("background", "Please upload the background verification documents", "background_check",
                  category="info_request", type_="background_check", thread="verification") == 1
    assert submit("references", "Please supply the requested referee contacts", "reference_check",
                  category="info_request", type_="reference_check", thread="verification", offset=1) == 1
    with db.session() as s:
        rows = s.query(RecruitmentRound).filter_by(application_id=app_id).order_by(RecruitmentRound.id).all()
        assert [(row.type, row.execution_status) for row in rows] == [("background_check", "pending"), ("reference_check", "pending")]
        for row in rows:
            assert s.query(Todo).filter_by(kind="followup", round_id=row.id, status="open").one().payload["category"] == "info_request"

def test_relative_assessment_deadline_is_computed_from_the_evidenced_period(app_env):
    from autoapply.mail_recruitment import dated_asks

    db.set_setting("time.zone", "UTC")
    received = datetime(2031, 1, 2, 10, tzinfo=timezone.utc)
    asks = {"due_from": "period", "due": "2090-01-01", "due_text": "within 14 days"}
    message = "Please complete the assessment within 14 days."
    assert dated_asks(asks, "Assessment", message, received)["due"] == "2031-01-16"
    assert "due" not in dated_asks(asks, "Assessment", "Please check the assessment.", received)


def test_expired_assessment_and_confirmed_extension_share_round_and_preparation(app_env, monkeypatch):
    from autoapply import agenda, alarms, applications, checkin, clock
    from autoapply.prep import sessions

    start = datetime(2033, 1, 10, 10, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: start.replace(tzinfo=None))
    aid, _, submit = _world(monkeypatch, started=start)
    options = {"category": "assessment", "type_": "online_assessment", "thread": "assessment", "timing": "deadline"}
    assert submit("invite", "Assessment invitation", "invitation", due="2033-01-20", **options) == 1
    initial = applications.detail(aid)["recruitment"]["rounds"][0]
    rid, tid = initial["id"], initial["events"][0]["id"]
    prep = sessions.create(round_id=rid)
    sessions.update(prep["id"], notes="Practice notes remain.")
    alarms.add(f"todo:{tid}", 1440)
    assert submit("expired", "The assessment has expired", "assessment_expired", **options, offset=16 * 1440,
                  application_pause="Your application is temporarily inactive.",
                  extension_evidence="You may request an extension.", extension_link="https://example.invalid/extend") == 1

    listed = next(row for row in applications.listing() if row["id"] == aid)
    detail = applications.detail(aid)
    assert detail["lifecycle"] == listed["lifecycle"] == "inactive"
    assert detail["recruitment"] == listed["recruitment"]
    round_ = detail["recruitment"]["rounds"][0]
    assert round_["execution_status"] == "pending" and round_["outcome"] == "unknown"
    assert round_["assessment_availability"] == round_["events"][0]["status"] == "expired"
    assert detail["recruitment"]["actions"][0]["type"] == "review_extension"
    with db.session() as s:
        recovery = s.query(Todo).filter_by(round_id=rid, status="open").one()
        assert recovery.payload["link"] == "https://example.invalid/extend"
        assert detail["recruitment"]["actions"][0]["target_ref"] == f"todo:{recovery.id}"
    assert sessions.for_todo(tid)["due_at"] is None
    assert sessions.for_todo(tid)["next_action"]["kind"] == "done"
    original_day = start.date() + timedelta(days=10)
    event = next(item for item in agenda.items(original_day, original_day + timedelta(days=1)) if item["round_id"] == rid)
    assert event["event_status"] == "expired" and not event["reminders_active"]
    assert checkin.ask_due(datetime(2033, 1, 21, 1)) == 0

    assert submit("extension", "The assessment deadline has been extended", "assessment_extended", offset=18 * 1440,
                  due="2033-02-08", **options) == 1
    restored = applications.detail(aid)
    assert restored["lifecycle"] == "in_process"
    renewed, = restored["recruitment"]["rounds"]
    assert renewed["id"] == rid and renewed["assessment_availability"] == "available"
    assert renewed["events"][0]["id"] == tid
    assert renewed["deadline"]["confirmed_at"] == "2033-02-08"
    assert [candidate["at"] for candidate in renewed["deadline"]["candidates"]] == ["2033-01-20", "2033-02-08"]
    retained = sessions.for_todo(tid)
    assert retained["id"] == prep["id"] and retained["notes"] == "Practice notes remain."
    assert retained["due_at"] == "2033-02-08T00:00"
    with db.session() as s:
        assert s.query(Todo).filter_by(round_id=rid, status="open").one().id == tid
    assert alarms.of(f"todo:{tid}")


def test_disagreeing_deadline_sources_require_confirmation_across_surfaces(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply import agenda, applications, checkin, clock
    from autoapply.api.main import app
    from autoapply.prep import sessions

    start = datetime(2026, 11, 27, 14, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: start.replace(tzinfo=None))
    aid, _, submit = _world(monkeypatch, started=start)
    options = {"category": "assessment", "type_": "online_assessment", "thread": "assessment", "timing": "deadline", "due_from": "period"}
    assert submit("invite", "Your assessment is ready", "invitation", due_text="7 days from the date of this email", **options) == 1
    assert submit("reminder", "Assessment reminder", "reminder", offset=2 * 1440, due="2026-12-04",
                  due_text="4 days from the date of this email", event="reminder", **options) == 1
    detail = applications.detail(aid)
    round_, = detail["recruitment"]["rounds"]
    event, = round_["events"]
    resolution = round_["deadline"]
    assert resolution["status"] == "conflict" and resolution["confirmed_at"] is None
    assert resolution["planning_at"] == "2026-12-03"
    assert [(c["message_id"], c["at"], c["offset"]) for c in resolution["candidates"]] == [
        ("invite", "2026-12-04", {"days": 7}), ("reminder", "2026-12-03", {"days": 4}),
    ]
    assert detail["recruitment"]["actions"][0]["type"] == "resolve_deadline"
    prep = sessions.create(round_id=round_["id"])
    assert prep["due_at"] is None and prep["deadline"] == resolution
    calendar = agenda.items(start.date(), start.date() + timedelta(days=9))
    occurrence = next(item for item in calendar if item["round_id"] == round_["id"])
    assert occurrence["deadline"] == resolution and not occurrence["reminders_active"]
    assert checkin.ask_due(datetime(2026, 12, 5, 14)) == 0

    url = f"/api/applications/{aid}/rounds/{round_['id']}"
    response = TestClient(app).patch(url, json={"revision": round_["revision"], "event": {"id": event["id"], "due_at": "2026-12-04"}})
    assert response.status_code == 200, response.text
    confirmed = response.json()["recruitment"]["rounds"][0]["deadline"]
    assert confirmed["status"] == "confirmed" and confirmed["confirmed_at"] == "2026-12-04"
    assert confirmed["candidates"][:2] == resolution["candidates"]
    assert sessions.for_todo(event["id"])["due_at"] == "2026-12-04T00:00"


def test_an_imported_assessment_can_be_corrected_to_an_interview(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply import applications
    from autoapply.api.main import app

    aid, _, submit = _world(monkeypatch)
    assert submit("invite", "Assessment invitation", "invitation", category="assessment", type_="online_assessment") == 1
    round_, = applications.detail(aid)["recruitment"]["rounds"]
    assert round_["assessment_availability"] == "available"
    response = TestClient(app).patch(f"/api/applications/{aid}/rounds/{round_['id']}",
                                     json={"revision": round_["revision"], "type": "technical_interview"})
    assert response.status_code == 200, response.text
    corrected, = response.json()["recruitment"]["rounds"]
    assert corrected["type"] == "technical_interview" and corrected["assessment_availability"] == "unknown"


def test_an_explicit_zone_confirms_the_same_assumed_deadline(app_env, monkeypatch):
    from autoapply import applications

    aid, started, submit = _world(monkeypatch, started=datetime(2033, 1, 15, 10, tzinfo=timezone.utc))
    options = {"category": "assessment", "type_": "online_assessment", "thread": "assessment", "timing": "deadline"}
    due = (started + timedelta(days=5)).isoformat(timespec="minutes")[:16]
    assert submit("invite", "Assessment invitation", "invitation", due=due, due_zone="", **options) == 1
    first, = applications.detail(aid)["recruitment"]["rounds"]
    assert first["deadline"]["status"] == "candidate"
    assert submit("reminder", "Assessment reminder", "reminder", due=due, event="reminder", offset=180, **options) == 1
    round_, = applications.detail(aid)["recruitment"]["rounds"]
    assert round_["deadline"]["status"] == "confirmed"
    assert round_["deadline"]["confirmed_at"] == first["deadline"]["planning_at"]


def test_confirming_an_original_deadline_restores_the_unanswered_checkin(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply import applications, checkin
    from autoapply.api.main import app

    start = datetime(2033, 1, 15, 10, tzinfo=timezone.utc)
    aid, _, submit = _world(monkeypatch, started=start)
    options = {"category": "assessment", "type_": "online_assessment", "thread": "assessment", "timing": "deadline"}
    due = start.replace(tzinfo=None) + timedelta(days=2)
    assert submit("invite", "Assessment invitation", "invitation", due=due.isoformat(timespec="minutes"), **options) == 1
    after_due = due + timedelta(hours=1)
    assert checkin.ask_due(after_due) == 1
    assert submit("reminder", "Assessment reminder", "reminder", due=(due + timedelta(days=1)).isoformat(timespec="minutes"),
                  event="reminder", offset=2 * 1440 + 120, **options) == 1
    round_, = applications.detail(aid)["recruitment"]["rounds"]
    assert round_["deadline"]["status"] == "conflict"
    assert checkin.ask_due(after_due) == 0
    event, = round_["events"]
    response = TestClient(app).patch(f"/api/applications/{aid}/rounds/{round_['id']}",
                                     json={"revision": round_["revision"], "event": {"id": event["id"], "due_at": due.isoformat(timespec="minutes")}})
    assert response.status_code == 200, response.text
    assert checkin.ask_due(after_due) == 1
    assert checkin.ask_due(after_due) == 0


def test_legacy_assessment_cancellation_repair_uses_attributed_source_quote(app_env, monkeypatch):
    from autoapply import applications, mail_recruitment

    aid, started, submit = _world(monkeypatch)
    options = {"category": "assessment", "type_": "online_assessment", "thread": "assessment", "timing": "deadline"}
    due = (started + timedelta(days=5)).date().isoformat()
    assert submit("invite", "Assessment invitation", "invitation", due=due, **options) == 1
    with monkeypatch.context() as old_classifier:
        old_classifier.setattr(mail_recruitment, "legacy_expiry", lambda evidence: {})
        assert submit("closed", "Your assessment has expired. Your application is temporarily inactive. You may request an extension.",
                      "cancellation", offset=1, scope="round", event="cancelled", **options) == 1
    before = applications.detail(aid)["recruitment"]["rounds"][0]
    assert before["execution_status"] == "cancelled"
    db.init_db()
    db.init_db()
    after = applications.detail(aid)
    round_, = after["recruitment"]["rounds"]
    assert round_["id"] == before["id"] and round_["execution_status"] == "pending" and round_["outcome"] == "unknown"
    assert round_["events"][0]["id"] == before["events"][0]["id"]
    assert round_["events"][0]["status"] == "expired"
    assert after["lifecycle"] == "inactive"
    assert after["recruitment"]["actions"][0]["type"] == "review_extension"
    with db.session() as s:
        assert s.query(Todo).filter_by(round_id=round_["id"], status="open").count() == 1


def test_legacy_deadline_migration_recovers_associated_reminder_evidence(app_env, monkeypatch):
    from autoapply import applications, clock

    start = datetime(2026, 11, 27, 14, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: start.replace(tzinfo=None))
    aid, _, submit = _world(monkeypatch, started=start)
    options = {"category": "assessment", "type_": "online_assessment", "thread": "assessment", "timing": "deadline", "due_from": "period"}
    assert submit("invite", "Your assessment is ready", "invitation", due_text="7 days from the date of this email", **options) == 1
    assert submit("reminder", "Assessment reminder", "reminder", offset=2 * 1440,
                  due_text="4 days from the date of this email", event="reminder", **options) == 1
    with db.session() as s:
        reminder = s.query(MailEvent).filter_by(message_id="reminder").one()
        reminder.recruitment_signal = {**reminder.recruitment_signal, "disposition": "associated"}
        item = s.query(Todo).filter_by(round_id=reminder.round_id, kind="followup", due_at=datetime(2026, 12, 3)).one()
        item.due_at = datetime(2026, 12, 4)
        item.payload = {key: val for key, val in item.payload.items() if key != "deadline"}
        s.query(Todo).filter_by(round_id=reminder.round_id, due_at=None).delete()
        tid = item.id
    db.init_db()
    db.init_db()
    round_, = applications.detail(aid)["recruitment"]["rounds"]
    assert round_["events"][0]["id"] == tid
    assert round_["deadline"]["status"] == "conflict" and round_["deadline"]["planning_at"] == "2026-12-03"
    assert len(round_["deadline"]["candidates"]) == 2
    with db.session() as s:
        assert s.query(Todo).filter_by(round_id=round_["id"], due_at=None).count() == 1


def test_reminder_keeps_deadline_referenced_to_original_invitation(app_env, monkeypatch):
    from autoapply import applications

    start = datetime(2033, 1, 10, 10, tzinfo=timezone.utc)
    aid, _, submit = _world(monkeypatch, started=start)
    options = {"category": "assessment", "type_": "online_assessment", "thread": "assessment", "timing": "deadline", "due_from": "period"}
    assert submit("invite", "Your assessment is ready", "invitation", due_text="7 days from the date of this email", **options) == 1
    assert submit("reminder", "Assessment reminder", "reminder", offset=2 * 1440,
                  due_text="7 days from your original invitation", event="reminder", **options) == 1
    resolution = applications.detail(aid)["recruitment"]["rounds"][0]["deadline"]
    assert resolution["status"] == "confirmed" and resolution["confirmed_at"] == "2033-01-17"
    assert [candidate["reference"] for candidate in resolution["candidates"]] == ["message", "invitation"]


def test_a_confirmation_from_the_subsidiary_whose_form_it_was_made_on_is_the_applications(app_env):
    """A parent company's site listed its subsidiary's opening; the application was made on the subsidiary's own board
    and its confirmation named the subsidiary. Filed under the parent's name, no application was "at" that employer:
    the mail went to "which application is this?". Where the form was says who the application was made to."""
    from autoapply.mail_identity import names_in_address

    assert names_in_address("https://job-boards.greenhouse.io/streamco/jobs/8886605002/confirmation") == {"streamco"}
    assert names_in_address("https://acme.wd1.myworkdayjobs.com/en-US/External/job/1") == {"acme"}
    assert names_in_address("https://boards.greenhouse.io/embed/job_app?for=acme") == set()      # (nothing in it names the employer)
    sent = datetime(2026, 12, 6, 15, 10, tzinfo=timezone.utc)
    with db.session() as s:
        kept = Job(source="parentco", source_id="10000002", company="ParentCo", title="Software Engineering Intern", status="queued", online=1,
                   apply_url="https://www.parentco.example/en/jobs/10000002/software-engineering-intern")
        twin = Job(source="parentco", source_id="10000006", company="ParentCo", title="Software Engineering Intern", status="queued", online=1,
                   apply_url="https://www.parentco.example/en/jobs/10000006/software-engineering-intern")
        other = Job(source="parentco", source_id="10000009", company="ParentCo", title="Data Engineer Intern", status="queued", online=1,
                    apply_url="https://www.parentco.example/en/jobs/10000009/data-engineer-intern")
        s.add_all([kept, twin, other])
        s.flush()
        twin.duplicate_of = kept.id
        s.add_all([Application(job_id=kept.id, status="submitted", submitted_at=sent, evidence={"url": "https://job-boards.greenhouse.io/streamco/jobs/8886605002/confirmation"}),
                   Application(job_id=twin.id, status="withdrawn"),      # the other listing, set aside
                   Application(job_id=other.id, status="submitted", submitted_at=sent, evidence={"url": "https://www.parentco.example/done"})])
        s.flush()
        want = s.query(Application).filter_by(job_id=kept.id).one().id
    got = mail.match_application("StreamCo", "Thank you for applying to StreamCo", sent, "Thank you for applying to StreamCo\nWe received your application.",
                                 subject="Thank you for applying to StreamCo", explicit_title=False)
    assert got == want
    # a mail from the parent itself about that title is still the parent's posting's - and one naming nobody's form is nobody's
    assert mail.match_application("ParentCo", "Software Engineering Intern", sent, "Software Engineering Intern\nThanks.", subject="Software Engineering Intern") == want
    assert mail.match_application("OtherCo", "Thank you for applying", sent, "Thank you for applying to OtherCo", subject="Thank you for applying", explicit_title=False) is None
