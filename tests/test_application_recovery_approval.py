from autoapply import db, drafts, tasks
from autoapply.api.main import approve_draft
from autoapply.models import Task
from test_agent_work import READY, SENT, _state, agent
import pytest


def _request(did):
    row = drafts.get(did)
    return {"manifest_id": row["manifest_id"], "digest": row["digest"], "expected_revision": row["revision"],
            "request_id": f"approve-{did}"}


def test_receiver_gets_one_submission_after_concurrent_approval(agent, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from playwright.sync_api import sync_playwright
    from autoapply.agent import run
    from autoapply.models import Job

    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"""<form method="post"><label>Degree<input value="Bachelor of Engineering"></label>
                <button type="button" onclick="this.outerHTML='&lt;input autocomplete=one-time-code&gt;&lt;button&gt;Confirm&lt;/button&gt;'">Submit</button></form>""")

        def do_POST(self):
            received.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Application received")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    serving = Thread(target=server.serve_forever, daemon=True)
    serving.start()
    url = f"http://127.0.0.1:{server.server_port}/job/123"
    try:
        with db.session() as session:
            session.get(Job, agent.job).apply_url = url
        agent.ends.append({**READY, "record": {**READY["record"], "files": [], "url": url}})
        did = agent.work.work(agent.job)["draft_id"]
        # The API handler is called while a preparation task still owns the old snapshot.
        approval = _request(did)

        def concurrent_clicks():
            assert approve_draft(did, approval) == approve_draft(did, approval) == {"ok": True}
        agent.ends.append({**READY, "during": concurrent_clicks})
        assert "skipped" in agent.work.work(agent.job)

        def drive(page, posting, applicant, folder, **options):
            assert options["mode"] == "send"
            with sync_playwright() as driver:
                browser = driver.chromium.launch()
                tab = browser.new_page()
                tab.goto(url)
                submit_once(tab, folder)
                browser.close()
            return run.Result(outcome="submitted", record={"confirmation": {
                "words": "Application received", "url": url, "ties_to_posting": "job/123"}})

        def submit_once(tab, folder):
            from autoapply.agent.hands import Hands
            desk = run.Desk(folder, Hands(tab), site="local", mode="send")
            assert "approval" in desk.ask("Can I submit the application now?")
            assert not desk.asked
            assert desk.sending().startswith("noted")
            click = next(tool for tool in desk.guard(desk.hands.tools()) if tool.name == "click")
            click.fn(selector="button")
            assert desk.submission_observation.outcome == "input_requested"
            tab.fill("input[autocomplete=one-time-code]", "testcode")
            assert desk.sending().startswith("noted")
            click.fn(selector="button")
            tab.wait_for_selector("text=Application received")
            assert "Application received" in tab.inner_text("body")

        monkeypatch.setattr(run, "apply", drive)
        tasks.drain()
        assert _state(agent.job)[0] == "submitted"
        assert received == ["/job/123"]
        assert not any(kind == "answer" for kind, ref in _state(agent.job)[2])
    finally:
        server.shutdown()
        server.server_close()
        serving.join()


def test_approval_while_preparing(agent):
    db.set_setting("submit.policy", "approve")
    agent.ends.append(READY)
    did = agent.work.work(agent.job)["draft_id"]

    approval = _request(did)

    def twice():
        approve_draft(did, approval)
        approve_draft(did, approval)

    agent.ends.append({**READY, "during": twice})
    assert "skipped" in agent.work.work(agent.job)
    assert _state(agent.job)[0] == "approved"
    with db.session() as s:
        intent, = s.query(Task).filter_by(kind="apply", status="queued").all()
        assert intent.payload["approved_draft"] == did
    agent.ends.append(SENT)
    tasks.drain()
    assert [run["mode"] for run in agent.seen].count("send") == 1
    assert _state(agent.job)[0] == "submitted"


def test_approval_rechecks_content_and_survives_restart(agent, tmp_path):
    from autoapply.agent import approval, work
    from autoapply.models import Draft

    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"reviewed")
    agent.ends.append(READY)
    did = agent.work.work(agent.job)["draft_id"]
    with db.session() as session:
        draft = session.get(Draft, did)
        aid = draft.application_id
    # Record the reviewed bytes before approval, without mutating an already versioned draft.
    did = work.keep_record(aid, READY["record"], {resume.name: str(resume)}, READY["record"]["url"])
    token = aid, did, "approved"
    approve_draft(did, _request(did))
    resume.write_bytes(b"other")
    with pytest.raises(ValueError):
        approval.reserve(token, {resume.name: resume})
    resume.write_bytes(b"reviewed")
    approval.reserve(token, {resume.name: resume})
    db.reset_engine()
    with db.session() as session:
        draft = session.get(Draft, did)
        assert work.mode_for("approved", draft) == "verify"
    with pytest.raises(ValueError):
        approval.reserve(token, {resume.name: resume})


def test_withdrawal_cancels_send(agent):
    agent.ends.append(READY)
    did = agent.work.work(agent.job)["draft_id"]
    approve_draft(did, _request(did))
    drafts.reject(did, withdraw=True)
    tasks.drain()
    assert len(agent.seen) == 1
    assert _state(agent.job)[0] == "withdrawn"


def test_a_changed_form_is_a_note_next_to_the_approved_record(agent):
    """A form that shows an answer reformatted, a field it added, or another address is the agent's to judge: the
    differences are notes kept with the run, not a stop."""
    from autoapply.agent import approval, work
    from autoapply.models import Draft
    agent.ends.append(READY)
    did = agent.work.work(agent.job)["draft_id"]
    assert work.submission_question("现在可以提交吗？")
    assert not work.submission_question("薪资变了，现在可以提交吗？")
    with db.session() as session:
        draft = session.get(Draft, did)
        class Page:
            url = draft.schema["url"]

            def evaluate(self, script):
                return [["Degree", "Changed", True], ["Pronouns", "", True]]

        notes = approval.check_page(Page(), draft)
        assert notes == ['The record says "Bachelor of Engineering" for "Degree"; the form has "Changed".',
                         'The form asks "Pronouns" (required), which is not in the approved record: it holds "".']
        Page.url = "https://careers.acme.example/other"
        assert "the record was made at" in approval.check_page(Page(), draft)[0]
