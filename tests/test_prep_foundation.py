"""Preparation for a hiring round - the foundation: the tables, the sessions and the hub, the guess of what a round is,
the queue's preparation lane and every route of /api/preparation."""
from __future__ import annotations

from datetime import timedelta

import pytest

from autoapply import db


def _application(n: int = 1, title: str = "Data Engineering Co-op", company: str = "Acme Robotics") -> int:
    from autoapply.models import Application, Job

    with db.session() as s:
        job = Job(source="manual", source_id=f"prep{n}", company=company, title=title, apply_url=f"https://acme.example/jobs/{n}", jd_text="x" * 300)
        s.add(job)
        s.flush()
        a = Application(job_id=job.id, status="confirmed")
        s.add(a)
        s.flush()
        return a.id


def _mail(message_id: str, app_id: int, category: str, summary: str, subject: str = "Next steps") -> None:
    from autoapply.models import MailEvent

    with db.session() as s:
        s.add(MailEvent(message_id=message_id, application_id=app_id, category=category, subject=subject, summary=summary, asks={"action": summary}))


def _round(app_id: int, category: str, summary: str, *, hours: float = 48, mid: str = "") -> int:
    """A round from an employer's mail: the mail event and its calendar item."""
    from autoapply import clock, reminders

    mid = mid or f"m-{app_id}-{category}"
    _mail(mid, app_id, category, summary)
    due = (clock.now() + timedelta(hours=hours)).replace(second=0, microsecond=0)
    return reminders.from_mail(app_id, "Acme Robotics · Data Engineering Co-op", category, "new", summary, {"due": due.isoformat(timespec="minutes")}, mid)


def _counts() -> dict[str, int]:
    from autoapply.models import PrepArtifact, PrepAttempt, PrepClaim, PrepExperience, PrepSession, PrepSource, Task

    with db.session() as s:
        return {m.__tablename__: s.query(m).count() for m in (PrepSession, PrepSource, PrepClaim, PrepArtifact, PrepAttempt, PrepExperience, Task)}


def test_the_tables_exist(app_env):
    from sqlalchemy import inspect

    names = set(inspect(db.get_engine()).get_table_names())
    assert {"prep_sessions", "prep_sources", "prep_claims", "prep_artifacts", "prep_attempts", "prep_experiences"} <= names
    assert "ix_prep_claims_session" in {i["name"] for i in inspect(db.get_engine()).get_indexes("prep_claims")}


def test_the_hub_lists_a_calendar_round_without_a_session_and_writes_nothing(app_env):
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    app_id = _application()
    tid = _round(app_id, "interview", "A technical interview with the data team")
    before = _counts()
    hub = sessions.hub()
    assert _counts() == before                              # reading it wrote nothing
    assert hub["experiences"] == 0
    [row] = hub["rows"]
    assert row["session_id"] is None and row["key"] == f"todo:{tid}" and row["todo_id"] == tid and row["application_id"] == app_id
    assert row["company"] == "Acme Robotics" and row["role"] == "Data Engineering Co-op" and row["stage"] == "technical"
    assert row["prep_status"] == "to_research" and row["progress"] == {"done": 0, "total": 0} and row["due_at"]


def test_a_round_long_over_or_called_off_is_not_offered(app_env):
    from autoapply import reminders
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    _round(_application(1), "interview", "Phone screen", hours=-24 * 10)
    a2 = _application(2)
    _round(a2, "assessment", "Online test")
    reminders.from_mail(a2, "Acme Robotics · Data Engineering Co-op", "assessment", "cancelled", "", None, "m-cancel")
    assert sessions.hub()["rows"] == []


def test_a_session_from_a_calendar_item_twice_is_one_session(app_env):
    from autoapply.models import PrepSession
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    tid = _round(_application(), "interview", "A behavioural interview with the hiring manager")
    a = sessions.create(todo_id=tid)
    b = sessions.create(todo_id=tid)
    assert a["id"] == b["id"] and a["key"] == f"todo:{tid}"
    with db.session() as s:
        assert s.query(PrepSession).count() == 1
    assert a["stage"] == "behavioral" and "behavioral" in a["components"] and a["role_family"] == "data_engineering" and a["level"] == "intern"
    assert a["research"]["state"] == "none" and a["prep_status"] == "to_research" and a["invitation"]["message_id"]
    assert sessions.for_todo(tid)["id"] == a["id"]
    [row] = sessions.hub()["rows"]
    assert row["session_id"] == a["id"]                    # the round is the session's row now, not a second one
    # an application and a stage that match the item: the same session
    assert sessions.create(application_id=a["application_id"], stage="behavioral")["id"] == a["id"]


