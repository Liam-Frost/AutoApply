"""The debrief after a real round: the applicant's words -> the model's four-part draft (adding nothing) -> confirmed
and ticked for reuse -> given to the next round at the same company; unticked or deleted, it is given to nothing. The
check-in after a round leads to the debrief, the application's time line shows the preparation's moments, and nothing
of this moves the application."""
from __future__ import annotations

from datetime import timedelta

import pytest

from autoapply import db, llm


def _application(n: int, company: str = "Acme Robotics", title: str = "Data Engineering Co-op") -> int:
    from autoapply.models import Application, Job

    with db.session() as s:
        job = Job(source="manual", source_id=f"pe{n}", company=company, title=title, apply_url=f"https://acme.example/{n}", jd_text="SQL and Python " * 30)
        s.add(job)
        s.flush()
        a = Application(job_id=job.id, status="confirmed")
        s.add(a)
        s.flush()
        return a.id


def _drafting(prompt, schema, *, system=None, **kw):
    assert "employer_said" in schema["properties"] and "add nothing they did not say" in system
    assert "Two SQL questions in 60 minutes" in prompt
    return {"facts": "Two SQL questions in 60 minutes on HackerRank.", "feelings": "Rushed at the end.",
            "employer_said": "The recruiter said in the invitation mail that results come within a week.", "advice": "Practise window functions under time.",
            "topics": ["SQL", "window functions", "sql"]}


def test_a_debrief_drafted_confirmed_and_given_to_the_next_round_at_that_company(app_env, monkeypatch):
    from autoapply.models import Application
    from autoapply.prep import experience, sessions

    first_app, second_app = _application(1), _application(2, title="Data Engineer Intern")
    first = sessions.create(application_id=first_app, stage="oa")["id"]
    second = sessions.create(application_id=second_app, stage="technical")
    e = experience.draft(first, "Two SQL questions in 60 minutes; ran short of time.", mode="quick", platform="HackerRank", topics=["SQL"])
    assert e["confirmed"] is False and e["draft"]["parts"] is None and e["draft"]["input"]["platform"] == "HackerRank"
    assert e["company"] == "Acme Robotics" and e["stage"] == "oa" and e["application_id"] == first_app
    assert experience.relevant(second) == []                         # (not confirmed: given to nothing)

    monkeypatch.setattr(llm, "json", lambda p, s, *, system=None, **k: _drafting(p.replace("ran short of time", "") + "Two SQL questions in 60 minutes", s, system=system))
    d = experience.write_draft(e["id"])
    assert d["draft"]["parts"]["advice"] == "Practise window functions under time." and d["draft"]["parts"]["topics"] == ["SQL", "window functions"]
    assert d["confirmed"] is False and d["draft"]["at"] and d["facts"] == ""

    c = experience.confirm(e["id"], feelings="Rushed, but fine.", reusable=True)
    assert c["confirmed"] and c["confirmed_at"] and c["reusable"]
    assert c["facts"] == "Two SQL questions in 60 minutes on HackerRank." and c["feelings"] == "Rushed, but fine."      # (the draft's parts, the applicant's edit over them)
    [got] = experience.relevant(second)
    assert got["id"] == e["id"] and got["why"] == ["company", "role_family"]      # (both data engineering)
    assert [x["id"] for x in sessions.get(second["id"])["experiences"]] == [e["id"]]
    assert experience.relevant(sessions.get(first)["session"]) == []        # (not to the round it was written in)
    with db.session() as s:
        assert s.get(Application, first_app).status == "confirmed" and s.get(Application, second_app).status == "confirmed"
    with pytest.raises(ValueError):
        experience.confirm(e["id"], mood="x")
    with pytest.raises(ValueError):
        experience.draft(first, "   ")
    with pytest.raises(ValueError):
        experience.draft(first, "x", mode="long")
    with pytest.raises(KeyError):
        experience.draft(99999, "x")


