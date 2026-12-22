"""Exercise the real queue and review snapshots with synthetic applications."""
from pathlib import Path
from uuid import uuid4

import pytest

from autoapply import db, delivery_review, drafts, tasks
from autoapply.api import supplements as api
from autoapply.agent.run import apply as browser_apply
from autoapply.models import Application, Document, Job, Task, Todo
from test_agent_work import agent  # noqa: F401
from test_onboarding_journeys import _pdf


def start(agent, docs="Proof of Co-op enrollment, Work History (if applicable)", channel="", policy="approve"):
    """The posting asks for documents the library does not hold: the run starts, fills what it can and asks for them at
    the form (request_document) - which puts them on the application's sheet."""
    from autoapply import supplements

    db.set_setting("submit.policy", policy)
    with db.session() as s:
        job = s.get(Job, agent.job)
        job.docs_required, job.channel = docs, channel
        asked = supplements.posting_items(job)
    if asked:
        agent.ends.insert(0, {"outcome": "ready", "record": {"summary": "Filled; documents missing.", "supplements": asked, "asked": []}})
    tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job})
    assert tasks.drain() == 1
    with db.session() as s:
        app = s.get(Job, agent.job).application
        assert app.status == "needs_input"
        return app.id


def command(aid, action, **kwargs):
    return api.Command(action=action, request_id=uuid4().hex, expected_revision=api.get(aid)["revision"], **kwargs)


def do(aid, action, **kwargs):
    return api.apply(aid, command(aid, action, **kwargs))


def choose(aid, tmp_path, item, library=False):
    path = tmp_path / "Proof.pdf"
    _pdf(path)
    return api.apply(aid, command(aid, "choose", item=item), (path.name, path.read_bytes(), library))


def fake_writer(monkeypatch):
    """The model that writes a requested document (supplement_build.write), and its check. Anything else: no model."""
    from autoapply import llm

    calls = []

    def model(prompt, schema, **kwargs):
        keys = set(schema["properties"])
        calls.append((keys, prompt))
        if keys == {"title", "text"}:
            return {"title": "Work History" if "history" in prompt.lower() else "Document",
                    "text": "Example Labs - Data Intern (2026)\n- Built SQL reports from the applicant's material."}
        if keys == {"unsupported_claims", "missing"}:
            return {"unsupported_claims": ["Example doubt."], "missing": []}
        raise llm.LLMUnavailable("no model in tests")

    monkeypatch.setattr(llm, "json", model)
    return calls


@pytest.fixture(autouse=True)
def writer(monkeypatch):
    return fake_writer(monkeypatch)


@pytest.fixture(autouse=True)
def recorded_uploads(agent, monkeypatch):
    # The general agent fixture predates the per-run source map. Mirror run.apply.
    from autoapply.agent import run
    stub = run.apply

    def finish(page, posting, applicant, *args, **kwargs):
        result = stub(page, posting, applicant, *args, **kwargs)
        result.used_files = dict(applicant.files)
        return result

    monkeypatch.setattr(run, "apply", finish)


def test_posting_to_exact_version_once(agent, tmp_path):
    aid = start(agent)
    a, h = api.get(aid)["items"]
    assert (a["kind"], h["kind"], h["level"]) == ("proof", "history", "conditional")
    with pytest.raises(delivery_review.Conflict):
        do(aid, "generate", item=a["id"], confirmed=True, text="Invalid")
    stale = command(aid, "skip", item=h["id"], confirmed=True)
    chosen = choose(aid, tmp_path, a["id"])["items"][0]["choice"]
    with pytest.raises(delivery_review.Conflict):
        api.apply(aid, stale)
    with db.session() as s:
        assert s.get(Document, chosen["document_id"]).job_id == agent.job
        assert s.query(Todo).filter_by(kind="answer", status="open").one().payload["supplements"]
    do(aid, "skip", item=h["id"], confirmed=True)
    click = command(aid, "continue")
    assert api.apply(aid, click)["phase"] == api.apply(aid, click)["phase"] == "queued"
    agent.ends.append({"outcome": "ready", "record": {"mode": "prepare", "files": [{"file": "Proof.pdf", "field": "Proof"}],
                       "supplement_evidence": {a["id"]: "site"}}})
    assert tasks.drain() == 1
    assert agent.seen[-1]["mode"] == "prepare"
    assert Path(agent.seen[-1]["files"]["Proof.pdf"]).read_bytes() == (tmp_path / "Proof.pdf").read_bytes()
    assert api.get(aid)["phase"] == "prepared"
    with db.session() as s:
        app = s.get(Application, aid)
        assert app.status == "draft_ready"
        assert delivery_review.current(s, app.drafts[-1]).items_json[0]["version_id"] == chosen["version_id"]


def test_generated_preview_requires_selection(agent, writer):
    aid = start(agent, "Work History")
    item = api.get(aid)["items"][0]["id"]
    do(aid, "generate", item=item, confirmed=True, text="Built SQL reports.")
    assert tasks.drain() == 1
    # the agent wrote it: the owner's words are an instruction in the prompt, the check's doubts stay with the document
    wrote = [prompt for keys, prompt in writer if keys == {"title", "text"}]
    assert len(wrote) == 1 and "Built SQL reports." in wrote[0] and "<profile>" in wrote[0] and "<job>" in wrote[0]
    assert api.get(aid)["items"][0]["doubts"] == ["unsupported: Example doubt."]
    preview = api.get(aid)["items"][0]["preview"]
    with pytest.raises(delivery_review.Conflict):
        do(aid, "continue")
    assert do(aid, "choose", item=item, version_id=preview["version_id"])["items"][0]["choice"] == preview