def test_a_manual_session(app_env):
    from autoapply.prep import sessions

    m = sessions.create(manual={"company": "Globex Analytics", "role": "Senior Software Engineer", "stage": "system_design", "due_at": "2030-01-15T14:00"})
    assert m["key"].startswith("manual:") and m["todo_id"] is None and m["due_at"] == "2030-01-15T14:00" and not m["date_only"]
    assert m["stage"] == "system_design" and m["components"] == ["system_design"] and m["role_family"] == "software" and m["level"] == "senior"
    assert sessions.create(manual={"company": "Globex Analytics", "role": "x"})["id"] != m["id"]       # always a new one
    with pytest.raises(ValueError):
        sessions.create(manual={"company": "", "role": ""})
    with pytest.raises(ValueError):
        sessions.create(manual={"company": "Globex", "stage": "lunch"})
    with pytest.raises(ValueError):
        sessions.create()


@pytest.mark.parametrize(("summary", "stage", "component"), [
    ("Please complete a recorded video interview: three questions about your motivation", "va", "motivation"),
    ("Please complete a HackerRank assessment with two coding problems and one SQL question", "oa", "coding"),
])
def test_the_guess_of_an_assessment_from_its_mail(app_env, summary, stage, component):
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    got = sessions.create(todo_id=_round(_application(), "assessment", summary))
    assert got["stage"] == stage and component in got["components"]
    if stage == "oa":
        assert got["components"] == ["coding", "sql"]


def test_the_guess_says_when_nothing_says(app_env):
    from autoapply.prep import sessions

    assert sessions.guess("interview", ["Let us talk next week"], "Associate") == {"stage": "other", "components": [], "role_family": "general", "level": "entry"}
    assert sessions.guess("", [], "")["level"] == "unknown"


def test_update_and_delete(app_env):
    from autoapply.models import PrepArtifact, PrepAttempt, PrepClaim, PrepExperience, PrepSession, PrepSource, Task, now
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    sid = sessions.create(todo_id=_round(_application(), "interview", "Technical interview"))["id"]
    got = sessions.update(sid, budget_minutes=90, notes="Revise Kafka", stage="system_design", components=["system_design", "sql"], level="mid",
                          plan=[{"title": "Read the brief", "minutes": 10, "done": True}, {"title": "Practise", "minutes": "20"}])
    assert got["budget_minutes"] == 90 and got["notes"] == "Revise Kafka" and got["stage"] == "system_design" and got["components"] == ["sql", "system_design"]
    assert got["plan_progress"] == {"done": 1, "total": 2, "minutes": 30, "minutes_left": 20}
    assert got["plan"][1] == {"id": "t2", "title": "Practise", "summary": "", "why": "", "minutes": 20, "artifact_id": None, "done": False, "done_when": "", "basis": "",
                              "locked": False, "activity": None}
    assert got["prep_status"] == "in_progress"
    for bad in ({"stage": "lunch"}, {"budget_minutes": 1}, {"research": {}}, {"components": ["juggling"]}, {"due_at": "2030-01-01"}):
        with pytest.raises(ValueError):
            sessions.update(sid, **bad)
    with pytest.raises(KeyError):
        sessions.update(99999, notes="x")
    assert sessions.update(sid, status="archived")["prep_status"] == "archived"
    # what it holds goes with it; a confirmed experience stays, without the session; a draft goes
    with db.session() as s:
        src = PrepSource(session_id=sid, url="https://example.com/a", read="ok")
        s.add(src)
        s.flush()
        s.add_all([PrepClaim(session_id=sid, topic="format", statement="Two rounds", source_id=src.id), PrepArtifact(session_id=sid, kind="brief", title="Brief"),
                   PrepAttempt(session_id=sid, question="Why us?", answer="..."), PrepExperience(session_id=sid, company="Acme Robotics", confirmed_at=now(), reusable=True),
                   PrepExperience(session_id=sid, company="Acme Robotics"), Task(kind="prep_generate", ref=f"prep:{sid}:plan", payload={"what": "plan", "session_id": sid})])
    assert sessions.delete(sid) == {"deleted": True}
    with db.session() as s:
        assert s.get(PrepSession, sid) is None
        assert s.query(PrepSource).count() == s.query(PrepClaim).count() == s.query(PrepArtifact).count() == s.query(PrepAttempt).count() == 0
        [kept] = s.query(PrepExperience).all()
        assert kept.session_id is None and kept.confirmed_at is not None
        assert s.query(Task).filter_by(kind="prep_generate").one().status == "cancelled"
    with pytest.raises(KeyError):
        sessions.delete(sid)


