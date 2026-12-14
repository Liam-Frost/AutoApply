from pathlib import Path

from docx import Document
from fastapi import HTTPException
import pytest

FORMS = ("# Profile\n\n## Identity & contact\n\n"
         "- Name on forms: **Robin Vale** (First: Robin) whenever a form just asks for a name. "
         "Legal name: **Roberta Valen** (when a form asks for the legal name). "
         "Preferred name: **Robin Frost** (in a separate preferred-name field).\n"
         "- Email: robin@vale.example\n\n"
         "## Work authorization (2026-09-27)\n\n- Open work permit until 2028-01-01.\n\n"
         "## Other standard answers\n\n- How did you hear about us: the company's careers page.\n\n"
         "## Projects\n\n### Tide tables\n\n- Built a tide prediction API in Python serving 40 harbours.\n")


def _fake_pdf(monkeypatch):
    """No Word and no LibreOffice in tests: a converter that writes a one-page PDF next to the .docx."""
    from pypdf import PdfWriter
    from autoapply import convert

    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    def to_pdf(docx, **kw):
        out = Path(docx).with_suffix(".pdf")
        w = PdfWriter()
        page = w.add_blank_page(612, 792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})})
        text = DecodedStreamObject()
        text.set_data(b"BT /F1 12 Tf 72 720 Td (A cover letter) Tj ET")
        page[NameObject("/Contents")] = w._add_object(text)
        with out.open("wb") as f:
            w.write(f)
        return out

    monkeypatch.setattr(convert, "docx_to_pdf", to_pdf)


def _job(**kw):
    from autoapply import db
    from autoapply.models import Application, Job

    with db.session() as s:
        job = Job(source="manual", source_id=kw.pop("source_id", "letter"), title=kw.pop("title", "API Intern"),
                  company=kw.pop("company", "Harbour Labs"), jd_text=kw.pop("jd_text", "Build APIs in Python."), **kw)
        s.add(job)
        s.flush()
        s.add(Application(job_id=job.id))
        s.flush()
        s.expunge(job)
    return job


def _model(monkeypatch, *, letter=None, objections=()):
    """The project's fake for model calls: a letter for the writer, the checker's findings for the check."""
    from autoapply import llm

    seen = []

    def answer(prompt, schema, **kw):
        seen.append({"prompt": prompt, "system": kw.get("system", "")})
        if "unsupported_claims" in schema.get("properties", {}):
            return {"unsupported_claims": list(objections), "wrong_names": [], "missed_requirements": []}
        return letter or {"recipient": "Hiring Team\nHarbour Labs", "re_line": "Re: API Intern",
                          "salutation": "Dear Hiring Team,", "paragraphs": ["My tide work is the kind of API you build."]}

    monkeypatch.setattr(llm, "json", answer)
    return seen


def test_word_ranges_links_and_replacements_are_template_specific(app_env, monkeypatch):
    from autoapply import convert, material_letters, materials

    path = app_env / "letter.docx"
    doc = Document()
    for i in range(1, 22):
        doc.add_paragraph({3: "Old Old", 12: "API API Old", 14: "API", 18: "Site Docs Site"}.get(i, ""))
    doc.save(path)
    monkeypatch.setattr(materials, "_template", lambda: path)
    monkeypatch.setattr(convert, "available", lambda: {"word": True})
    preview = material_letters.preview()
    assert preview["layout"] == "word"
    options = {"cover_letter.bold_terms": ["API"], "cover_letter.links": [
        {"text": "Site", "url": "https://site.example"}, {"text": "Docs", "url": "https://docs.example"}],
        "cover_letter.replace": [{"find": "Old", "with": "New"}]}
    changes = material_letters.validate_settings({**options, "letter_preview": preview})
    assert [c["paragraph"] for c in changes] == [12, 14, 18, 18, 18, 3, 3]
    with pytest.raises(HTTPException) as e:
        material_letters.validate_settings({"cover_letter.links": ["broken pair"], "letter_preview": preview})
    assert e.value.status_code == 422
    doc.add_paragraph("Changed")
    doc.save(path)
    with pytest.raises(HTTPException) as e:
        material_letters.validate_settings({**options, "letter_preview": preview})
    assert e.value.status_code == 409
    assert material_letters.preview()["layout"] == "word"


