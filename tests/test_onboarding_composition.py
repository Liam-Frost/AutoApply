from docx import Document
import pytest


def projects():
    return [{"key": str(i), "title": f"Project {i}", "bullets": [topic, f"Maintained {i} services.", "Wrote tests."]}
            for i, topic in enumerate(("graphics", "API", "API", "firmware", "storage", "sensors", "reliability", "drivers"), 1)]


def test_eight_choose_three_for_two_directions_and_pins():
    from autoapply.material_composition import choose, validate_claims

    rows = projects()
    def picked(description, **options):
        return [p["key"] for p in choose(rows, description, **options)["selected"]]
    assert picked("API storage reliability") == ["2", "5", "7"]
    assert picked("API storage reliability", locked=["3"]) == ["3", "5", "7"]
    assert picked("API storage reliability", excluded=["2"]) == ["3", "5", "7"]
    assert picked("firmware sensors drivers") == ["4", "6", "8"]
    assert picked("firmware") == ["4"]
    assert not picked("unknown")
    for bullets in (rows[1]["bullets"], ["Maintained 1 TB"], ["Led a Rust project"], ["2020"]):
        with pytest.raises(ValueError, match="claim"):
            validate_claims([{**rows[0], "bullets": bullets}], rows)


def test_rewording_may_not_add_numbers_or_names_absent_from_the_resume():
    """2.2.0's rule: a reworded bullet keeps its numbers and names only tools and terms the résumé has."""
    from autoapply.tailor import rewrite_problem

    resume = "Used Java for 10 calls.\nBuilt CI checks with GitHub Actions."
    assert rewrite_problem("Used Java for 10 calls.", "Used Java for 12 calls.", resume)
    assert rewrite_problem("Used Java for 10 calls.", "Used Kotlin for 10 calls.", resume)
    assert rewrite_problem("Used Java for 10 calls.", "Used Java for 10 calls and much more than that, every day.", resume)
    assert not rewrite_problem("Used Java for 10 calls.", "Handled 10 calls in Java.", resume)
    assert not rewrite_problem("Built CI checks for the team.", "Ran GitHub Actions checks.", resume)


def test_template_matching_locked_fields_and_manual_mapping(tmp_path):
    from autoapply.material_composition import compose
    from autoapply.material_selection import read_text
    from autoapply import tailor

    original = tmp_path / "source.docx"
    filled = tmp_path / "result.docx"
    plan = {"selected": projects()[:3], "name": "Applicant"}
    doc = Document()
    doc.add_paragraph("{{name}}")
    doc.add_paragraph("Locked text")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Sample project"
    doc.save(original)
    before = original.read_bytes()
    with pytest.raises(ValueError, match="mapping"):
        compose(plan, original)
    compose(plan, original, {"body:2": "projects"}).save(filled)
    text = read_text(filled)
    assert original.read_bytes() == before and "Locked text" in text and "Sample project" not in text
    assert "Applicant" in text and "Project 3" in text and "Project 4" not in text
    with pytest.raises(ValueError, match="evidence"):
        compose({"name": "Applicant"}, original)
    doc = Document()
    doc.add_paragraph("Projects")
    for project in projects():
        doc.add_paragraph(project["title"])
        for line in project["bullets"]:
            doc.add_paragraph("• " + line)
    doc.save(filled)
    assert len(tailor.parse(str(filled))["sections"][0]["entries"]) == 8


def test_too_long_drops_the_least_relevant_bullets_without_any_setting(app_env, monkeypatch):
    from autoapply import db, tailor
    from autoapply.models import Job, Document as Record
    from pypdf import PdfWriter

    src = app_env / "cv.docx"
    doc = Document()
    doc.add_heading("Projects")
    for project in projects():
        doc.add_paragraph(project["title"])
        for line in project["bullets"]:
            doc.add_paragraph(line, style="List Bullet")
    doc.save(src)
    with db.session() as s:
        job = Job(source="manual", source_id="size", title="API")
        s.add_all([job, Record(kind="resume_docx", name=src.name, path=str(src))])
        s.flush()
        s.expunge(job)
    monkeypatch.setattr(tailor, "settings", lambda: {"allow_drop": False, "target_pages": 1})
    monkeypatch.setattr(tailor, "plan", lambda j, st, cfg, instructions: {"least_relevant": [
        b["id"] for sec in st["sections"] for e in sec["entries"] for b in e["bullets"]]})
    counts = []
    def render(doc, path):
        counts.append(len(doc.paragraphs))
        doc.save(path)
        pdf = PdfWriter()
        pdf.add_blank_page(100, 100)
        pdf.add_blank_page(100, 100)
        pdf.write(path.with_suffix(".pdf"))
        return {"pages": 2, "pdf": str(path.with_suffix(".pdf")), "docx": str(path)}
    monkeypatch.setattr(tailor, "render", render)
    result = tailor.make(job)
    dropped = [c for c in result["tailor"]["changes"] if c["type"] == "drop"]
    assert dropped and all(c["why"] == "to fit the page" for c in dropped)
    assert counts[0] == 33 and counts[-1] == 33 - len(dropped)
    assert len({c["where"] for c in dropped}) == len(dropped)       # at most one per project: two bullets stay in each
    assert not result["current"] and result["tailor"]["problems"]       # still two pages: not the one in use