def test_a_session_shows_the_new_date_of_a_moved_round(app_env):
    from autoapply import clock, reminders
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    app_id = _application()
    tid = _round(app_id, "interview", "Final interview", mid="m-move")
    sid = sessions.create(todo_id=tid)["id"]
    later = (clock.now() + timedelta(days=5)).replace(second=0, microsecond=0)
    assert reminders.from_mail(app_id, "Acme Robotics · Data Engineering Co-op", "interview", "changed", "Moved", {"due": later.isoformat(timespec="minutes")}, "m-move2") == tid
    assert sessions.get(sid)["session"]["due_at"] == later.isoformat(timespec="minutes")
    assert [r["due_at"] for r in sessions.hub()["rows"]] == [later.isoformat(timespec="minutes")]


def test_the_payload_of_a_session(app_env):
    from autoapply.models import PrepArtifact, PrepClaim, PrepSource
    from autoapply.prep import sessions

    sid = sessions.create(manual={"company": "Initech", "role": "QA Analyst", "stage": "screen"})["id"]
    with db.session() as s:
        src = PrepSource(session_id=sid, url="https://initech.example/careers", title="Careers", kind="employer", read="ok")
        s.add(src)
        s.flush()
        s.add_all([PrepClaim(session_id=sid, topic="format", statement="30 minutes by phone", status="confirmed", source_id=src.id, quote="30 minutes", verified=True),
                   PrepArtifact(session_id=sid, kind="questions", title="Questions", body="Q1", answers="A1")])
    got = sessions.get(sid)
    assert set(got) == {"session", "claims", "sources", "artifacts", "attempts", "practices", "failures", "experiences", "search"}
    assert got["claims"][0]["source"]["url"] == "https://initech.example/careers" and got["claims"][0]["verified"] is True
    assert "answers" not in got["artifacts"][0] and got["artifacts"][0]["has_answers"] is True
    assert got["experiences"] == [] and {"provider", "ready"} <= set(got["search"])
    c = sessions.correct_claim(got["claims"][0]["id"], status="reported", reason="The recruiter said 45 minutes")
    assert c["status"] == "confirmed" and c["correction"]["status"] == "reported" and c["correction"]["statement"] == "30 minutes by phone"
    with pytest.raises(ValueError):
        sessions.correct_claim(c["id"], status="reported", reason="")
    with pytest.raises(KeyError):
        sessions.get(99999)


def test_the_preparation_lane_does_not_hold_a_forms_slot(app_env):
    from autoapply import tasks
    from autoapply.models import Task

    for kind in tasks.PREPARATION:
        assert tasks.lane_of(kind) == "preparation"
    assert tasks.lane_of("apply") == "forms" and tasks.lane_of("mail") == "background" and "preparation" in tasks.LANES
    db.set_setting("agent.parallel", 1)
    with db.session() as s:
        for kind, prio in (("prep_research", 1), ("prep_evaluate", 2), ("recon", 50), ("execute", 60)):
            s.add(Task(kind=kind, ref=f"x:{kind}", payload={}, priority=prio))
    assert tasks._claim("preparation").kind == "prep_research"
    assert tasks._claim("preparation") is None                           # one at a time
    assert tasks._claim("forms").kind == "recon"                          # the running preparation is not counted as an application at work
    assert tasks._claim("forms") is None                                  # (one application at a time, as set)
    assert {r["kind"]: r["lane"] for r in tasks.plan()["running"]} == {"prep_research": "preparation", "recon": "forms"}
    with db.session() as s:                                               # a forms worker never takes preparation work
        for t in s.query(Task).filter(Task.kind.in_(("recon",))):
            t.status = "done"
    t = tasks._claim("forms")
    assert t.kind == "execute" and tasks._claim("forms") is None