def test_without_word_the_letter_is_written_in_the_builtin_layout_and_says_so(app_env, monkeypatch):
    from autoapply import convert, knowledge, materials

    path = app_env / "letter.docx"
    doc = Document()
    for i in range(1, 22):
        doc.add_paragraph({1: "Robin Vale", 8: "Re:", 20: "Sincerely,", 21: "Robin Vale"}.get(i, ""))
    doc.save(path)
    knowledge.write("profile", FORMS, source="user")
    monkeypatch.setattr(materials, "_template", lambda: path)
    monkeypatch.setattr(convert, "available", lambda: {"word": False})
    _fake_pdf(monkeypatch)
    letter = {"recipient": "Team", "re_line": "Re: Posting", "salutation": "Hello", "paragraphs": ["body"]}
    out = materials.render_letter(letter, app_env / "out", "output")
    assert out["layout"] == "builtin" and out["fallback"] == "no_word" and Path(out["pdf"]).is_file()

    def broken(*a, **kw):
        raise RuntimeError("word_failed")

    monkeypatch.setattr(convert, "available", lambda: {"word": True})
    monkeypatch.setattr(materials, "_render_word", broken)
    again = materials.render_letter(letter, app_env / "again", "output")
    assert again["layout"] == "builtin" and again["fallback"] == "word_failed"


def test_builtin_letter_uses_profile_and_never_fails_for_want_of_a_name(app_env):
    from autoapply import config, materials, material_letters

    assert material_letters.preview()["layout"] == "builtin"
    config.PROFILE_MD.write_text("## Identity & contact\n- Name: Applicant\n- Email: applicant@vale.example", encoding="utf-8")
    letter = {"recipient": "Team", "re_line": "Re: Posting", "salutation": "Hello", "paragraphs": ["Evidence"]}
    path = app_env / "letter.docx"
    materials._render_builtin(letter, path, "Today")
    paragraphs = [p.text for p in Document(path).paragraphs]
    assert paragraphs[:2] == ["Applicant", "applicant@vale.example"] and paragraphs[-1] == "Applicant"
    config.PROFILE_MD.write_text("## Identity & contact\n- TODO: Name", encoding="utf-8")
    materials._render_builtin(letter, path, "Today")      # no name anywhere: the letter is written without one
    paragraphs = [p.text for p in Document(path).paragraphs]
    assert paragraphs[-1] == "Sincerely," and "Evidence" in paragraphs


def test_a_profile_with_several_names_signs_with_the_name_on_forms_without_any_setting(app_env, monkeypatch):
    """Owner-visible: 'Name on forms / Legal name / Preferred name' -> the letter is signed Robin Vale, nothing adopted."""
    from autoapply import db, knowledge, material_letters, materials

    knowledge.write("profile", FORMS, source="user")
    _model(monkeypatch)
    _fake_pdf(monkeypatch)
    made = materials.make_cover_letter(_job())
    docx = Path(made["path"]).with_suffix(".docx")
    lines = [p.text for p in Document(docx).paragraphs]
    assert lines[0] == "Robin Vale" and lines[-1] == "Robin Vale"
    assert not db.get_setting(material_letters.PREFS)
    assert material_letters.preview()["signature"] == {"name": "Robin Vale", "source": "profile"}


def test_what_the_owner_told_the_agent_wins_then_the_resume_first_line(app_env):
    from autoapply import config, db, knowledge, material_letters, material_versions
    from autoapply.models import Document as Record

    knowledge.write("profile", FORMS + "\n## Agent-added\n\n- Sign cover letters as R. Vale (agent, 2026-12-01)\n", source="user")
    assert material_letters.sender()["name"] == "R. Vale"
    knowledge.write("profile", "## Projects\n- Tide tables", source="user")
    resume = config.FILES / "cv.docx"
    doc = Document()
    doc.add_paragraph("Robin Vale | robin@vale.example")
    doc.add_paragraph("Built a tide prediction API.")
    doc.save(resume)
    with db.session() as s:
        record = Record(kind="resume_site", name=resume.name, path=str(resume))
        s.add(record)
        material_versions.ensure(s, record)
    signed = material_letters.sender()
    assert (signed["name"], signed["source"], signed["contact"]) == ("Robin Vale", "resume", "")