def test_unticked_or_deleted_it_is_out_of_every_later_use(app_env, monkeypatch):
    from autoapply.models import PrepExperience, now
    from autoapply.prep import experience, materials, sessions

    other_app = _application(3, company="Globex", title="Data Engineer")
    sid = sessions.create(application_id=_application(4), stage="oa")["id"]
    with db.session() as s:
        keep = PrepExperience(company="Acme Robotics", stage="technical", role_family="general", facts="KEEP-ME", reusable=True, confirmed_at=now())
        same_stage = PrepExperience(company="Globex", stage="oa", role_family="general", facts="SAME-STAGE", reusable=True, confirmed_at=now(), application_id=other_app)
        unrelated = PrepExperience(company="Initech", stage="final", role_family="healthcare", facts="UNRELATED", reusable=True, confirmed_at=now())
        s.add_all([keep, same_stage, unrelated])
        s.flush()
        keep_id, stage_id = keep.id, same_stage.id
    session = sessions.get(sid)["session"]
    got = experience.relevant(session)
    assert [(x["id"], x["why"]) for x in got] == [(keep_id, ["company"]), (stage_id, ["stage"])]

    prompts = []

    def model(prompt, schema, *, system=None, **kw):
        prompts.append(prompt)
        if "tasks" in schema["properties"]:
            return {"tasks": []}
        raise AssertionError

    monkeypatch.setattr(llm, "json", model)
    materials.plan(sid)
    assert "KEEP-ME" in prompts[-1] and "SAME-STAGE" in prompts[-1] and "UNRELATED" not in prompts[-1]
    experience.update(keep_id, reusable=False)
    experience.delete(stage_id)
    assert experience.relevant(session) == []
    materials.plan(sid)
    assert "KEEP-ME" not in prompts[-1] and "SAME-STAGE" not in prompts[-1]
    with db.session() as s:
        assert s.get(PrepExperience, stage_id) is None                   # (really deleted)
    with pytest.raises(KeyError):
        experience.delete(stage_id)
    with pytest.raises(ValueError):
        experience.update(keep_id, stage="lunch")


def test_finding_them(app_env):
    from autoapply.models import PrepExperience, now
    from autoapply.prep import experience

    with db.session() as s:
        s.add_all([PrepExperience(company="Acme Robotics", stage="oa", role_family="data_engineering", facts="Window functions on HackerRank", topics=["SQL"], confirmed_at=now()),
                   PrepExperience(company="Globex", stage="va", role_family="business_analysis", advice="Structure answers with STAR", confirmed_at=now()),
                   PrepExperience(company="Acme Robotics", stage="final", draft={"input": {"text": "Panel of three, asked about Kafka"}, "parts": None, "at": None, "error": ""})])
    assert len(experience.find()) == 3
    assert {e["stage"] for e in experience.find(company="acme")} == {"oa", "final"}
    assert [e["company"] for e in experience.find(q="star structure")] == ["Globex"]
    assert [e["stage"] for e in experience.find(q="kafka")] == ["final"]          # (a draft is found by the applicant's words)
    assert [e["stage"] for e in experience.find(role_family="data_engineering", stage="oa", q="sql")] == ["oa"]


def test_a_drafting_that_fails_says_so_and_the_words_can_be_confirmed_by_hand(app_env, monkeypatch):
    from autoapply.prep import experience, sessions

    sid = sessions.create(manual={"company": "Initech", "role": "QA Analyst", "stage": "screen"})["id"]
    e = experience.draft(sid, "A short call about my availability.")

    def down(*a, **k):
        raise llm.LLMUnavailable("no model")

    monkeypatch.setattr(llm, "json", down)
    with pytest.raises(llm.LLMUnavailable):
        experience.write_draft(e["id"])
    assert "no model" in experience.find()[0]["draft"]["error"]
    c = experience.confirm(e["id"], reusable=True)
    assert c["facts"] == "A short call about my availability." and c["confirmed"]


