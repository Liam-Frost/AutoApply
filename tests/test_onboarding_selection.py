"""Synthetic library and job-level plans. No remote service or office suite."""
from pathlib import Path

from docx import Document as Docx
from fastapi import HTTPException
import pytest


def test_selection_order_and_hard_constraints():
    from autoapply.material_selection import select

    doc = {"kind": "resume_site", "role": "finished", "name": "resume.pdf", "format": "pdf",
           "can_send": True, "permitted": True, "valid": True, "state": "active", "language": "en", "size_bytes": 900}
    a = {**doc, "version_id": 1, "default": True, "text": "queues"}
    b = {**doc, "version_id": 2, "directions": ["software"], "text": "storage"}
    req = {"channel": "web", "direction": "software", "language": "en", "description": "storage and queues"}
    assert select([a, b], req)["selected"] == 2
    assert select([a, b], {**req, "version_id": 1})["selected"] == 1
    assert select([b, {**b, "version_id": 3}], req)["reasons"] == ["tie"]
    assert select([{**a, "channels": ["mail"]}, b], {**req, "version_id": 1})["reasons"] == ["invalid_pin"]
    assert select([a, b], {**req, "formats": ["docx"]})["reasons"] == ["missing"]
    assert select([a, b], {**req, "language": "fr", "optional": True})["reasons"] == ["optional"]
    assert select([a], {**req, "max_bytes": 100})["selected"] is None
    assert select([a], {**req, "reviewed": True})["selected"] is None
    image = {**b, "role": "reviewed", "reviewed": True, "derived": True, "can_send": False, "reasons": ["image_only"]}
    assert select([image], {**req, "reviewed": True})["selected"] == 2
    assert select([image], {**req, "original": True})["selected"] is None
    assert select([a, {**image, "state": "revoked"}], {**req, "reviewed": True})["selected"] is None


def test_no_blank_placeholder_or_example_is_a_finished_file(tmp_path):
    from autoapply.material_selection import inspect_file
    from pypdf import PdfWriter

    doc = Docx()
    path = tmp_path / "file.docx"
    doc.save(path)
    assert inspect_file(path, "resume_site")["reasons"] == ["empty"]
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "{{projects}}"
    doc.add_paragraph("• item")
    doc.add_paragraph("item", style="List Bullet")
    doc.save(path)
    caps = inspect_file(path, "resume_site")
    assert not caps["can_send"] and caps["layout"]["table"] == caps["layout"]["manual"] == caps["layout"]["list"] == 1
    doc.tables[0].cell(0, 0).text = "Test evidence"
    doc.save(path)
    assert inspect_file(path, "resume_site")["can_send"]
    assert inspect_file(path, "cl_example")["can_reference"] and not inspect_file(path, "cl_example", "finished")["can_send"]
    legacy = tmp_path / "old.doc"
    legacy.write_bytes(b"old")
    assert inspect_file(legacy, "resume_site")["reasons"] == ["legacy_doc"]
    pdf = PdfWriter()
    pdf.add_blank_page(100, 100)
    pdf.write(tmp_path / "blank.pdf")
    assert inspect_file(tmp_path / "blank.pdf", "resume_site", "reviewed")["reasons"] == ["empty"]


def test_one_file_no_profile_and_replay_on_same_request(app_env):
    from autoapply import config, db, material_plans, material_versions
    from autoapply.api import material_plans as route
    from autoapply.models import Job, Document

    config.PROFILE_MD.write_text("", encoding="utf-8")
    src = app_env / "cv.docx"
    doc = Docx()
    doc.add_paragraph("API maintenance")
    doc.save(src)
    with db.session() as s:
        job = Job(source="manual", source_id="plan", title="API")
        d = Document(kind="resume_site", name=src.name, path=str(src))
        s.add_all([d, job])
        s.flush()
        version = material_versions.ensure(s, d)
        jid, did, vid = job.id, d.id, version.id
        payload = {"request_id": "choice", "expected_revision": material_plans.job_revision(job)}
    with pytest.raises(HTTPException) as e:
        route.create(jid, {"request_id": "missing"})
    assert e.value.status_code == 428
    selected = route.create(jid, payload)
    assert selected["selection"]["selected"] == vid and selected["can_act"]
    assert route.create(jid, payload) == selected
    with pytest.raises(HTTPException) as e:
        route.create(jid, {**payload, "version_id": vid})
    assert e.value.status_code == 409
    with db.session() as s:
        assert material_plans.files_for_job(s, s.get(Job, jid), selected["input_id"])["document_ids"] == [did]
        assert Path(s.get(Document, did).path).read_bytes() == src.read_bytes()
        material_versions.update(s, s.get(Document, did), {"state": "revoked"})
    assert route.read(jid, selected["input_id"])["reasons"] == ["permission"]


