"""Browser journeys against a disposable database, the real HTTP routes and a synthetic applicant."""

import asyncio
import hashlib
import threading
import time
import zipfile
from uuid import uuid4

import pytest
import uvicorn
from docx import Document as Word
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import ui_server
from autoapply import config, consents, db, delivery_review, drafts, knowledge, mail, material_versions, onboarding_fields, outbox
from autoapply.agent import work
from autoapply.models import UNKNOWN, Application, DeliveryAttempt, Document, Draft, Job, Outgoing, Task


@pytest.fixture
def browser_page(app_env):
    """A writable instance per test. Never enable scheduling or touch the shared demo server."""
    from autoapply.api.main import app

    if not ui_server.DIST.is_file():
        ui_server.missing("Run npm run build inside frontend before browser tests")
    db.set_setting("onboarding.done", True)
    port = ui_server.free_port()
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    browser = pw.chromium.launch()
    context = browser.new_context(base_url=base, locale="en-US", viewport={"width": 1200, "height": 850})
    context.add_init_script("if (!localStorage.getItem('lang')) localStorage.setItem('lang', 'en')")
    page = context.new_page()
    page.set_default_timeout(18000)
    external, errors = [], []

    def local_only(route):
        if route.request.url.startswith(base + "/"):
            route.continue_()
        else:
            external.append(route.request.resource_type)
            route.abort()

    context.route("**/*", local_only)
    page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.025)
        assert server.started
        yield page
        assert not errors and not external
    finally:
        context.close()
        browser.close()
        pw.stop()
        server.should_exit = True
        thread.join(timeout=6)


def _pdf(path):
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F 12 Tf 55 700 Td (Built SQL reports and tested API integrations.) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)


def _job(slug="api"):
    with db.session() as s:
        j = Job(source="manual", source_id=slug, title=f"{slug} Software Developer Intern", online=1,
                jd_text="SQL reports and software integration testing", apply_url="https://example.invalid/local")
        s.add(j)
        s.flush()
        return j.id


def _doc(directory, text):
    directory.mkdir()
    path = directory / "same.docx"
    doc = Word()
    doc.add_paragraph(text)
    doc.save(path)
    with db.session() as s:
        row = Document(name=path.name, path=str(path), kind="resume_site", active=1)
        s.add(row)
        v = material_versions.ensure(s, row)
        return row.id, v.id, path


def _application(slug):
    jid = _job(slug)
    with db.session() as s:
        a = Application(job_id=jid, status="draft_ready")
        s.add(a)
        s.flush()
        return a.id


def _approved(aid):
    did = work.keep_record(aid, {"answers": [{"question": "Role", "entered": "API"}]},
                           {}, "https://example.invalid/local")
    drafts.approve(did)
    return did


def test_e1_first_run_with_a_slow_model_and_real_pdf(browser_page, app_env, monkeypatch):
    page = browser_page
    db.set_setting("onboarding.done", False)
    config.PROFILE_MD.write_text(knowledge.EMPTY_PROFILE, encoding="utf-8")
    started, release = threading.Event(), threading.Event()

    async def stalled(*args):
        started.set()
        while not release.is_set():
            await asyncio.sleep(0.02)
        return "{}"

    monkeypatch.setattr(onboarding_fields, "_ask", stalled)
    file = app_env / "sample.pdf"
    _pdf(file)
    page.goto("/welcome")
    wiz = page.locator(".wiz")
    page.locator(".wiz-acts .primary").click()
    wiz.locator(".row .primary").last.click()
    wiz.locator(".wiz-opts button").first.click()
    for field in ("software", "business"):
        wiz.locator(f'input[value="{field}"]').check()
    wiz.locator("button.primary").last.click()
    with page.expect_response("**/api/documents") as uploaded:
        wiz.locator('input[type=file]').set_input_files(file)
    assert uploaded.value.ok
    wiz.locator("button.primary").last.click()
    for field in ("software", "business"):
        assert wiz.locator(f'[data-field="{field}"] [data-rule="title_role_any"]').is_editable()
    try:
        wiz.locator(".field > button:not(.ghost)").first.click()
        assert started.wait(4)
        wiz.locator("button.primary").last.click()
        wiz.locator("#onb-search").fill("intern")
        wiz.locator("button.primary").last.click()
        wiz.locator('input[name="onboarding-scan"]').first.wait_for()
        with page.expect_response("**/api/persona/apply") as saved:
            wiz.locator("button.primary").last.click()
        assert saved.value.ok, saved.value.text()
    finally:
        release.set()
    preview = wiz.locator(".preview")
    preview.locator("textarea").fill("Build SQL reports and API tools.")
    preview.locator("input[type=radio]").last.check()
    preview.locator("button.primary").click()
    preview.locator("details").wait_for()
    assert "SQL" in preview.text_content()
    preview.locator(".row button").last.click()
    page.wait_for_url("**/home")
    first = page.request.get("/api/persona").json()
    assert [g["field"] for g in first["groups"]] == ["software", "business"]
    page.reload()
    page.wait_for_url("**/home")
    assert page.request.get("/api/persona").json()["revision"] == first["revision"]
    with db.session() as s:
        assert s.query(Document).one().name == file.name
        for model in (Job, Application, Draft, Outgoing, Task):
            assert s.query(model).count() == 0


