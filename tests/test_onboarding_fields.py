"""Search fields are user preferences. A posting and its application keep their own identity."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from autoapply import db, discover, employers, intake, knowledge, llm, persona, scoring
from autoapply.models import Application, Job, JobDirectionMatch, Task


def configure(**extra):
    return {"expected_revision": persona.editor(persona.get())["revision"], "request_id": uuid4().hex,
            "persona": {"stage": "student", "countries": ["CA"], "groups": [{"field": "software"}, {"field": "business"}]},
            "settings": {"intake.title_any": ["intern"], "intake.title_none": ["senior"], "submit.policy": "auto"}, **extra}


def test_fields_use_union_and_global_restrictions_with_real_program_exceptions(app_env):
    body = configure()
    persona.save(body, finish=True)
    titles = ["Software Engineer Intern", "Finance Analyst Intern", "Data Analyst Intern", "Finance Software Engineer Intern", "Senior Data Analyst Intern"]
    rules = intake.rules()
    trial = intake.try_rules({"examples": titles, "groups": rules["groups"]})["results"]
    assert [x["kept"] for x in trial] == [True, True, True, False, False]
    assert [not g["reason"] for g in trial[1]["groups"]] == [False, True]
    assert [g["word"] for g in trial[3]["groups"]] == ["finance", "software engineer"]
    assert trial[4]["common"] == "excluded"
    assert [intake.keeper(rules)(t) for t in titles] == [x["kept"] for x in trial]
    stats = {}
    rows = [{"source": "feed", "source_id": str(i), "title": title} for i, title in enumerate(titles)]
    assert list(intake.apply(rows, stats)) == rows[:3]
    assert stats["matched"] == {"software": 2, "business": 2}
    for source in ("manual", "pdportal"):
        assert not intake.check({"source": source, "title": "Other", "location": "Singapore"})
    assert intake.check({**rows[0], "location": "Singapore"}) == "country"
    assert intake.not_for_me("Open To All Majors: No\nTargeted Co-op Programs:\nChemical Engineering", {"computer"})
    assert db.get_setting("submit.policy") == "auto"      # the guide does not touch the default
    choices = employers.recommendations(persona.get())["employers"]
    assert any(e["matched_fields"] == ["software", "business"] for e in choices)
    assert len({e["url"] for e in choices}) == len(choices)


def test_fields_keep_one_score_existing_application_and_user_override(app_env, monkeypatch):
    persona.save(configure(), finish=True)
    row = {"source_id": "shared", "company": "Example", "title": "Data Analyst Intern", "apply_url": "https://example.invalid/posting",
           "jd_text": "Reporting and data pipelines. " * 15}
    for source in ("pdportal", "feed"):
        discover.upsert([row], source=source)
    discover.link_duplicates()
    with db.session() as s:
        job = s.query(Job).filter(Job.duplicate_of.is_(None)).one()
        job_id = job.id
        s.add(Application(job_id=job_id, status="draft_ready"))
    calls = []

    def ask(prompt, schema, **kwargs):
        calls.append(schema["properties"]["primary_group"]["enum"])
        return {"score": 8.5, "excluded": False, "reason": "Match", "direction": "", "summary": "Summary", "months": "", "term": "", "primary_group": "business"}

    monkeypatch.setattr(llm, "json", ask)
    scoring.score_job(job_id)
    assert calls == [["software", "business"]]
    with db.session() as s:
        job = s.get(Job, job_id)
        assert job.score == 8.5
        job.online = 0
        match = persona.directions(job, s)
        assert match["matched_ids"] == ["software", "business"] and match["selected_id"] == "business"
    change = {"job_id": job_id, "selected_id": "software", "expected_revision": match["revision"], "request_id": uuid4().hex}
    persona.save(change, finish=False)
    assert persona.for_job(job_id)["field"] == "software"
    with pytest.raises(HTTPException) as stale:
        persona.save({**change, "request_id": uuid4().hex}, finish=False)
    assert stale.value.status_code == 409
    with db.session() as s:
        assert s.query(Application).one().status == "draft_ready"
        assert s.get(Job, job_id).online == 0
        assert s.query(JobDirectionMatch).filter_by(job_id=job_id).one().selected_id == "software"
        assert s.query(Task).count() == 0


def test_legacy_empty_values_source_selection_and_replay(app_env):
    db.set_setting("persona", persona.LEGACY["persona"])
    db.set_setting("intake.title_role_any", [])
    db.set_setting("intake.title_none", ["handwritten", "finance"])
    knowledge.write("scoring", "Custom rules")
    meta = persona.editor(persona.get())
    old = meta["groups"][0]
    assert meta["legacy_group"] and not old["title_role_any"] and old["title_none"] == ["handwritten", "finance"]
    body = configure(sources=[employers.catalog()[0]["url"]])
    body["persona"]["groups"][0] = old
    body["settings"]["intake.title_none"] = []
    save = persona.save(body, finish=True)
    assert persona.save(body, finish=True)["revision"] == save["revision"]
    assert len(employers.listing()) == 1 and knowledge.read("scoring") == "Custom rules"
    assert not intake.check({"title": "Finance Analyst Intern", "source": "feed"})
    with db.session() as s:
        assert s.query(Task).count() == 0
    with pytest.raises(HTTPException) as reused:
        persona.save({**body, "scoring_md": "changed"}, finish=True)
    assert reused.value.status_code == 409
    with pytest.raises(HTTPException) as missing:
        persona.save({**body, "expected_revision": None}, finish=True)
    assert missing.value.status_code == 428
    with pytest.raises(HTTPException) as late:
        persona.save({**body, "request_id": uuid4().hex}, finish=True)
    assert late.value.status_code == 409


def test_other_needs_a_target_and_late_score_does_not_overwrite(app_env, monkeypatch):
    body = configure()
    body["persona"]["groups"] = [{"field": "other"}]
    with pytest.raises(HTTPException) as missing:
        persona.save(body, finish=True)
    assert missing.value.status_code == 422
    body["persona"]["groups"][0]["targets"] = ["fieldwork"]
    persona.save(body, finish=True)
    assert not intake.check({"title": "Fieldwork Intern", "source": "feed"})
    discover.upsert([{"source_id": "1", "title": "Fieldwork Intern", "jd_text": "Testing. " * 35}], source="manual")

    def delayed(*args, **kwargs):
        db.set_setting("intake.title_none", ["fieldwork"])
        return {"reason": "Late score"}

    monkeypatch.setattr(llm, "json", delayed)
    assert scoring.score_job(1) is None
    with db.session() as s:
        assert s.get(Job, 1).score is None


def test_readable_resume_scores_without_creating_a_profile_and_revocation_stops_late_scores(app_env, monkeypatch):
    from docx import Document as Word

    from autoapply import config, material_versions
    from autoapply.models import Document

    config.PROFILE_MD.write_text(knowledge.EMPTY_PROFILE, encoding="utf-8")
    resume = app_env / "direct.docx"
    word = Word()
    word.add_paragraph("Built SQL reporting tools")
    word.save(resume)
    with db.session() as s:
        doc = Document(kind="resume_site", name=resume.name, path=str(resume), active=1)
        s.add(doc)
        material_versions.ensure(s, doc)
        did = doc.id
        for key in ("first", "second"):
            s.add(Job(source="manual", source_id=key, title="Software Intern", jd_text="SQL skills required. " * 14, online=1))
    calls = []

    def score(prompt, schema, **kwargs):
        calls.append(prompt)
        if len(calls) == 2:
            with db.session() as s:
                material_versions.update(s, s.get(Document, did), {"state": "revoked"})
        return {"score": 8, "excluded": False, "reason": "Match", "direction": "", "summary": "Summary", "months": "", "term": ""}

    monkeypatch.setattr(llm, "json", score)
    assert not scoring.nobody_to_score_for() and scoring.score_job(1)["score"] == 8
    assert scoring.score_job(2) is None and scoring.nobody_to_score_for(quiet=True)
    assert len(calls) == 2 and all("Built SQL reporting tools" in prompt for prompt in calls)
    assert knowledge.blank() and scoring.queue_qualifying() == 0
    with db.session() as s:
        assert s.get(Job, 2).score is None