def test_library_selection_revalidates_on_handoff_and_recovers_card(agent, tmp_path):
    from autoapply import chain
    aid = start(agent, "Proof of enrollment")
    item = api.get(aid)["items"][0]
    chosen = choose(aid, tmp_path, item["id"], True)["items"][0]["choice"]
    with db.session() as s:
        s.query(Todo).filter_by(kind="answer").one().status = "done"
        s.get(Document, chosen["document_id"]).active = 0
    chain.mend(settled=agent.job)
    with db.session() as s:
        assert s.query(Todo).filter_by(kind="answer", status="open").one().payload["application_id"] == aid
        assert s.get(Application, aid).status == "needs_input"
    with pytest.raises(delivery_review.Conflict):
        do(aid, "continue")


def test_mixed_old_questions_never_resume_on_last_answer(agent):
    agent.ends.append({"outcome": "ready", "record": {"asked": [{"question": "Proof of enrollment"},
                                                                 {"question": "Start date"}]}})
    aid = start(agent, "")
    first, second = api.get(aid)["questions"]
    sheet = do(aid, "convert", question=first["id"])
    assert sheet["items"][0]["kind"] == "proof"
    with db.session() as s:
        did = s.get(Application, aid).drafts[-1].id
    drafts.edit_answer(did, second["id"], "2027-06-01")
    assert not api.get(aid)["questions"]
    with db.session() as s:
        assert not s.query(Task).filter_by(status="queued").count()
        assert s.get(Application, aid).status == "needs_input"
    with pytest.raises(delivery_review.Conflict):
        drafts.approve(did)


def test_late_generator_cannot_overwrite_user_selection(agent, tmp_path):
    aid = start(agent, "Work history")
    key = api.get(aid)["items"][0]["id"]
    do(aid, "generate", item=key, confirmed=True, text="Maintained build scripts.")
    choice = choose(aid, tmp_path, key)["items"][0]["choice"]
    assert tasks.drain() == 1
    item = api.get(aid)["items"][0]
    assert "preview" not in item and item["choice"] == choice


def test_mail_only_builds_a_reviewable_draft(agent, tmp_path):
    from autoapply import outbox
    from autoapply.models import Outgoing, MaterialVersion

    aid = start(agent, "Proof of enrollment", "email")
    item = api.get(aid)["items"][0]
    chosen = choose(aid, tmp_path, item["id"])["items"][0]["choice"]
    do(aid, "continue")
    with db.session() as s:
        path = s.get(MaterialVersion, chosen["version_id"]).storage_key
    def compose(files):
        return outbox.compose(aid, kind="application", to="test@example.invalid", subject="Example", body="Attached.", attachments=files)
    oid = compose([{"name": chosen["name"], "path": path}])
    assert api.get(aid)["items"][0]["evidence"] == "mail"
    with db.session() as s:
        row = s.get(Outgoing, oid)
        assert row.status == "draft"
        assert delivery_review.current(s, row).items_json[0]["version_id"] == chosen["version_id"]


def test_portal_library_is_not_the_application_package(agent, tmp_path):
    aid = start(agent, "Proof of enrollment", "PD Portal")
    item = api.get(aid)["items"][0]
    choose(aid, tmp_path, item["id"])
    do(aid, "continue")
    agent.ends.append({"outcome": "ready", "record": {"mode": "prepare", "files": [{"file": "Proof.pdf"}],
                       "supplement_evidence": {item["id"]: "library"}}})
    tasks.drain()
    sheet = api.get(aid)
    # what the browser showed is kept with the document (a library row, not yet the package): a note on the record,
    # not a stop - the run's record is ready for the applicant
    assert sheet["phase"] == "prepared" and sheet["items"][0]["evidence"] == "library"
    with db.session() as s:
        assert s.get(Application, aid).status == "draft_ready"


def test_local_portal_upload_and_package_readback(agent, tmp_path):
    from playwright.sync_api import sync_playwright
    from autoapply.agent import run
    from autoapply.agent.hands import Hands
    from autoapply.models import MaterialVersion

    aid = start(agent, "Proof of enrollment", "PD Portal")
    key = api.get(aid)["items"][0]["id"]
    selected = choose(aid, tmp_path, key)["items"][0]
    with db.session() as s:
        path = s.get(MaterialVersion, selected["choice"]["version_id"]).storage_key
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(offline=True)
        from urllib.parse import quote
        page.goto("data:text/html," + quote("""<form><fieldset>
        <label for="proof">Proof of enrollment</label><input type=file id=proof required accept=".pdf">
        <output id=library></output></fieldset><label for="history">Work History</label><input type=file id=history>
        <section id=package>Application package a1 <div id=row></div></section></form>
        <script>proof.onchange = () => library.innerText = proof.files[0].name</script>"""))
        hands = Hands(page, files={"Proof.pdf": path})
        hands.snapshot_upload = lambda path, alias="": run.snapshot_upload(tmp_path, path, alias)
        hands.supplement_targets = {"Proof.pdf": [selected]}
        hands.package_id = "a1"
        desk = run.Desk(tmp_path, hands, site="synthetic", mode="prepare", job_id=agent.job)
        hands.upload("Proof.pdf", selector="#proof")
        assert page.evaluate("() => proof.files[0].size") == Path(path).stat().st_size
        desk.verify_attachment("Proof.pdf", "#library")
        assert desk.supplement_evidence[key] == "library"
        page.evaluate("() => row.innerText = library.innerText")
        desk.verify_attachment("Proof.pdf", "#row", "#package")
        assert desk.supplement_evidence[key] == "package"
        desk.request_document("#history")
        assert desk.supplements[0]["kind"] == "history"
        assert not desk.asked
        browser.close()