def test_the_four_kinds_run_through_their_handlers(app_env, monkeypatch):
    from autoapply import handlers, tasks  # noqa: F401  (registers the handlers)
    from autoapply.models import Task
    from autoapply.prep import experience, materials, practice, research

    seen = []
    monkeypatch.setattr(research, "run", lambda sid, mode: seen.append(("research", sid, mode)) or {"state": "done"})
    monkeypatch.setattr(materials, "plan", lambda sid: seen.append(("plan", sid)) or {"plan": []})
    monkeypatch.setattr(materials, "generate", lambda sid, kind, objective="": seen.append(("artifact", sid, kind, objective)) or {"id": 1})
    monkeypatch.setattr(materials, "regenerate", lambda aid: seen.append(("regenerate", aid)) or {"id": 2})
    monkeypatch.setattr(practice, "evaluate", lambda aid: seen.append(("evaluate", aid)) or {"id": aid})
    monkeypatch.setattr(experience, "write_draft", lambda eid: seen.append(("reflect", eid)) or {"id": eid})
    for kind, payload in (("prep_research", {"session_id": 3, "mode": "standard"}), ("prep_generate", {"what": "plan", "session_id": 3}),
                          ("prep_generate", {"what": "artifact", "session_id": 3, "kind": "brief", "objective": "SQL"}), ("prep_generate", {"what": "regenerate", "artifact_id": 7}),
                          ("prep_evaluate", {"attempt_id": 4}), ("prep_reflect", {"experience_id": 5})):
        tasks.enqueue(kind, ref=f"t:{kind}:{len(payload)}:{payload.get('what', '')}", payload=payload)
    assert tasks.drain() == 6
    assert seen == [("research", 3, "standard"), ("plan", 3), ("artifact", 3, "brief", "SQL"), ("regenerate", 7), ("evaluate", 4), ("reflect", 5)]
    with db.session() as s:
        assert {t.status for t in s.query(Task)} == {"done"}


def test_a_research_that_fails_says_so_on_the_session(app_env):
    from autoapply import handlers, tasks  # noqa: F401
    from autoapply.prep import sessions

    from fastapi.testclient import TestClient

    from autoapply.api.main import app

    sid = sessions.create(manual={"company": "Initech", "role": "QA Analyst"})["id"]
    r = TestClient(app).post(f"/api/preparation/sessions/{sid}/research", json={"mode": "quick"})
    assert r.status_code == 202
    assert sessions.get(sid)["session"]["research"]["state"] == "queued" and sessions.get(sid)["session"]["prep_status"] == "researching"
    assert tasks.drain() == 1               # (no model answers in the tests: the research fails, and the session says so)
    research = sessions.get(sid)["session"]["research"]
    assert research["state"] == "failed" and research["error"] and research["task_id"] == r.json()["task_id"]