def test_a_letter_that_paraphrases_the_resume_is_kept_and_usable_with_the_checker_note(app_env, monkeypatch):
    """Owner-visible: the check objects; the letter is still the one in use, sendable, and the agent is told why."""
    from autoapply import db, knowledge, material_versions, materials
    from autoapply.models import Document as Record

    knowledge.write("profile", FORMS, source="user")
    note = "'forty harbours' is phrased differently from the résumé"
    seen = _model(monkeypatch, letter={"recipient": "Hiring Team\nHarbour Labs", "re_line": "Re: API Intern",
                                       "salutation": "Dear Hiring Team,",
                                       "paragraphs": ["I built and ran a Python API that forecasts tides for forty harbours."]},
                  objections=[note])
    _fake_pdf(monkeypatch)
    job = _job()
    made = materials.make_cover_letter(job)
    assert made["problems"] == [f"unsupported: {note}"] and made["letter"]["paragraphs"][0].startswith("I built and ran")
    with db.session() as s:
        d = s.get(Record, made["id"])
        assert d.active == 1 and material_versions.sendable(s, material_versions.current(s, d.id).id)
        assert d.meta["profile_revision"]
    got = materials.existing_cover_letter(job.id)
    assert got["id"] == made["id"] and got["problems"] == made["problems"]
    writes = [c for c in seen if "unsupported_claims" not in c["prompt"] and "<letter>" not in c["prompt"]]
    assert note in writes[-1]["prompt"]      # the rewrite was told what the check objected to


def test_the_writer_gets_the_whole_profile_and_writes_every_part_itself(app_env, monkeypatch):
    from autoapply import knowledge, materials

    knowledge.write("profile", FORMS, source="user")
    seen = _model(monkeypatch)
    materials.write_letter(_job())
    prompt, system = seen[0]["prompt"], seen[0]["system"]
    assert "Other standard answers" in prompt and "Open work permit until 2028-01-01." in prompt
    assert "tide prediction API" in prompt and "The letter is signed with the name: Robin Vale" in prompt
    assert "Copy each experience statement" not in prompt and "Use only the following sentences" not in prompt
    assert "language of the posting" in system and "write your own" in prompt


def test_two_letter_templates_use_the_default_else_the_newest(app_env):
    from autoapply import config, db, material_versions, materials
    from autoapply.models import Document as Record

    paths = []
    for name in ("old.docx", "new.docx"):
        path = config.FILES / name
        doc = Document()
        for i in range(1, 22):
            doc.add_paragraph({1: "Robin Vale", 8: "Re: role", 20: "Sincerely,", 21: "Robin Vale"}.get(i, "text"))
        doc.save(path)
        paths.append(path)
    with db.session() as s:
        rows = [Record(kind="cl_template", name=p.name, path=str(p)) for p in paths]
        s.add_all(rows)
        s.flush()
        for row in rows:
            material_versions.update(s, row, {"role": "template"})
    assert Path(materials._template()).name == "new.docx"
    with db.session() as s:
        material_versions.update(s, s.get(Record, rows[0].id), {"default": True})
    assert Path(materials._template()).name == "old.docx"


def test_same_posting_different_versions_do_not_reuse_a_letter(app_env, monkeypatch):
    from autoapply import config, db, llm, material_plans, materials, material_versions
    from autoapply.models import Job, Document as Record

    ids = []
    with db.session() as s:
        job = Job(source="manual", source_id="letter", title="API", company="Team")
        s.add(job)
        s.flush()
        for i in range(2):
            path = config.FILES / f"source{i}.docx"
            doc = Document()
            doc.add_paragraph(f"Built a Java service number {i}.")
            doc.save(path)
            record = Record(kind="resume_site", name="resume.docx", path=str(path))
            s.add(record)
            v = material_versions.ensure(s, record)
            plan = material_plans.create(s, job, {"expected_revision": material_plans.job_revision(job), "version_id": v.id})
            ids.append(plan.id)
        s.expunge(job)
    assert materials.letter_request_key(job, "", input_id=ids[0]) != materials.letter_request_key(job, "", input_id=ids[1])
    monkeypatch.setattr(llm, "json", lambda *a, **kw: {"wrong_names": [], "unsupported_claims": [], "missed_requirements": []})
    base = {"recipient": "Team", "re_line": "Re: API", "salutation": "Hello"}
    # A rephrased claim, headings the model wrote itself: the program raises nothing of its own; the check decides.
    assert not materials.check_letter(job, {**base, "paragraphs": ["I built a Go service."]}, input_id=ids[0])
    assert not materials.check_letter(job, {**base, "re_line": "Application: API developer role",
                                            "paragraphs": ["I wrote Java services."]}, input_id=ids[0])


