from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest
from pypdf import PdfReader, PdfWriter

from autoapply import application_continuity as continuity, browser, db, delivery_review, material_inputs, material_selection, material_versions, notify
from autoapply.agent import approval, run, work
from autoapply.agent.hands import Hands
from autoapply.agent.upload_recovery import Dialogs
from autoapply.models import Application, Document, Draft, Job
from test_onboarding_journeys import _pdf


def _stored_with_an_approval(d):
    """What a build before 2.2.1 kept on an approved draft: digests of its record and files. Read now only where a
    file from before is brought back (application_continuity)."""
    from autoapply import config

    files = {}
    for item in d.materials or []:
        name, path = item.get("name"), item.get("path")
        if name:
            location = config.DATA / path if path else None
            files[name] = approval.content_digest(location) if location and location.is_file() else None
    return {"record": approval.reviewed(d), "files": files, "pressed": False}


@pytest.mark.parametrize("backend", ["nodriver", "playwright"])
def test_dialog_between_upload_and_navigation(app_env, tmp_path, backend):
    db.set_setting("browser.nodriver_enabled", True)
    form = """<button onclick="alert('Resume Import is mandatory')">Next</button>
    <button id="confirm" onclick="window.consent = confirm('Proceed?')">Confirm</button>
    <fieldset><input id="resume" required type="file"><output></output></fieldset>
    <script>resume.onchange = () => {
      const name = resume.files[0].name;
      if(name.length >= 45){ resume.value=''; alert('Resume File Name must be less than 45 characters'); }
      else document.querySelector('output').innerText = name;
    }</script>"""
    path = tmp_path / ("Resume" + "x" * 40 + ".pdf")
    _pdf(path)

    def exercise():
        with browser.open_page(None, backend=backend, headless=True) as page:
            page.goto("data:text/html," + quote(form))
            h = Hands(page, files={path.name: str(path)})
            h.snapshot_upload = lambda p, alias="": run.snapshot_upload(tmp_path, p, alias)
            h.dialogs = Dialogs()
            h.dialogs.watch(page)
            desk = run.Desk(tmp_path, h, site="example.invalid", mode="prepare")
            tools = {t.name: t.fn for t in desk.guard(h.tools())}
            try:
                desk.hidden.add("private-test-value")
                h.dialogs.queue.append(("alert", "private-test-value"))
                with pytest.raises(ValueError, match="hidden") as masked:
                    tools["click"](selector="button")
                assert "private-test-value" not in str(masked.value)
                with pytest.raises(ValueError, match="Resume Import is mandatory"):
                    tools["click"](selector="button")
                with pytest.raises(ValueError, match="confirm"):
                    tools["click"](selector="#confirm")
                assert page.evaluate("() => window.consent") is False
                with pytest.raises(LookupError):
                    tools["upload"](file="unknown.pdf", selector="#resume")
                with pytest.raises(ValueError, match="required file"):
                    tools["click"](selector="button")
                tools["upload"](file=path.name, selector="#resume")
                assert page.evaluate("() => resume.files[0].name") == "Resume.pdf"
                assert not h.dialogs.queue
                assert "Resume Import is mandatory" in tools["steps"](actions=[
                    {"do": "click", "selector": "button"}, {"do": "click", "selector": "#confirm"}])
            finally:
                h.dialogs.close()
            assert not h.dialogs.listeners

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(exercise).result()


def test_protected_pdf_requires_readable_content(app_env, tmp_path):
    path = tmp_path / "input.pdf"
    _pdf(path)
    before = path.read_bytes()
    for password in ("", "locked"):
        w = PdfWriter(clone_from=PdfReader(path))
        w.encrypt(password, owner_password="owner")
        target = tmp_path / "other.pdf"
        w.write(target)
        info = material_selection.inspect_file(target, "transcript")
        assert info["can_send"] is (not password)
    assert path.read_bytes() == before


def previous(s, tmp_path):
    job = Job(source="manual", source_id="legacy", apply_url="https://example.invalid/apply", online=1)
    a = Application(job=job, status="draft_ready")
    s.add(a)
    s.flush()
    folder = work.folder_of(a.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "journal.jsonl").write_text("", encoding="utf-8")
    pdf = tmp_path / "proof.pdf"
    _pdf(pdf)
    doc = Document(name=pdf.name, kind="resume_site", path=str(pdf), active=1)
    s.add(doc)
    material_versions.ensure(s, doc)
    path = run.snapshot_upload(folder, str(pdf))
    draft = Draft(application=a, review_status="pending", materials=[{"name": pdf.name, "path": path, "slot": "Resume"}])
    s.add(draft)
    s.flush()
    delivery_review.current(s, draft)
    return a, draft, pdf