def test_every_route_is_there_and_answers(app_env):
    from fastapi.testclient import TestClient

    from autoapply.api.main import app
    from autoapply.models import PrepArtifact, PrepAttempt, PrepClaim, PrepExperience, Task

    db.set_setting("time.zone", "UTC")
    c = TestClient(app)
    routes = {(m, r.path) for r in app.routes if getattr(r, "path", "").startswith("/api/preparation") for m in r.methods}
    expected = {("GET", "/api/preparation/hub"), ("POST", "/api/preparation/sessions"), ("GET", "/api/preparation/sessions/{session_id}"),
                ("PATCH", "/api/preparation/sessions/{session_id}"), ("DELETE", "/api/preparation/sessions/{session_id}"),
                ("POST", "/api/preparation/sessions/{session_id}/research"), ("POST", "/api/preparation/sessions/{session_id}/research/cancel"),
                ("POST", "/api/preparation/claims/{claim_id}/correct"), ("POST", "/api/preparation/sessions/{session_id}/plan"),
                ("POST", "/api/preparation/sessions/{session_id}/artifacts"), ("PATCH", "/api/preparation/artifacts/{artifact_id}"),
                ("DELETE", "/api/preparation/artifacts/{artifact_id}"), ("POST", "/api/preparation/artifacts/{artifact_id}/regenerate"),
                ("POST", "/api/preparation/artifacts/{artifact_id}/reveal"), ("POST", "/api/preparation/sessions/{session_id}/attempts"),
                ("POST", "/api/preparation/attempts/{attempt_id}/evaluate"), ("POST", "/api/preparation/attempts/{attempt_id}/self"),
                ("POST", "/api/preparation/sessions/{session_id}/reflections"), ("POST", "/api/preparation/experiences/{experience_id}/confirm"),
                ("GET", "/api/preparation/experiences"), ("PATCH", "/api/preparation/experiences/{experience_id}"),
                ("DELETE", "/api/preparation/experiences/{experience_id}")}
    assert expected <= routes

    tid = _round(_application(), "assessment", "A HackerRank test")
    assert c.get("/api/preparation/hub").json()["rows"][0]["session_id"] is None
    s1 = c.post("/api/preparation/sessions", json={"todo_id": tid}).json()
    assert c.post("/api/preparation/sessions", json={"todo_id": tid}).json()["id"] == s1["id"] and s1["stage"] == "oa"
    sid = s1["id"]
    assert c.post("/api/preparation/sessions", json={"todo_id": 99999}).status_code == 404
    assert c.post("/api/preparation/sessions", json={}).status_code == 400
    assert c.post("/api/preparation/sessions", json={"manual": {"company": "Initech", "role": "QA", "stage": "screen"}}).json()["stage"] == "screen"
    assert c.get(f"/api/preparation/sessions/{sid}").json()["session"]["id"] == sid
    assert c.get("/api/preparation/sessions/99999").status_code == 404
    assert c.patch(f"/api/preparation/sessions/{sid}", json={"budget_minutes": 45}).json()["budget_minutes"] == 45
    assert c.patch(f"/api/preparation/sessions/{sid}", json={"stage": "lunch"}).status_code == 400
    assert c.get(f"/api/preparation/for-todo/{tid}").json()["session"]["id"] == sid
    assert [x["id"] for x in c.get(f"/api/preparation/applications/{s1['application_id']}").json()["sessions"]] == [sid]
    # queued work: {task_id}
    assert c.post(f"/api/preparation/sessions/{sid}/research", json={"mode": "deep"}).status_code == 400
    assert c.post("/api/preparation/sessions/99999/research", json={}).status_code == 404
    assert c.post(f"/api/preparation/sessions/{sid}/plan").json()["task_id"]
    assert c.post(f"/api/preparation/sessions/{sid}/artifacts", json={"kind": "brief"}).json()["task_id"]
    assert c.post(f"/api/preparation/sessions/{sid}/artifacts", json={"kind": "novel"}).status_code == 400
    with db.session() as s:
        art = PrepArtifact(session_id=sid, kind="brief", title="Brief")
        att = PrepAttempt(session_id=sid, question="Q", answer="A")
        s.add_all([art, att])
        s.flush()
        s.add(PrepClaim(session_id=sid, topic="format", statement="90 minutes"))
        s.add(PrepExperience(company="Acme Robotics"))
        s.flush()
        aid, tid2 = art.id, att.id
        cid = s.query(PrepClaim).one().id
        eid = s.query(PrepExperience).one().id
    assert c.post(f"/api/preparation/artifacts/{aid}/regenerate").json()["task_id"]
    assert c.post("/api/preparation/artifacts/99999/regenerate").status_code == 404
    assert c.post(f"/api/preparation/attempts/{tid2}/evaluate").json()["task_id"]
    assert c.post(f"/api/preparation/claims/{cid}/correct", json={"statement": "60 minutes", "reason": "The invitation says 60"}).json()["correction"]["statement"] == "60 minutes"
    assert c.post(f"/api/preparation/claims/{cid}/correct", json={"statement": "60 minutes"}).status_code == 400
    with db.session() as s:
        assert {t.kind for t in s.query(Task)} == {"prep_generate", "prep_evaluate"}
    # the rest, each once
    rest = [("post", f"/api/preparation/sessions/{sid}/research/cancel", None), ("post", f"/api/preparation/artifacts/{aid}/reveal", None),
             ("patch", f"/api/preparation/artifacts/{aid}", {"body": "x"}),
             ("post", f"/api/preparation/sessions/{sid}/attempts", {"question": "Q", "answer": "A", "mode": "text"}), ("post", f"/api/preparation/attempts/{tid2}/self", {"summary": "ok"}),
             ("post", f"/api/preparation/sessions/{sid}/reflections", {"text": "It went fine", "mode": "quick"}), ("post", f"/api/preparation/experiences/{eid}/confirm", {"facts": "x"}),
             ("get", "/api/preparation/experiences", None), ("patch", f"/api/preparation/experiences/{eid}", {"advice": "x"}), ("delete", f"/api/preparation/experiences/{eid}", None),
             ("delete", f"/api/preparation/artifacts/{aid}", None)]
    for method, path, body in rest:
        r = getattr(c, method)(path, **({"json": body} if body is not None else {}))
        assert r.status_code < 300, (method, path, r.status_code, r.text[:200])
    # a session that is not there is a 404 before anything else
    assert c.post("/api/preparation/sessions/99999/attempts", json={"question": "Q", "answer": "A"}).status_code == 404
    assert c.delete(f"/api/preparation/sessions/{sid}").json() == {"deleted": True}
    assert c.delete(f"/api/preparation/sessions/{sid}").status_code == 404