def test_portfolio_originals_and_link_are_distinct(agent, tmp_path):
    from autoapply import material_versions
    from autoapply.models import MaterialVersion
    from pypdf import PdfReader
    aid = start(agent, "Portfolio, Portfolio URL")
    portfolio, url = api.get(aid)["items"]
    assert url["kind"] == "link"
    with pytest.raises(delivery_review.Conflict):
        do(aid, "link", item=url["id"], text="file:///invalid")
    do(aid, "link", item=url["id"], text="https://example.invalid/work")
    originals = []
    for idx in range(2):
        path = tmp_path / f"Original-{idx}.pdf"
        _pdf(path)
        with db.session() as s:
            doc = Document(name=path.name, path=str(path), kind="other")
            s.add(doc)
            originals.append(material_versions.ensure(s, doc).id)
    do(aid, "generate", item=portfolio["id"], originals=originals, confirmed=True)
    tasks.drain()
    preview = api.get(aid)["items"][0]["preview"]
    with db.session() as s:
        pages = PdfReader(s.get(MaterialVersion, preview["version_id"]).storage_key).pages
        assert len(pages) == 3 and "Original-0.pdf" in pages[0].extract_text()
    do(aid, "choose", item=portfolio["id"], version_id=preview["version_id"])
    with db.session() as s:
        v = s.get(MaterialVersion, originals[0])
        Path(v.storage_key).write_bytes(b"changed source")
    with pytest.raises(delivery_review.Conflict):
        do(aid, "continue")


def test_rejected_file_leaves_no_library_entry(agent):
    from autoapply import config
    aid = start(agent, "Proof of enrollment PDF")
    key = api.get(aid)["items"][0]["id"]
    with pytest.raises(delivery_review.Conflict):
        api.apply(aid, command(aid, "choose", item=key), ("Invalid.pdf", b"not a pdf", True))
    assert not list(config.FILES.rglob("Invalid.pdf"))
    assert not list((config.DATA / "material-versions").rglob("Invalid.pdf"))
    with db.session() as s:
        assert not s.query(Document).count()


@pytest.mark.parametrize("label", ["Transcript", "成绩单", "Letter of reference", "Work history certificate"])
def test_issuer_documents_are_never_authored(agent, tmp_path, label):
    from autoapply import material_versions

    aid = start(agent, label)
    item = api.get(aid)["items"][0]
    assert item["kind"] == "official"
    with pytest.raises(delivery_review.Conflict):
        do(aid, "generate", item=item["id"], text="Invented", confirmed=True)
    path = tmp_path / "Generated.pdf"
    _pdf(path)
    with db.session() as s:
        doc = Document(name=path.name, path=str(path), kind="other", meta={"generated": True})
        s.add(doc)
        vid = material_versions.ensure(s, doc).id
    with pytest.raises(delivery_review.Conflict):
        do(aid, "choose", item=item["id"], version_id=vid)
    # A document of another kind (a statement, a supporting document) is written by the agent like a work history.
    unknown = do(aid, "add", label="Supporting document")["items"][-1]
    assert unknown["kind"] == "other"
    assert next(i for i in do(aid, "generate", item=unknown["id"], text="", confirmed=True)["items"]
                if i["id"] == unknown["id"])["building"]


def test_an_empty_instruction_still_yields_a_written_document(agent, writer):
    from pypdf import PdfReader
    from autoapply.models import MaterialVersion

    aid = start(agent, "Work History")
    item = api.get(aid)["items"][0]["id"]
    do(aid, "generate", item=item, confirmed=True)
    assert tasks.drain() == 1
    wrote = [prompt for keys, prompt in writer if keys == {"title", "text"}]
    assert len(wrote) == 1 and "(none: write the complete document from the material)" in wrote[0]
    assert any(keys == {"unsupported_claims", "missing"} for keys, _ in writer)      # the second pass ran
    preview = api.get(aid)["items"][0]["preview"]
    with db.session() as s:
        text = PdfReader(s.get(MaterialVersion, preview["version_id"]).storage_key).pages[0].extract_text()
    assert "Work History" in text and "Built SQL reports from the applicant" in text


