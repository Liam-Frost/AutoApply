import json
import time
import pytest
from types import SimpleNamespace

from autoapply import remote
from autoapply.agent import native_handoff as native, verification, work


@pytest.mark.parametrize("probe,expected", [((False, True, False), "check_result"),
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


def test_handoff_prevents_auto_retry_after_ambiguous_result(tmp_path):
    journal = tmp_path / "journal.jsonl"
    for event in (dict(state="native_control", pressed=False), dict(state="waiting", pressed=True)):
        journal.write_text(json.dumps(dict(kind="verification_handoff", **event)) + '\n'
                           + json.dumps(dict(kind="report", not_sent="uncertain")), encoding="utf8")
        assert work._was_sending(tmp_path, None)
        assert work._handoff_risk(tmp_path)
        with journal.open("a", encoding="utf8") as f:
            f.write('\n{"kind":"run","mode":"verify"}')
        assert work._handoff_risk(tmp_path, through_checks=True)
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


def test_ambiguous_handoff_only_schedules_verification(app_env, tmp_path, monkeypatch):
    from autoapply import lifecycle, tasks
    from autoapply.models import UNKNOWN

    calls = []
    monkeypatch.setattr(lifecycle, "outcome_unknown", lambda *args: calls.append("unknown"))
    monkeypatch.setattr(tasks, "enqueue_later", lambda *args, **kwargs: calls.append("check"))
    monkeypatch.setattr(tasks, "enqueue", lambda *args, **kwargs: pytest.fail("unexpected resend"))
    monkeypatch.setattr(work, "folder_of", lambda app_id: tmp_path)
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"kind":"verification_handoff","pressed":true}', encoding="utf8")
    result = SimpleNamespace(record={}, outcome="ready", steps=1, stopped="")
    assert work.settle(1, 2, "test", "test", "auto", result, tmp_path)["status"] == UNKNOWN
    assert calls == ["unknown", "check"]
    assert work.mode_for(UNKNOWN, None) == "verify"
    with journal.open("a", encoding="utf8") as f:
        f.write('\n{"kind":"run","mode":"verify"}')
    assert work.settle(1, 2, "test", "test", "verify", result, tmp_path)["status"] == UNKNOWN
    assert calls == ["unknown", "check"]
