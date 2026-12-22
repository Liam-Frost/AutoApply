import json
import importlib.util
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from autoapply import db
from autoapply.agent import approval, submission
from autoapply.models import Draft
from test_agent_work import agent, READY  # noqa: F401
from autoapply.agent import approval as _approval


@pytest.fixture
def recover():
    spec = importlib.util.spec_from_file_location("recover", Path(__file__).parents[1] / "scripts/recover_submission.py")
    recover = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recover)
    return recover


def test_rejections_do_not_transfer_between_attempts(recover):
    press = {"kind": "sending", "url": "https://example.test/?job=1"}
    rejected = {"kind": "report", "not_sent": "Unable to apply"}
    assert recover.history([press, rejected], press["url"]) == []
    assert len(recover.history([press, dict(press, at="later"), rejected], press["url"])) == 1
    for events in ([press, {"kind": "run"}, rejected], [press, rejected, {"kind": "report", "sent": True}],
                   [press, {"kind": "log", "text": "Previous attempt: unable to apply"}],
                   [dict(press, url="https://example.test/?job=2"), rejected]):
        with pytest.raises(ValueError):
            recover.history(events, press["url"])


def test_an_approval_from_before_submission_records_is_honoured_once(agent):
    """An approval given before approvals carried a submission record is still the applicant's approval: the press is
    marked on it (resubmitting a web application costs nothing), and a second press in the same run is refused."""
    agent.ends.append(READY)
    did = agent.work.work(agent.job)["draft_id"]
    with db.session() as session:
        draft = session.get(Draft, did)
        draft.review_status = "approved"
        token = draft.application_id, did, "approved"
    approval.reserve(token, {})
    with db.session() as session:
        assert _approval.pressed(session.get(Draft, did))
    with pytest.raises(ValueError, match="already started"):
        approval.reserve(token, {})


def test_recovery_requires_same_backup_and_preapproval_snapshot(agent, tmp_path, recover):
    import sqlite3
    from datetime import datetime, timedelta
    from autoapply import config, drafts, lifecycle
    from autoapply.agent import work
    from autoapply.models import Task

    agent.ends.append({**READY, "record": {**READY["record"], "files": [{"file": "file.pdf"}]}})
    did = work.work(agent.job)["draft_id"]
    with db.session() as session:
        draft = session.get(Draft, did)
        folder = work.folder_of(draft.application_id)
        url = draft.application.job.apply_url
        draft.schema = {**draft.schema, "url": url}
    drafts.approve(did)
    with db.session() as session:
        draft = session.get(Draft, did)
        draft.schema = {"url": url}
        session.query(Task).filter_by(kind="apply").one().status = "done"
        lifecycle.move(draft.application, "failed", source="run")
    backup = tmp_path / "past.db"
    with sqlite3.connect(config.DB_PATH) as source, sqlite3.connect(backup) as dest:
        source.backup(dest)
    path = tmp_path / "file.pdf"
    path.write_bytes(b"reviewed")
    digest = approval.content_digest(path)
    folder = Path(folder)
    target = folder / "uploads" / digest / path.name
    target.parent.mkdir(parents=True)
    target.write_bytes(path.read_bytes())
    events = [{"kind": "attachment_observed", "url": url, "local_sha256": digest, "file": path.name,
               "at": (datetime.now() - timedelta(days=1)).isoformat()},
              {"kind": "sending", "url": url}, {"kind": "report", "not_sent": "Unable to apply"}]
    (folder / "journal.jsonl").write_text("\n".join(map(json.dumps, events)))
    with db.session() as session:
        ambiguous = [events[0], dict(events[1], at="earlier"), *events[1:]]
        (folder / "journal.jsonl").write_text("\n".join(map(json.dumps, ambiguous)))
        with pytest.raises(ValueError, match="Unresolved"):
            recover.inspect(session, did, backup)
        assert "submission_authorization" not in session.get(Draft, did).schema
        ambiguous.insert(2, dict(events[1], at="intermediate"))
        (folder / "journal.jsonl").write_text("\n".join(map(json.dumps, ambiguous)))
        accepted = recover.history(ambiguous, url)
        assert len(accepted) == 2
        for mismatch in [accepted[:1], accepted[::-1], accepted + ["extra"]]:
            with pytest.raises(ValueError, match="Unresolved"):
                recover.inspect(session, did, backup, mismatch)
        recover.inspect(session, did, backup, accepted)
        ambiguous.insert(3, dict(events[1], at="new"))
        (folder / "journal.jsonl").write_text("\n".join(map(json.dumps, ambiguous)))
        with pytest.raises(ValueError, match="Unresolved"):
            recover.inspect(session, did, backup, accepted)
        (folder / "journal.jsonl").write_text("\n".join(map(json.dumps, events)))
        draft, materials = recover.inspect(session, did, backup)
        assert materials[0]["path"] == str(target)
        target.write_bytes(b"changed")
        with pytest.raises(ValueError, match="snapshot"):
            recover.inspect(session, did, backup)
        draft.answers = [{"label": "Changed"}]
        with pytest.raises(ValueError, match="Historical"):
            recover.inspect(session, did, backup)
        session.rollback()
    target.write_bytes(path.read_bytes())
    with db.session() as session:
        draft, materials = recover.inspect(session, did, backup)
        recover.restore(draft, materials, [])
        token = draft.application_id, did, "approved"
    from autoapply.agent import run
    from autoapply.agent.hands import Hands
    class Page:
        def __init__(self):
            self.url = url
            self.clicks = 0
        def evaluate(self, js):
            return []
        def on(self, event, fn):
            self.listener = fn
        def remove_listener(self, event, fn):
            pass
    page = Page()
    hands = Hands(page)
    hands.uploaded[path.name] = str(target)
    def click(**kwargs):
        page.clicks += 1
        return "clicked"
    hands.click = click
    desk = run.Desk(folder, hands, site="local", mode="send")
    mark = work._initial_draft.set(token)
    try:
        assert desk.sending().startswith("noted")
        press = next(t.fn for t in desk.guard(hands.tools()) if t.name == "click")
        press(selector="button")
        assert desk.submission_observation is not None and page.clicks == 1
        press(selector="button")
        assert page.clicks == 2
        with pytest.raises(ValueError):
            approval.reserve(token, hands.uploaded)
    finally:
        work._initial_draft.reset(mark)