def test_profile_to_pdf_rechecks_selected_sources_at_publication(app_env, monkeypatch):
    """Real local HTTP plan, DOCX creation and PDF checks, with a synthetic text converter."""
    from pathlib import Path

    from fastapi.testclient import TestClient
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, DictionaryObject, DecodedStreamObject
    from autoapply import config, db, material_plans, tailor
    from autoapply.api.main import app
    from autoapply.models import Job

    profile = "## Identity & contact\n- Name: Applicant\n## Projects\n" + "".join(
        f"### {p['title']}\n" + "".join("- " + b + "\n" for b in p["bullets"]) for p in projects())
    config.PROFILE_MD.write_text(profile, encoding="utf-8")
    with db.session() as s:
        job = Job(source="manual", source_id="from-profile", title="API storage reliability")
        s.add(job)
        s.flush()
        s.expunge(job)
    client = TestClient(app)
    snap = client.get("/api/profile").json()["facts"]
    assert len(snap["items"]) == 8      # nothing granted: everything the applicant saved is usable
    result = client.post(f"/api/jobs/{job.id}/material-plans", json={"request_id": "preview", "method": "compose",
                         "expected_revision": material_plans.job_revision(job)}).json()
    assert result["can_act"] and [p["title"] for p in result["projects"]] == ["Project 2", "Project 5", "Project 7"]
    assert all(p["hits"] and len(p["ranges"]) == 3 for p in result["projects"])
    change_source = False

    def render(doc, path):
        doc.save(path)
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(("BT /F1 12 Tf 24 760 Td 16 TL " + "".join(f"({p.text}) Tj T* " for p in doc.paragraphs) + "ET").encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
        writer.write(path.with_suffix(".pdf"))
        if change_source:
            config.PROFILE_MD.write_text(profile.replace("storage", "Unrelated"), encoding="utf-8")
        return {"docx": str(path), "pdf": str(path.with_suffix(".pdf")), "pages": 1}

    monkeypatch.setattr(tailor, "render", render)
    outcome = tailor.make(job, input_id=result["input_id"])
    assert outcome["current"] and Path(outcome["path"]).is_file()
    with db.session() as s:
        chosen = material_plans.files_for_job(s, job, result["input_id"])
        assert chosen["document_ids"] == [outcome["id"]] and len(chosen["version_ids"]) == 1
    change_source = True      # the profile is saved while the résumé is made: the résumé is still published
    again = tailor.make(job, input_id=result["input_id"])
    assert again["current"] and Path(again["path"]).is_file() and Path(outcome["path"]).is_file()


@pytest.mark.parametrize("method", ["compose", "adjust"])
def test_output_is_checked_separately_from_template(app_env, monkeypatch, method):
    from pathlib import Path
    from autoapply import config, db, fact_review, material_plans, material_versions, materials, tailor
    from autoapply.models import Document as Record, Job
    from pypdf import PdfWriter

    config.PROFILE_MD.write_text("## Identity & contact\n- Name: Applicant\n## Projects\n### Test\n- API support", encoding="utf-8")
    doc = Document()
    doc.add_heading("Projects")
    doc.add_paragraph("Queue")
    for line in ("Built an API", "Wrote tests", "Documented API"):
        doc.add_paragraph(line, style="List Bullet")
    src = config.FILES / "resume.docx"
    doc.save(src)
    with db.session() as s:
        snap = fact_review.snapshot()
        fact_review.review(s, {"expected_revision": snap["revision"], "items": [{**snap["items"][0], "scope": "applications"}]})
        job = Job(source="manual", source_id="docx-only", title="API", docs_required="Resume DOCX-only")
        record = Record(kind="resume_docx", name=src.name, path=str(src))
        s.add_all([job, record])
        v = material_versions.ensure(s, record)
        body = {"method": method, "expected_revision": material_plans.job_revision(job)}
        if method == "adjust":
            body.update(version_id=v.id)
        selected = material_plans.create(s, job, body)
        too_small = material_plans.create(s, job, {**body, "max_bytes": 10})
        for item in (selected, too_small):
            assert not material_plans.verify_input(s, job, item)
            assert item.constraints_json["output_format"] == "docx"
        assert "channel" in material_plans.output_problems(job, selected.constraints_json, "docx", 100, channel="mail")
        assert "format" in material_plans.output_problems(job, selected.constraints_json, "pdf", 100)
        s.expunge_all()

    def render(doc, path):
        doc.save(path)
        pdf = PdfWriter()
        pdf.add_blank_page(100, 100)
        pdf.write(path.with_suffix(".pdf"))
        return {"pages": 1, "pdf": str(path.with_suffix(".pdf")), "docx": str(path)}

    # Isolate the delivery choice from the existing PDF text and layout tests.
    monkeypatch.setattr("autoapply.material_composition.pdf_problems", lambda *a: [])
    monkeypatch.setattr(tailor, "render", render)
    monkeypatch.setattr(tailor, "plan", lambda *a: {})
    chosen = tailor.make(job, input_id=selected.id)
    assert chosen["current"] and Path(chosen["path"]).suffix == ".docx"
    withheld = tailor.make(job, input_id=too_small.id)
    assert "too_large" in withheld["tailor"]["problems"] and not withheld["current"]
    with db.session() as s:
        assert material_plans.files_for_job(s, job, selected.id)["document_ids"] == [chosen["id"]]
        assert not material_plans.files_for_job(s, job, too_small.id)["document_ids"]
    with pytest.raises(ValueError, match="format"):
        materials.publish("tailored_resume", job.id, str(Path(chosen["path"]).with_suffix(".pdf")), {}, input_id=selected.id)


def test_the_model_picks_the_projects_when_one_is_available(monkeypatch):
    from autoapply import llm
    from autoapply.material_composition import pick
    from autoapply.models import Job

    asked = []
    monkeypatch.setattr(llm, "json", lambda prompt, schema, **kw: asked.append(prompt) or {"picks": [
        {"id": "6", "why": "sensor data pipelines"}, {"id": "missing", "why": "-"}, {"id": "1", "why": "rendering"}]})
    job = Job(title="Embedded data intern", company="Tide Works", jd_text="Collect sensor data.")
    result = pick(projects(), job, capacity=2, excluded=["8"])
    assert result["by"] == "model" and [p["key"] for p in result["selected"]] == ["6", "1"]
    assert "[8]" not in asked[0] and "Collect sensor data." in asked[0]
    monkeypatch.setattr(llm, "json", lambda *a, **kw: (_ for _ in ()).throw(llm.LLMUnavailable("none")))
    assert pick(projects(), job, capacity=2)["by"] == "keywords"


def test_the_agent_can_tailor_during_an_application_with_the_default_plan(app_env, monkeypatch):
    """Owner-visible: an application run (bound to the default "direct" plan) can still have the résumé tailored."""
    from pathlib import Path

    from autoapply import db, material_inputs, tailor
    from autoapply.models import Document as Record, Job, MaterialInput, Task
    from pypdf import PdfWriter

    src = app_env / "robin.docx"
    doc = Document()
    doc.add_paragraph("Robin Vale")
    doc.add_heading("Projects")
    for project in projects()[:3]:
        doc.add_paragraph(project["title"])
        for line in project["bullets"]:
            doc.add_paragraph(line, style="List Bullet")
    doc.save(src)
    with db.session() as s:
        job = Job(source="manual", source_id="tailor-in-run", title="API", company="Tide Works", jd_text="API work.",
                  apply_url="https://tide.example/apply", online=1)
        s.add_all([job, Record(kind="resume_docx", name=src.name, path=str(src))])
        s.flush()
        payload = material_inputs.bind(s, "apply", {"job_id": job.id})
        task = Task(kind="apply", status="running", attempts=1, payload=payload)
        s.add(task)
        s.flush()
        s.expunge(job)
    assert payload["input_id"]      # every application run gets the default plan
    with db.session() as s:
        assert s.get(MaterialInput, payload["input_id"]).constraints_json["method"] == "direct"
    monkeypatch.setattr(tailor, "plan", lambda j, st, cfg, instructions: {"focus": "API", "order": [], "least_relevant": []})

    def render(doc, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(path)
        pdf = PdfWriter()
        pdf.add_blank_page(100, 100)
        pdf.write(path.with_suffix(".pdf"))
        return {"pages": 1, "pdf": str(path.with_suffix(".pdf")), "docx": str(path)}

    monkeypatch.setattr(tailor, "render", render)
    with material_inputs.running(task):
        assert not material_inputs.tailoring_locked()
        made = tailor.make(job, automatic=False)
    assert Path(made["path"]).is_file() and made["tailor"]["base_name"] == "robin.docx"


def test_two_word_resumes_use_the_default_else_the_newest(app_env):
    from autoapply import db, material_versions, tailor
    from autoapply.models import Document as Record

    ids = []
    for name in ("first.docx", "second.docx"):
        path = app_env / name
        doc = Document()
        doc.add_paragraph("Robin Vale")
        doc.add_paragraph("Built a tide API.", style="List Bullet")
        doc.save(path)
        with db.session() as s:
            record = Record(kind="resume_docx", name=name, path=str(path))
            s.add(record)
            s.flush()
            material_versions.ensure(s, record)
            ids.append(record.id)
    chosen = tailor.base_doc()
    assert chosen["name"] == "second.docx" and chosen["chosen_from"] == 2
    with db.session() as s:
        material_versions.update(s, s.get(Record, ids[0]), {"default": True})
    assert tailor.base_doc()["name"] == "first.docx"
