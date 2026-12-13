from docx import Document
from fastapi import HTTPException
import pytest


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
    monkeypatch.setattr(convert, "available", lambda: {"word": False})
    with pytest.raises(convert.NoConverter):
        materials.render_letter({"paragraphs": ["body"]}, app_env, "output")
    assert material_letters.preview()["layout"] == "no_word"


def test_builtin_letter_uses_profile_and_never_guesses_signature(app_env):
    from autoapply import config, materials, material_letters

    assert material_letters.preview()["layout"] == "builtin"
    config.PROFILE_MD.write_text("## Identity & contact\n- Name: Applicant\n- Contact: Contact details", encoding="utf-8")
    letter = {"recipient": "Team", "re_line": "Re: Posting", "salutation": "Hello", "paragraphs": ["Evidence"]}
    path = app_env / "letter.docx"
    materials._render_builtin(letter, path, "Today")
    paragraphs = [p.text for p in Document(path).paragraphs]
    assert paragraphs[:2] == ["Applicant", "Contact details"] and paragraphs[-1] == "Applicant"
    config.PROFILE_MD.write_text("## Identity & contact\n- TODO: Name", encoding="utf-8")
    with pytest.raises(ValueError, match="identity"):
        materials._render_builtin(letter, path, "Today")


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
            doc.add_paragraph("Built a Java service.")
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
    assert not materials.check_letter(job, {**base, "paragraphs": ["I built a Java service."]}, input_id=ids[0])
    assert "claim" in materials.check_letter(job, {**base, "paragraphs": ["I built a Go service."]}, input_id=ids[0])
    for field, text in (("re_line", "Re: API - Certified Kubernetes Administrator"),
                        ("recipient", "Team\nCertified Kubernetes Administrator"),
                        ("salutation", "Hello, I hold a Kubernetes certification.")):
        letter = {**base, "paragraphs": ["I built a Java service."], field: text}
        assert "recipient" in materials.check_letter(job, letter, input_id=ids[0])


def test_word_output_check_detects_wrong_signature_or_missing_link(tmp_path):
    from autoapply import material_letters

    template, out = tmp_path / "layout.docx", tmp_path / "out.docx"
    doc = Document()
    for index in range(1, 22):
        doc.add_paragraph({1: "Applicant", 21: "Wrong", 12: "API"}.get(index, ""))
    doc.save(template)
    doc.save(out)
    options = {"replace": [], "hits": [{"key": "links", "paragraph": 12, "find": "API", "value": "https://api.example"}]}
    body = ["API", "", "", ""]
    with pytest.raises(ValueError, match="identity"):
        material_letters.verify_word(template, out, options, body, "Applicant")
    doc.paragraphs[20].text = "Applicant"
    doc.save(out)
    with pytest.raises(ValueError, match="unsafe_link"):
        material_letters.verify_word(template, out, options, body, "Applicant")
    material_letters.verify_word(template, out, {**options, "hits": []}, body, "Applicant")


@pytest.mark.parametrize("sentences,swap", [
    (["I built the API at Delta.", "I deployed a dashboard at Gamma."], "I deployed a dashboard at Delta."),
    (["我在甲项目负责接口测试。", "我在乙项目负责图表展示。"], "我在甲项目负责图表展示。"),
    (["J’ai conçu le portail pour Delta.", "J’ai testé le moteur pour Gamma."], "J’ai testé le moteur pour Delta."),
])
def test_letters_reject_a_real_claim_assigned_to_another_project_even_without_a_plan(app_env, monkeypatch, sentences, swap):
    from autoapply import config, db, llm, material_plans, materials, material_versions
    from autoapply.models import Document as Record, Job

    doc = Document()
    for line in sentences:
        doc.add_paragraph(line)
    path = config.FILES / "cv.docx"
    doc.save(path)
    with db.session() as s:
        job = Job(source="manual", source_id="letter-check", title="API", company="Team")
        record = Record(kind="resume_site", name=path.name, path=str(path))
        s.add_all([record, job])
        version = material_versions.ensure(s, record)
        plan = material_plans.create(s, job, {"expected_revision": material_plans.job_revision(job), "version_id": version.id})
        s.expunge_all()
    monkeypatch.setattr(llm, "json", lambda *a, **kw: {"wrong_names": [], "unsupported_claims": [], "missed_requirements": []})
    letter = {"recipient": "Team", "re_line": "Re: API", "salutation": "Hello"}
    for input_id in (None, plan.id):
        assert not materials.check_letter(job, {**letter, "paragraphs": sentences}, input_id=input_id)
        assert "claim" in materials.check_letter(job, {**letter, "paragraphs": [swap]}, input_id=input_id)


