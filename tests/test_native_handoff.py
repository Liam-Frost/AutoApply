import json
import time
import pytest
from types import SimpleNamespace

from autoapply import remote
from autoapply.agent import native_handoff as native, verification, work


@pytest.mark.parametrize("probe,expected", [((False, True, False), "recheck"),
                                            ((False, False, True), "check_result"),
                                            ((True, False, False), "unresolved"), (None, "unresolved")])
def test_tray_controls_only_original_window(app_env, monkeypatch, probe, expected):
    shown, log = [], []
    desk = SimpleNamespace(folder=work.folder_of(42))
    page = SimpleNamespace(context=SimpleNamespace(_native_handoff=True), is_closed=lambda: False,
                           set_window=shown.append, wait_for_timeout=lambda ms: None)
    class Writer:
        folder = desk.folder

        def write(self, kind, **event):
            log.append((kind, event))

    def announce(window):
        info, = native.windows()
        assert info["application_id"] == 42
        assert not shown and info["phase"] == "waiting"
        assert native.command(window.id, "show")
        assert not native.command(window.id, "reload")
        assert not native.command("other", "show")

    def wait(ms):
        if shown:
            assert native.windows()[0]["phase"] == "shown"
            assert native.command(native.windows()[0]["id"], "finish")
            time.sleep(0.75)
    page.wait_for_timeout = wait
    monkeypatch.setattr(remote, "announce", announce)
    monkeypatch.setattr(verification, "probe", lambda page: probe)
    assert verification.handoff(page, Writer().write, pressed=False, seconds=4) == expected
    assert page._verification_private == (expected == "unresolved")
    assert shown == ["shown"] and not native.windows()
    assert [e["state"] for _, e in log] == ["waiting", "native_control", expected]


def test_expired_control(app_env):
    window = SimpleNamespace(id="expired", title="Test")
    owner = native.Owner(window, 22, time.time() - 1)
    assert not native.command(window.id, "show")
    assert not native.windows()
    owner.close()


def test_handoff_tracks_an_actual_press_or_terminal_page(tmp_path):
    journal = tmp_path / "journal.jsonl"
    for event in (dict(state="native_control", pressed=False), dict(state="waiting", pressed=True),
                  dict(state="check_result", pressed=False)):
        risk = event["pressed"] or event["state"] == "check_result"
        journal.write_text(json.dumps(dict(kind="verification_handoff", **event)) + '\n'
                           + json.dumps(dict(kind="report", not_sent="uncertain")), encoding="utf8")
        assert work._was_sending(tmp_path, None) is risk
        assert work._handoff_risk(tmp_path) is risk
        with journal.open("a", encoding="utf8") as f:
            f.write('\n{"kind":"run","mode":"verify"}')
        assert work._handoff_risk(tmp_path, through_checks=True) is risk
        with journal.open("a", encoding="utf8") as f:
            f.write('\n{"kind":"run"}')
        assert not work._was_sending(tmp_path, None)


def test_tray_access_and_cleanup(app_env):
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    owner = native.Owner(SimpleNamespace(id="example", title="Test"), 73, time.time() + 100)
    client = TestClient(app)
    assert client.get("/api/remote").json()[0]["application_id"] == 73
    assert any(t["payload"].get("window") == "example" for t in client.get("/api/todos").json())
    path = "/api/remote/example"
    data = {"events": [{"t": "native", "action": "show"}]}
    assert client.post(path + "/input", json=data, headers={"x-forwarded-for": "203.0.113.5"}).status_code == 403
    assert client.get(path).json()["phase"] == "waiting"
    assert client.post(path + "/input", json=data).status_code == 200
    assert client.get(path).json()["phase"] == "show"
    owner.close()
    assert client.get(path).status_code == 404
    assert client.post(path + "/input", json=data).status_code == 404


@pytest.mark.parametrize("channel", ["employer site", "email"])
def test_ambiguous_handoff_resumes_web_but_only_verifies_mail(app_env, tmp_path, channel):
    from autoapply import db
    from autoapply.models import UNKNOWN, Application, Job, Task

    with db.session() as s:
        job = Job(source="manual", source_id="handoff", channel=channel, apply_url="https://example.invalid/apply")
        app = Application(job=job, status="executing")
        s.add(app)
        s.flush()
        aid, jid = app.id, job.id
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"kind":"verification_handoff","pressed":true}', encoding="utf8")
    result = SimpleNamespace(record={}, outcome="ready", steps=1, stopped="")
    status = work.settle(aid, jid, "test", "test", "auto", result, tmp_path)["status"]
    with db.session() as s:
        app = s.get(Application, aid)
        retry = s.query(Task).filter_by(kind="apply", ref=f"job:{jid}", status="queued").one()
        assert retry.due_at
        if channel == "email":
            assert status == app.status == UNKNOWN
            assert work.mode_for(app.status, None) == "verify"
        else:
            assert status == "pressed_no_answer"
            assert app.status == "draft_ready"
            assert retry.payload["after"] == "a press that got no answer"


def test_a_window_that_is_not_found_to_put_behind_is_restored_and_the_work_goes_on(monkeypatch):
    """It was an error after three seconds: the browser "could not be opened", for a window in the wrong place."""
    import os
    from types import SimpleNamespace
    from autoapply import nodriver_backend as nd

    put = []
    page = SimpleNamespace(context=SimpleNamespace(browser=SimpleNamespace(_process=SimpleNamespace(pid=1))),
                           send=lambda command: put.append(command) or (1, None))
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(nd, "BEHIND_WAIT", 0.2)
    monkeypatch.setattr(nd, "_behind", lambda pid: 0)
    nd.Page.set_window(page, "away")      # (no error)
    assert len(put) == 3                   # the window asked for, minimized, restored
    put.clear()
    monkeypatch.setattr(nd, "_behind", lambda pid: 1)
    nd.Page.set_window(page, "away")
    assert len(put) == 2                   # found and put behind: not restored in front