def test_returned_draft_restarts_with_the_chosen_document(agent, tmp_path):
    aid = start(agent, "Proof of enrollment")
    item = api.get(aid)["items"][0]
    choose(aid, tmp_path, item["id"])
    with db.session() as s:
        old = s.get(Application, aid).drafts[-1].id
    drafts.reject(old)
    assert not api.matches(1)
    # Worked again after the record was sent back: the run starts (no stop before it) and is given the document the
    # applicant chose; the record it reports stands.
    agent.ends.append({"outcome": "ready", "record": {"summary": "Filled.", "files": [{"file": "Proof.pdf", "field": "Proof of enrollment"}]}})
    tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job}, dedupe=False)
    assert tasks.drain() == 1
    assert len(agent.seen) == 2 and "Proof.pdf" in agent.seen[-1]["files"]
    sheet = api.get(aid)
    assert not sheet["locked"] and sheet["phase"] == "prepared"
    with db.session() as s:
        assert s.get(Application, aid).drafts[-1].id != old


def test_preparation_preserves_instructions_and_selected_plan(agent, tmp_path):
    from test_onboarding_approval import _selected_plan

    from autoapply import supplements

    db.set_setting("submit.policy", "approve")
    with db.session() as s:
        s.get(Job, agent.job).docs_required = "Proof of enrollment"
        asked = supplements.posting_items(s.get(Job, agent.job))
    note = "Use the shorter example."
    agent.ends.append({"outcome": "ready", "record": {"supplements": asked, "asked": []}})
    tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job, "instructions": note})
    assert tasks.drain() == 1
    with db.session() as s:
        aid = s.get(Job, agent.job).application.id
    plan = _selected_plan(agent, tmp_path)
    key = api.get(aid)["items"][0]["id"]
    choose(aid, tmp_path, key)
    do(aid, "continue", input_id=plan)
    with db.session() as s:
        assert s.query(Task).filter_by(status="queued", kind="apply").one().payload["input_id"] == plan
    agent.ends.append({"outcome": "ready", "record": {}})
    tasks.drain()
    assert note in agent.seen[-1]["answers"].values()
    assert "selected.docx" in agent.seen[-1]["files"] and "default.docx" not in agent.seen[-1]["files"]


def test_explicit_file_wins_over_library_name(agent, tmp_path):
    from autoapply import supplements
    from autoapply.agent.brief import Applicant
    aid = start(agent, "Proof of enrollment")
    key = api.get(aid)["items"][0]["id"]
    item = choose(aid, tmp_path, key)["items"][0]
    applicant = Applicant()
    applicant.files["Proof.pdf"] = "other-document"
    with db.session() as s:
        supplements.supply(s, s.get(Application, aid), [item], applicant, {})
    assert Path(applicant.files["Proof.pdf"]).read_bytes() == (tmp_path / "Proof.pdf").read_bytes()


def test_revoked_history_cannot_be_reused_by_dropping_sources(agent, monkeypatch):
    from autoapply import supplements
    facts = [{"id": 17, "text": "Wrote tests."}]
    monkeypatch.setattr(supplements, "history", lambda *args: facts)
    aid = start(agent, "Work history")
    key = api.get(aid)["items"][0]["id"]
    do(aid, "generate", item=key, confirmed=True, sources=[17], text="Wrote tests.")
    tasks.drain()
    facts.clear()
    with pytest.raises(delivery_review.Conflict):
        do(aid, "generate", item=key, confirmed=True, sources=[], text="Wrote tests.")


def test_history_references_saved_before_the_upgrade_still_hold(agent, monkeypatch):
    """Before the upgrade a work-history reference was the confirmed item's revision id (an integer); the items are now
    named by their own key. A generation queued and a document written before the upgrade keep working."""
    from autoapply import supplements
    from autoapply.models import FactRevision, SupplementSheet

    monkeypatch.setattr(supplements, "history", lambda *args: [{"id": "exp-lantern", "source": "profile", "text": "Wrote tests."}])
    with db.session() as s:
        evidence = {"kind": "history", "title": "Lantern Works - Intern", "bullets": ["Wrote tests."], "ranges": [],
                    "source_kind": "profile", "source_ref": "", "group": "g-lantern"}
        rev = FactRevision(fact_key="exp-lantern", revision=1, project_key="exp-lantern", source_kind="profile",
                           evidence_json=evidence, permitted_scope="applications")
        s.add(rev)
        s.flush()
        old_id = rev.id
    aid = start(agent, "Work history")
    key = api.get(aid)["items"][0]["id"]
    do(aid, "generate", item=key, confirmed=True, sources=["exp-lantern"], text="Wrote tests.")
    with db.session() as s:     # the queued generation as it was stored before the upgrade
        sheet = s.get(SupplementSheet, aid)
        items = [dict(i) for i in sheet.items]
        items[0]["recipe"] = {**items[0]["recipe"], "history": [old_id]}
        sheet.items = items
    assert tasks.drain() == 1
    item = api.get(aid)["items"][0]
    assert item.get("preview"), item
    with db.session() as s:     # and the document as it was written before the upgrade
        doc = s.get(Document, item["preview"]["document_id"])
        doc.meta = {**doc.meta, "history_refs": [old_id]}
    assert do(aid, "choose", item=key, version_id=item["preview"]["version_id"])["items"][0]["choice"] == item["preview"]


