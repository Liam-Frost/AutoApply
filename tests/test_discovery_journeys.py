"""Discoverability from the actual upload controls, with synthetic data and local HTTP only."""

import re
import zipfile
from uuid import uuid4

from playwright.sync_api import expect

from autoapply import db, persona, profile_init
from autoapply.models import Document
from test_onboarding_journeys import _job, browser_page  # noqa: F401

_SOURCE = r"""\documentclass{article}
\begin{document}
\section{Projects}
Original project
\end{document}
"""


def _upload(page, scope, path):
    with page.expect_response(lambda r: r.url.endswith("/api/documents") and r.request.method == "POST") as result:
        scope.locator('input[type="file"]').first.set_input_files(path)
    assert result.value.ok, result.value.text()
    uploaded = result.value.json()
    assert uploaded["profile_task"] is None
    return next(d for d in page.request.get("/api/documents").json() if d["id"] == uploaded["id"])


def _choose_region(page, panel, doc):
    expect(panel).to_be_visible()
    panel.get_by_role("combobox").nth(2).click()
    page.get_by_role("option").filter(has_text="Projects").first.click()
    with page.expect_response(f"**/api/documents/{doc['id']}/inspect") as saved:
        panel.locator("button.sm").last.click()
    assert saved.value.ok, saved.value.text()
    assert saved.value.json()["fields"]["body"]
    expect(panel.locator("pre").first).to_contain_text("Original project")


def test_tex_library_visible_before_upload_save_and_reopen(browser_page, app_env):
    page = browser_page
    page.goto("/files")
    for lang in ("zh", "fr", "en"):
        page.evaluate("lang => localStorage.setItem('lang', lang)", lang)
        page.goto("/files")
        expect(page.locator("p.material-guide")).to_contain_text("LaTeX")
        page.locator(".page-head [role=combobox]").first.click()
        expect(page.get_by_role("listbox")).to_contain_text("LaTeX")
        expect(page.get_by_role("listbox")).not_to_contain_text("PD Portal")
        page.keyboard.press("Escape")
    path = app_env / "sample.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("main.tex", _SOURCE)
    doc = _upload(page, page, path)
    assert doc["kind"] == "resume_docx" and not doc["capabilities"]["can_send"]
    assert not profile_init.documents_for_init() and not page.request.get("/api/profile/init").json()["task"]
    panel = page.locator(".tex-project")
    _choose_region(page, panel, doc)
    page.goto(f"/files?open={doc['id']}")
    expect(panel.locator("pre").first).to_contain_text("Original project")
    from test_onboarding_preview import _approved_profile
    _approved_profile()
    fresh = next(d for d in page.request.get("/api/documents").json() if d["id"] == doc["id"])
    changed = page.request.patch(f"/api/documents/{doc['id']}", data={
        "role": "template", "expected_revision": fresh["revision"], "request_id": uuid4().hex})
    assert changed.ok and changed.json()["capabilities"]["can_edit"]
    jid = _job()
    page.goto(f"/jobs?open={jid}")
    plan = page.locator(".job-materials")
    plan.locator("summary").first.click()
    plan.get_by_role("combobox").nth(1).click()
    expect(page.get_by_role("listbox")).not_to_contain_text(path.name)
    page.keyboard.press("Escape")
    plan.get_by_role("combobox").first.click()
    page.get_by_role("option").last.click()
    plan.get_by_role("combobox").nth(1).click()
    page.get_by_role("option").filter(has_text=path.name).click()
    expect(plan).to_contain_text("main.tex")
    with page.expect_response(f"**/api/jobs/{jid}/material-plans") as planned:
        plan.locator(".form-acts button").last.click()
    result = planned.value.json()
    assert planned.value.ok and result["can_act"] and result["projects"], result
    assert result["selection"]["selected"] == doc["version_id"]


def _portal(page, enabled):
    page.goto("/settings/goals/profile")
    choice = page.locator(".school-choice")
    choice.locator("summary").click()
    toggle = choice.get_by_role("checkbox")
    assert toggle.is_checked() != enabled
    with page.expect_response(lambda r: r.url.endswith("/api/persona") and r.request.method == "PUT") as saved:
        toggle.click()
    assert saved.value.ok, saved.value.text()
    expect(toggle).to_be_checked(checked=enabled)
    expect(toggle).to_be_enabled()


