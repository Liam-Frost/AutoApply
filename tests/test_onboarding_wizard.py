"""Exercise the built guide on the isolated UI server. No live service, employer or user data."""
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import ui_server
from autoapply import db, onboarding_fields


def test_wizard_rejects_missing_or_changed_version_and_invalid_suggestions(app_env, monkeypatch):
    from autoapply.api.main import app

    c = TestClient(app)
    meta = c.get("/api/persona").json()
    body = {"persona": {"stage": "student", "groups": [{"field": "software"}]}, "request_id": uuid4().hex}
    assert c.post("/api/persona/apply", json=body).status_code == 428
    body["expected_revision"] = meta["revision"]
    db.set_setting("intake.title_none", ["exclude"])
    assert c.post("/api/persona/apply", json=body).status_code == 409
    assert db.get_setting("intake.title_none") == ["exclude"]

    async def bad(*args):
        return "{}"

    monkeypatch.setattr(onboarding_fields, "_ask", bad)
    proposal = {**body, "service": meta["suggest_service"], "input_id": uuid4().hex}
    assert c.post("/api/persona/suggest", json=proposal).status_code == 503

    async def good(*args):
        return json.dumps({"groups": [{"field": "software", "title_role_any": ["developer"], "title_none": []}],
                           "scoring_md": "Only assess full descriptions", "examples": ["Developer Intern"]})

    monkeypatch.setattr(onboarding_fields, "_ask", good)
    result = c.post("/api/persona/suggest", json=proposal).json()
    assert result["input_id"] == proposal["input_id"] and result["groups"][0]["title_role_any"] == ["developer"]
    assert db.get_setting("intake.title_none") == ["exclude"] and not db.get_setting("persona")


@pytest.fixture
def wizard_browser(monkeypatch):
    # Do not leave a synchronous Playwright event loop attached to later suites.
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        monkeypatch.setattr(ui_server, "browser", lambda: browser)
        yield
        browser.close()


@pytest.mark.parametrize("lang,width,theme", [("en", 1280, "light"), ("zh", 1024, "dark"), ("fr", 1440, "light")])
def test_wizard_edit_continue_retry_and_exit_preview(lang, width, theme, wizard_browser):
    context = ui_server.context(width=width, height=820, lang=lang, theme=theme)
    page = context.new_page()
    page.set_default_timeout(9000)
    errors, actions, saved = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: actions.append(req.url) if req.method in ("PUT", "POST", "DELETE") else None)

    def persona(route):
        r = route.fetch()
        meta = r.json()
        meta.update(groups=[], legacy_group=False, search_terms=[], following=[], persona={"stage": "", "field": "", "countries": [], "targets": []})
        meta["rules"].update(title_any=[], title_none=[], title_role_any=[])
        route.fulfill(response=r, json=meta)

    def apply(route):
        saved.append(route.request.post_data_json)
        route.fulfill(json={"ok": True, "scan_started": False})

    page.route("**/api/persona", persona)
    page.route("**/api/persona/apply", apply)
    page.route("**/api/sources/try-rules", lambda route: route.fulfill(status=500, json={"detail": "fixture"}), times=1)
    page.add_init_script("""
      const original = window.fetch
      window.fetch = async (url, options) => {
        if (!String(url).endsWith('/persona/suggest')) return original(url, options)
        window.requests = (window.requests || 0) + 1
        if (window.requests === 2) return new Response('{}', {status: 500})
        if (window.requests === 3) return new Response('{}')
        return new Promise(resolve => {
          let body = JSON.parse(options.body)
          window.deliver = () => resolve(new Response(JSON.stringify({
            input_id: body.input_id, scoring_md: 'Proposed',
            groups: body.persona.groups.map(g => ({id: g.id, title_role_any:['proposal'], title_none:['exclude']}))
          })))
        })
      }
    """)
    try:
        page.goto("/welcome")
        wiz = page.locator(".wiz")
        page.locator(".wiz-acts .primary").click()
        wiz.locator(".row .primary").last.click()
        wiz.locator(".wiz-opts button").first.click()
        for field in ["software", "business"]:
            wiz.locator(f'input[value="{field}"]').check()
        wiz.locator("button.primary").last.click()
        wiz.locator("button.primary").last.click()
        included = wiz.locator('[data-field="software"] [data-rule="title_role_any"]')
        excluded = wiz.locator('[data-field="software"] [data-rule="title_none"]')
        included.wait_for()
        assert "software" in included.input_value() and "finance" in excluded.input_value()
        buttons = wiz.locator('.field > button:not(.ghost)')
        buttons.first.click()
        page.wait_for_function("window.requests === 1")
        included.fill("my edit")
        excluded.fill("")
        page.evaluate("window.deliver()")
        wiz.locator('[data-field="software"] .callout').first.wait_for()
        assert included.input_value() == "my edit" and excluded.input_value() == ""
        for count in [2, 3]:
            buttons.first.click()
            page.wait_for_function("n => window.requests === n", arg=count)
            wiz.locator('[role="alert"]').first.wait_for()
        buttons.first.click()
        page.wait_for_function("window.requests === 4")
        buttons.last.click()
        wiz.locator('.field span[role="alert"]').wait_for()
        buttons.last.click()
        wiz.locator(".field .t-secondary").first.wait_for()
        wiz.locator("button.primary").last.click()
        wiz.locator("#onb-search").wait_for()
        page.evaluate("window.deliver()")
        wiz.locator(".row.mt-3 button").first.click()
        assert included.input_value() == "my edit" and excluded.input_value() == ""
        assert not wiz.locator('[data-field="software"] .callout').count()
        wiz.locator("button.primary").last.click()
        wiz.locator("#onb-search").fill("intern")
        wiz.locator("button.primary").last.click()
        wiz.locator('input[name="onboarding-web"][value="approve"]').wait_for()
        assert wiz.locator('input[name="onboarding-scan"][value="off"]').is_checked()
        wiz.locator("button.primary").last.click()
        preview = wiz.locator(".preview")
        preview.locator("textarea").fill("Reporting and SQL skills. https://example.invalid/open")
        preview.locator("input[type=radio]").first.check()
        preview.locator("button.primary").click()
        preview.locator("details").wait_for()
        assert saved[0]["scan"] is False and len(saved[0]["persona"]["groups"]) == 2
        assert saved[0]["persona"]["groups"][0]["title_none"] == []
        assert saved[0]["settings"]["sources.search_terms"] == ["intern"]
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        preview.locator(".row button").last.click()
        page.wait_for_url("**/home")
        assert not [url for url in actions if any(part in url for part in ("/api/tasks", "/api/jobs", "/api/consents", "/api/mail"))]
        assert not errors
    finally:
        context.close()