def offline_worker(monkeypatch, channel, name, expected, *, resume=False):
    """Use real application work, tools and snapshots. Only the model and remote pages are simulated."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    from playwright.sync_api import sync_playwright
    from autoapply import browser
    from autoapply.agent import run

    seen = []
    @contextmanager
    def opened(*args, **kwargs):
        with sync_playwright() as pw:
            chrome = pw.chromium.launch(headless=True)
            page = chrome.new_page(offline=True)
            html = """<form onsubmit="window.sent=true;return false">
              <label for="proof">Proof of enrollment</label><input type="file" id="proof">
              <output id="library" data-document-id="v1"></output>
              <section id="package">Application package a1
                <div id="row" data-document-id="v1"><input type="checkbox">Proof of enrollment <span></span></div>
              </section><button>Submit</button></form>
              <script>proof.onchange = () => library.innerText = proof.files[0].name</script>"""
            page.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html", body=html))
            try:
                yield page
            finally:
                chrome.close()

    def act(goal, tools, **kwargs):
        invoke = {t.name: t.fn for t in tools}
        page = kwargs["on_step"].__self__.hands.page
        if channel == "email":
            invoke["email_application"](to="test@example.invalid", subject="Example", body="Attached.", files=[name])
        else:
            if not resume:
                invoke["upload"](file=name, selector="#proof")
                assert bytes(page.evaluate("async () => [...new Uint8Array(await proof.files[0].arrayBuffer())]")) == expected
                invoke["verify_attachment"](file=name, selector="#library")
                if channel == "PD Portal":
                    page.locator("#row span").evaluate("(e, name) => e.innerText=name", name)
                    nested = invoke["verify_attachment"](file=name, selector="#row span", package_selector="#package")
                    assert "Library only" in nested
            else:
                page.locator("#row span").evaluate("(e, name) => e.innerText=name", name)
                assert page.evaluate("() => proof.files.length") == 0
                verify = lambda: invoke["verify_attachment"](file=name, selector="#row", package_selector="#package")
                assert "Library only" in verify()
                page.locator("#row input").check()
                assert "Recorded" in verify()
            invoke["report"](outcome="ready", summary="Prepared", files=[{"file": name, "field": "Proof of enrollment"}])
        seen.append(page.evaluate("() => !!window.sent"))
        return SimpleNamespace(stopped="end_turn", steps=[], final_text="", budget={})

    monkeypatch.setattr(browser, "open_page", opened)
    monkeypatch.setattr(browser, "save_state", lambda *args: None)
    monkeypatch.setattr(run, "apply", browser_apply)
    monkeypatch.setattr(run.llm, "agent", act)
    db.set_setting("agent.keep_window_minutes", 0)
    return seen


@pytest.mark.parametrize(("channel", "resume"), [("", False), ("PD Portal", False), ("PD Portal", True), ("email", False)])
def test_worker_handoff_against_offline_destination(agent, tmp_path, monkeypatch, channel, resume):
    from autoapply.models import Outgoing

    aid = start(agent, "Proof of enrollment", channel)
    key = api.get(aid)["items"][0]["id"]
    choice = choose(aid, tmp_path, key)["items"][0]["choice"]
    expected = (tmp_path / "Proof.pdf").read_bytes()
    for again in ([False, True] if resume else [False]):      # (resume: a second run reads back what the first uploaded)
        seen = offline_worker(monkeypatch, channel, choice["name"], expected, resume=again)
        do(aid, "continue")
        assert tasks.drain() == 1
        with db.session() as s:
            task = s.query(Task).filter_by(kind="apply").order_by(Task.id.desc()).first()
            assert seen == [False], vars(task)
    if channel == "PD Portal" and resume:
        assert api.get(aid)["items"][0]["evidence"] == "package"
    elif channel == "PD Portal":
        # read back in the portal's library only: kept with the document as what the browser showed (a note for
        # the applicant), not a stop that needs another round (the package read-back: offline_worker resume=True)
        assert api.get(aid)["items"][0]["evidence"] == "library"
    assert api.get(aid)["phase"] == "prepared"
    with db.session() as s:
        app = s.get(Application, aid)
        assert app.status != "submitted"
        record = s.query(Outgoing).one() if channel == "email" else app.drafts[-1]
        if channel == "email":
            assert record.status == "draft"
        manifest = delivery_review.current(s, record)
        assert manifest.items_json[0]["version_id"] == choice["version_id"]
        assert delivery_review.data(s, manifest.items_json[0]) == expected


def test_same_category_slot_and_fresh_evidence_before_send(agent, tmp_path):
    from playwright.sync_api import sync_playwright
    from autoapply import supplements
    from autoapply.agent import run
    from autoapply.agent.hands import Hands
    from autoapply.agent.brief import Applicant

    aid = start(agent, "Reference letter, Certificate")
    letter, cert = api.get(aid)["items"]
    chosen = choose(aid, tmp_path, letter["id"])
    data = (tmp_path / "Proof.pdf").read_bytes()
    chosen = api.apply(aid, command(aid, "choose", item=cert["id"]), ("Certificate.pdf", data, False))
    applicant = Applicant()
    with db.session() as s:
        supplements.supply(s, s.get(Application, aid), chosen["items"], applicant, {})
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(offline=True)
        page.set_content("""<label for="ref">Reference letter</label><input type=file id=ref>
            <label for="cert">Certificate</label><input type=file id=cert>
            <div id="bad">Certificate Proof.pdf</div>
            <div id="ok" data-document-id="a">Reference letter Proof.pdf</div>
            <div id="second">Certificate Certificate.pdf</div>""")
        hands = Hands(page, files=applicant.files)
        hands.supplement_targets, hands.package_id = applicant.supplement_targets, None
        desk = run.Desk(tmp_path, hands, site="synthetic", mode="send", job_id=agent.job)
        with pytest.raises(ValueError):
            hands.upload("Proof.pdf", selector="#cert")
        assert not page.locator("#cert").evaluate("e => e.files.length")
        hands.upload("Proof.pdf", selector="#ref")
        hands.upload("Certificate.pdf", selector="#cert")
        assert "Unverified" in desk.verify_attachment("Proof.pdf", "#bad")
        desk.verify_attachment("Proof.pdf", "#ok")
        # a row that keeps an empty, hidden place for a message it may show is not a row with an error ...
        page.locator("#second").evaluate("e => e.insertAdjacentHTML('beforeend', '<span role=alert hidden></span><span class=error></span>')")
        # ... and one whose own box is not ticked lists the file without attaching it
        page.locator("#second").evaluate("e => e.insertAdjacentHTML('afterbegin', '<input type=checkbox id=tick>')")
        assert "not selected" in desk.verify_attachment("Certificate.pdf", "#second")
        assert cert["id"] not in desk.supplement_evidence
        page.locator("#tick").check()
        desk.verify_attachment("Certificate.pdf", "#second")
        assert desk._attachments_ready()
        # the file's line inside the entry that is ticked: the box is the entry's, outside the line named
        page.locator("#second").evaluate("""e => e.insertAdjacentHTML('afterend',
            '<ul><li id=outer><input type=checkbox id=around><ul><li id=inner>Certificate Certificate.pdf</li></ul></li></ul>')""")
        assert "not selected" in desk.verify_attachment("Certificate.pdf", "#inner")
        page.locator("#around").check()
        assert "Unverified" not in desk.verify_attachment("Certificate.pdf", "#inner")
        # a failed upload shown as a sign with no words is an error the row shows
        page.locator("#inner").evaluate("e => e.insertAdjacentHTML('beforeend', '<span role=alert id=sign style=\"display:inline-block\"><svg width=12 height=12></svg></span>')")
        assert "Unverified" in desk.verify_attachment("Certificate.pdf", "#inner")
        page.locator("#outer").evaluate("e => e.parentElement.remove()")
        # The filename has its own ID but the box and errors belong to its containing row.
        probe = run.Desk(tmp_path, hands, site="synthetic", mode="send", job_id=agent.job)
        page.locator("#second").evaluate("""e => e.insertAdjacentHTML('afterend',
            '<ul id=uploads><li><div><input type=checkbox id=choose><span data-document-id=b id=deep>Certificate Certificate.pdf</span></div>' +
            '<div id=message></div></li><li><input type=checkbox><span role=alert>Other file failed</span></li></ul>')""")
        assert "not selected" in probe.verify_attachment("Certificate.pdf", "#deep")
        page.locator("#choose").check()
        probe.verify_attachment("Proof.pdf", "#ok")
        assert "Unverified" not in probe.verify_attachment("Certificate.pdf", "#deep")
        assert probe._attachments_ready()
        for error in ('<img class=error alt="Upload failed" width=20 height=20>',
                      '<svg class=error width=12 height=12></svg>', '<span role=alert>Upload failed</span>'):
            page.locator("#message").evaluate("(e, html) => e.innerHTML = html", error)
            assert "Unverified" in probe.verify_attachment("Certificate.pdf", "#deep")
            assert not probe._attachments_ready()
        page.locator("#message").evaluate("e => e.style.visibility='hidden'")
        assert "Unverified" not in probe.verify_attachment("Certificate.pdf", "#deep")
        page.locator("#uploads").evaluate("e => e.remove()")
        desk.verify_attachment("Certificate.pdf", "#second")
        assert desk._attachments_ready()
        page.locator("#ok").evaluate("e => e.dataset.documentId='b'")
        assert not desk._attachments_ready()
        page.locator("#ok").evaluate("e => e.dataset.documentId='a'")
        desk.verify_attachment("Proof.pdf", "#ok")
        page.locator("#ok").evaluate("e => e.innerText += ' rejected'")
        assert desk._unread_documents() == ["Proof.pdf"] and letter["id"] not in desk.supplement_evidence
        assert desk._unread_notes() == ["'Proof.pdf' was chosen for this application; the page did not show it back as attached."]
        browser.close()


def _library_transcript(tmp_path, name):
    from autoapply import material_versions

    path = tmp_path / name
    _pdf(path)
    with db.session() as s:
        doc = Document(name=name, path=str(path), kind="transcript")
        s.add(doc)
        material_versions.ensure(s, doc)
        return doc.id


def test_a_posting_that_lists_a_transcript_starts_and_uploads_the_only_one_in_the_library(agent, tmp_path):
    """PD Portal postings nearly all list a transcript. The application used to stop before it began until the
    applicant picked a file, then was prepared and approved again. With one transcript in the library the run starts,
    is given it and told to upload it, and the choice is on the application's journal."""
    from autoapply.agent import work

    db.set_setting("submit.policy", "auto")
    _library_transcript(tmp_path, "Transcript-Robin-Vale.pdf")
    with db.session() as s:
        s.get(Job, agent.job).docs_required = "Resume, Transcript"
    agent.ends.append({"outcome": "submitted", "record": {"summary": "Sent.", "files": [{"field": "Transcript", "file": "Transcript-Robin-Vale.pdf"}],
                       "confirmation": {"words": "Application received", "url": "https://careers.acme.example/done", "ties_to_posting": "Backend Intern"}}})
    tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job})
    assert tasks.drain() == 1
    run = agent.seen[0]
    assert run["mode"] == "auto" and "Transcript-Robin-Vale.pdf" in run["files"]
    assert "upload 'Transcript-Robin-Vale.pdf' (the only one in the library)" in run["answers"]["(documents the posting asks for)"]
    with db.session() as s:
        app = s.get(Job, agent.job).application
        assert app.status == "submitted" and s.get(supplements_model(), app.id) is None
        aid = app.id
    assert any(e["kind"] == "note" and "Transcript-Robin-Vale.pdf" in e["text"] for e in work.journal(aid))


