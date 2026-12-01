"""Recruitment mail is evidence for one round, with replay-safe calendar writes."""
from datetime import datetime, timedelta, timezone

from autoapply import db, mail, mailbox
from autoapply.models import Application, Job, MailEvent, RecruitmentRound, Todo


def _world(monkeypatch):
    db.set_setting("time.zone", "UTC")
    started = datetime.now(timezone.utc).replace(second=0, microsecond=0)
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
               timing="appointment", event="new"):
        body = "\n".join((subject, external_id, schedule_id))
        read[subject] = {"category": category, "company": "Fictional Employer", "job_title": "Prototype Designer",
                         "summary": subject, "event": event, "due": due, "due_zone": "UTC",
                         "recruitment": {"kind": kind, "round_type": type_, "round_number": number,
                                         "external_id": external_id, "schedule_id": schedule_id, "timing": timing,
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