def test_reconcile_pins_verified_copy_once(app_env, tmp_path):
    with db.session() as s:
        a, draft, pdf = previous(s, tmp_path)
        assert continuity.repair(s, a) == "attachments_restored"
        assert continuity.repair(s, a) == "no_legacy_files"
        payload = material_inputs.bind(s, "apply", {"job_id": a.job_id})
        assert "input_id" not in payload
        assert list(continuity.restored_attachments(s, draft, payload["restore_files"])) == [pdf.name]
        assert draft.review_status == "pending"
        pdf.write_bytes(b"changed")
        with pytest.raises(delivery_review.Conflict):
            continuity.restored_attachments(s, draft, payload["restore_files"])


def test_a_profile_edit_no_answer_rests_on_does_not_block_repair(app_env, tmp_path, monkeypatch):
    # (only a changed profile line that an answer of the record rests on holds a record back: delivery_review._profile_affected)
    with db.session() as s:
        a, d, _ = previous(s, tmp_path)
        prior = delivery_review.latest(s, d)
        monkeypatch.setattr(delivery_review.knowledge, "read", lambda: "Different profile")
        assert continuity.repair(s, a) == "attachments_restored"
        assert delivery_review.latest(s, d).id != prior.id


def test_missing_approval_never_inferred(app_env, tmp_path):
    with db.session() as s:
        a, d, _ = previous(s, tmp_path)
        d.review_status = "approved"
        d.schema = {"submission_authorization": _stored_with_an_approval(d)}
        with pytest.raises(delivery_review.Conflict, match="approval_changed"):
            continuity.repair(s, a)


def test_cannot_only_pushes_todo(app_env, tmp_path, monkeypatch):
    with db.session() as s:
        a, _, _ = previous(s, tmp_path)
    calls = []
    monkeypatch.setattr(notify, "send", lambda kind, *args, **kw: calls.append(kind))
    result = run.Result(outcome="cannot", record={"summary": "failed"})
    work.settle(a.id, a.job_id, "Example", "example.invalid", "prepare", result, work.folder_of(a.id))
    assert calls == ["todo"]


def test_original_approval_survives_repair(app_env, tmp_path):
    from autoapply.models import ApplicationEvent, now

    with db.session() as s:
        a, d, pdf = previous(s, tmp_path)
        d.review_status, d.approved_at = "approved", now()
        d.schema = {"submission_authorization": _stored_with_an_approval(d)}
        s.add(ApplicationEvent(application_id=a.id, source="user", new="approved"))
        s.flush()
        assert continuity.repair(s, a) == "approved_restored"
        m = delivery_review.latest(s, d)
        assert delivery_review.require_approved(s, d, m.id).id == m.id
        assert m.items_json[0]["sha256"] == approval.content_digest(pdf) and approval.unchanged(d)
        assert continuity.repair(s, a) == "no_legacy_files"


def test_reprepared_upload_retains_grants(app_env, tmp_path):
    with db.session() as s:
        a, d, pdf = previous(s, tmp_path)
        continuity.repair(s, a)
        m = delivery_review.latest(s, d)
        item = m.items_json[0]
    did = work.keep_record(a.id, {"files": [{"field": "File", "file": pdf.name}]},
                           {pdf.name: item["storage_key"]}, "https://example.invalid")
    with db.session() as s:
        draft = s.get(Draft, did)
        copy = delivery_review.latest(s, draft).items_json[0]
        assert copy["recovered"] and copy["permissions"] == item["permissions"]
        assert draft.review_status == "pending"
        pdf.write_bytes(b"changed")
        with pytest.raises(delivery_review.Conflict):
            delivery_review.data(s, copy)


@pytest.mark.parametrize("enabled", [["todo"], ["task_result"], ["todo", "task_result"], []])
def test_one_card_across_subscriptions(app_env, monkeypatch, enabled):
    from types import SimpleNamespace

    db.set_setting("notify.channel_categories", {"fake": enabled})
    db.set_setting("notify.todo", True)
    db.set_setting("notify.task_result", True)
    calls = []
    monkeypatch.setattr(notify, "_channels", lambda: [SimpleNamespace(name="fake", send=calls.append)])
    monkeypatch.setattr(notify, "quiet_now", lambda: False)
    for _ in range(2):
        notify.add_todo("failed", "Example", ref="application:1", payload={"application_id": 1})
    assert len(calls) == int(bool(enabled))