def test_school_choice_wizard_and_revocation(browser_page, app_env):
    page = browser_page
    page.goto("/welcome")
    wiz = page.locator(".wiz")
    wiz.locator(".wiz-acts .primary").click()
    wiz.locator(".pr-nav").wait_for()
    wiz.locator(".row button.primary").last.click()
    wiz.locator(".wiz-opts button").first.click()
    school = wiz.locator('[name="school-ubc"]')
    expect(school).not_to_be_checked()
    school.check()
    for field in ("software", "business"):
        wiz.locator(f'input[value="{field}"]').check()
    wiz.locator("button.primary").last.click()
    expect(wiz).to_contain_text("LaTeX")
    path = app_env / "source.tex"
    path.write_text(_SOURCE, encoding="utf8")
    doc = _upload(page, wiz, path)
    _choose_region(page, wiz.locator(".tex-project"), doc)
    wiz.locator(".row.mt-2 button.primary").click()
    wiz.locator("#onb-kinds").wait_for()
    wiz.locator("button.primary").last.click()
    wiz.locator("#onb-search").wait_for()
    wiz.locator("button.primary").last.click()
    wiz.locator('input[name="onboarding-scan"][value="off"]').wait_for()
    with page.expect_response("**/api/persona/apply") as saved:
        wiz.locator("button.primary").last.click()
    assert saved.value.ok, saved.value.text()
    wiz.locator(".preview").wait_for()
    before = page.request.get("/api/persona").json()
    assert before["features"]["portal"] == "ubc" and len(before["groups"]) == 2
    page.goto("/files")
    page.locator(".page-head [role=combobox]").first.click()
    expect(page.get_by_role("listbox")).to_contain_text("PD Portal")
    page.keyboard.press("Escape")
    page.goto("/jobs/sources")
    expect(page.locator("body")).to_contain_text("UBC PD Portal")
    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/api/settings")) as scan:
        page.locator(".src-toggle input").check()
    assert scan.value.ok and db.get_setting("sources.pdportal")
    _portal(page, False)
    assert not db.get_setting("sources.pdportal")
    after = page.request.get("/api/persona").json()
    assert not after["features"]["portal"] and after["groups"] == before["groups"]
    assert page.request.put("/api/settings", data={"settings": {"sources.pdportal": True}}).status == 409
    assert page.request.put("/api/persona", data={"expected_revision": before["revision"],
        "request_id": uuid4().hex, "persona": {"portal": "ubc"}}).status == 409
    for route in ("/files", "/jobs/sources", "/settings/goals/filters", "/settings/system/browser",
                  "/settings/materials/cover", "/profile?tab=init", "/accounts"):
        page.goto(route, wait_until="networkidle")
        text = page.locator("body").inner_text()
        assert not re.search(r"UBC|PD ?Portal|CWL", text, re.I), route
    _portal(page, True)
    assert not db.get_setting("sources.pdportal")
    with db.session() as s:
        assert s.get(Document, doc["id"]).name == path.name


def test_schools_default_off_even_for_legacy_profiles(app_env):
    for preset in ({}, {"stage": "student"}, {"stage": "other"}):
        assert not persona.features(preset)["portal"]
        assert not {"resume_portal", "summary_sheet"}.intersection(persona.features(preset)["doc_kinds"])


def test_hidden_portal_resume_alone_does_not_unlock_scoring(app_env):
    from test_onboarding_journeys import _doc

    did, _, _ = _doc(app_env / "portal", "Built an API.")
    with db.session() as s:
        s.get(Document, did).kind = "resume_portal"
    assert not profile_init.can_score_any()
    assert not profile_init.scoring_material()
    db.set_setting("persona", {"portal": "ubc"})
    assert profile_init.can_score_any()