def test_word_output_check_leaves_the_template_names_alone_and_detects_a_missing_link(tmp_path):
    from autoapply import material_letters

    template, out = tmp_path / "layout.docx", tmp_path / "out.docx"
    doc = Document()
    for index in range(1, 22):
        doc.add_paragraph({1: "Robin Vale", 21: "Robin", 12: "API"}.get(index, ""))
    doc.save(template)
    doc.save(out)
    options = {"replace": [], "hits": [{"key": "links", "paragraph": 12, "find": "API", "value": "https://api.example"}]}
    body = ["API", "", "", ""]
    with pytest.raises(ValueError, match="unsafe_link"):
        material_letters.verify_word(template, out, options, body)
    material_letters.verify_word(template, out, {**options, "hits": []}, body)


def test_settings_show_who_signs_and_offer_no_applicant_fields(app_env):
    from autoapply import db, knowledge
    from autoapply.api.main import app
    from fastapi.testclient import TestClient

    client = TestClient(app)
    knowledge.write("profile", FORMS, source="user")
    db.set_setting("persona", {"stage": "student", "field": "software", "targets": ["Developer"], "countries": ["CA"]})
    seen = client.get("/api/settings").json()["letter_preview"]
    assert seen["signature"]["name"] == "Robin Vale"
    assert set(seen["suggestions"]) == {"bold_terms", "links", "replace"}
    refused = client.put("/api/settings", json={"settings": {
        "letter_preview": {"digest": seen["digest"], "template": seen["template"]},
        "cover_letter.preferences": {"name": {"state": "manual", "value": "Somebody"}}}})
    assert refused.status_code == 422


def test_preferences_saved_before_the_upgrade_do_not_stop_an_ordinary_save(app_env, monkeypatch):
    """Preferences saved before the upgrade still hold fields that are no longer edited (the signature name, a major).
    The settings page sends them back with a change of bold terms: the save goes through, the signature name stays
    what the letter is signed with, and the other old fields are dropped."""
    from autoapply import convert, db, material_letters, materials
    from autoapply.api.main import app
    from fastapi.testclient import TestClient

    path = app_env / "letter.docx"
    doc = Document()
    for i in range(1, 22):
        doc.add_paragraph({12: "I build Python tools."}.get(i, ""))
    doc.save(path)
    monkeypatch.setattr(materials, "_template", lambda: path)
    monkeypatch.setattr(convert, "available", lambda: {"word": True})
    old = {"name": {"state": "manual", "value": "Avery Example"}, "major": {"state": "manual", "value": "Lantern Studies"},
           "pages": {"state": "manual", "value": "1"}}
    db.set_setting("cover_letter.preferences", old)
    client = TestClient(app)
    stored = client.get("/api/settings").json()
    seen = stored["letter_preview"]
    form = {**(stored.get("cover_letter.preferences") or old), "bold_terms": {"state": "manual", "value": ["Python"]}}
    saved = client.put("/api/settings", json={"settings": {
        "letter_preview": {"digest": seen["digest"], "template": seen["template"]},
        "cover_letter.preferences": form, "cover_letter.bold_terms": ["Python"]}})
    assert saved.status_code == 200, saved.text
    assert db.get_setting("cover_letter.bold_terms") == ["Python"]
    prefs = db.get_setting("cover_letter.preferences")
    assert prefs["name"] == old["name"] and "major" not in prefs and prefs["bold_terms"]["value"] == ["Python"]
    assert material_letters.sender()["name"] == "Avery Example"


