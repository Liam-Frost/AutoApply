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
    # Two equally good files never stop the work: the newer one is used, and the result says so.
    assert select([b, {**b, "version_id": 3}], req) == {**select([b, {**b, "version_id": 3}], req), "selected": 3, "reasons": ["newest"]}
    assert select([{**a, "channels": ["mail"]}, b], {**req, "version_id": 1})["reasons"] == ["invalid_pin"]
    assert select([a, b], {**req, "formats": ["docx"]})["reasons"] == ["missing"]
    assert select([a, b], {**req, "language": "fr", "optional": True})["reasons"] == ["optional"]
    assert select([a], {**req, "max_bytes": 100})["selected"] is None
    assert select([a], {**req, "reviewed": True})["selected"] is None
    image = {**b, "role": "reviewed", "reviewed": True, "derived": True, "can_send": True, "reasons": ["image_only"]}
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
    # A real unfilled token makes it a layout to fill (said as a note on the file); ordinary words do not (below).
    assert not caps["can_send"] and caps["reasons"] == ["placeholder"] and caps["role"] == "template"
    assert caps["layout"]["table"] == caps["layout"]["manual"] == caps["layout"]["list"] == 1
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
    assert profile_init.scoring_material() == "API maintenance at a different company"      # two résumés: the newest
    job = client.get(f"/api/jobs/{jid}").json()
    chosen = client.post(f"/api/jobs/{jid}/material-plans", json={"expected_revision": job["material_revision"],
                         "version_id": first["version_id"], "method": "direct", "request_id": "pin"}).json()
    assert chosen["can_act"] and chosen["selection"]["selected"] == first["version_id"]
    queued = client.post(f"/api/jobs/{jid}/draft", json={"input_id": chosen["input_id"],
                         "expected_revision": job["material_revision"], "request_id": "choose-first"})
    assert queued.status_code == 200
    # (the second upload became the kind's default, which is a change to the first one's permission: its revision is read again)
    first = {**first, "revision": next(d for d in client.get("/api/documents").json() if d["id"] == first["id"])["revision"]}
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
    # Preparing qualifying postings is on by default (consents.DEFAULTS): a 9 reaches the default line of 8 and is
    # prepared from the finished résumé alone, without a profile and without switching anything on first.
    assert scoring.queue_qualifying() == 1
    assert scoring.queue_qualifying() == 0      # (once: it is queued now)
    with db.session() as s:
        assert s.query(Task).filter_by(status="queued", kind="apply").one().payload["auto_prepare"]


def test_ordinary_words_like_tbd_and_a_word_resume_are_sendable_without_relabelling(app_env):
    """Owner-visible: a résumé saying "TBD" is still a résumé, and a Word résumé kept active can be sent as it is."""
    from autoapply import config, db, material_versions
    from autoapply.material_selection import inspect_file
    from autoapply.models import Document

    path = config.FILES / "robin.docx"
    doc = Docx()
    doc.add_paragraph("Robin Vale")
    doc.add_paragraph("Graduation: TBD (expected 2027). TODO list app; placeholder text detector.")
    doc.save(path)
    caps = inspect_file(path, "resume_site")
    assert caps["can_send"] and caps["reasons"] == [] and caps["role"] == "finished"
    with db.session() as s:
        word = Document(kind="resume_docx", name=path.name, path=str(path))
        s.add(word)
        s.flush()
        v = material_versions.ensure(s, word)
        assert material_versions.permission(s, v.id).roles_json == ["source"]
        assert material_versions.sendable(s, v.id)


def test_a_rescanned_posting_text_does_not_make_a_plan_stale(app_env):
    from autoapply import config, db, material_plans, material_versions
    from autoapply.models import Document, Job

    src = config.FILES / "robin.docx"
    doc = Docx()
    doc.add_paragraph("Robin Vale: tide API.")
    doc.save(src)
    with db.session() as s:
        job = Job(source="manual", source_id="rescan", title="API", jd_text="Old text", deadline="2027-01-01")
        record = Document(kind="resume_site", name=src.name, path=str(src))
        s.add_all([job, record])
        s.flush()
        version = material_versions.ensure(s, record)
        plan = material_plans.create(s, job, {"expected_revision": material_plans.job_revision(job), "version_id": version.id})
        job.jd_text, job.deadline, job.location = "Rescanned text", "2027-02-01", "Elsewhere"
        s.flush()
        assert material_plans.verify_input(s, job, plan) == []
        assert material_plans.require_input(s, job, plan.id).id == plan.id