def test_the_settings_of_the_preparation(app_env):
    from fastapi.testclient import TestClient

    from autoapply.api.main import app

    c = TestClient(app)
    got = c.get("/api/settings").json()
    assert got["settings"]["prep.search.provider"] == "auto" and got["settings"]["prep.auto_research"] is False and "prep_brave_key" in got["secrets"]
    assert c.put("/api/settings", json={"settings": {"prep.search.provider": "searxng", "prep.search.searxng_url": "https://searx.example"}}).status_code == 200
    assert db.get_setting("prep.search.provider") == "searxng"
    assert c.put("/api/settings", json={"settings": {"prep.search.provider": "duckduckgo"}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"prep.search.searxng_url": "file:///etc"}}).status_code == 400


def _research_tasks() -> list:
    from autoapply.models import Task

    with db.session() as s:
        return [(t.ref, t.payload) for t in s.query(Task).filter_by(kind="prep_research").order_by(Task.id)]


def test_auto_research_off_a_new_round_waits_for_the_applicant(app_env):
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    tid = _round(_application(), "assessment", "Please complete the HackerRank test")
    assert sessions.for_todo(tid) is None and _research_tasks() == []
    s = sessions.create(todo_id=tid)
    assert s["research"]["state"] == "none" and _research_tasks() == []


def test_auto_research_on_a_new_round_gets_its_session_and_a_quick_research_once(app_env):
    from autoapply import reminders
    from autoapply.prep import ref_research, sessions

    db.set_setting("time.zone", "UTC")
    db.set_setting("prep.auto_research", True)
    app_id = _application()
    tid = _round(app_id, "assessment", "Please complete the HackerRank test")
    s = sessions.for_todo(tid)
    assert s is not None and s["research"]["state"] == "queued" and s["research"]["mode"] == "quick"
    assert _research_tasks() == [(ref_research(s["id"]), {"session_id": s["id"], "mode": "quick"})]
    # the same round again (a reminder, a second mail; the page's "start"): the one session, no second research
    reminders.from_mail(app_id, "Acme Robotics · Data Engineering Co-op", "assessment", "reminder", "A reminder", {}, "m-again")
    assert sessions.create(todo_id=tid)["id"] == s["id"] and len(_research_tasks()) == 1
    # a session typed in by hand, or of an application without a calendar item: never by itself
    sessions.create(manual={"company": "Initech", "role": "QA Analyst"})
    sessions.create(application_id=_application(2), stage="technical")
    assert len(_research_tasks()) == 1


