from fastapi import HTTPException
import pytest


def _review(snap, scope="applications", app_id=None, rid="accept"):
    from autoapply.api.material_plans import review_facts
    return review_facts({"request_id": rid, "expected_revision": snap["revision"],
                         "items": [{**row, "scope": scope, "application_id": app_id} for row in snap["items"]]})


def test_once_never_leaks_and_story_example_is_removed(app_env):
    from autoapply import config, db, fact_review, knowledge
    from autoapply.models import CandidateStory, Job, Application, now

    config.STORIES_MD.write_text(knowledge.EMPTY_STORIES + "\n## A release\n\nI reviewed logs.\n", encoding="utf-8")
    assert "A release" in knowledge.stories() and "example" not in knowledge.stories()
    with db.session() as s:
        job = Job(source="manual", source_id="once")
        s.add(job)
        s.flush()
        a = Application(job_id=job.id)
        s.add_all([a, CandidateStory(title="API project", situation="Task", task="Review", action="Implemented an API",
                                    result="Tests pass", confirmed_at=now()), CandidateStory(title="Private notes")])
        s.flush()
        aid = a.id
    snap = fact_review.snapshot()
    assert len(snap["items"]) == 2
    with db.session() as s:      # (nothing has to be granted first: what the applicant saved is the agent's to use)
        assert len(fact_review.usable(s, aid)) == 2
    after = _review(snap, "once", aid)
    with db.session() as s:
        assert len(fact_review.usable(s, aid)) == 2 and len(fact_review.usable(s, aid + 1)) == 2
    with pytest.raises(HTTPException) as exc:
        _review(snap, "lock", rid="late")
    assert exc.value.status_code == 409
    excluded = _review(after, "exclude", rid="exclude")
    with db.session() as s:      # (the one choice that takes an item out)
        assert not fact_review.usable(s, aid)
    _review(excluded, "revoke", rid="withdraw")
    with db.session() as s:
        assert len(fact_review.usable(s, aid)) == 2


def test_short_profile_with_todo_retained(app_env, monkeypatch):
    from autoapply import config, llm, profile_init

    original = "## Experience\n- Worked on APIs\n- TODO: Dates"
    config.PROFILE_MD.write_text(original, encoding="utf-8")
    seen = []
    monkeypatch.setattr(llm, "backend", lambda: "local")
    monkeypatch.setattr(llm, "text", lambda prompt, **kw: seen.append(prompt) or "## Experience\n- Additional")
    assert not profile_init.run("Additional")["applied"]
    assert original in seen[0] and config.PROFILE_MD.read_text(encoding="utf-8") == original


def test_first_profile_write_never_wins_over_a_concurrent_edit(app_env, monkeypatch):
    from autoapply import config, knowledge, profile_init

    config.PROFILE_MD.write_text("", encoding="utf-8")
    def generating(notes):
        config.PROFILE_MD.write_text("## Experience\n- Edited while running", encoding="utf-8")
        return "## Experience\n- Proposal"
    monkeypatch.setattr(profile_init, "draft_profile", generating)
    result = profile_init.run()
    assert not result["applied"] and "Proposal" in result["draft"]
    assert "Edited while running" in knowledge.read()


def test_profile_proposal_is_bound_to_the_revision_at_enqueue(app_env, monkeypatch):
    from autoapply import knowledge, llm, tasks
    from autoapply.api.main import app
    from fastapi.testclient import TestClient

    client = TestClient(app)
    monkeypatch.setattr(llm, "text", lambda *a, **kw: "## Experience\n- Proposed update")
    seen = client.get("/api/profile/init").json()
    queued = client.post("/api/profile/init", json={"notes": "Updated", "request_id": "init",
                         "expected_revision": seen["revision"]}).json()
    tasks.drain()
    fresh = client.get("/api/profile/init").json()["task"]
    assert fresh["draft"] and fresh["expected_revision"] == seen["revision"]
    knowledge.write("profile", "## Experience\n- Another update")
    reread = client.get("/api/profile/init").json()
    for index, revision in enumerate((seen["revision"], reread["revision"])):
        response = client.post(f"/api/profile/init/{queued['task_id']}/adopt",
                               json={"request_id": f"adopt-{index}", "expected_revision": revision})
        assert response.status_code == 409
    assert "Another update" in knowledge.read() and client.get("/api/profile/init").json()["task"]["draft"]