def test_payloads_never_enter_diagnostics():
    for reason, error in [("duplicate", "already applied"), ("validation", "invalid email"),
                          ("verification", "captcha failed"), ("unclassified", "opaque")]:
        raw = json.dumps({"error": error, "email": "private@example.test", "code": "token-123"})
        assert submission.summarize(422, raw) == {"status": 422, "reason": reason}
    nested = json.dumps({"errors": {"email": "invalid email private@example.test"}})
    assert submission.summarize(400, nested) == {"status": 400, "reason": "validation", "fields_present": ["email"]}
    assert submission.summarize(200, '{"data":{"user":"private"}}') == {"status": 200}
    assert not submission.candidate("GET", "https://example.test/apply", "example.test")
    assert not submission.candidate("POST", "https://example.test/analytics", "example.test")


@pytest.mark.parametrize("backend", ["playwright", "nodriver"])
def test_local_failure_observed_once(backend, app_env):
    from autoapply import browser
    db.set_setting("browser.nodriver_enabled", True)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"""<button onclick="fetch('/apply?secret=private',{method:'POST'}).then(
                ()=>document.body.innerText='Please try again later')">Apply</button>""")

        def do_POST(self):
            requests.append(1)
            self.send_response(422)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"invalid email private@example.test"}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/job"
            with browser.real_open_page(None, headless=True, url=url, operation="apply", backend=backend) as page:
                page.goto(url)
                entries = []
                watcher = submission.Observation(page, lambda kind, **data: entries.append(data))
                watcher.start()
                page.evaluate("() => document.querySelector('button').click()")
                page.wait_for_function("() => document.body.innerText.includes('try again later')")
                page.wait_for_timeout(500)
                result = watcher.finish()
                assert result == {"responses": [{"status": 422, "reason": "validation"}], "page_reason": "temporary"}
                assert "private" not in str(entries)
                assert len(requests) == 1
                assert submission.classify("Unable to apply") == "generic_failure"
        finally:
            server.shutdown()