def test_school_preference_changes_labels_without_changing_history(app_env):
    from datetime import datetime
    from autoapply import analytics, humanize, rules
    from autoapply.models import Application, Job
    from autoapply.say import say

    jid = _job("previous")
    with db.session() as s:
        job = s.get(Job, jid)
        job.ats, job.channel = "pdportal", "PD Portal"
        s.add(Application(job_id=jid, status="submitted", submitted_at=datetime.now()))
    db.set_setting("intake.enabled", True)
    db.set_setting("sources.pdportal", True)

    def snapshot():
        label = humanize.site("pdportal:ubc")["name"]
        texts = [r["text"] for r in rules.what_i_apply_to()]
        channels = analytics.applications(analytics.window())["by_channel"]
        assert len(channels) == 1 and channels[0]["label"] == label
        return label, texts, {k: v for k, v in channels[0].items() if k != "label"}

    db.set_setting("persona", {"portal": "ubc"})
    name, enabled, counts = snapshot()
    assert "PD Portal" in name
    assert say("server.rules.theSchoolPortalAnd") in enabled
    assert say("server.rules.theSchoolPortalIs") in enabled
    db.set_setting("persona", {"portal": ""})
    name, hidden, after = snapshot()
    assert name == say("server.humanize.archivedSource") and after == counts
    assert say("server.rules.manualOnly") in hidden
    assert say("server.rules.theSchoolPortalAnd") not in hidden
    assert say("server.rules.theSchoolPortalIs") not in hidden


def test_prefill_is_an_explicit_choice_and_letter_upload_keeps_its_purpose(browser_page, app_env):
    from autoapply import knowledge
    from autoapply.models import ProfileVersion

    page = browser_page
    profile = "## Identity & contact\n- Name: Synthetic Applicant\n"
    knowledge.DOCS["profile"].write_text(profile, encoding="utf8")
    with db.session() as s:
        s.add(ProfileVersion(doc="profile", content=profile, source="user", note="fixture"))
    page.goto("/settings/materials/cover")
    prefs = page.locator(".letter-prefs")
    prefs.locator("summary").click()
    name = prefs.locator('[data-pref="name"]')
    expect(name.locator("input")).to_have_value("")
    name.locator(".adopt").first.click()
    expect(name.locator("input")).to_have_value("Synthetic Applicant")
    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/api/settings")) as saved:
        page.locator(".page-head button.primary").click()
    assert saved.value.ok, saved.value.text()
    page.reload()
    prefs.locator("summary").click()
    expect(name.locator("input")).to_have_value("Synthetic Applicant")
    page.locator('a[href$="/files?kind=cl_template"]').first.click()
    path = app_env / "letter.tex"
    path.write_text(_SOURCE, encoding="utf8")
    doc = _upload(page, page, path)
    assert doc["kind"] == "cl_template"
    _choose_region(page, page.locator(".tex-project"), doc)
    assert page.request.get("/api/settings").json()["letter_preview"]["layout"] == "latex"

    # Identical sources may have different editable regions. Link the chosen version, not the newest copy.
    from autoapply import material_versions

    with db.session() as s:
        material_versions.update(s, s.get(Document, doc["id"]), {"default": True})
    second = page.request.post("/api/documents", multipart={"kind": "cl_template", "request_id": uuid4().hex,
        "file": {"name": "second.tex", "mimeType": "text/plain", "buffer": path.read_bytes()}})
    assert second.ok and second.json()["id"] != doc["id"]
    page.goto("/settings/materials/cover")
    expect(page.locator(f'a[href$="/files?open={doc["id"]}"]')).to_have_text("letter.tex")