def test_saved_word_settings_bind_manual_replacements_and_declared_blank_to_the_template(app_env, monkeypatch):
    from autoapply import convert, db, knowledge, material_letters, materials

    path = app_env / "letter.docx"
    doc = Document()
    for i in range(1, 22):
        doc.add_paragraph({3: "old@example.test", 12: "Portfolio", 14: "https://portfolio.example"}.get(i, ""))
    doc.save(path)
    monkeypatch.setattr(materials, "_template", lambda: path)
    monkeypatch.setattr(convert, "available", lambda: {"word": True})
    knowledge.write("profile", "## Identity & contact\n- Portfolio: https://portfolio.example\n- Email: updated@example.test")
    current = material_letters.preview()
    assert current["suggestions"]["replace"][0]["value"]["find"] == "old@example.test"
    link = next(p for p in current["suggestions"]["links"] if p["value"]["url"] == "https://portfolio.example")
    replace = [{"find": "old@example.test", "with": "preferred@example.test"}]
    material_letters.save_settings({"letter_preview": current, "cover_letter.replace": replace, "cover_letter.links": [link["value"]],
                                    "cover_letter.preferences": {"replace": {"state": "manual", "value": replace},
                                                                 "links": {**link, "state": "accepted", "value": [link["value"]]},
                                                                 "bold_terms": {"state": "empty"}}})
    updated = material_letters.preview()
    assert updated["saved"]["bold_terms"]["state"] == "empty"
    assert updated["saved"]["links"]["source"] == "profile"
    assert db.get_setting("cover_letter.replace") == [{**replace[0], "template": current["template"]}]
    assert {hit["key"] for hit in updated["hits"]} == {"links", "replace"}
    doc.add_paragraph("Different layout")
    doc.save(path)
    assert material_letters.preview()["review"]
    with pytest.raises(HTTPException) as exc:
        material_letters.save_settings({"letter_preview": updated, "cover_letter.replace": []})
    assert exc.value.status_code == 409


def test_a_portfolio_address_without_its_scheme_is_offered_as_https(app_env):
    from autoapply import db, knowledge, material_letters

    knowledge.write("profile", "## Identity & contact\n- Portfolio: github.example/robin", source="user")
    template = {"template": "", "links": [], "fields": {}}
    with db.session() as s:
        links = material_letters._suggestions(s, {}, template)["links"]
    assert [row["value"]["url"] for row in links] == ["https://github.example/robin"]


NOTED = ("# Profile\n\n## Identity & contact\n\n- Name on forms: **Robin Vale**\n"
         "- Email: robin@vale.example  (older letters misspell it \"vael\" - never copy that)\n"
         "- Phone: +1 555-010-0199 (Canada)\n"
         "- LinkedIn: https://www.linkedin.example/in/robin-vale\n"
         "- Portfolio: **https://robin.example/** (resume 2026-11-11; older forms used robinv.example)\n\n"
         "## Projects\n\n### Tide tables\n\n- Built a tide prediction API in Python serving 40 harbours.\n")


def test_contact_lines_with_notes_give_a_letterhead_of_bare_details(app_env, monkeypatch):
    """Owner-visible: notes written beside the contact lines for the agent never reach the letterhead."""
    from autoapply import knowledge, material_letters, materials

    knowledge.write("profile", NOTED, source="user")
    signed = material_letters.sender()
    assert signed["contact"] == "robin@vale.example · +1 555-010-0199 · https://www.linkedin.example/in/robin-vale"
    _fake_pdf(monkeypatch)
    base = {"recipient": "Hiring Team\nHarbour Labs", "re_line": "Re: API Intern", "salutation": "Dear Hiring Team,",
            "paragraphs": ["My tide work is the kind of API you build."], "closing": "Sincerely,"}

    made_for = []

    def header(contact):
        _model(monkeypatch, letter={**base, "contact": contact})
        made_for.append(1)
        made = materials.make_cover_letter(_job(source_id=f"letter-{len(made_for)}"))
        return [p.text for p in Document(Path(made["path"]).with_suffix(".docx")).paragraphs][1]

    # what the writer returns, when it is in the materials
    assert header({"email": "robin@vale.example", "phone": "+1 555-010-0199", "link": "https://robin.example/"}) == \
        "robin@vale.example · +1 555-010-0199 · https://robin.example/"
    # the writer copied a note with the detail, or a detail that is not the applicant's: the profile's bare detail
    assert header({"email": "robin@vale.example (older letters misspell it)", "phone": "+1 555-010-0199 (Canada)",
                   "link": "https://other.example/x"}) == signed["contact"]
    # the writer gave nothing: the profile's bare details
    assert header({"email": "", "phone": "", "link": ""}) == signed["contact"]