@pytest.mark.parametrize("error", [{"network": True}, {"handoff": "timeout"}])
def test_single_run_pauses_without_scheduling(app_env, tmp_path, error):
    from autoapply import verification_recovery as r
    from autoapply.models import Task

    with db.session() as s:
        a, d, pdf = previous(s, tmp_path)
        ctx = dict(app_id=a.id, task=None, mode="prepare", snapshot=r.signature(a), single_run=True, **error)
    token = r.current.set(ctx)
    try:
        assert r.finish()["status"] == "paused"
        with db.session() as s:
            assert not s.query(Task).filter_by(kind="apply", status="queued").count()
    finally:
        r.current.reset(token)


def test_no_report_single_run_stops(app_env, tmp_path):
    from autoapply.models import Task

    with db.session() as s:
        a, _, _ = previous(s, tmp_path)
        a.status = "recon"
    result = work.settle(a.id, a.job_id, "Example", "example.invalid", "prepare",
                         run.Result(stopped="budget"), work.folder_of(a.id), task_payload={"single_run": True})
    assert result["status"] == "cannot"
    with db.session() as s:
        assert not s.query(Task).filter_by(kind="apply").count()


def test_form_name_excludes_instructions_and_alternative_identities(app_env, monkeypatch):
    from autoapply import material_plans

    source = ("## Identity & contact\n- Name on forms: **Candidate Example** (for forms).\n"
              "  Legal name: **Legal Example**\n  Preferred name: **Other Example**\n"
              "- Email: user@example.invalid  (use for forms)\n")
    monkeypatch.setattr(material_plans.knowledge, "read", lambda section: source)
    assert material_plans.identity() == {"name": "Candidate Example", "contact": "user@example.invalid"}
    # Another name line elsewhere does not leave the documents unsigned: the "name on forms" line is the one used
    # (material_letters.sender chooses without asking).
    source += "- Full name: Different Example\n"
    assert material_plans.identity()["name"] == "Candidate Example"


def test_single_run_worker_error_cannot_trigger_chain_retry(app_env, tmp_path, monkeypatch):
    from autoapply import tasks
    from autoapply.models import Task

    with db.session() as s:
        a, _, _ = previous(s, tmp_path)
        a.status = "recon"
        t = Task(kind="apply", status="running", ref=f"job:{a.job_id}", attempts=1,
                 payload={"job_id": a.job_id, "single_run": True})
        s.add(t)
        s.flush()
        s.expunge(t)

    def fail(task):
        raise RuntimeError("test failure")

    monkeypatch.setitem(tasks._handlers, "apply", fail)
    tasks.run_one(t)
    with db.session() as s:
        assert s.get(Application, a.id).status == "failed"
        assert s.query(Task).filter_by(kind="apply").one().status == "failed"


def test_pending_recovered_file_with_no_original_path(app_env, tmp_path):
    from autoapply import drafts

    with db.session() as s:
        a, d, pdf = previous(s, tmp_path)
        continuity.repair(s, a)
        d.materials = [dict(d.materials[0], path="")]
        m = delivery_review.latest(s, d)
        m.body_json = delivery_review._body(d)
    drafts.approve(d.id)
    with db.session() as s:
        d = s.get(Draft, d.id)      # (what was approved is the version's own record of its files)
        assert delivery_review.latest(s, d).items_json[0]["sha256"] == approval.content_digest(pdf) and approval.unchanged(d)


@pytest.mark.parametrize("mode,outcome", [("send", "ready"), ("send", "needs_you"), ("prepare", "material_pending")])
def test_single_run_stays_done_after_reconciliation(app_env, tmp_path, monkeypatch, mode, outcome):
    from autoapply import tasks
    from autoapply.models import Task, Todo

    with db.session() as s:
        a, d, _ = previous(s, tmp_path)
        a.status = "executing" if mode == "send" else "recon"
        if mode == "send":
            d.review_status = "approved"
            d.schema = {"submission_authorization": _stored_with_an_approval(d)}
        letter = Task(kind="cover_letter", status="done")
        t = Task(kind="apply", status="running", ref=f"job:{a.job_id}", attempts=1,
                 payload={"job_id": a.job_id, "single_run": True})
        s.add_all([t, letter])
        s.flush()
        s.expunge(t)

    def finish(task):
        result = run.Result(outcome=outcome, record={"summary": "stopped", "material_task": letter.id})
        return work.settle(a.id, a.job_id, "Example", "example.invalid", mode, result,
                           work.folder_of(a.id), task_payload=task.payload)

    monkeypatch.setitem(tasks._handlers, "apply", finish)
    tasks.run_one(t)
    tasks.reconcile_materials()
    with db.session() as s:
        assert s.query(Task).filter_by(kind="apply").one().status == "done"
        assert s.get(Application, a.id).status == "failed"
        assert s.query(Todo).filter_by(ref=f"application:{a.id}", status="open").count() == 1
        assert s.get(Draft, d.id).review_status == ("approved" if mode == "send" else "pending")


