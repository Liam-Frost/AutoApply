"""Preparation material: the plan that fits the budget (the employer's ask first), the pieces it needs (reused when
they exist), answers kept apart until revealed, versions, and what the model is given (claim statuses, the résumé and
how it is known, only the experiences given for reuse)."""
from __future__ import annotations

import json

import pytest

from autoapply import db, llm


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


class FakeModel:
    """llm.json as the tests give it: looks at what is asked (the schema) and answers in kind; keeps every call."""

    def __init__(self, tasks=None, claims_used=None):
        self.calls: list[dict] = []
        self.tasks = tasks
        self.claims_used = claims_used or []

    def __call__(self, prompt, schema, *, system=None, **kw):
        props = schema["properties"]
        self.calls.append({"prompt": prompt, "system": system or "", "schema": list(props)})
        if "tasks" in props:
            return {"tasks": self.tasks}
        if "claims_used" in props:
            kind = prompt.split("# The piece to write: ", 1)[1].split("\n", 1)[0]
            return {"title": f"A {kind}", "body": f"## {kind}\nExercise 1: find each customer's latest order.", "answers": "SECRET-SOLUTION: ROW_NUMBER() OVER (...)",
                    "claims_used": self.claims_used, "materials_used": ["posting", "resume", "made-up"]}
        raise AssertionError(f"unexpected call: {list(props)}")

    def pieces(self):
        return [c for c in self.calls if "claims_used" in c["schema"]]


def _task(title, basis, minutes, kind, objective):
    return {"title": title, "why": f"because {basis}", "minutes": minutes, "done_when": "done", "basis": basis, "artifact": {"kind": kind, "objective": objective}}


TASKS = [_task("Diagnose window functions", "unverified_topic", 15, "review", "SQL window functions"),
         _task("Practise the SQL test format", "employer_ask", 20, "review", "SQL joins under time"),
         _task("Walk through the pipeline project", "applicant_material", 10, "deep_dive", "The ETL pipeline project")]