def test_auto_research_on_a_session_the_applicant_makes_from_an_older_round_is_researched_once(app_env):
    from autoapply.prep import research, sessions

    db.set_setting("time.zone", "UTC")
    tid = _round(_application(), "interview", "A technical interview")          # (arrived while the setting was off)
    db.set_setting("prep.auto_research", True)
    s = sessions.create(todo_id=tid)
    assert s["research"]["state"] == "queued" and len(_research_tasks()) == 1
    research.cancel(s["id"])                                                      # (cancelled: it is not started again)
    assert sessions.create(todo_id=tid)["research"]["state"] == "cancelled" and len(_research_tasks()) == 1


def test_queued_work_that_failed_is_on_the_session_until_it_is_done_again(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply import handlers, llm, tasks  # noqa: F401
    from autoapply.api.main import app
    from autoapply.prep import materials, sessions

    c = TestClient(app)
    sid = sessions.create(manual={"company": "Initech", "role": "QA Analyst"})["id"]
    plan_task = c.post(f"/api/preparation/sessions/{sid}/plan").json()["task_id"]
    assert tasks.drain() == 1           # (no model answers in the tests)
    [f] = sessions.get(sid)["failures"]
    assert f["task_id"] == plan_task and f["what"] == "plan" and f["error"] and f["at"]
    # asked again: while it waits it is not a failure any more
    again = c.post(f"/api/preparation/sessions/{sid}/plan").json()["task_id"]
    assert again != plan_task and sessions.get(sid)["failures"] == []
    # the plan is written, one of its pieces is not: that piece is said, with what to write it from
    monkeypatch.setattr(materials, "plan", lambda s_: {"session_id": s_, "plan": [], "artifact_ids": [],
                                                       "failed": [{"kind": "questions", "objective": "SQL joins", "error": "LLMError: busy"}]})
    assert tasks.drain() == 1
    [p] = sessions.get(sid)["failures"]
    assert p["what"] == "piece" and p["kind"] == "questions" and p["objective"] == "SQL joins" and "busy" in p["error"]
    # an answer whose feedback failed: said with the answer it belongs to
    r = c.post(f"/api/preparation/sessions/{sid}/attempts", json={"question": "Why us?", "answer": "Because of the product."}).json()
    assert tasks.drain() == 1
    ev = [x for x in sessions.get(sid)["failures"] if x["what"] == "evaluate"]
    assert ev and ev[0]["attempt_id"] == r["attempt"]["id"] and ev[0]["task_id"] == r["task_id"]
    assert c.get(f"/api/preparation/sessions/{sid}").json()["failures"][0]["what"] == "evaluate"     # (newest first)


def test_what_the_review_found(app_env):
    from autoapply import tasks
    from autoapply.models import PrepClaim, Todo
    from autoapply.prep import research, sessions

    db.set_setting("time.zone", "UTC")
    # a research cancelled from the work plan: the round is not "being researched" for ever
    sid = sessions.create(manual={"company": "Initech", "role": "QA Analyst"})["id"]
    tid = sessions.queue_research(sid)
    tasks.cancel(tid)
    assert sessions.get(sid)["session"]["research"]["state"] == "cancelled"
    # a second correction keeps what the first one changed
    with db.session() as s:
        c = PrepClaim(session_id=sid, topic="duration", statement="90 minutes", status="reported")
        s.add(c)
        s.flush()
        cid = c.id
    sessions.correct_claim(cid, statement="60 minutes", reason="The invitation says 60")
    got = sessions.correct_claim(cid, status="confirmed", reason="The recruiter confirmed it")["correction"]
    assert got["statement"] == "60 minutes" and got["status"] == "confirmed"
    # every part of a shortened quote is looked for, however short
    page = "You have 30 minutes. Complete the assessment online."
    assert not research.quote_in("90 minutes ... Complete the assessment online", page)
    assert research.quote_in("30 minutes ... Complete the assessment online", page)
    # an application's round: a newer note about an offer is not taken for its interview
    aid = _application()
    iv = _round(aid, "interview", "Technical interview")
    with db.session() as s:
        s.add(Todo(kind="followup", title="An offer", payload={"application_id": aid, "category": "offer"}))
    assert sessions.create(application_id=aid, stage="technical")["todo_id"] == iv
