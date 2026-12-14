"""E3/E4. Use real plans, files and delivery records. Only the explicitly invoked helper uses office tools."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import re
from unittest.mock import patch

from docx import Document as Word
import pytest


def _data(folder):
    from autoapply import config, db, fact_review, material_versions, latex_project
    from autoapply.api.material_plans import review_facts
    from autoapply.models import Document
    from test_onboarding_latex import project

    topics = ["API", "Storage", "Network", "Queue", "Firmware", "Sensor", "Board", "Driver"]
    profile = "## Identity & contact\n- Name: Applicant\n- Contact: Office\n## Projects\n"
    profile += "".join(f"### {topic} project\n- Tested the {topic} system.\n" for topic in topics)
    profile += "## Experience\n### Company A\n- First assignment\n### Company B\n- Second assignment\n"
    config.PROFILE_MD.write_text(profile, encoding="utf-8")
    snap = fact_review.snapshot()
    assert sum(p["kind"] == "project" for p in snap["items"]) == 8
    facts = review_facts({"expected_revision": snap["revision"], "request_id": "confirm",
                          "items": [{**p, "scope": "applications"} for p in snap["items"]]})
    ready = config.FILES / "ready.docx"
    blank = config.FILES / "blank.docx"
    doc = Word()
    doc.add_paragraph("Applicant ready to apply")
    doc.save(ready)
    doc = Word()
    for _ in range(3):
        doc.add_paragraph()
    doc.save(blank)
    source = project(folder, content=br"\custom{Before}")
    region = next(r for r in latex_project.inspect(source)["regions"] if r["file"] == "parts/projects.tex")
    with db.session() as s:
        versions = []
        for path, kind, params in [
            (ready, "resume_site", {}),
            (blank, "resume_docx", {"role": "template", "fields": {"body:0": "name", "body:1": "contact", "body:2": "projects"}}),
            (source, "source", {"entry": "resume.tex", "fields": {"body": region["id"], "identity": True}, "engine": "pdflatex"}),
        ]:
            record = Document(path=str(path), kind=kind, name=path.name)
            s.add(record)
            v = material_versions.ensure(s, record)
            if params:
                material_versions.update(s, record, params)
            assert material_versions.sendable(s, v.id) == (path == ready)
            versions.append(v.id)
    return versions, {p["title"].split()[0]: p["key"] for p in facts["items"] if p["kind"] == "project"}, source


def _job(slot, versions, keys):
    from autoapply import db, material_plans, material_inputs
    from autoapply.models import Job, Application, Task

    team, words, channel = (("Software", "API Storage Network Queue", "employer site") if slot == 1
                            else ("Embedded", "Firmware Sensor Board Driver", "email"))
    with db.session() as s:
        job = Job(source="manual", source_id=team, title=team, company="Team", jd_text=words,
                  apply_url="https://example.invalid/role", online=1, channel=channel)
        s.add(job)
        s.flush()
        app = Application(job_id=job.id, status="draft_ready")
        s.add(app)
        s.flush()
        base = {"expected_revision": material_plans.job_revision(job), "application_id": app.id, "complete_history": True}
        direct = material_plans.create(s, job, {**base, "version_id": versions[0]})
        assert material_plans.files_for_job(s, job, direct.id)["version_ids"] == [versions[0]]
        body = {**base, "method": "compose", "version_id": versions[slot], "capacity": 3}
        initial = material_plans.describe(s, job, material_plans.create(s, job, body))
        assert initial["can_act"] and len(initial["projects"]) == 3, initial["reasons"]
        keep, exclude = keys[words.split()[-1]], initial["projects"][0]["key"]
        plan = material_plans.create(s, job, {**body, "locked": [keep], "excluded": [exclude]})
        chosen = material_plans.describe(s, job, plan)
        assert chosen["can_act"] and len(chosen["projects"]) == 3 and plan.id != initial["input_id"]
        assert chosen["projects"][0]["key"] == keep
        assert all(p["ranges"] and p["hits"] and p["key"] != exclude for p in chosen["projects"])
        assert chosen["history"] == ["Company A", "First assignment", "Company B", "Second assignment"]
        payload = material_inputs.bind(s, "apply", {"job_id": job.id, "input_id": plan.id})
        task = Task(kind="apply", status="running", attempts=1, payload=payload)
        s.add(task)
        s.flush()
        s.expunge_all()
    return job, app.id, task, chosen, initial["projects"][0]["title"]


def _check_project(folder, original, doc_id, expected):
    from autoapply import db, latex_project as tex, material_versions
    from autoapply.models import Document

    with db.session() as s:
        record = s.get(Document, doc_id)
        info = record.meta
        assert material_versions.describe(s, record)["project"]["generated"]
    empty = folder / "clean"
    empty.mkdir()
    archive = empty / "rebuilt.zip"
    archive.write_bytes(Path(info["project"]).read_bytes())
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == info["project_sha256"]
    tree, base = tex.read_project(archive), tex.read_project(original)
    assert set(base) == set(tree)
    assert tree["parts/projects.tex"].count(br"\custom{") == 3
    assert all(tree[k] == base[k] for k in base if k != "parts/projects.tex")
    for entry in ("resume.tex", "cv.tex"):
        pdf = tex.baseline(archive, entry, "pdflatex")
        assert tex._verify(pdf, ["Locked text", *expected]) == (1, [])


def _journey(folder):
    from autoapply import config, db, drafts, delivery_review as review, latex_project, llm, mail
    from autoapply import material_composition, material_inputs, material_plans, material_versions, materials, outbox, tailor
    from autoapply.agent import brief, work, run
    from autoapply.models import ApplicationManifest, Document, Draft, Task, Outgoing

    assert config.DATA.resolve() == (folder / "data").resolve()
    assert config.KNOWLEDGE.resolve() == (folder / "knowledge").resolve()
    versions, keys, source = _data(folder)
    original = source.read_bytes(), (config.FILES / "blank.docx").read_bytes()
    for slot in (1, 2):
        job, aid, task, chosen, excluded = _job(slot, versions, keys)
        pid, projects = chosen["input_id"], chosen["projects"]
        result = tailor.make(job, input_id=pid)
        assert result["current"], result["tailor"]["problems"]
        expected = ["Applicant", "Office", *material_composition.lines(projects)]
        pdf = Path(result["path"]).read_bytes()
        assert latex_project._verify(pdf, expected) == (1, [])
        if slot == 2:
            _check_project(folder, source, result["id"], expected)
        with db.session() as s:
            selection = material_plans.files_for_job(s, job, pid)
            assert selection["document_ids"] == [result["id"]]
            assert material_versions.sendable(s, selection["version_ids"][0])
        applicant = brief.applicant_on_file(job.channel, job_id=job.id, input_id=pid)
        assert excluded not in applicant.resume and excluded not in applicant.stories
        assert all(line in applicant.profile for line in chosen["history"])
        assert Path(applicant.files[result["name"]]).read_bytes() == pdf
        assert not any(name.endswith((".tex", ".zip")) or name == "blank.docx" for name in applicant.files)
        text = materials.resume_text(job, pid)
        assert excluded not in text and all(line in text for line in expected[2:])
        content = {"recipient": "Team", "re_line": "Re: " + job.title, "salutation": "Hello,",
                   "paragraphs": [p["bullets"][0] for p in projects]}
        checked = {"wrong_names": [], "unsupported_claims": [], "missed_requirements": []}
        with patch.object(llm, "json", side_effect=[content, checked]) as author:
            letter = materials.make_cover_letter(job, input_id=pid)
        # The plan's exclusion is about this résumé's projects; the letter writer reads the applicant's whole profile.
        assert not letter["problems"] and all(line in author.call_args_list[0].args[0] for line in chosen["history"])
        files = {result["name"]: applicant.files[result["name"]], letter["name"]: letter["path"]}
        wanted = {name: Path(path).read_bytes() for name, path in files.items()}
        with material_inputs.running(task):
            if slot == 1:
                entry = {"files": [{"field": k, "file": name} for k, name in zip(("Resume", "Letter"), files)],
                         "answers": [{"question": "Full history", "entered": " ".join(chosen["history"]),
                                      "from": "Experience", "complete_history": True}]}
                did = work.keep_record(aid, entry, files, job.apply_url)
            else:
                oid = outbox.compose(aid, kind="application", to="intake@example.invalid", subject=job.title, body="Attached.",
                                     attachments=[{"name": name, "path": path} for name, path in files.items()])
        with db.session() as s:
            s.get(Task, task.id).status = "done"
        if slot == 1:
            drafts.approve(did)
        with db.session() as s:
            m = review.require_approved(s, s.get(Draft, did)) if slot == 1 else review.current(s, s.get(Outgoing, oid))
            assert review.plan_id(s, m) == pid
            assert all(item.get("input_id") == pid for item in m.items_json)
            pinned = review.files(s, m)
            mid = m.id
        if slot == 1:
            uploads = {name: review.upload(mid, name, run.snapshot_upload(folder / "browser", path)) for name, path in pinned.items()}
            assert {name: Path(path).read_bytes() for name, path in uploads.items()} == wanted
            attempt = review.start_web(aid, mid, uploaded=uploads)
            with db.session() as s:
                review.finish(s, attempt, "unknown")
            with pytest.raises(review.Conflict, match="outcome_unknown"):
                review.start_web(aid, mid, uploaded=uploads)
        else:
            received = []

            def fake_mail(**parts):
                parts["before_send"]()
                received.append({a["name"]: a["data"] for a in parts["attachments"]})
                return {"id": "local-only"}

            with patch.object(mail, "send_message", fake_mail), patch.object(mail, "can_send", lambda: True):
                preview = outbox.get(oid)
                seen = {"request_id": "local-only", "manifest_id": mid, "digest": preview["digest"], "expected_revision": preview["revision"]}
                outbox.send(oid, seen=seen)
                outbox.send(oid, seen=seen)
                assert received == [wanted]
        with db.session() as s:
            record = s.get(Document, result["id"])
            material_versions.update(s, record, {"state": "revoked"})
            historical = s.get(ApplicationManifest, mid)
            assert {i["name"]: review.data(s, i, historical=True) for i in historical.items_json} == wanted
            with pytest.raises(review.Conflict):
                review.files(s, historical)
        assert original == (source.read_bytes(), (config.FILES / "blank.docx").read_bytes())


def _text_pdf(text):
    """Portable test renderer. No native tools or fonts are necessary to check selection and delivery."""
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, DictionaryObject, DecodedStreamObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(("BT /F1 10 Tf 24 760 Td 14 TL " + "".join(f"({line}) Tj T* " for line in text.splitlines()) + "ET").encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_plan_to_both_delivery_channels_without_native_tools(app_env, monkeypatch):
    from autoapply import convert, latex_engine, material_selection

    def word(path):
        out = Path(path).with_suffix(".pdf")
        out.write_bytes(_text_pdf(material_selection.read_text(path)))
        return out

    def compile_tex(files, *args):
        content = files["parts/projects.tex"].decode()
        return _text_pdf("Locked text\n" + re.sub(r"\\\w+|[{}]", "", content))

    monkeypatch.setattr(convert, "docx_to_pdf", word)
    monkeypatch.setattr(latex_engine, "compile_pdf", compile_tex)
    monkeypatch.setattr(latex_engine, "capabilities", lambda: {"image": "test"})
    _journey(app_env)


def verify_real_render(folder: Path):
    """Explicit host acceptance. Call only in an empty, isolated application with the offline TeX image."""
    from autoapply import config, convert, latex_engine, db
    from autoapply.models import Job, Document

    assert config.DATA == folder / "data" and config.KNOWLEDGE == folder / "knowledge"
    with db.session() as s:
        assert not s.query(Job).count() and not s.query(Document).count()
    assert convert.available()["word"]
    assert latex_engine.capabilities()["available"]
    _journey(folder)
    print("Verified Word, TeX, both roots recompiled, local upload and mailbox, revocation and history.")
