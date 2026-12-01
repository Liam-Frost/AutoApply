"""Shared recruitment identity across calendars, preparation, follow-ups and analytics."""
from datetime import date, datetime

from autoapply import agenda, analytics, checkin, db, ics, recruitment, reminders
from autoapply.models import Application, Job, PrepSession, RecruitmentRound, Todo
from autoapply.prep import experience, sessions


def _application():
    with db.session() as s:
        job = Job(source="manual", source_id="recruitment-integration", company="Example Studio", title="Engineer")
        s.add(job)
        s.flush()
        application = Application(job_id=job.id, status="submitted", submitted_at=datetime(2026, 11, 3))
        s.add(application)
        s.flush()
        return application.id


def test_parallel_rounds_own_their_preparation_and_calendar(app_env):
    aid = _application()
    with db.session() as s:
        application = s.get(Application, aid)
        first = recruitment.create(s, application, type="online_assessment", execution_status="pending", round_number=1)
        second = recruitment.create(s, application, type="online_assessment", execution_status="pending", round_number=2)
        extra = recruitment.create(s, application, type="video_assessment", execution_status="pending")
        first_id, second_id, extra_id = first.id, second.id, extra.id
    first_event = reminders.from_mail(aid, "Engineer", "assessment", "new", "", {"due": "2033-01-01"}, "invite-one", round_id=first_id)
    second_event = reminders.from_mail(aid, "Engineer", "assessment", "new", "", {"due": "2033-01-05"}, "invite-two", round_id=second_id)
    reminders.from_mail(aid, "Engineer", "assessment", "reminder", "", {"due": "2033-01-01"}, "remind-one", round_id=first_id)
    assert first_event != second_event
    first_prep = sessions.create(todo_id=first_event)
    second_prep = sessions.create(round_id=second_id)
    assert first_prep["round_id"] == first_id
    assert second_prep["id"] != first_prep["id"]
    assert sessions.create(round_id=first_id)["id"] == first_prep["id"]
    assert any(r["round_id"] == extra_id and r["session_id"] is None for r in sessions.hub()["rows"])
    sessions.update(first_prep["id"], status="done")
    with db.session() as s:
        assert s.get(RecruitmentRound, first_id).execution_status == "pending"
        assert s.get(RecruitmentRound, first_id).outcome == "unknown"
    assert reminders.from_mail(aid, "Engineer", "assessment", "changed", "", {"due": "2033-02-01"}, "reschedule-one", round_id=first_id) == first_event
    assert sessions.for_todo(first_event)["id"] == first_prep["id"]
    assert sessions.for_todo(first_event)["due_at"] == "2033-02-01T00:00"
    with db.session() as s:
        assert s.query(Todo).filter_by(round_id=first_id).count() == 1
        assert s.get(Todo, first_event).payload["schedule_history"][0]["start"] == "2033-01-01T00:00:00"
        recruitment.update(s, s.get(RecruitmentRound, first_id), execution_status="completed")
    stats = analytics.applications(analytics.window())["recruitment"]["by_round_type"]
    oa = next(row for row in stats if row["type"] == "online_assessment")
    assert (oa["applications"], oa["rounds"], oa["execution"]["completed"]) == (1, 2, 1)
    assert oa["known_completed_pass_rate"] is None


def test_checkin_needs_explicit_fact_and_terminal_stops_pending_work(app_env, monkeypatch):
    from autoapply import notify

    monkeypatch.setattr(notify, "send", lambda *_args, **_kwargs: True)
    aid = _application()
    with db.session() as s:
        application = s.get(Application, aid)
        hiring_round = recruitment.create(s, application, type="technical_interview", execution_status="scheduled")
        item = reminders.schedule_round(s, hiring_round, start="2033-03-04T09:00", end="2033-03-04T10:00")
        rid, tid = hiring_round.id, item.id
    when = datetime(2033, 3, 4, 11)
    prep = sessions.create(round_id=rid)
    assert checkin.ask_due(when) == 1
    with db.session() as s:
        assert s.get(RecruitmentRound, rid).execution_status == "scheduled"
        assert sessions.next_action(s, s.get(PrepSession, prep["id"]), at=when)["kind"] == "confirm_completion"
        card = s.query(Todo).filter_by(kind="checkin", round_id=rid).one()
        cid = card.id
    result = checkin.answer(cid, done=True)
    assert result["todo_id"] == tid
    reflected = experience.draft(prep["id"], "Practiced a concise project walkthrough beforehand.")
    assert experience.confirm(reflected["id"])["round_id"] == rid
    with db.session() as s:
        hiring_round = s.get(RecruitmentRound, rid)
        assert (hiring_round.execution_status, hiring_round.outcome) == ("completed", "pending_feedback")
        application = s.get(Application, aid)
        next_round = recruitment.create(s, application, type="technical_interview", execution_status="scheduled")
        pending = reminders.schedule_round(s, next_round, start="2033-03-05T09:00")
        pending_id, next_id = pending.id, next_round.id
        application.recruitment_end = "rejected"
        reminders.stop_recruitment(s, aid)
    assert analytics.applications(analytics.window())["total"]["rejected"] == 1
    assert checkin.ask_due(datetime(2033, 3, 5, 11)) == 0
    calendar = agenda.items(date(2033, 3, 5), date(2033, 3, 6))
    item = next(x for x in calendar if x["id"] == f"todo:{pending_id}")
    assert item["round_id"] == next_id and not item["reminders_active"]
    assert f"UID:todo:{pending_id}@autoapply" not in ics.build(calendar)
    with db.session() as s:
        assert s.get(RecruitmentRound, next_id).execution_status == "scheduled"
        assert s.get(RecruitmentRound, next_id).outcome == "unknown"
        assert s.get(Todo, pending_id).status == "done"
