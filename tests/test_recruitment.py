from datetime import datetime

from fastapi.testclient import TestClient

from autoapply import db, lifecycle, recruitment
from autoapply.models import Application, Job, MailEvent, PrepSession, RecruitmentRound, Task, Todo
from autoapply.recruitment_migration import backfill


def application(status="submitted"):
    with db.session() as s:
        job = Job(source="manual", source_id="fixture-posting", company="Example Systems", title="Developer")
        s.add(job)
        s.flush()
        a = Application(job_id=job.id, status=status)
        s.add(a)
        s.flush()
        return a.id


def test_manual_rounds_calendar_prep_and_terminal_lifecycle(app_env):
    from autoapply.api.main import app

    aid = application()
    client = TestClient(app)
    path = f"/api/applications/{aid}"
    response = client.post(path + "/rounds", json={
        "type": "online_assessment", "round_number": 1, "execution_status": "completed",
    })
    assert response.status_code == 200, response.text
    first = response.json()["round_id"]
    response = client.post(path + "/rounds", json={
        "type": "online_assessment", "round_number": 2, "name": "Work simulation",
        "execution_status": "pending", "event": {"due_at": "2099-12-06T15:00"},
    })
    assert response.status_code == 200, response.text
    second = response.json()["round_id"]
    assert second != first
    out = response.json()
    assert out["lifecycle"] == "in_process"
    assert out["recruitment"]["primary_round_id"] == second
    rows = {r["id"]: r for r in out["recruitment"]["rounds"]}
    assert rows[first]["outcome"] == "pending_feedback"
    assert rows[second]["events"][0]["due_at"] == "2099-12-06T15:00:00"
    prep = client.post(path + f"/rounds/{second}/preparation")
    assert prep.status_code == 200, prep.text
    edited = client.patch(path + f"/rounds/{second}", json={
        "revision": rows[second]["revision"], "event": {
            "id": rows[second]["events"][0]["id"], "due_at": "2099-12-08T12:00",
        },
    })
    assert edited.status_code == 200, edited.text
    changed = next(r for r in edited.json()["recruitment"]["rounds"] if r["id"] == second)
    assert changed["preparation"]["id"] == prep.json()["id"]
    assert changed["events"][0]["id"] == rows[second]["events"][0]["id"]
    assert client.patch(path + f"/rounds/{second}", json={"revision": rows[second]["revision"], "outcome": "passed"}).status_code == 409
    assert client.post(path + "/recruitment-end", json={"status": "closed", "reason": "Position cancelled"}).status_code == 200
    out = client.get(path).json()
    assert out["lifecycle"] == "closed"
    assert out["lifecycle_reason"] == "Position cancelled"
    assert out["recruitment"]["actions"] == []
    assert not any(r["outcome"] == "failed" for r in out["recruitment"]["rounds"])
    with db.session() as s:
        assert s.get(PrepSession, prep.json()["id"]).round_id == second
        assert s.get(Todo, changed["events"][0]["id"]).payload["recruitment_inactive"]


def test_temporal_status_does_not_complete_a_round(app_env):
    aid = application()
    with db.session() as s:
        a = s.get(Application, aid)
        r = recruitment.create(s, a, type="technical_interview", execution_status="scheduled")
        s.add(Todo(kind="followup", ref=f"round:{r.id}", due_at=datetime(2026, 11, 20, 13),
                   round_id=r.id, payload={"category": "interview"}))
        s.flush()
        lifecycle_state, projection = recruitment.overview(a, recruitment.context(s), at=datetime(2026, 11, 21, 12))
        assert lifecycle_state == "in_process"
        assert projection["actions"][0]["type"] == "confirm_completion"
        assert projection["rounds"][0]["execution_status"] == "scheduled"
        assert projection["rounds"][0]["outcome"] == "unknown"


def test_backfilled_cancellation_stays_cancelled_and_does_not_require_confirmation(app_env):
    aid = application("interview")
    with db.session() as s:
        s.add(Todo(kind="followup", status="done", due_at=datetime(2025, 1, 1, 9),
                   payload={"category": "interview", "application_id": aid, "cancelled": True}))
    backfill()
    with db.session() as s:
        _, projection = recruitment.overview(s.get(Application, aid), recruitment.context(s), at=datetime(2025, 1, 2))
        assert projection["rounds"][0]["events"][0]["status"] == "cancelled"
        assert not projection["actions"]


def test_closing_recruitment_requires_the_active_application_run_to_finish(app_env):
    from autoapply.api.main import app

    aid = application("executing")
    with db.session() as s:
        a = s.get(Application, aid)
        t = Task(kind="apply", ref=f"job:{a.job_id}", status="running")
        s.add(t)
        s.flush()
        task_id = t.id
    client = TestClient(app)
    path = f"/api/applications/{aid}/recruitment-end"
    body = {"status": "closed", "reason": "The position was closed"}
    assert client.post(path, json=body).status_code == 409
    with db.session() as s:
        assert s.get(Application, aid).recruitment_end is None
        s.get(Task, task_id).status = "cancelled"
    assert client.post(path, json=body).json()["lifecycle"] == "closed"