def test_preferences_retain_source_manual_entries_and_blank_after_another_profile(app_env):
    from autoapply import db, knowledge, materials, material_letters
    from autoapply.api.main import app
    from autoapply.models import PreferenceRevision
    from fastapi.testclient import TestClient

    client = TestClient(app)
    original = ("## Identity & contact\n- Name: Applicant\n- Email: apply@example.test\n"
                "- Portfolio: https://portfolio.example\n- Salary: private\n## Education\n- Major: Software")
    db.set_setting("persona", {"stage": "student", "field": "software", "targets": ["Developer"], "countries": ["CA"]})
    db.set_setting("account.email", "login@example.test")
    knowledge.write("profile", original, source="init")

    def get():
        return client.get("/api/settings").json()["letter_preview"]

    def submit(seen, edits):
        return client.put("/api/settings", json={"settings": {
            "letter_preview": {"digest": seen["digest"], "template": seen["template"]},
            "cover_letter.preferences": edits}})

    assert not get()["suggestions"]["name"]
    knowledge.write("profile", original)
    initial = get()
    proposed = initial["suggestions"]
    assert not initial["saved"] and "private" not in str(proposed)
    assert [r["source"] for r in proposed["contact"]] == ["profile", "account"]
    picked = {k: {**proposed[k][0], "state": "accepted"} for k in ("name", "contact", "major", "direction", "pages")}
    assert submit(initial, {**picked, "name": {**picked["name"], "value": "Not the source"}}).status_code == 422
    assert submit(initial, picked).status_code == 200
    assert db.get_setting("tailor.target_pages") == 1
    applied = get()
    assert applied["saved"]["name"]["source"] == "profile"
    assert materials._sender() == ("Applicant", "apply@example.test")
    assert material_letters.writing() == {"major": "Software", "direction": "Developer"}
    assert submit(applied, {"name": {"state": "manual", "value": "Preferred name"},
                            "contact": {"state": "empty"}, "portfolio": {"state": "empty"}}).status_code == 200
    assert materials._sender() == ("Preferred name", "")
    before = get()
    knowledge.write("profile", original.replace("Applicant", "Updated name").replace("apply@", "new@"))
    db.set_setting("persona", {"stage": "early", "field": "design", "targets": ["Designer"], "countries": ["US"]})
    assert submit(before, {"name": {"state": "manual", "value": "Late save"}}).status_code == 409
    after = get()
    assert after["saved"] == before["saved"]
    assert after["suggestions"]["direction"][0]["value"] == "Designer"
    assert after["saved"]["direction"]["value"] == "Developer"
    assert after["suggestions"]["name"][0]["value"] == "Updated name" and materials._sender() == ("Preferred name", "")
    refused = after["suggestions"]["portfolio"][0]["proof"]
    assert submit(after, {"portfolio": {"state": "decline", "proof": refused}}).status_code == 200
    assert refused in get()["saved"]["portfolio"]["dismissed"]
    assert submit(get(), {"name": {"restore": True}, "contact": {"restore": True}}).status_code == 200
    assert materials._sender() == ("Applicant", "apply@example.test")
    assert client.put("/api/settings", json={"settings": {"cover_letter.preferences": get()["saved"]}}).status_code == 200
    with db.session() as s:
        assert s.query(PreferenceRevision).filter_by(scope="letter").count() == 4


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


@pytest.mark.parametrize("one,two,prefix", [
    ("Built SQL reports.", "Automated API tests.", "I "),
    ("开发了报表。", "通过了接口测试。", "我"),
    ("Développe des rapports.", "Automatise les tests.", "Je "),
])
def test_claims_keep_multisentence_evidence_together(one, two, prefix):
    from autoapply import materials
    from autoapply.models import Job

    job = Job(company="Team", title="Role")
    source = one + ("" if one.endswith("。") else " ") + two
    supported = materials._letter_claims_supported
    for resume, profile in ((source, ""), ("", "## Projects\n- " + source)):
        assert supported(job, [source], resume, profile)
        assert supported(job, [two], resume, profile)
        assert supported(job, ["Thank you for your time and consideration. " + source], resume, profile)
        assert not supported(job, [source + " Unverified addition."], resume, profile)
    assert supported(job, [prefix + source], source, "")
    assert not supported(job, [two], "", "## Notes\n" + source)