def test_e2_reopen_legacy_settings_and_same_named_files(browser_page, app_env):
    page = browser_page
    db.set_setting("persona", {"stage": "student", "field": "software"})
    db.set_setting("intake.title_role_any", ["custom"])
    config.PROFILE_MD.write_text("## Work\n- SQL reporting\n", encoding="utf-8")
    versions = [_doc(app_env / tag, f"API experience {tag}") for tag in ("one", "two")]
    approved = _approved(_application("approved"))
    oid = outbox.compose(_application("mail"), kind="application", to="intake@example.invalid",
                         subject="Application", body="Attached.")
    interrupted = _application("interrupted")
    manifest = drafts.get(_approved(interrupted))["manifest_id"]
    delivery_review.start_web(interrupted, manifest)
    for _ in range(2):
        db.init_db()
        delivery_review.recover_attempts()
        page.goto("/welcome")
        page.locator(".wiz-acts .primary").wait_for()
        meta = page.request.get("/api/persona").json()
        assert meta["groups"][0]["title_role_any"] == ["custom"]
        files = page.request.get("/api/documents").json()
        assert {d["version_id"]: d["sha256"] for d in files} == {
            vid: hashlib.sha256(path.read_bytes()).hexdigest() for _, vid, path in versions}
        assert config.PROFILE_MD.read_text(encoding="utf-8") == "## Work\n- SQL reporting\n"
        assert consents.enabled("schedule") and consents.enabled("prepare")     # reopening the guide turns nothing off
        assert page.request.get(f"/api/drafts/{approved}").json()["review_status"] == "approved"
        assert page.request.get(f"/api/mail/out/{oid}").json()["status"] == "draft"
        assert page.request.get(f"/api/applications/{interrupted}").json()["status"] == UNKNOWN
        with db.session() as s:
            assert s.query(DeliveryAttempt).one().state == "unknown"


def test_e3_job_material_preview_and_version_identity(browser_page, app_env):
    page = browser_page
    _, vid, file = _doc(app_env / "one", "SQL reports and API tests")
    blank = app_env / "blank.docx"
    Word().save(blank)
    project = app_env / "source.zip"
    with zipfile.ZipFile(project, "w") as bundle:
        bundle.writestr("resume.tex", r"\documentclass{article}\begin{document}\input{parts/skills}\end{document}")
        bundle.writestr("parts/skills.tex", r"\section{Projects} SQL reporting")
    for item, kind in ((blank, "resume_docx"), (project, "source")):
        uploaded = page.request.post("/api/documents", multipart={
            "kind": kind, "request_id": uuid4().hex, "profile_init": "off", "file": item})
        assert uploaded.ok, uploaded.text()
        document = uploaded.json()
        assert not document["capabilities"]["can_send"]
        url = f"/api/documents/{document['id']}/versions/{document['version_id']}/file"
        assert page.request.get(url).body() == item.read_bytes()
        if item == project:
            assert document["project"]["entries"] == ["resume.tex"]
    jid = _job()
    page.goto(f"/jobs?open={jid}")
    panel = page.locator(".job-materials")
    panel.locator("summary").first.click()
    with page.expect_response(f"**/api/jobs/{jid}/material-plans") as pending:
        panel.locator(".form-acts button").last.click()
    assert pending.value.ok, pending.value.text()
    result = pending.value.json()
    assert result["can_act"] and result["selection"]["selected"] == vid
    panel.get_by_text(file.name, exact=False).last.wait_for()
    saved = page.request.get(f"/api/jobs/{jid}/material-plans/{result['input_id']}").json()
    assert saved["selection"] == result["selection"]
    stale = page.request.post(f"/api/jobs/{jid}/material-plans", data={
        "method": "direct", "version_id": document["version_id"], "request_id": uuid4().hex,
        "expected_revision": result["revision"]})
    assert stale.ok and not stale.json()["can_act"]


