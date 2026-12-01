"""Preparation material: the plan that fits the budget (the employer's ask first) and what the planner is given (claim
statuses, the posting, the résumé and how it is known, only the experiences given for reuse), a budget of nothing, and
the applicant's own handling of a Markdown piece from before typed content (answers kept apart until revealed, edits as
versions, written again as typed content, removed with every version)."""
from __future__ import annotations

import json

import pytest

from autoapply import db, llm
from test_prep_pipeline import Model, _spec, _task


def _application(n: int = 1, company: str = "Acme Robotics", title: str = "Data Engineering Co-op", status: str = "confirmed") -> int:
    from autoapply.models import Application, Job

    with db.session() as s:
        job = Job(source="manual", source_id=f"pm{n}", company=company, title=title, apply_url=f"https://acme.example/jobs/{n}",
                  jd_text="We need strong SQL (joins, window functions) and Python. " + "x" * 300)
        s.add(job)
        s.flush()
        a = Application(job_id=job.id, status=status)
        s.add(a)
        s.flush()
        return a.id


def _session(app_id: int, stage: str = "oa", budget: int = 30) -> int:
    from autoapply.prep import sessions

    sid = sessions.create(application_id=app_id, stage=stage)["id"]
    sessions.update(sid, budget_minutes=budget)
    return sid


def _claims(sid: int) -> tuple[int, int]:
    from autoapply.models import PrepClaim

    with db.session() as s:
        a = PrepClaim(session_id=sid, topic="format", statement="A 60-minute SQL test on HackerRank", status="confirmed", quote="60 minutes")
        b = PrepClaim(session_id=sid, topic="questions", statement="Two SQL questions", status="reported", scope="2025, Canada")
        s.add_all([a, b])
        s.flush()
        return a.id, b.id


def _experience(company: str, marker: str, *, reusable: bool, confirmed: bool = True, stage: str = "oa") -> int:
    from autoapply.models import PrepExperience, now

    with db.session() as s:
        e = PrepExperience(company=company, stage=stage, role_family="data_engineering", facts=marker, reusable=reusable, confirmed_at=now() if confirmed else None)
        s.add(e)
        s.flush()
        return e.id


def _legacy(sid: int, kind: str = "review", objective: str = "SQL window functions") -> int:
    """A Markdown piece as the program wrote them before typed content."""
    from autoapply.models import PrepArtifact

    with db.session() as s:
        a = PrepArtifact(session_id=sid, kind=kind, title="Window functions review", objective=objective, body="## Review\nExercise 1: find each customer's latest order.",
                         answers="SECRET-SOLUTION: ROW_NUMBER() OVER (...)", version=1, current=True, by="model", basis={"claims": [], "materials": ["posting"]})
        s.add(a)
        s.flush()
        return a.id


TASKS = [_task("Diagnose window functions", "study", 15, _spec("knowledge_module", "Window functions", ["Use window functions"]), basis="unverified_topic"),
         _task("Practise the SQL test format", "practice", 20, _spec("question_set", "SQL under time", ["Write joins under time"])),
         _task("Walk through the pipeline project", "practice", 10, _spec("question_set", "Pipeline deep dive", ["Explain the ETL pipeline"], material=["stories", "resume"]),
               basis="applicant_material")]