def test_claims_cannot_move_a_sentence_to_a_different_source_entry():
    from autoapply import materials
    from autoapply.models import Job

    resume = "Built the Delta dashboard. Reduced latency by 30%.\nBuilt the Gamma dashboard. Reduced latency by 15%."
    job = Job(company="Team", title="Role")
    supported = materials._letter_claims_supported
    assert supported(job, [" ".join(resume.splitlines())], resume, "")
    assert supported(job, ["Built the Gamma dashboard.", "I reduced latency by 15%."], resume, "")
    assert not supported(job, ["Built the Gamma dashboard.", "I reduced latency by 30%."], resume, "")
    assert not supported(job, ["Built the Gamma dashboard. Reduced latency by 30%."], resume, "")
    assert not supported(job, ["Built the Delta dashboard. Reduced latency by 99%."], resume, "")


@pytest.mark.parametrize("entry", ["Our vendor Acme Inc. built an API.", "Our team in the U.S. built an API."])
def test_letter_cannot_quote_a_clause_after_an_abbreviation_as_a_personal_claim(entry):
    from autoapply import materials
    from autoapply.models import Job

    job = Job(company="Team", title="Role")
    assert materials._letter_claims_supported(job, [entry], entry, "")
    assert not materials._letter_claims_supported(job, ["I built an API."], entry, "")


def test_complete_source_can_end_with_an_abbreviation():
    from autoapply import materials
    from autoapply.models import Job

    job = Job(company="Team", title="Role")
    supported = materials._letter_claims_supported
    resume = "Developed APIs in C.\nAutomated API tests."
    assert supported(job, ["Developed APIs in C. Automated API tests."], resume, "")
    assert supported(job, ["I worked for Acme Inc. Thank you for considering my application."], "I worked for Acme Inc.", "")
    assert not supported(job, ["Our vendor Acme Inc. I built an API."], "Our vendor Acme Inc. built an API.", "")


def test_every_name_on_a_line_is_offered_and_none_is_chosen(app_env):
    """A profile may give several names, each for its own use: the settings offer them all, the letter waits."""
    import pytest
    from autoapply import db, knowledge, material_letters, materials

    knowledge.write("profile", "# Profile\n\n## Identity & contact\n\n"
                    "- Name on forms: **Robin Vale** (First: Robin) whenever a form just asks for a name. "
                    "Legal name: **Roberta Valen** (when a form asks for the legal name). "
                    "Preferred name: **Robin Frost** (in a separate preferred-name field).\n", source="user")
    names = material_letters.preview()["suggestions"]["name"]
    assert [(n["value"], n["excerpt"]) for n in names] == [
        ("Robin Vale", "Name on forms: Robin Vale"), ("Roberta Valen", "Legal name: Roberta Valen"),
        ("Robin Frost", "Preferred name: Robin Frost")]
    with pytest.raises(ValueError, match="identity"):
        materials._sender()
    picked = names[0]
    material_letters.save_settings({"cover_letter.preferences": {"name": {"state": "accepted", "value": picked["value"], "proof": picked["proof"]}},
                                    "letter_preview": {k: material_letters.preview()[k] for k in ("template", "digest")}})
    assert materials._sender()[0] == "Robin Vale"


def test_a_portfolio_address_without_its_scheme_is_kept_as_https(app_env):
    from autoapply import material_letters

    current = {"previous": {}, "suggestions": {"portfolio": []}, "saved": {}}
    assert material_letters._preference("portfolio", {"state": "manual", "value": "github.example/robin"}, current)["value"] == "https://github.example/robin"


def test_a_letter_without_a_name_is_explained_in_words():
    from autoapply import humanize

    said = humanize.explain("ValueError: identity")
    assert "Settings" in str(said) or "设置" in str(said) or "Réglages" in str(said)