def test_e4_old_tab_cannot_approve_after_revocation(browser_page, app_env):
    page = browser_page
    jid = _job()
    doc_id, vid, file = _doc(app_env / "one", "SQL reports reliably generated")
    with db.session() as s:
        a = Application(job_id=jid, status="draft_ready")
        s.add(a)
        s.flush()
        aid = a.id
    did = work.keep_record(aid, {"files": [{"field": "Resume", "file": file.name}]},
                           {file.name: str(file)}, "https://example.invalid/local")
    page.goto(f"/applications/{aid}#record")
    approve = page.locator(".status-acts button.primary").first
    approve.wait_for()
    assert approve.is_enabled()
    seen = page.request.get("/api/documents").json()[0]
    assert seen["version_id"] == vid
    change = page.request.patch(f"/api/documents/{doc_id}", data={
        "expected_revision": seen["revision"], "request_id": uuid4().hex, "state": "revoked"})
    assert change.ok
    with page.expect_response(f"**/api/drafts/{did}/approve") as response:
        approve.click()
    assert response.value.status == 409
    current = page.request.get(f"/api/drafts/{did}").json()
    assert not current["can_act"] and current["reasons"]
    with db.session() as s:
        assert s.get(Draft, did).review_status != "approved"
        assert s.query(Task).filter_by(kind="apply").count() == 0 and s.query(Outgoing).count() == 0


def test_e3_confirm_eight_projects_then_pin_and_exclude(browser_page):
    page = browser_page
    topics = ["API", "SQL", "testing", "firmware", "sensors", "drivers", "API", "graphics"]
    projects = [f"### Project {number}\n- Built {topic} tools.\n- Reviewed changes.\n- Published updates.\n"
                for number, topic in enumerate(topics, 1)]
    config.PROFILE_MD.write_text("## Identity & contact\n- Name: Synthetic Applicant\n\n## Projects\n" +
                                 "\n".join(projects), encoding="utf-8")
    page.goto("/profile")
    facts = page.request.get("/api/profile").json()["facts"]
    assert len(facts["items"]) == 8
    reviewed = page.request.post("/api/profile/facts/review", data={
        "expected_revision": facts["revision"], "request_id": uuid4().hex,
        "items": [{**row, "scope": "applications"} for row in facts["items"]]})
    assert reviewed.ok, reviewed.text()

    def plan(slug, description, **extra):
        jid = _job(slug)
        with db.session() as s:
            s.get(Job, jid).jd_text = description
        job = page.request.get(f"/api/jobs/{jid}").json()
        response = page.request.post(f"/api/jobs/{jid}/material-plans", data={
            "request_id": uuid4().hex, "expected_revision": job["material_revision"], "method": "compose",
            "capacity": 3, "complete_history": True, **extra})
        assert response.ok, response.text()
        result = response.json()
        assert result["can_act"] and len(result["projects"]) == 3, result["reasons"]
        assert all(item["source_ref"] and item["hits"] for item in result["projects"])
        return {p["title"]: p["key"] for p in result["projects"]}

    software = plan("software", "API SQL testing")
    hardware = plan("embedded", "firmware sensors drivers")
    assert set(hardware) == {"Project 4", "Project 5", "Project 6"} and not set(software) & set(hardware)
    first = next(label for label in software if label in ("Project 1", "Project 7"))
    changed = plan("changed", "API SQL testing", locked=[software["Project 2"]], excluded=[software[first]])
    assert first not in changed and "Project 2" in changed


def test_e4_mail_review_holds_the_original_bytes(browser_page, app_env, monkeypatch):
    page = browser_page
    aid = _application("email")
    _, _, source = _doc(app_env / "before", "Original content")
    expected = source.read_bytes()
    oid = outbox.compose(aid, kind="application", to="inbox@example.invalid", subject="Application", body="Attached.",
                         attachments=[{"name": source.name, "path": str(source)}])
    received = []

    def deliver(**kw):
        kw["before_send"]()
        received.append(kw["attachments"][0]["data"])
        return {"id": "fixture"}

    monkeypatch.setattr(mail, "send_message", deliver)
    page.goto(f"/applications/{aid}")
    seen = page.request.get(f"/api/mail/out/{oid}").json()
    _doc(app_env / "after", "Same filename, unrelated bytes")
    confirmation = {"expected_revision": seen["revision"], "request_id": uuid4().hex,
                    "manifest_id": seen["manifest_id"], "digest": seen["digest"]}
    for _ in range(2):
        response = page.request.post(f"/api/mail/out/{oid}/send", data=confirmation)
        assert response.ok, response.text()
    assert received == [expected]
    assert outbox.attachment(oid, source.name, seen=confirmation) == expected