def supplements_model():
    from autoapply.models import SupplementSheet
    return SupplementSheet


def test_several_transcripts_the_newest_is_used_and_noted(agent, tmp_path):
    db.set_setting("submit.policy", "approve")
    _library_transcript(tmp_path, "Transcript-2025.pdf")
    _library_transcript(tmp_path, "Transcript-2026.pdf")
    with db.session() as s:
        s.get(Job, agent.job).docs_required = "Unofficial transcript"
    agent.ends.append({"outcome": "ready", "record": {"summary": "Filled."}})
    tasks.enqueue("apply", ref=f"job:{agent.job}", payload={"job_id": agent.job})
    assert tasks.drain() == 1
    told = agent.seen[0]["answers"]["(documents the posting asks for)"]
    assert "upload 'Transcript-2026.pdf' (the newest of" in told and "Transcript-2025.pdf" in told
    with db.session() as s:
        assert s.get(Job, agent.job).application.status == "draft_ready"


def test_a_posting_that_says_no_transcript_is_required_asks_for_none():
    from types import SimpleNamespace
    from autoapply.supplements import posting_items

    for text in ("No transcript required", "Transcripts are not required", "Résumé, cover letter (no transcript needed)",
                 "Please do not send reference letters", "成绩单无需提交"):
        assert posting_items(SimpleNamespace(docs_required=text, jd_text="")) == [], text
    asked = posting_items(SimpleNamespace(docs_required="Resume, Transcript, No reference letters required", jd_text=""))
    assert [i["label"] for i in asked] == ["Transcript"]