def _sign_off_letter():
    return {"recipient": "Hiring Team\nHarbour Labs", "re_line": "Re: API Intern", "salutation": "Dear Hiring Team,",
            "closing": "Sincerely,", "paragraphs": ["My tide work is the kind of API you build.", "Second point.", "Third point.",
                                                    "Thank you for your time.\n\nSincerely,\nRobin Vale", "Best regards,\nRobin Vale"]}


def test_one_closing_and_one_signature_even_when_the_body_signs_off(app_env, monkeypatch):
    """Owner-visible: the writer ends the body with 'Sincerely, Robin Vale'; the letter still closes once."""
    from autoapply import knowledge, materials

    knowledge.write("profile", FORMS, source="user")
    _model(monkeypatch, letter=_sign_off_letter())
    _fake_pdf(monkeypatch)
    made = materials.make_cover_letter(_job())
    assert made["letter"]["paragraphs"][-1] == "Thank you for your time."
    lines = [p.text for p in Document(Path(made["path"]).with_suffix(".docx")).paragraphs]
    assert lines.count("Sincerely,") == 1 and lines.count("Robin Vale") == 2 and lines[-2:] == ["Sincerely,", "Robin Vale"]
    assert not any("Best regards" in line for line in lines)
    # a body written on one line keeps its words and loses the sign-off
    body, close = materials._sign_off(["I would welcome a conversation. Kind regards, Robin Vale"], "Robin Vale")
    assert body == ["I would welcome a conversation."] and close == "Kind regards,"
    assert materials._sign_off(["Thank you for your time."], "Robin Vale") == (["Thank you for your time."], "")


def test_one_closing_in_the_word_and_latex_layouts_too(app_env, monkeypatch):
    from autoapply import convert, knowledge, latex_project, materials

    knowledge.write("profile", FORMS, source="user")
    letter = _sign_off_letter()
    given = {}

    def word(letter, tpl, paras, out_dir, basename, docx, today):
        given["word"] = list(paras)
        docx.parent.mkdir(parents=True, exist_ok=True)
        Document().save(docx)
        return {}

    path = app_env / "layout.docx"
    Document().save(path)
    monkeypatch.setattr(materials, "_template", lambda: path)
    monkeypatch.setattr(convert, "available", lambda: {"word": True})
    monkeypatch.setattr(materials, "_render_word", word)
    _fake_pdf(monkeypatch)
    materials.render_letter(letter, app_env / "w", "out")
    assert given["word"][-1] == "Thank you for your time." and not any("Sincerely" in p or "Robin Vale" in p for p in given["word"])

    tex = app_env / "layout.tex"
    tex.write_text("x", encoding="utf-8")
    monkeypatch.setattr(materials, "_template", lambda: tex)
    monkeypatch.setattr(materials, "_template_doc", lambda *a: type("D", (), {"meta": {"version_id": None, "options": {
        "entry": "main.tex", "fields": {"body": "r"}}}, "kind": "cl_template"})())
    drawn = []

    def render(path, target, *, body, identity, **kw):
        drawn.append(list(body))
        target.mkdir(parents=True, exist_ok=True)
        pdf = target / "Letter.pdf"
        from pypdf import PdfWriter

        w = PdfWriter()
        w.add_blank_page(612, 792)
        with pdf.open("wb") as f:
            w.write(f)
        (target / "p.zip").write_bytes(b"")
        return {"pdf": str(pdf), "project": str(target / "p.zip"), "problems": []}

    monkeypatch.setattr(latex_project, "render", render)
    out = materials.render_letter(letter, app_env / "t", "out")
    # the template's sign-off was in the replaced part (the PDF shows none): the close and name are added once
    assert out["layout"] == "latex" and drawn[-1][-2:] == ["Sincerely,", "Robin Vale"]
    assert sum("Sincerely" in line for line in drawn[-1]) == 1