def test_backfill_counts_every_existing_round_without_a_migration_key(app_env):
    aid = application("interview")
    with db.session() as s:
        a = s.get(Application, aid)
        recruitment.create(s, a, type="technical_interview", execution_status="scheduled")
        recruitment.create(s, a, type="background_check", execution_status="in_progress")
    db.init_db()
    db.init_db()
    with db.session() as s:
        rows = s.query(RecruitmentRound).filter_by(application_id=aid).order_by(RecruitmentRound.id).all()
        assert [r.type for r in rows] == ["technical_interview", "background_check"]


def test_backfill_preserves_links_without_inventing_a_round_number_or_result(app_env):
    aid = application("interview")
    with db.session() as s:
        s.add(MailEvent(message_id="fixture-invite", category="interview", application_id=aid))
        t = Todo(kind="followup", ref="legacy", status="done", due_at=datetime(2026, 5, 4, 12),
                 payload={"category": "interview", "application_id": aid, "message_id": "fixture-invite"})
        s.add(t)
        s.flush()
        s.add(PrepSession(key=f"todo:{t.id}", application_id=aid, todo_id=t.id, status="done"))
    backfill()
    backfill()
    with db.session() as s:
        assert s.query(Application).count() == s.query(MailEvent).count() == s.query(Todo).count() == s.query(PrepSession).count() == 1
        row = s.query(RecruitmentRound).one()
        assert row.round_number is None
        assert row.execution_status == row.outcome == "unknown"
        assert s.query(MailEvent).one().round_id == s.query(Todo).one().round_id == s.query(PrepSession).one().round_id == row.id


def test_rejection_stops_reminders_without_inventing_a_round_result(app_env):
    from autoapply import agenda, reminders

    aid = application()
    with db.session() as s:
        a = s.get(Application, aid)
        r = recruitment.create(s, a, type="technical_interview", execution_status="scheduled")
        t = reminders.schedule_round(s, r, start="2099-12-07T15:00")
        rid, tid = r.id, t.id
        linked = agenda.store_own(s, "Interview", datetime(2099, 12, 7), all_day=True, application_id=aid,
                                  recruitment_round_id=rid, recruitment_event="meeting")
        other = agenda.store_own(s, "A personal reminder", datetime(2099, 12, 7), all_day=True, application_id=aid)
        lifecycle.move(a, "rejected", source="mail")
    with db.session() as s:
        a, r, t = s.get(Application, aid), s.get(RecruitmentRound, rid), s.get(Todo, tid)
        assert recruitment.lifecycle_of(a) == "rejected" and t.payload["recruitment_inactive"]
        assert s.get(Todo, linked).payload["recruitment_inactive"]
        assert s.get(Todo, other).status == "open"
        assert r.execution_status == "scheduled" and r.outcome == "unknown"


def test_reassigning_calendar_evidence_preserves_the_preparation_session(app_env):
    from autoapply.api.main import app

    aid = application()
    api = TestClient(app)
    url = f"/api/applications/{aid}/rounds"
    first = api.post(url, json={"type": "technical_interview", "event": {"start_at": "2099-12-20T14:00"}}).json()
    second = api.post(url, json={"type": "system_design_interview"}).json()
    first_id, second_id = first["round_id"], second["round_id"]
    item = first["recruitment"]["rounds"][0]["events"][0]
    prep = api.post(url + f"/{first_id}/preparation").json()
    candidate = next(r for r in second["recruitment"]["rounds"] if r["id"] == second_id)
    result = api.patch(url + f"/{second_id}", json={"revision": candidate["revision"], "move_event_ids": [item["id"]]})
    assert result.status_code == 200, result.text
    old, current = result.json()["recruitment"]["rounds"]
    assert old["events"] == [] and current["events"][0]["id"] == item["id"]
    assert current["preparation"]["id"] == prep["id"]
    new_prep = api.post(url + f"/{first_id}/preparation")
    assert new_prep.status_code == 200 and new_prep.json()["id"] != prep["id"]


def test_schedule_input_keeps_original_zone(app_env):
    from autoapply import reminders

    aid = application()
    db.set_setting("time.zone", "Asia/Shanghai")
    with db.session() as s:
        a = s.get(Application, aid)
        r = recruitment.create(s, a, type="interview")
        t = reminders.schedule_round(s, r, start="2027-07-09T10:00", end="2027-07-09T11:00", original_timezone="America/Toronto")
        event = recruitment.event_json(t)
        assert event["start_at"].startswith("2027-07-09T22:00")
        assert event["input_timezone"] == "America/Toronto"
        assert event["input_start_at"] == "2027-07-09T10:00"
        assert event["input_end_at"] == "2027-07-09T11:00"


def test_answered_background_request_waits_for_verification(app_env):
    aid = application()
    with db.session() as s:
        a = s.get(Application, aid)
        row = recruitment.create(s, a, type="background_check", execution_status="in_progress")
        card = Todo(kind="followup", status="done", round_id=row.id, due_at=datetime(2026, 11, 20, 13),
                    payload={"category": "info_request"})
        s.add(card)
        s.flush()
        _, data = recruitment.overview(a, recruitment.context(s), at=datetime(2026, 11, 21, 12))
        assert data["actions"][0]["type"] == "wait_for_feedback"
        assert data["actions"][0]["owner"] == "external_party"
        assert data["rounds"][0]["execution_status"] == "in_progress"