def test_documents_chosen_in_auto_mode_go_on_without_a_new_approval(agent, tmp_path):
    """The applicant gives the document the run could not find: in "auto" the run goes on and sends - not a forced
    preparation and a second approval."""
    aid = start(agent, "Proof of enrollment", policy="auto")
    key = api.get(aid)["items"][0]["id"]
    choose(aid, tmp_path, key)
    do(aid, "continue")
    with db.session() as s:
        payload = s.query(Task).filter_by(kind="apply", status="queued").one().payload
        assert payload.get("continuation") and not payload.get("review_only")
    agent.ends.append({"outcome": "submitted", "record": {"summary": "Sent.", "files": [{"file": "Proof.pdf", "field": "Proof of enrollment"}],
                       "confirmation": {"words": "Thanks", "url": "https://careers.acme.example/done", "ties_to_posting": "Backend Intern"}}})
    assert tasks.drain() == 1
    assert agent.seen[-1]["mode"] == "auto" and "Proof.pdf" in agent.seen[-1]["files"]
    with db.session() as s:
        assert s.get(Application, aid).status == "submitted"


def test_file_size_limits_parse_whole_values_only():
    from autoapply.supplements import requirement

    assert requirement("Portfolio PDF 2.5 MB", "form")["limit"] == 2621440
    assert requirement("Proof 512KB", "form")["limit"] == 524288
    assert requirement("9" * 338 + "MB", "form")["limit"] == 0


def test_supplement_link_validation_keeps_single_recipient_rules():
    from autoapply.material_selection import safe_link

    assert safe_link("mailto:test@example.invalid")
    assert safe_link("https://example.invalid/work")
    for invalid in ("@domain.invalid", "example@", "one@two@three", "one@two?to=other", "one@two#id", '"' * 24000):
        assert not safe_link("mailto:" + invalid)