def test_the_check_in_leads_to_the_debrief_and_the_time_line_shows_the_preparation(app_env):
    from autoapply import applications, checkin, clock, reminders
    from autoapply.models import PrepExperience, Todo, now
    from autoapply.prep import experience, sessions

    db.set_setting("time.zone", "UTC")
    at = clock.now().replace(second=0, microsecond=0)
    app_a, app_b = _application(5), _application(6)
    item_a = reminders.from_mail(app_a, "Acme Robotics · Co-op", "interview", "new", "Technical interview", {"due": (at + timedelta(hours=2)).isoformat(timespec="minutes")}, "pm-a")
    item_b = reminders.from_mail(app_b, "Acme Robotics · Co-op 2", "assessment", "new", "Online test", {"due": (at + timedelta(hours=2)).isoformat(timespec="minutes")}, "pm-b")
    sid = sessions.create(todo_id=item_a)["id"]
    assert checkin.ask_due(at + timedelta(hours=3, minutes=5)) == 2
    with db.session() as s:
        cards = {t.payload["item_id"]: t.id for t in s.query(Todo).filter_by(kind="checkin")}
    got = checkin.answer(cards[item_a], done=True, feeling="good")
    assert got == {"done": True, "moved": True, "session_id": sid, "todo_id": item_a}
    with db.session() as s:
        n = s.query(PrepExperience).count()
    got = checkin.answer(cards[item_b], done=True)
    assert got["session_id"] is None and got["todo_id"] == item_b                 # (no session: nothing made; the item to make it from)
    assert sessions.for_todo(item_b) is None

    # the time line: the research that finished, the debrief that was confirmed - and the check-in as before
    sessions.note_research(sid, state="done", finished_at=now().replace(tzinfo=None).isoformat(timespec="seconds"))
    e = experience.draft(sid, "Asked about joins and a project.")
    before = [x for x in applications.detail(app_a)["timeline"] if x["kind"] == "prep"]
    assert [x["what"] for x in before] == ["researched"]                         # (a draft is not on it)
    experience.confirm(e["id"], reusable=False)
    line = applications.detail(app_a)["timeline"]
    prep = {x["what"]: x for x in line if x["kind"] == "prep"}
    assert set(prep) == {"researched", "debrief"} and prep["researched"]["session_id"] == sid and prep["debrief"]["session_id"] == sid
    assert prep["debrief"]["experience_id"] == e["id"] and any(x["kind"] == "checkin" for x in line)
    with db.session() as s:
        assert s.query(PrepExperience).count() == n + 1


def test_the_routes_answer(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply.api.main import app
    from autoapply.models import PrepArtifact, Task
    from autoapply.prep import sessions

    c = TestClient(app)
    sid = sessions.create(application_id=_application(7), stage="oa")["id"]
    with db.session() as s:
        art = PrepArtifact(session_id=sid, kind="review", title="Joins", body="Exercise", answers="Solution")
        s.add(art)
        s.flush()
        aid = art.id
    assert c.patch(f"/api/preparation/artifacts/{aid}", json={"body": "Mine"}).json()["version"] == 2
    assert c.patch(f"/api/preparation/artifacts/{aid}", json={"colour": "red"}).status_code == 400
    assert c.post(f"/api/preparation/artifacts/{aid}/reveal").json()["answers"] == "Solution"
    r = c.post(f"/api/preparation/sessions/{sid}/attempts", json={"question": "Q", "answer": "A", "mode": "text"}).json()
    assert r["attempt"]["answer"] == "A" and r["task_id"]
    assert c.post(f"/api/preparation/sessions/{sid}/attempts", json={"question": "Q", "answer": ""}).status_code == 400
    assert c.post(f"/api/preparation/attempts/{r['attempt']['id']}/self", json={"summary": "ok"}).json()["evaluation"]["by"] == "self"
    e = c.post(f"/api/preparation/sessions/{sid}/reflections", json={"text": "It went fine", "mode": "quick"}).json()
    assert e["experience_id"] and e["task_id"]
    assert c.post(f"/api/preparation/experiences/{e['experience_id']}/confirm", json={"facts": "x", "reusable": True}).json()["confirmed"] is True
    assert [x["id"] for x in c.get("/api/preparation/experiences?company=acme").json()["experiences"]] == [e["experience_id"]]
    assert c.patch(f"/api/preparation/experiences/{e['experience_id']}", json={"advice": "y"}).json()["advice"] == "y"
    assert c.delete(f"/api/preparation/experiences/{e['experience_id']}").json() == {"deleted": True}
    assert c.delete(f"/api/preparation/artifacts/{aid}").json() == {"deleted": True}
    assert c.delete(f"/api/preparation/artifacts/{aid}").status_code == 404
    with db.session() as s:
        assert {t.kind for t in s.query(Task)} == {"prep_evaluate", "prep_reflect"}