def _check_wizard_layout(page, root, control):
    """Check both surface themes as a user tabs through the live component, without reloading the app."""
    for width in (390, 1024, 1440):
        page.set_viewport_size({"width": width, "height": 850})
        for theme in ("dark", "light"):
            page.emulate_media(color_scheme=theme)
            result = root.evaluate("""(root, selector) => {
                const button = root.querySelector(selector)
                button.scrollIntoView({block: 'center', behavior: 'instant'})
                const box = button.getBoundingClientRect()
                const center = document.elementFromPoint(box.left + box.width/2, box.top + box.height/2)
                const bad = [...root.querySelectorAll('button, input, textarea, summary, .set-check')].filter(el => {
                    const r = el.getBoundingClientRect()
                    return r.width && (r.left < -1 || r.right > innerWidth + 1)
                })
                const main = document.querySelector('main.content')
                return {
                    lang: document.documentElement.lang,
                    theme: getComputedStyle(document.documentElement).colorScheme,
                    reachable: button.contains(center) && !button.disabled,
                    overflow: Math.max(document.documentElement.scrollWidth - innerWidth, main.scrollWidth - main.clientWidth,
                                       root.scrollWidth - root.clientWidth),
                    clipped: bad.map(el => [el.tagName + '.' + el.className, el.parentElement.className,
                                            el.parentElement.parentElement.className])
                }
            }""", control)
            case = str((width, theme, control, result))
            assert result["theme"] == theme and result["reachable"], case
            assert result["overflow"] <= 1 and not result["clipped"], case


def _focused(control):
    control.wait_for()
    assert control.evaluate("""el => {
        const s = getComputedStyle(el)
        return el === document.activeElement && el.matches(':focus-visible') &&
            s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0
    }"""), control