def test_scoped_document_cannot_supply_projects_outside_the_authorised_channel(app_env):
    from autoapply import db, fact_review, material_versions
    from autoapply.models import Document

    src = app_env / "evidence.md"
    src.write_text("## Projects\n### Test\n- API testing", encoding="utf-8")
    with db.session() as s:
        doc = Document(kind="source", name=src.name, path=str(src))
        s.add(doc)
        material_versions.update(s, doc, {"channels": ["mail"], "directions": ["test"]})
    _review(fact_review.snapshot())
    with db.session() as s:
        assert fact_review.usable(s, requirements={"channel": "mail", "direction": "test"})
        assert not fact_review.usable(s, requirements={"channel": "web", "direction": "test"})
        assert not fact_review.usable(s, requirements={"channel": "mail", "direction": "other"})




PROFILE = ("# Applicant profile\n\n## Identity & contact\n\n- Name: Robin Vale\n- Email: robin@vale.example\n\n"
           "## Work authorization (2026-09-27)\n\n- Visa status: open work permit, no sponsorship needed.\n\n"
           "## Other standard answers\n\n- Separate each skill with a comma: Python, SQL, Docker\n"
           "- How did you hear about us: careers page\n\n"
           "## Projects\n\n### Tide tables\n\n- Built a tide prediction API serving 40 harbours.\n\n"
           "### Undisclosed\n\n- A project the applicant keeps out of applications.\n\n"
           "## Experience\n\n### Harbour Office\n\n- Maintained the berth booking service.\n")


def _app_for(title="API"):
    from autoapply import db
    from autoapply.models import Application, Job

    with db.session() as s:
        job = Job(source="manual", source_id=f"brief-{title}", title=title, company="Tide Works")
        s.add(job)
        s.flush()
        app = Application(job_id=job.id)
        s.add(app)
        s.flush()
        return job.id, app.id


def test_the_brief_has_every_profile_section_and_the_experience_without_any_grant(app_env):
    """Owner-visible: 'Other standard answers', a dated section title, visa lines and the experience reach the agent."""
    from autoapply import config, db, knowledge, material_versions
    from autoapply.agent import brief
    from autoapply.models import Document
    from docx import Document as Docx

    knowledge.write("profile", PROFILE, source="user")
    config.STORIES_MD.write_text(knowledge.EMPTY_STORIES + "\n## Night shift\n\nI kept the harbour API up overnight.\n", encoding="utf-8")
    resume = config.FILES / "robin.docx"
    doc = Docx()
    doc.add_paragraph("Robin Vale")
    doc.add_paragraph("Projects")
    doc.add_paragraph("Tide tables")
    doc.add_paragraph("Wrote a tidal forecast service in Python for 40 harbours.", style="List Bullet")
    doc.save(resume)
    with db.session() as s:
        record = Document(kind="resume_docx", name=resume.name, path=str(resume))
        s.add(record)
        s.flush()
        material_versions.ensure(s, record)
    job_id, _ = _app_for()
    a = brief.applicant_on_file("web", job_id=job_id)
    for text in ("## Other standard answers", "Separate each skill with a comma: Python, SQL, Docker",
                 "## Work authorization (2026-09-27)", "Visa status: open work permit", "Maintained the berth booking service.",
                 "Built a tide prediction API serving 40 harbours."):
        assert text in a.profile
    # Two wordings of one project (profile and résumé) are both passed on.
    assert "Wrote a tidal forecast service in Python for 40 harbours." in a.profile
    assert "I kept the harbour API up overnight." in a.stories
    assert a.resume.startswith("Robin Vale")