@pytest.mark.parametrize("backend", ["nodriver", "playwright"])
def test_background_only_overrides_site_window_preference(app_env, monkeypatch, backend):
    from autoapply import sites

    monkeypatch.delenv("AUTOAPPLY_ORDINARY_HIDDEN", raising=False)
    db.set_setting("browser.nodriver_enabled", True)
    monkeypatch.setattr(sites, "fact", lambda *a, **kw: True if a[1] == "needs_window" else None)

    def exercise():
        with browser.open_page("example.invalid", headless=False, background_only=True, backend=backend) as page:
            assert not browser.in_use()[1]
            assert not getattr(page.context, "_native_handoff", False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(exercise).result()


def test_upload_success_notice_is_not_a_rejection():
    from autoapply.agent.upload_recovery import name_limit, upload_errors

    notice = "Your file has been successfully attached."
    assert name_limit([("alert", notice)], None, None) is None
    assert not upload_errors([("alert", notice)])
    with pytest.raises(ValueError, match="confirm"):
        name_limit([("confirm", notice)], None, None)
    with pytest.raises(ValueError, match="rejected"):
        name_limit([("alert", notice), ("alert", "rejected")], None, None)
    with pytest.raises(ValueError, match="rejected"):
        name_limit([("alert", notice)], {"error": "rejected"}, {})


def test_the_approved_record_guides_the_send(app_env, tmp_path):
    """The approved record is the agent's guide, not a lock: a form that orders, words or lists the answers its own way
    is sent, and where it differs from the record is kept with the run for the applicant (no comparison tool that stops
    it first)."""
    from types import SimpleNamespace

    with db.session() as s:
        a, d, _ = previous(s, tmp_path)
        d.answers = [{"label": "First", "value": "A"}, {"label": "Second", "value": "B"}]
        mid = delivery_review.record(s, d).id
        files = [{"file": item["name"], "field": item["slot"]} for item in d.materials]
    h = Hands(SimpleNamespace(url="https://example.invalid"))
    h.manifest_id = mid
    desk = run.Desk(tmp_path, h, site="example.invalid", mode="send")
    attempts = []
    desk.before_send = attempts.append
    assert "check_submission" not in {tool.name for tool in desk.tools()}
    rows = [{"question": "Second", "entered": "B"}, {"question": "First", "entered": "A; as the site lists it"},
            {"question": "Added by the site", "entered": "Yes"}]
    out = desk.sending("Submit", rows, files)
    assert out.startswith("noted.") and attempts == [desk] and desk.sending_started
    notes = desk.submission["notes"]
    assert notes == desk.send_notes and len(notes) == 2
    assert any('"First"' in n and "as the site lists it" in n for n in notes)
    assert any("Added by the site" in n for n in notes)
    assert "Added by the site" in (tmp_path / "journal.jsonl").read_text("utf-8")


@pytest.mark.parametrize("with_attempt", [False, True])
def test_single_run_verifies_unsent_without_resuming(app_env, tmp_path, with_attempt):
    from autoapply import chain
    from autoapply.models import UNKNOWN, DeliveryAttempt, Task, Todo

    with db.session() as s:
        a, draft, _ = previous(s, tmp_path)
        draft.review_status = "approved"
        a.status = UNKNOWN
        if with_attempt:
            manifest = delivery_review.latest(s, draft)
            s.add(DeliveryAttempt(application_id=a.id, manifest_id=manifest.id, channel="web",
                                  operation_key="verify", attempt=1, state="unknown"))
    record = {"url": "https://example.invalid/apply", "not_sent": "Listed as draft"}
    result = work.settle(a.id, a.job_id, "Example", "example.invalid", "verify",
                         run.Result("ready", record), work.folder_of(a.id),
                         task_payload={"single_run": True, "background_only": True})
    assert result["status"] == "not_sent"
    chain.mend()
    with db.session() as s:
        if with_attempt:
            assert s.query(DeliveryAttempt).one().state == "not_sent"
        assert s.get(Application, a.id).status == "failed"
        assert s.get(Draft, draft.id).review_status == "approved"
        assert not s.query(Task).filter_by(kind="apply").count()
        assert s.query(Todo).filter_by(ref=f"application:{a.id}", status="open", kind="failed").count() == 1