def test_with_only_an_example_letter_its_layout_is_used_and_named(app_env, monkeypatch):
    """Owner-visible: no template, one example letter in the Word layout -> every letter is in that layout."""
    from autoapply import config, convert, db, knowledge, material_versions, materials
    from autoapply.models import Document as Record

    knowledge.write("profile", FORMS, source="user")
    path = config.FILES / "example.docx"
    doc = Document()
    for i in range(1, 22):
        doc.add_paragraph({1: "Robin Vale", 3: "robin@vale.example", 8: "Re: role", 20: "Sincerely,", 21: "Robin Vale"}.get(i, "text"))
    doc.save(path)
    with db.session() as s:
        row = Record(kind="cl_example", name=path.name, path=str(path))
        s.add(row)
        s.flush()
        material_versions.ensure(s, row)
    assert materials._template() == Path(materials._docs("cl_example")[0].path)
    monkeypatch.setattr(convert, "available", lambda: {"word": True})
    used = []

    def word(letter, tpl, paras, out_dir, basename, docx, today):
        used.append(tpl)
        docx.parent.mkdir(parents=True, exist_ok=True)
        Document().save(docx)
        return {}

    monkeypatch.setattr(materials, "_render_word", word)
    _model(monkeypatch)
    _fake_pdf(monkeypatch)
    made = materials.make_cover_letter(_job())
    assert used and made["meta"]["layout"] == "word" and made["meta"]["layout_source"] == "cl_example"
    assert made["meta"]["fallback"] == ""


def test_a_correction_saved_before_corrections_named_a_template_does_not_cost_the_layout(app_env, monkeypatch):
    from autoapply import convert, db, material_letters

    path = app_env / "layout.docx"
    doc = Document()
    for i in range(1, 22):
        doc.add_paragraph({3: "robin@vael.example"}.get(i, ""))
    doc.save(path)
    monkeypatch.setattr(convert, "available", lambda: {"word": True})
    db.set_setting("cover_letter.replace", [{"find": "vael.example", "with": "vale.example"},
                                            {"find": "x", "with": "y", "template": "another"}])
    options = material_letters.prepare(path, ["", "", "", ""])
    assert [(p["find"], p["with"]) for p in options["replace"]] == [("vael.example", "vale.example")]


def test_the_resume_page_target_follows_the_career_stage(app_env):
    from autoapply import db, persona

    persona.apply({"stage": "student", "field": "software", "targets": ["Developer"], "countries": ["CA"]}, {})
    assert db.get_setting("tailor.target_pages") == 1
    persona.apply({"stage": "mid", "field": "software", "targets": ["Developer"], "countries": ["CA"]}, {})
    assert db.get_setting("tailor.target_pages") == 2


def test_a_failed_word_export_is_converted_by_libreoffice(app_env, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    from autoapply import convert

    docx = app_env / "letter.docx"
    Document().save(docx)
    monkeypatch.setattr(convert, "_has_word", lambda: True)
    monkeypatch.setattr(convert, "_soffice", lambda: "soffice")
    used = []

    def run(args, **kw):
        used.append(args[0])
        if args[0] == "soffice":
            docx.with_suffix(".pdf").write_bytes(b"%PDF-1.4 converted")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="Word stopped")

    monkeypatch.setattr(subprocess, "run", run)
    assert convert.docx_to_pdf(docx).read_bytes().startswith(b"%PDF") and used == ["powershell", "soffice"]


def test_a_letter_is_published_when_the_profile_is_saved_while_it_is_written(app_env, monkeypatch):
    """Owner-visible: saving the profile during a generation does not discard it; the record names the revision used."""
    from autoapply import db, knowledge, llm, material_inputs, materials
    from autoapply.models import Document as Record, Task

    knowledge.write("profile", FORMS, source="user")
    before = material_inputs.profile_revision()
    with db.session() as s:
        task = Task(kind="cover_letter", status="running", attempts=1, payload={"profile_revision": before})
        s.add(task)
        s.flush()

    def answer(prompt, schema, **kw):
        if "unsupported_claims" in schema.get("properties", {}):
            knowledge.write("profile", FORMS + "\n- Phone: 555 0100\n", source="user")      # saved meanwhile
            return {"unsupported_claims": [], "wrong_names": [], "missed_requirements": []}
        return {"recipient": "Harbour Labs", "re_line": "Re: API Intern", "salutation": "Hello", "paragraphs": ["Body"]}

    monkeypatch.setattr(llm, "json", answer)
    _fake_pdf(monkeypatch)
    with material_inputs.running(task):
        made = materials.make_cover_letter(_job())
    with db.session() as s:
        d = s.get(Record, made["id"])
        assert d.active == 1 and d.meta["profile_revision"] == before != material_inputs.profile_revision()