def test_an_exclusion_is_the_only_thing_that_takes_an_item_out(app_env, monkeypatch):
    from autoapply import config, db, fact_review, knowledge, llm, materials
    from autoapply.models import Job

    knowledge.write("profile", PROFILE, source="user")
    config.STORIES_MD.write_text(knowledge.EMPTY_STORIES + "\n## Internal\n\nPrivate anecdote\n## Approved\n\nShared anecdote\n",
                                 encoding="utf-8")
    snap = fact_review.snapshot()
    _review({**snap, "items": [i for i in snap["items"] if i["title"] in ("Undisclosed", "Internal")]}, "exclude", rid="out")
    job_id, app_id = _app_for()
    with db.session() as s:
        profile, stories = fact_review.application_context(s, app_id, {"channel": "web"})
        job = s.get(Job, job_id)
        s.expunge(job)
    assert "keeps out of applications" not in profile and "Undisclosed" not in profile and "Private anecdote" not in stories
    assert "Tide tables" in profile and "Shared anecdote" in stories and "## Other standard answers" in profile
    seen = []
    monkeypatch.setattr(llm, "json", lambda prompt, schema, **kw: seen.append(prompt) or {
        "recipient": "Tide Works", "re_line": "Re: API", "salutation": "Hello", "paragraphs": ["Body"]})
    materials.write_letter(job)
    assert "Separate each skill with a comma" in seen[0] and "keeps out of applications" not in seen[0]
    # An edited wording of the excluded project stays out: the exclusion is of the project, not of one wording.
    knowledge.write("profile", PROFILE.replace("A project the applicant keeps", "A reworded project the applicant keeps"), source="user")
    with db.session() as s:
        assert "reworded project" not in fact_review.application_context(s, app_id, {"channel": "web"})[0]


def test_complete_history_and_projects_need_no_grant_and_edits_do_not_stop_a_plan(app_env):
    from autoapply import config, db, fact_review
    from autoapply.api.material_plans import create, read
    from autoapply import material_plans
    from autoapply.models import Job

    profile = ("## Identity & contact\n- Name: Applicant\n## Projects\n### Queue\n- API testing\n"
               "### Editor\n- Text rendering\n## Experience\n### Work A\n- UX\n### Work B\n- QA\n- TODO: Dates")
    config.PROFILE_MD.write_text(profile, encoding="utf-8")
    assert len(fact_review.snapshot()["items"]) == 4
    with db.session() as s:
        j = Job(source="manual", source_id="history", title="API")
        s.add(j)
        s.flush()
        jid, rev = j.id, material_plans.job_revision(j)
    body = {"method": "compose", "expected_revision": rev, "request_id": "first"}
    plan = create(jid, body)
    full = create(jid, {**body, "complete_history": True, "request_id": "second"})
    assert plan["can_act"] and [p["title"] for p in plan["projects"]] == ["Queue"]
    assert full["history"] == ["Work A", "UX", "Work B", "QA"]
    config.PROFILE_MD.write_text(profile + "\n### Work C\n- Third", encoding="utf-8")
    assert read(jid, plan["input_id"])["can_act"] and read(jid, full["input_id"])["can_act"]
    assert read(jid, full["input_id"])["history"][-2:] == ["Work C", "Third"]
    config.PROFILE_MD.write_text(profile.replace("API testing", "API support"), encoding="utf-8")
    reread = read(jid, plan["input_id"])
    assert reread["can_act"] and reread["projects"][0]["bullets"] == ["API support"]      # used as it now reads
    snap = fact_review.snapshot()
    _review({**snap, "items": [i for i in snap["items"] if i["title"] == "Queue"]}, "exclude", rid="drop-queue")
    assert read(jid, plan["input_id"])["reasons"] == ["evidence"]      # only an exclusion makes the pick stale
