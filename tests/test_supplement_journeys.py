"""Headless local UI with the production API, no scheduler or external traffic."""
from autoapply import db, material_versions
from autoapply.models import Document, Task
from test_agent_work import agent  # noqa: F401
from test_onboarding_journeys import _pdf, browser_page  # noqa: F401
from test_supplements import start


def test_three_entries_one_checklist(browser_page, agent, tmp_path):
    page = browser_page
    page.set_default_timeout(7000)
    agent.ends.append({"outcome": "ready", "record": {"asked": [{"question": "Proof of enrollment (PDF)"}]}})
    aid = start(agent, "")
    page.goto(f"/applications/{aid}#record")
    page.get_by_text("Treat as a document request", exact=True).press("Enter")
    panel = page.locator(".supplement-panel")
    panel.locator("form button.primary").click()
    panel.locator(".request").wait_for()
    assert "Generate with the agent" not in panel.inner_text()
    page.goto("/todos")
    page.get_by_role("link", name="Add documents", exact=True).first.click()
    panel.locator(".request").wait_for()
    assert f"/applications/{aid}#materials" in page.url
    path = tmp_path / "Enrollment.pdf"
    _pdf(path)
    with db.session() as s:
        doc = Document(name=path.name, kind="other", path=str(path))
        s.add(doc)
        material_versions.ensure(s, doc)
    page.goto("/files")
    page.locator(".mat-item").filter(has_text=path.name).first.click()
    page.locator('a[href*="item="]').filter(has_text="Proof of enrollment").click()
    panel.get_by_text("Use Enrollment.pdf for this request").click()
    panel.get_by_text("Selected", exact=True).wait_for()
    for lang, width in (("zh", 390), ("fr", 390), ("en", 1200)):
        page.evaluate("lang => localStorage.setItem('lang', lang)", lang)
        page.emulate_media(color_scheme="dark" if lang == "fr" else "light")
        page.set_viewport_size({"width": width, "height": 850})
        page.reload()
        panel.locator(".request a").wait_for()
        assert panel.locator(".request").count() == 1
        assert panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    panel.get_by_text("Ask the agent to continue", exact=True).press("Enter")
    panel.get_by_text("The agent has been asked", exact=False).wait_for()
    with db.session() as s:
        assert s.query(Task).filter_by(kind="apply", status="queued").one().payload["review_only"]


def test_local_upload_and_generate_in_place(browser_page, agent, tmp_path, monkeypatch):
    from autoapply import tasks
    from autoapply.api import supplements
    from test_supplements import fake_writer
    written = fake_writer(monkeypatch)
    page = browser_page
    aid = start(agent)
    page.goto(f"/applications/{aid}#materials")
    panel = page.locator(".supplement-panel")
    proof, history = (panel.locator(".request").nth(n) for n in range(2))
    path = tmp_path / "Proof.pdf"
    _pdf(path)
    proof.locator('input[type=file]').set_input_files(path)
    proof.get_by_text("Selected", exact=True).wait_for()
    history.get_by_text("Generate with the agent").click()
    history.locator("textarea").fill("Built SQL reports and tested API integrations.")
    history.locator(".composer input[type=checkbox]").last.check()
    history.get_by_text("Create PDF preview").click()
    history.locator('[role=status]').wait_for()
    from concurrent.futures import ThreadPoolExecutor
    # Run work on a worker thread, outside the browser client's event loop.
    with ThreadPoolExecutor(max_workers=1) as worker:
        assert worker.submit(tasks.drain).result() == 1
    history.get_by_text("Open to review").wait_for()
    assert any(keys == {"title", "text"} and "Built SQL reports and tested API integrations." in prompt for keys, prompt in written)
    history.locator(".pdf-pages canvas").first.wait_for()
    assert panel.get_by_text("Ask the agent to continue").is_disabled()
    history.get_by_text("Use this version").click()
    history.get_by_text("Selected", exact=True).wait_for()
    assert panel.get_by_text("Ask the agent to continue").is_enabled()
    assert supplements.get(aid)["phase"] == "waiting"
    assert len(agent.seen) == 1      # (the run that asked for the documents; nothing runs again until the applicant says so)


def test_browser_to_verified_file_without_submitting(browser_page, agent, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from autoapply import tasks
    from autoapply.api import supplements
    from test_supplements import offline_worker

    page = browser_page
    aid = start(agent, "Proof of enrollment")
    page.goto("/todos")
    page.get_by_role("link", name="Add documents", exact=True).first.click()
    panel = page.locator(".supplement-panel")
    path = tmp_path / "Enrollment.pdf"
    _pdf(path)
    panel.locator("input[type=file]").set_input_files(path)
    panel.get_by_text("Selected", exact=True).wait_for()
    for width, lang, scheme in [(1440, "en", "light"), (1024, "zh", "dark"), (390, "fr", "light"), (1024, "en", "dark")]:
        page.set_viewport_size({"width": width, "height": 880})
        page.evaluate("v => localStorage.setItem('lang', v)", lang)
        page.emulate_media(color_scheme=scheme)
        page.reload()
        panel.locator(".request a").wait_for()
        assert panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        if width > 390:
            panel.screenshot(path=tmp_path / f"check-{width}-{lang}.png")
    panel.get_by_text("Ask the agent to continue", exact=True).press("Enter")
    panel.get_by_text("The agent has been asked", exact=False).wait_for()
    seen = offline_worker(monkeypatch, "", path.name, path.read_bytes())
    with ThreadPoolExecutor(max_workers=1) as worker:
        assert worker.submit(tasks.drain).result() == 1
    assert seen == [False]
    panel.get_by_text("Documents checked. Review the application.", exact=True).wait_for()
    assert supplements.get(aid)["items"][0]["evidence"] == "site"