def test_history_and_hidden_channel_survive_school_switch(browser_page, app_env):
    from datetime import datetime
    from autoapply import browser, material_versions
    from autoapply.models import Account, Todo
    from test_onboarding_journeys import _doc

    page = browser_page
    did, _, _ = _doc(app_env / "previous", "Built an API.")
    ordinary, _, _ = _doc(app_env / "restricted", "Built reports.")
    with db.session() as s:
        s.add(Account(tenant_key="pdportal:ubc", ats="pdportal", last_login_ok=datetime(2026, 3, 2)))
        s.add(Todo(kind="config", ref="config:pdportal-blocked", title="PD Portal"))
        s.add(Todo(kind="config", ref="config:other", title="Other"))
        s.add(Todo(kind="takeover", ref="account:pdportal:ubc", title="PD Portal",
                   payload={"tenant_key": "pdportal:ubc", "url": "https://example.invalid"}))
        s.get(Document, did).kind = "resume_portal"
        material_versions.ensure(s, s.get(Document, did), replace=True)
        material_versions.update(s, s.get(Document, ordinary), {"channels": ["portal"]})
    browser.write_state("pdportal:ubc", {"cookies": [{"name": "sid", "value": "fixture",
                        "domain": ".example.invalid", "path": "/"}], "origins": []})
    assert page.request.get("/api/accounts/sessions").json() == []
    page.goto("/accounts")
    history = page.locator("details.tech").filter(has_text="Sign-in history")
    history.locator("summary").click()
    expect(history.locator("p")).to_be_visible()
    expect(page.locator("body")).not_to_contain_text("pdportal:ubc")
    assert page.request.get("/api/overview").json()["open_todos"] == 1
    rows = page.request.get("/api/todos").json()
    assert [r["ref"] for r in rows if r["kind"] == "config"] == ["config:other"]
    assert "remembers" in next(r for r in rows if r["kind"] == "takeover")
    for route in ("/todos", "/home"):
        page.goto(route, wait_until="networkidle")
        assert not re.search("PD ?Portal", page.locator("body").inner_text(), re.I)
    page.goto(f"/files?open={did}")
    usage = page.locator(".fm-view .usage")
    usage.locator("summary").last.click()
    expect(usage.locator("a[download]")).to_have_count(2)
    expect(usage.locator("button")).to_be_visible()
    page.goto(f"/files?open={ordinary}")
    usage.locator("summary").first.click()
    expect(usage).to_contain_text("hidden channel")
    with page.expect_response(f"**/api/documents/{ordinary}") as result:
        usage.locator(".form-acts button").click()
    assert result.value.ok and result.value.json()["channels"] == ["portal"]
    _portal(page, True)
    assert page.request.get("/api/overview").json()["open_todos"] == 3
    assert [row["tenant_key"] for row in page.request.get("/api/accounts/sessions").json()] == ["pdportal:ubc"]


def test_reload_after_another_tab_changes_school(browser_page):
    page = browser_page
    page.goto("/settings/goals/profile")
    choice = page.locator(".school-choice")
    choice.locator("summary").click()
    toggle = choice.get_by_role("checkbox")
    expect(toggle).not_to_be_checked()
    meta = page.request.get("/api/persona").json()
    assert page.request.put("/api/persona", data={"expected_revision": meta["revision"],
        "request_id": uuid4().hex, "persona": {"portal": "ubc"}}).ok
    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/api/persona")) as stale:
        toggle.click()
    assert stale.value.status == 409
    choice.locator("..").locator(".callout.warn button").first.click()
    expect(toggle).to_be_checked()
    expect(toggle).to_be_enabled()


def test_school_disabled_while_other_sources_are_loading(app_env, monkeypatch):
    from autoapply import discover, employers, onboarding_fields
    from autoapply.sources import pdportal

    db.set_setting("persona", {"portal": "ubc"})
    onboarding_fields.set_scan(True)
    calls = []
    monkeypatch.setattr(pdportal, "scan", lambda: calls.append("scan") or [])
    monkeypatch.setattr(employers, "listing", lambda: [])
    discover.run(notify_user=False)
    assert calls == ["scan"]

    meta = onboarding_fields.editor(persona.get())

    def turn_off():
        persona.save({"persona": {"portal": ""}, "expected_revision": meta["revision"],
                      "request_id": uuid4().hex}, finish=False)
        return []

    monkeypatch.setattr(employers, "listing", turn_off)
    summary = discover.run(notify_user=False)
    assert calls == ["scan"] and "pdportal" not in summary["sources"]
    assert not db.get_setting("sources.pdportal")


def test_first_visit_is_guided_and_profile_opens_the_uploaded_source(browser_page, app_env):
    page = browser_page
    db.set_setting("onboarding.done", False)
    page.goto("/")
    expect(page.locator(".wiz-acts")).to_be_visible()
    page.locator(".wiz-acts .ghost").click()
    page.wait_for_url("**/home")
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/profile?tab=init")
    expect(page.locator("main")).to_contain_text("LaTeX")
    path = app_env / "layout.tex"
    path.write_text(_SOURCE, encoding="utf8")
    doc = _upload(page, page, path)
    page.locator(f'.init-files a[href$="/files?open={doc["id"]}"]').click()
    expect(page.locator(".tex-project")).to_contain_text("layout.tex")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