def test_the_plan_fits_the_budget_puts_the_employers_ask_first_and_is_given_the_facts(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    app_id = _application()
    sid = _session(app_id, budget=30)
    _claims(sid)
    _experience("Acme Robotics", "EXP-REUSABLE: they asked about joins", reusable=True)
    _experience("ACME robotics", "EXP-PRIVATE: do not reuse", reusable=False)
    _experience("Acme Robotics", "EXP-DRAFT: not confirmed", reusable=True, confirmed=False)
    model = Model(TASKS)
    monkeypatch.setattr(llm, "json", model)

    out = materials.plan(sid)
    prompt = model.calls[0]["prompt"]
    assert "(confirmed" in prompt and "(reported" in prompt and "Two SQL questions" in prompt and "Budget: 30 minutes" in prompt and "Today" not in prompt
    assert "EXP-REUSABLE" in prompt and "EXP-PRIVATE" not in prompt and "EXP-DRAFT" not in prompt
    assert "We need strong SQL" in prompt and "employer explicitly asks" in model.calls[0]["system"]
    plan = out["plan"]
    # the employer's ask first; the diagnostic (15) does not fit after it (20 + 15 > 30), the project (10) does
    assert [p["title"] for p in plan] == ["Practise the SQL test format", "Walk through the pipeline project"]
    assert sum(p["minutes"] for p in plan) <= 30
    assert all({"id", "title", "summary", "why", "minutes", "artifact_id", "done", "done_when", "basis", "locked", "activity"} <= set(p) for p in plan)
    assert all(p["artifact_id"] and p["activity"]["type"] == "practice" for p in plan) and len(out["artifact_ids"]) == 2 and out["failed"] == []
    stored = sessions.get(sid)
    assert [p["id"] for p in stored["session"]["plan"]] == [p["id"] for p in plan]
    assert stored["session"]["plan_progress"]["done"] == 0 and stored["session"]["plan_progress"]["total"] == 2
    assert {a["ctype"] for a in stored["artifacts"]} == {"question_set"}
    # the project's set was given the applicant's résumé; the format's was not
    pieces = model.pieces()
    assert "## The résumé" in pieces[1]["prompt"] and "## The résumé" not in pieces[0]["prompt"]


def test_a_budget_of_nothing_still_gets_a_reading_list(app_env, monkeypatch):
    from autoapply.models import PrepSession
    from autoapply.prep import materials

    sid = _session(_application())
    with db.session() as s:
        s.get(PrepSession, sid).budget_minutes = 0
    model = Model([_task("Read the brief", "study", 10, _spec("company_brief", "Acme at a glance", ["Know the team"], material=["posting"]))])
    monkeypatch.setattr(llm, "json", model)
    plan = materials.plan(sid)["plan"]
    assert "reading list" in model.calls[0]["prompt"] and [p["minutes"] for p in plan] == [0] and plan[0]["artifact_id"]
    assert "We need strong SQL" in model.pieces()[0]["prompt"]           # (a brief is given the posting)


def test_a_markdown_piece_keeps_its_answers_apart_until_revealed_once(app_env):
    from autoapply.prep import materials, sessions

    sid = _session(_application())
    aid = _legacy(sid)
    a = sessions.get(sid)["artifacts"][0]
    assert "answers" not in a and a["has_answers"] and a["revealed_at"] is None and a["ctype"] == "legacy_document"
    assert "SECRET-SOLUTION" not in json.dumps(sessions.get(sid))
    r1 = materials.reveal(aid)
    assert r1["answers"].startswith("SECRET-SOLUTION") and r1["revealed_at"]
    assert materials.reveal(aid)["revealed_at"] == r1["revealed_at"]          # (set once)
    assert sessions.get(sid)["artifacts"][0]["revealed_at"] == r1["revealed_at"]
    with pytest.raises(KeyError):
        materials.reveal(99999)


def test_edit_makes_versions_and_writing_again_makes_it_typed(app_env, monkeypatch):
    from autoapply.models import PrepArtifact
    from autoapply.prep import materials, sessions

    sid = _session(_application(), budget=60)
    v1 = _legacy(sid)
    sessions.update(sid, plan=[{"id": "t1", "title": "Review", "minutes": 10, "artifact_id": v1, "activity": {"type": "study", "artifact_id": v1}}])
    v2 = materials.edit(v1, body="My own notes: watch the tie-break.")
    assert (v2["version"], v2["replaces_id"], v2["by"], v2["current"]) == (2, v1, "user", True) and v2["objective"] == "SQL window functions"
    model = Model()
    monkeypatch.setattr(llm, "json", model)
    v3 = materials.regenerate(v2["id"])
    assert (v3["version"], v3["replaces_id"], v3["by"], v3["ctype"], v3["kind"], v3["root"]) == (3, v2["id"], "model", "knowledge_module", "review", v1)
    assert "My own notes: watch the tie-break." in model.pieces()[-1]["prompt"] and "SQL window functions" in model.pieces()[-1]["prompt"]
    current = [a for a in sessions.get(sid)["artifacts"] if a["kind"] == "review"]
    assert [a["id"] for a in current] == [v3["id"]]
    with db.session() as s:
        assert s.get(PrepArtifact, v2["id"]).body == "My own notes: watch the tie-break." and not s.get(PrepArtifact, v2["id"]).current
    task = sessions.get(sid)["session"]["plan"][0]
    assert task["artifact_id"] == v3["id"] and task["activity"]["artifact_id"] == v1          # (the task follows its piece; the root stays)
    with pytest.raises(ValueError):
        materials.edit(v1, colour="red")
    with pytest.raises(ValueError):
        materials.edit(v1)
    with pytest.raises(KeyError):
        materials.regenerate(99999)


def test_removing_a_piece_takes_every_version_and_leaves_the_task_and_the_answers(app_env):
    from autoapply.models import PrepArtifact
    from autoapply.prep import materials, practice, sessions

    sid = _session(_application(), budget=60)
    v1 = _legacy(sid)
    sessions.update(sid, plan=[{"id": "t1", "title": "Review", "minutes": 10, "artifact_id": v1, "activity": {"type": "study", "artifact_id": v1}}])
    v2 = materials.edit(v1, title="Joins, my way")
    att = practice.submit(sid, question="Join orders to customers", answer="SELECT ...", artifact_id=v2["id"])
    assert materials.remove(v1) == {"deleted": True}
    with db.session() as s:
        assert s.query(PrepArtifact).count() == 0
    got = sessions.get(sid)
    task = got["session"]["plan"][0]
    assert task["artifact_id"] is None and task["activity"]["artifact_id"] is None and task["title"] == "Review"
    assert got["attempts"][0]["id"] == att["id"] and got["attempts"][0]["artifact_id"] is None
    with pytest.raises(KeyError):
        materials.remove(v1)


def test_the_resume_and_how_it_is_known(app_env, monkeypatch, tmp_path):
    from autoapply.models import Document, Draft
    from autoapply.prep import materials

    sent_app, drafted_app = _application(1), _application(2, status="draft_ready")
    cv = tmp_path / "cv.txt"
    cv.write_text("RESUME-TEXT: built an ETL pipeline in Python", encoding="utf-8")
    with db.session() as s:
        d = Document(kind="resume_site", name="Applicant_CV.pdf", path=str(cv))
        s.add(d)
        s.flush()
        for app_id in (sent_app, drafted_app):
            s.add(Draft(application_id=app_id, version=1, review_status="approved", materials=[{"slot": "Resume", "document_id": d.id, "name": "Applicant_CV.pdf", "path": str(cv)}]))
    ctx = materials.context(_session(sent_app))
    assert ctx["resume"]["how"] == "sent" and ctx["resume"]["name"] == "Applicant_CV.pdf" and "RESUME-TEXT" in ctx["resume"]["text"]
    assert "sent from" in "\n".join(materials._applicant_text(ctx, ("resume",)))
    assert materials.context(_session(drafted_app))["resume"]["how"] == "draft"
    # a round of no application: the library's résumé, said to be not known as the one used
    from autoapply.prep import sessions

    other = sessions.create(manual={"company": "Initech", "role": "Analyst"})["id"]
    ctx = materials.context(other)
    assert ctx["resume"]["how"] == "unknown" and "RESUME-TEXT" in ctx["resume"]["text"] and "not known" in ctx["resume"]["note"]
    cv.unlink()
    assert materials.context(other)["resume"]["how"] == "none"
