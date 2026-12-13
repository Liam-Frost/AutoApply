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
    with db.session() as s:
        assert not fact_review.permitted(s, aid)
    after = _review(snap, "once", aid)
    with db.session() as s:
        assert len(fact_review.permitted(s, aid)) == 2 and not fact_review.permitted(s, aid + 1)
    with pytest.raises(HTTPException) as exc:
        _review(snap, "lock", rid="late")
    assert exc.value.status_code == 409
    _review(after, "revoke", rid="withdraw")
    with db.session() as s:
        assert not fact_review.permitted(s, aid)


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
        assert fact_review.permitted(s, requirements={"channel": "mail", "direction": "test"})
        assert not fact_review.permitted(s, requirements={"channel": "web", "direction": "test"})
        assert not fact_review.permitted(s, requirements={"channel": "mail", "direction": "other"})


def test_generation_prompts_only_receive_permitted_experience(app_env, monkeypatch):
    from autoapply import config, db, fact_review, llm, materials
    from autoapply.api.material_plans import review_facts
    from autoapply.models import Job, Application

    config.PROFILE_MD.write_text(
        "## Identity & contact\n- Name: Applicant\n## Projects\n### Owned\n- Confirmed API\n"
        "### Other\n- Pending storage\n### Prior\n- Withdrawn sensor\n"
        "## Experience\n### Undisclosed\n- Excluded role\n### Confirmed\n- Authorised history", encoding="utf-8")
    config.STORIES_MD.write_text("## Internal\nPrivate anecdote\n## Approved\nAuthorised anecdote\n"
                                 "## Temporary\nOne time only", encoding="utf-8")
    with db.session() as s:
        jobs = [Job(source="manual", source_id=f"review-{i}", title="API", company="Demo") for i in (1, 2)]
        s.add_all(jobs)
        s.flush()
        apps = [Application(job_id=j.id) for j in jobs]
        s.add_all(apps)
        s.flush()
        s.expunge_all()
    snap = fact_review.snapshot()
    scopes = {"Approved": "applications", "Temporary": "once", "Owned": "applications",
              "Confirmed": "applications", "Prior": "applications", "Undisclosed": "exclude"}
    fresh = review_facts({"request_id": "grant", "expected_revision": snap["revision"],
                          "items": [{**i, "scope": scopes[i["title"]], "application_id": apps[0].id}
                                    for i in snap["items"] if i["title"] in scopes]})
    review_facts({"request_id": "revoke", "expected_revision": fresh["revision"],
                  "items": [{**i, "scope": "revoke"} for i in fresh["items"] if i["title"] == "Prior"]})
    seen = []
    def check(prompt, schema, **kw):
        seen.append(prompt)
        return {"unsupported_claims": [], "wrong_names": [], "missed_requirements": []}
    monkeypatch.setattr(llm, "json", check)
    materials.write_letter(jobs[0])
    materials.write_letter(jobs[1])
    materials.check_letter(jobs[1], {"recipient": "Demo", "re_line": "Re: API", "salutation": "Hello", "paragraphs": []})
    assert "One time only" in seen[0] and "One time only" not in "".join(seen[1:])
    for prompt in seen:
        assert all(t in prompt for t in ("Confirmed API", "Authorised anecdote", "Authorised history"))
        assert not any(t in prompt for t in ("Pending storage", "Withdrawn sensor", "Excluded role", "Private anecdote"))
    with db.session() as s:
        profile, stories = fact_review.application_context(s, apps[0].id, {"project_keys": []})
        assert "Confirmed API" not in profile and not stories and "Authorised history" in profile
        pinned = next(p["key"] for p in fresh["items"] if p["title"] == "Owned")
        profile, stories = fact_review.application_context(s, apps[0].id, {"project_keys": [pinned]})
        assert "Confirmed API" in profile and "Authorised history" in profile and not stories
        story = next(p["key"] for p in fresh["items"] if p["title"] == "Approved")
        profile, stories = fact_review.application_context(s, apps[0].id, {"project_keys": [story]})
        assert "Confirmed API" not in profile and "Authorised history" in profile
        assert "Authorised anecdote" in stories and "One time only" not in stories


def test_complete_history_separate_and_unrelated_edits_continue(app_env):
    from autoapply import config, db, fact_review, material_plans
    from autoapply.api.material_plans import create, read
    from autoapply.models import Job

    profile = ("## Identity & contact\n- Name: Applicant\n## Projects\n### Queue\n- API testing\n"
               "### Editor\n- Text rendering\n## Experience\n### Work A\n- UX\n### Work B\n- QA\n- TODO: Dates")
    config.PROFILE_MD.write_text(profile, encoding="utf-8")
    snap = _review(fact_review.snapshot())
    assert len(snap["items"]) == 4
    with db.session() as s:
        j = Job(source="manual", source_id="history", title="API")
        s.add(j)
        s.flush()
        jid, rev = j.id, material_plans.job_revision(j)
    body = {"method": "compose", "expected_revision": rev, "request_id": "first"}
    plan = create(jid, body)
    full = create(jid, {**body, "complete_history": True, "request_id": "second"})
    assert plan["can_act"] and len(plan["projects"]) == 1 and plan["history"] == ["Work A", "UX", "Work B", "QA"]
    config.PROFILE_MD.write_text(profile + "\n### Work C\n- Third", encoding="utf-8")
    _review(fact_review.snapshot(), rid="additional")
    assert read(jid, plan["input_id"])["can_act"] and read(jid, full["input_id"])["reasons"] == ["history"]
    config.PROFILE_MD.write_text(profile.replace("API testing", "API support"), encoding="utf-8")
    assert read(jid, plan["input_id"])["reasons"] == ["evidence"]