def test_the_plan_fits_the_budget_puts_the_employers_ask_first_and_is_given_the_facts(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    app_id = _application()
    sid = _session(app_id, budget=30)
    c1, _ = _claims(sid)
    _experience("Acme Robotics", "EXP-REUSABLE: they asked about joins", reusable=True)
    _experience("ACME robotics", "EXP-PRIVATE: do not reuse", reusable=False)
    _experience("Acme Robotics", "EXP-DRAFT: not confirmed", reusable=True, confirmed=False)
    model = FakeModel(tasks=TASKS, claims_used=[c1, 99999])
    monkeypatch.setattr(llm, "json", model)

    out = materials.plan(sid)
    prompt = model.calls[0]["prompt"]
    assert "(confirmed" in prompt and "(reported" in prompt and "Two SQL questions" in prompt and "Budget: 30 minutes" in prompt
    assert "EXP-REUSABLE" in prompt and "EXP-PRIVATE" not in prompt and "EXP-DRAFT" not in prompt
    assert "We need strong SQL" in prompt and "employer explicitly asks" in model.calls[0]["system"]
    plan = out["plan"]
    # the employer's ask first; the diagnostic (15) does not fit after it (20 + 15 > 30), the project (10) does
    assert [p["title"] for p in plan] == ["Practise the SQL test format", "Walk through the pipeline project"]
    assert sum(p["minutes"] for p in plan) <= 30
    assert all(set(p) == {"id", "title", "why", "minutes", "artifact_id", "done", "done_when"} for p in plan)
    assert all(p["artifact_id"] for p in plan) and len(out["artifact_ids"]) == 2 and out["failed"] == []
    stored = sessions.get(sid)
    assert [p["id"] for p in stored["session"]["plan"]] == [p["id"] for p in plan]
    assert stored["session"]["progress"] == {"done": 0, "total": 2}
    assert {a["kind"] for a in stored["artifacts"]} == {"review", "deep_dive"}
    review = next(a for a in stored["artifacts"] if a["kind"] == "review")
    assert review["basis"] == {"claims": [c1], "materials": ["posting"]}      # (a claim of no session and a material not offered are left out)
    assert review["objective"] == "SQL joins under time" and review["version"] == 1 and review["by"] == "model"


def test_planning_again_keeps_what_was_done_and_reuses_the_pieces_there_are(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    sid = _session(_application(), budget=60)
    model = FakeModel(tasks=TASKS)
    monkeypatch.setattr(llm, "json", model)
    first = materials.plan(sid)["plan"]
    assert len(model.pieces()) == 3
    sessions.update(sid, plan=[{**p, "done": p["title"] == "Practise the SQL test format"} for p in first])     # (the applicant ticks one off)

    model.tasks = [_task("Practise the SQL format again", "employer_ask", 25, "review", "sql joins  under TIME"), TASKS[2],
                   _task("Last check", "final_check", 5, "checklist", "")]
    again = materials.plan(sid)["plan"]
    assert len(model.pieces()) == 4                     # only the checklist is new: the two pieces there were are used as they are
    assert [p["done"] for p in again] == [True, False, False]
    assert again[0]["artifact_id"] == first[0]["artifact_id"] and again[1]["artifact_id"] == next(p["artifact_id"] for p in first if "pipeline" in p["title"])
    assert again[0]["id"] == materials.task_id("review", "SQL joins under time")


def test_a_budget_of_nothing_still_gets_a_reading_list(app_env, monkeypatch):
    from autoapply.models import PrepSession
    from autoapply.prep import materials

    sid = _session(_application())
    with db.session() as s:
        s.get(PrepSession, sid).budget_minutes = 0
    model = FakeModel(tasks=[_task("Read the brief", "employer_ask", 10, "brief", "")])
    monkeypatch.setattr(llm, "json", model)
    plan = materials.plan(sid)["plan"]
    assert "reading list" in model.calls[0]["prompt"] and [p["minutes"] for p in plan] == [0] and plan[0]["artifact_id"]


def test_a_piece_keeps_its_answers_apart_until_revealed_once(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    sid = _session(_application())
    model = FakeModel()
    monkeypatch.setattr(llm, "json", model)
    a = materials.generate(sid, "review", "SQL window functions")
    assert "answers" not in a and a["has_answers"] and a["revealed_at"] is None
    assert "SECRET-SOLUTION" not in json.dumps(a) and "SECRET-SOLUTION" not in json.dumps(sessions.get(sid))
    assert "SECRET-SOLUTION" not in a["body"]
    r1 = materials.reveal(a["id"])
    assert r1["answers"].startswith("SECRET-SOLUTION") and r1["revealed_at"]
    assert materials.reveal(a["id"])["revealed_at"] == r1["revealed_at"]          # (set once)
    assert sessions.get(sid)["artifacts"][0]["revealed_at"] == r1["revealed_at"]
    # the kind's own instructions and the language are what the model is given
    assert "worked example" in model.calls[0]["prompt"] and "Write for the applicant in" in model.calls[0]["prompt"]
    with pytest.raises(ValueError):
        materials.generate(sid, "novel")
    with pytest.raises(KeyError):
        materials.generate(99999, "brief")
    with pytest.raises(KeyError):
        materials.reveal(99999)


def test_regenerate_and_edit_make_versions_and_the_page_shows_the_current_one(app_env, monkeypatch):
    from autoapply.models import PrepArtifact
    from autoapply.prep import materials, sessions

    sid = _session(_application(), budget=60)
    model = FakeModel(tasks=[TASKS[1]])
    monkeypatch.setattr(llm, "json", model)
    [task] = materials.plan(sid)["plan"]
    v1 = task["artifact_id"]
    v2 = materials.edit(v1, body="My own notes: watch the tie-break.")
    assert (v2["version"], v2["replaces_id"], v2["by"], v2["current"]) == (2, v1, "user", True) and v2["objective"] == "SQL joins under time"
    v3 = materials.regenerate(v2["id"])
    assert (v3["version"], v3["replaces_id"], v3["by"]) == (3, v2["id"], "model")
    assert "My own notes: watch the tie-break." in model.calls[-1]["prompt"]          # the applicant's edit is given to keep
    assert [a["id"] for a in sessions.get(sid)["artifacts"]] == [v3["id"]]
    with db.session() as s:
        assert {(a.id, a.current) for a in s.query(PrepArtifact)} == {(v1, False), (v2["id"], False), (v3["id"], True)}
        assert s.get(PrepArtifact, v2["id"]).body == "My own notes: watch the tie-break."     # the old version stays readable
    assert sessions.get(sid)["session"]["plan"][0]["artifact_id"] == v3["id"]          # the task follows its piece
    with pytest.raises(ValueError):
        materials.edit(v3["id"], colour="red")
    with pytest.raises(ValueError):
        materials.edit(v3["id"])
    with pytest.raises(KeyError):
        materials.regenerate(99999)


def test_removing_a_piece_takes_every_version_and_leaves_the_task_and_the_answers(app_env, monkeypatch):
    from autoapply.models import PrepArtifact
    from autoapply.prep import materials, practice, sessions

    sid = _session(_application(), budget=60)
    monkeypatch.setattr(llm, "json", FakeModel(tasks=[TASKS[1]]))
    [task] = materials.plan(sid)["plan"]
    v2 = materials.edit(task["artifact_id"], title="Joins, my way")
    att = practice.submit(sid, question="Join orders to customers", answer="SELECT ...", artifact_id=v2["id"])
    assert materials.remove(task["artifact_id"]) == {"deleted": True}
    with db.session() as s:
        assert s.query(PrepArtifact).count() == 0
    got = sessions.get(sid)
    assert got["session"]["plan"][0]["artifact_id"] is None and got["session"]["plan"][0]["title"] == task["title"]
    assert got["attempts"][0]["id"] == att["id"] and got["attempts"][0]["artifact_id"] is None
    with pytest.raises(KeyError):
        materials.remove(task["artifact_id"])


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
    assert "sent from" in materials.facts_text(ctx)
    assert materials.context(_session(drafted_app))["resume"]["how"] == "draft"
    # a round of no application: the library's résumé, said to be not known as the one used
    from autoapply.prep import sessions

    other = sessions.create(manual={"company": "Initech", "role": "Analyst"})["id"]
    ctx = materials.context(other)
    assert ctx["resume"]["how"] == "unknown" and "RESUME-TEXT" in ctx["resume"]["text"] and "not known" in ctx["resume"]["note"]
    cv.unlink()
    assert materials.context(other)["resume"]["how"] == "none"