def test_open_shadow_roots_for_request_upload_and_readback(agent, tmp_path):
    from playwright.sync_api import sync_playwright
    from autoapply.agent import run
    from autoapply.agent.hands import Hands

    aid = start(agent, "Proof of enrollment")
    key = api.get(aid)["items"][0]["id"]
    entry = choose(aid, tmp_path, key)["items"][0]
    with sync_playwright() as pw:
        chrome = pw.chromium.launch(headless=True)
        page = chrome.new_page(offline=True)
        page.set_content("""<section id="package">Application package a1<div id="host"></div></section>
            <script>
            const outer = host.attachShadow({mode:'open'});
            outer.innerHTML = '<div id="nested"></div>';
            const form = outer.querySelector('#nested').attachShadow({mode:'open'});
            form.innerHTML = '<input type=file aria-label="Proof of enrollment" id="proof"><output id="file"></output>';
            form.querySelector('#proof').onchange = e => form.querySelector('#file').innerText = e.target.files[0].name;
            </script>""")
        from autoapply.models import MaterialVersion
        with db.session() as s:
            path = s.get(MaterialVersion, entry["choice"]["version_id"]).storage_key
        hands = Hands(page, files={"Proof.pdf": path})
        hands.snapshot_upload = lambda path, alias="": run.snapshot_upload(tmp_path, path, alias)
        hands.supplement_targets, hands.package_id = {"Proof.pdf": [entry]}, "a1"
        desk = run.Desk(tmp_path, hands, site="synthetic", mode="prepare", job_id=agent.job)
        desk.request_document("#proof")
        assert desk.supplements[0]["control"] == "proof"
        hands.controls()
        ref = page.locator("#proof").get_attribute("data-aa")
        hands.upload("Proof.pdf", ref=ref)
        desk.verify_attachment("Proof.pdf", "#file", "#package")
        assert desk.supplement_evidence[key] == "package"
        page.locator("body").evaluate("e => e.insertAdjacentHTML('beforeend', '<p id=file>Proof.pdf</p>')")
        assert "Unverified" in desk.verify_attachment("Proof.pdf", "#file", "#package")
        assert key not in desk.supplement_evidence
        chrome.close()

def test_explicit_preparation_does_not_inherit_auto_submission(agent, tmp_path):
    aid = start(agent, docs="Proof of enrollment", policy="auto")
    item = api.get(aid)["items"][0]
    choose(aid, tmp_path, item["id"])
    api.apply(aid, command(aid, "continue"), prepare_only=True)
    with db.session() as s:
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert task.payload["review_only"] and not task.payload.get("continuation")
        assert not task.payload.get("approved_draft")

def test_choose_application_redaction_and_recheck_on_resume(agent, tmp_path):
    import json
    from types import SimpleNamespace
    from autoapply import material_versions, supplements
    from autoapply.agent import work
    from autoapply.agent.hands import Hands
    from autoapply.agent.run import Desk
    from autoapply.models import SupplementSheet
    from test_pdf_redaction import transcript

    aid = start(agent, "Work History")
    source = tmp_path / "sample.pdf"
    transcript(source)
    with db.session() as s:
        doc = Document(kind="resume_site", name=source.name, path=str(source), active=1, meta={})
        s.add(doc)
        s.flush()
        material_versions.ensure(s, doc)
        sheet = s.get(SupplementSheet, aid)
        sheet.items = [supplements.requirement("Upload your resume", "form", kind="other")]
    desk = Desk(work.folder_of(aid), Hands(SimpleNamespace(), files={source.name: str(source)}),
                site="generic:example.test", mode="prepare", job_id=agent.job)
    fields = ["graduation_date"]
    info = json.loads(desk.inspect_pdf(source.name, fields, False, True, True))
    desk.redact_pdf(source.name, info["version"], fields, [x["id"] for x in info["regions"]])
    row = api.get(aid)["items"][0]
    assert row["kind"] == "resume"
    assert any(c["name"] == source.name and c["reason"] == "redaction_required" for c in row["candidates"])
    copy, = [c for c in row["candidates"] if c["kind"] == "made" and not c["reason"]]
    do(aid, "choose", item=row["id"], version_id=copy["version_id"])
    desk.inspect_pdf(source.name, ["student_id"], False, True, True)
    with pytest.raises(delivery_review.Conflict):
        do(aid, "continue")


def test_verified_dropdown_attachment_survives_close_and_restart(agent, tmp_path):
    import hashlib
    from playwright.sync_api import sync_playwright
    from autoapply.agent import run
    from autoapply.agent.hands import Hands

    from autoapply import supplements
    from autoapply.agent.brief import Applicant

    aid = start(agent, "Reference letter")
    source = tmp_path / "proof.pdf"
    _pdf(source)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    name = f"Redacted-{digest[:16]}.pdf"
    item = api.get(aid)["items"][0]
    chosen = api.apply(aid, command(aid, "choose", item=item["id"]), (name, source.read_bytes(), False))
    applicant = Applicant()
    with db.session() as s:
        supplements.supply(s, s.get(Application, aid), chosen["items"], applicant, {})
    path = applicant.files[name]

    def session(page):
        hands = Hands(page, files=applicant.files)
        hands.package_id = None
        hands.supplement_targets = applicant.supplement_targets
        return run.Desk(tmp_path, hands, site="synthetic", mode="send", job_id=agent.job)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(offline=True)
        page.set_content(f"""<form><input id="choice" role="combobox" aria-controls="list"
            aria-expanded="true" value="{name}"></form><div id="list" role="listbox">
            <button id="option" role="option" aria-selected="true">{name}</button></div>""")
        desk = session(page)
        assert "Unverified" in desk.verify_attachment(name, "#option")
        desk.hands.uploaded[name] = str(path)
        assert "Recorded" in desk.verify_attachment(name, "#option")
        desk = session(page)
        assert "Recorded" in desk.verify_attachment(name, "#option")
        page.evaluate("""() => {
            document.querySelector('#list').remove();
            document.querySelector('#choice').setAttribute('aria-expanded','false');
        }""")
        assert desk._attachments_ready()
        assert desk._attachments_ready()
        page.locator("#choice").fill("another.pdf")
        assert not desk._attachments_ready()
        browser.close()