def test_a22_keyboard_wizard_and_personal_preview_across_languages_and_themes(browser_page, app_env):
    from test_onboarding_preview import _approved_profile

    page = browser_page
    _approved_profile()
    doc_id, _, _ = _doc(app_env / "long-file", "Tested SQL reporting.")
    long_name = "Résultats-软件-" + "Project" * 18 + ".docx"
    with db.session() as s:
        s.get(Document, doc_id).name = long_name
    page.goto("/welcome")
    wiz = page.locator(".wiz")
    preview = wiz.locator(".preview")
    for language in ("zh", "en", "fr"):
        page.evaluate("lang => localStorage.setItem('lang', lang)", language)
        page.reload()
        wiz.locator(".wiz-acts .ghost").focus()
        assert page.locator("html").get_attribute("lang").split("-")[0] == language
        page.keyboard.press("Tab")
        _focused(wiz.locator(".wiz-acts .primary"))
        _check_wizard_layout(page, wiz, '.wiz-acts button.primary')
        page.keyboard.press("Enter")
        wiz.locator(".pr-nav").wait_for()
        _check_wizard_layout(page, wiz, ':scope > div > .row button.primary')
        wiz.locator(".row button.primary").last.press("Enter")
        stage = wiz.locator(".wiz-opts button").first
        stage.wait_for()
        _focused(wiz.locator(".wiz-card h2"))
        page.keyboard.press("Tab")
        _focused(stage)
        page.keyboard.press("Space")
        for group in ("software", "business"):
            option = wiz.locator(f'input[value="{group}"]')
            if not option.is_checked():
                option.press("Space")
            assert option.is_checked()
        _check_wizard_layout(page, wiz, '.wiz-card > .row button.primary')
        wiz.locator("button.primary").last.press("Enter")
        wiz.locator(".row.mt-2 button.primary").wait_for()
        _check_wizard_layout(page, wiz, '.row.mt-2 button.primary')
        wiz.locator(".row.mt-2 button.primary").press("Enter")
        kinds = wiz.locator("#onb-kinds")
        kinds.wait_for()
        _focused(wiz.locator(".wiz-card h2"))
        page.keyboard.press("Tab")
        _focused(kinds)
        rules = wiz.locator('[data-field="software"] [data-rule="title_role_any"]')
        rules.fill("developer, software")
        _check_wizard_layout(page, wiz, '.wiz-card > .row.mt-3 button.primary')
        wiz.locator("button.primary").last.press("Enter")
        wiz.locator("#onb-search").wait_for()
        _check_wizard_layout(page, wiz, '.wiz-card > .row.mt-3 button.primary')
        wiz.locator(".row.mt-3 button").first.press("Enter")
        assert rules.input_value() == "developer, software"
        wiz.locator("button.primary").last.press("Enter")
        wiz.locator("#onb-search").wait_for()
        wiz.locator("button.primary").last.press("Enter")
        assert wiz.locator('input[name="onboarding-scan"][value="off"]').is_checked()
        _check_wizard_layout(page, wiz, '.wiz-card > .row.mt-3 button.primary')
        wiz.locator("button.primary").last.press("Enter")
        text = preview.locator("textarea")
        text.wait_for()
        _focused(preview.locator("h2"))
        page.keyboard.press("Tab")
        _focused(text)
        text.fill("API SQL testing. https://example.invalid/" + "a" * 110)
        files = preview.locator('input[name="preview-material"]')
        files.nth(1).wait_for()
        assert long_name in preview.inner_text()
        page.keyboard.press("Tab")
        _focused(files.first)
        page.keyboard.press("ArrowDown")
        _focused(files.nth(1))
        assert files.nth(1).evaluate("el => { const label = el.nextElementSibling; return label.scrollWidth <= label.clientWidth + 1 }")
        page.keyboard.press("ArrowUp")
        _focused(files.first)
        page.keyboard.press("Space")
        page.keyboard.press("Tab")
        _focused(preview.locator("button.primary"))
        if language == "zh":
            page.route("**/api/onboarding/previews", lambda route: route.fulfill(status=503, json={}), times=1)
            page.keyboard.press("Enter")
            preview.get_by_role("alert").wait_for()
            assert text.input_value().startswith("API")
            _focused(preview.locator("button.primary"))
        page.keyboard.press("Enter")
        choices = preview.locator(".layout .project").first.locator('input[value="auto"]')
        choices.wait_for()
        _check_wizard_layout(page, preview, '.layout button.render')
        choices.press("ArrowRight")
        lock = preview.locator(".layout .project").first.locator('input[value="lock"]')
        assert lock.is_checked()
        _focused(lock)
        preview.locator(".row button").last.press("Enter")
        page.wait_for_url("**/home")
        page.goto("/welcome")
    with db.session() as s:
        for model in (Job, Application, Draft, Outgoing, Task):
            assert not s.query(model).count()


@pytest.mark.parametrize("channel,ats,expected", [
    ("email", "", "mail"),
    ("PD Portal", "", "portal"),
    ("", "pdportal", "portal"),
    ("", "generic", "web"),
])
def test_application_plan_defaults_to_the_loaded_channel_and_keeps_a_manual_choice(browser_page, app_env, channel, ats, expected):
    page = browser_page
    aid = _application("channel")
    with db.session() as s:
        job = s.get(Application, aid).job
        job.channel, job.ats = channel, ats
        jid = job.id
    _doc(app_env / "resume", "Built SQL reports and API tests.")
    page.goto(f"/applications/{aid}#materials")
    panel = page.locator(".job-materials")
    panel.locator("summary").first.click()
    panel.get_by_role("combobox", name="How to use the files").click()
    page.get_by_role("option", name="Adjust the original only").click()
    with page.expect_response(f"**/api/jobs/{jid}/material-plans") as preview:
        panel.locator(".form-acts button").last.click()
    response = preview.value
    assert response.request.post_data_json["channel"] == expected
    assert response.ok and response.json()["can_act"], response.text()
    if expected == "mail":
        panel.get_by_role("combobox", name="Channel").click()
        page.get_by_role("option", name="Employer site").click()
        panel.locator("summary").first.click()
        with page.expect_response(f"**/api/jobs/{jid}"):
            panel.locator("summary").first.click()
        with page.expect_response(f"**/api/jobs/{jid}/material-plans") as changed:
            panel.locator(".form-acts button").last.click()
        assert changed.value.request.post_data_json["channel"] == "web"
        assert "channel" in changed.value.json()["reasons"]