def test_empty_profile_one_finished_resume_then_explicit_same_name_version(app_env, monkeypatch):
    """Use the real draft route, queue and agent file selection without opening an external site."""
    import io
    from fastapi.testclient import TestClient
    from autoapply import config, db, knowledge, material_inputs, profile_init, tasks
    from autoapply.agent import brief, work
    from autoapply.api.main import app
    from autoapply.models import Job, Task

    config.PROFILE_MD.write_text("", encoding="utf-8")
    client = TestClient(app)
    def upload(text, key, replace=None):
        doc = Docx()
        doc.add_paragraph(text)
        buf = io.BytesIO()
        doc.save(buf)
        data = {"kind": "resume_site", "profile_init": "off", "request_id": key}
        if replace:
            data.update(replace_id=replace["id"], expected_revision=replace["revision"])
        response = client.post("/api/documents", data=data, files={"file": ("same.docx", buf.getvalue())})
        assert response.status_code == 200
        return response.json(), buf.getvalue()

    first, original = upload("API maintenance", "original")
    assert profile_init.can_score_any() and profile_init.scoring_material() == "API maintenance"
    with db.session() as s:
        j = Job(source="manual", source_id="direct", title="API", apply_url="https://example.test/posting",
                jd_text="API maintenance. " * 20, status="scored", online=1)
        s.add(j)
        s.flush()
        jid = j.id
    upload("API maintenance at a different company", "other")
    assert not profile_init.scoring_material()
    job = client.get(f"/api/jobs/{jid}").json()
    chosen = client.post(f"/api/jobs/{jid}/material-plans", json={"expected_revision": job["material_revision"],
                         "version_id": first["version_id"], "method": "direct", "request_id": "pin"}).json()
    assert chosen["can_act"] and chosen["selection"]["selected"] == first["version_id"]
    queued = client.post(f"/api/jobs/{jid}/draft", json={"input_id": chosen["input_id"],
                         "expected_revision": job["material_revision"], "request_id": "choose-first"})
    assert queued.status_code == 200
    second, _ = upload("New profile", "replacement", replace=first)
    assert first["version_id"] != second["version_id"]
    seen = []
    def read_only(job_id, **kw):
        selected = brief.applicant_on_file(job_id=job_id, input_id=material_inputs.active_input())
        seen.append((selected.resume, Path(selected.files["same.docx"]).read_bytes()))
        return {}
    monkeypatch.setattr(work, "work", read_only)
    tasks.drain()
    assert seen == [("API maintenance", original)] and knowledge.blank()
    with db.session() as s:
        assert s.get(Task, queued.json()["task_id"]).status == "done"


def test_finished_resume_enables_scoring_and_authorised_preparation_before_profile(app_env, monkeypatch):
    from autoapply import config, db, llm, scoring
    from autoapply.models import Document, Job, Task

    config.PROFILE_MD.write_text("", encoding="utf-8")
    src = config.FILES / "finished.docx"
    doc = Docx()
    doc.add_paragraph("API maintenance")
    doc.save(src)
    with db.session() as s:
        job = Job(source="manual", source_id="prepare", title="API", jd_text="API maintenance. " * 20,
                  online=1, apply_url="https://example.test/posting")
        s.add_all([Document(kind="resume_site", name=src.name, path=str(src)), job])
        s.flush()
        jid = job.id
    seen = []
    def assess(prompt, schema, **kw):
        seen.append(prompt)
        return {"excluded": False, "score": 9, "reason": "experience", "direction": "", "summary": "",
                "exclusion_rule": "", "term": "", "months": ""}
    monkeypatch.setattr(llm, "json", assess)
    monkeypatch.setattr(scoring, "_whole_text", lambda job_id: None)
    assert scoring.score_job(jid)["score"] == 9
    assert "<applicant>\nAPI maintenance\n</applicant>" in seen[0]
    assert scoring.queue_qualifying() == 0
    db.set_setting("queue.min_score_for_draft", 7)
    assert scoring.queue_qualifying() == 1
    with db.session() as s:
        assert s.query(Task).filter_by(status="queued", kind="apply").one().payload["auto_prepare"]