def test_a_pdf_is_sent_before_the_word_file_and_a_new_upload_is_the_one_used(app_env):
    """Two things that 2.2.0 did by having one résumé in use: the Word file a résumé is written in did not go out in
    place of its PDF, and a résumé uploaded over an older one was the one sent."""
    from fastapi.testclient import TestClient
    from autoapply.api.main import app
    from autoapply.material_selection import select

    doc = {"kind": "resume_site", "role": "finished", "name": "resume.pdf", "format": "pdf", "can_send": True,
           "permitted": True, "valid": True, "state": "active", "language": "en", "size_bytes": 900, "text": "storage"}
    word = {**doc, "kind": "resume_docx", "role": "source", "name": "resume.docx", "format": "docx", "version_id": 2,
            "document_id": 2, "text": "storage and queues"}      # (uploaded later, and sharing more words with the posting)
    req = {"channel": "web", "language": "en", "description": "storage and queues"}
    got = select([{**doc, "version_id": 1, "document_id": 1}, word], req)
    assert got["selected"] == 1 and got["alternatives"][0]["reason"] == "finished"
    # where the file is to be worked on, not sent as it is, the format decides nothing
    assert select([{**doc, "version_id": 1, "document_id": 1, "role": "source", "can_edit": True}, {**word, "can_edit": True}],
                  {**req, "method": "tailor"})["selected"] == 2
    # two PDFs: the one that shares more with the posting, and it is said to be for that - not for being newer
    more = select([{**doc, "version_id": 1, "document_id": 1, "text": "storage and queues"}, {**doc, "version_id": 5, "document_id": 5}], req)
    assert more["selected"] == 1 and more["reasons"] != ["newest"]
    assert select([{**doc, "version_id": 1, "document_id": 1}, {**doc, "version_id": 5, "document_id": 5}], req)["reasons"] == ["newest"]
    # a scan has no text to score postings by: it is not put before the Word file that has
    scan = {**doc, "version_id": 1, "document_id": 1, "can_read": False, "can_send": False, "reasons": ["image_only"], "text": ""}
    assert select([scan, {**word, "can_read": True}], req)["selected"] == 2

    c = TestClient(app)
    ids = []
    for name in ("cv-2025.txt", "cv-2026.txt"):
        r = c.post("/api/documents", data={"kind": "transcript", "profile_init": "off"}, files={"file": (name, b"courses and grades " + name.encode(), "text/plain")})
        assert r.status_code == 200, r.text
        ids.append(r.json()["id"])
    rows = {d["id"]: d for d in c.get("/api/documents").json()}
    assert rows[ids[1]]["default"] is True and not rows[ids[0]].get("default") and rows[ids[0]]["active"]
    # its form saved with the box as it was (another property changed) chose nothing: the next upload is still the one used
    assert c.patch(f"/api/documents/{ids[1]}", json={"default": True, "language": "en", "expected_revision": rows[ids[1]]["revision"], "request_id": "language"}).status_code == 200
    r = c.post("/api/documents", data={"kind": "transcript", "profile_init": "off"}, files={"file": ("cv-2026b.txt", b"courses and grades 2026b", "text/plain")})
    rows = {d["id"]: d for d in c.get("/api/documents").json()}
    assert rows[r.json()["id"]]["default"] is True and not rows[ids[1]].get("default")
    # a default they chose themselves is not taken by the next upload
    chosen = rows[ids[0]]
    assert c.patch(f"/api/documents/{ids[0]}", json={"default": True, "expected_revision": chosen["revision"], "request_id": "choose"}).status_code == 200
    r = c.post("/api/documents", data={"kind": "transcript", "profile_init": "off"}, files={"file": ("cv-2027.txt", b"courses and grades 2027", "text/plain")})
    rows = {d["id"]: d for d in c.get("/api/documents").json()}
    assert rows[ids[0]]["default"] is True and not rows[r.json()["id"]].get("default")


def test_a_scan_uploaded_later_does_not_take_the_default_from_a_file_with_its_text(app_env):
    """The default is also the file postings are scored by: a scan has no text, and with it as the default no
    posting was scored although a readable file was there."""
    import io
    from fastapi.testclient import TestClient
    from pypdf import PdfWriter
    from autoapply.api.main import app

    c = TestClient(app)
    first = c.post("/api/documents", data={"kind": "transcript", "profile_init": "off"}, files={"file": ("grades.txt", b"courses and grades", "text/plain")})
    assert first.status_code == 200, first.text
    blank = PdfWriter()
    blank.add_blank_page(width=300, height=300)
    buf = io.BytesIO()
    blank.write(buf)
    scan = c.post("/api/documents", data={"kind": "transcript", "profile_init": "off"}, files={"file": ("scan.pdf", buf.getvalue(), "application/pdf")})
    assert scan.status_code == 200, scan.text
    rows = {d["id"]: d for d in c.get("/api/documents").json()}
    assert rows[first.json()["id"]]["default"] is True and not rows[scan.json()["id"]].get("default")


def test_the_default_file_replaced_is_still_the_default(app_env):
    """A replaced file began with no choices: the default résumé, replaced, was no longer the default, and the older
    one beside it was the one sent."""
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    c = TestClient(app)
    ids = [c.post("/api/documents", data={"kind": "transcript", "profile_init": "off"},
                  files={"file": (name, b"courses and grades " + name.encode(), "text/plain")}).json()["id"] for name in ("old.txt", "new.txt")]
    rows = {d["id"]: d for d in c.get("/api/documents").json()}
    assert rows[ids[1]]["default"] is True
    r = c.post("/api/documents", data={"kind": "transcript", "profile_init": "off", "replace_id": ids[1], "expected_revision": rows[ids[1]]["revision"],
                                       "request_id": "replace"}, files={"file": ("new.txt", b"courses and grades, corrected", "text/plain")})
    assert r.status_code == 200, r.text
    rows = {d["id"]: d for d in c.get("/api/documents").json()}
    assert rows[ids[1]]["default"] is True and not rows[ids[0]].get("default")
    # ... and the next upload is still the one used (the mark that it is the newest upload's stays with it)
    third = c.post("/api/documents", data={"kind": "transcript", "profile_init": "off"}, files={"file": ("newest.txt", b"courses and grades 3", "text/plain")}).json()["id"]
    rows = {d["id"]: d for d in c.get("/api/documents").json()}
    assert rows[third]["default"] is True and not rows[ids[1]].get("default")
