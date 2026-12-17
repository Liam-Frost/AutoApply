from concurrent.futures import ThreadPoolExecutor
from functools import wraps

import pytest

from autoapply import browser, db, remote
from autoapply.agent import verification
from autoapply.agent.hands import Hands
from autoapply.agent.submission import Observation


def isolated_browser(test):
    # UI tests keep the Playwright loop alive on the suite's main thread.
    @wraps(test)
    def run(*args, **kwargs):
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(test, *args, **kwargs).result()
    return run


@pytest.mark.parametrize("backend", ["playwright", "nodriver"])
@isolated_browser
def test_same_page_after_click_without_repeat(app_env, monkeypatch, backend):
    db.set_setting("browser.nodriver_enabled", True)
    notices = []
    log = []
    def announce(win):
        notices.append(win.id)
        assert remote.get(win.id) is win
        win.send([{"t":"key","k":" "},{"t":"key","k":"Enter"},{"t":"nav","a":"reload"}])
        win.send([{"t": k, "x": 50, "y": y} for y in (35, 125) for k in ("down", "up")])
    monkeypatch.setattr(remote, "announce", announce)
    with browser.real_open_page(None, headless=True, url="https://example.test", operation="apply", backend=backend) as page:
        page.goto("data:text/html,<body></body>")
        page.evaluate("""()=>{
            window.n=0;
            document.body.innerHTML='<input value="kept"><button id="go" style="position:fixed;top:0;left:0;width:200px;height:70px">Apply</button><button type="button" id="check" style="display:none;position:fixed;top:80px;left:0;width:240px;height:100px">Verify you are human</button>';
            go.onclick=()=>{window.n++;go.type="button";go.innerText="Submit application";go.focus();check.style.display="block"};
            check.onclick=()=>{check.remove();go.innerText="Application received"};
        }""")
        trace = Observation(page, lambda kind, **data: log.append((kind, data)))
        trace.start()
        hands = Hands(page)
        hands.final_observation = trace
        original = verification.handoff
        monkeypatch.setattr(verification, "handoff", lambda *a, **kw: original(*a, **kw, seconds=6))
        hands.click(selector="#go")
        assert page.evaluate("()=>[window.n,document.querySelector('input').value]") == [1, "kept"]
        assert len(notices) == 1 and remote.get(notices[0]) is None
        assert [e["state"] for k,e in log if k=="verification_handoff"] == ["waiting","check_result"]
        assert trace.outcome == "page_signal"
        assert "kept" not in str(log)


@isolated_browser
def test_expiry_close_and_invisible_frame(app_env, monkeypatch):
    notices = []
    monkeypatch.setattr(remote, "announce", lambda win: notices.append(win))
    with browser.real_open_page(None, headless=True, url="https://example.test", operation="apply", backend="playwright") as page:
        page.set_content('<iframe title="captcha" style="display:none"></iframe><input>')
        assert verification.probe(page) == (False,True,False)
        wait = page.wait_for_timeout
        assert verification.handoff(page, lambda *a,**k: None, pressed=True, stalled=True, seconds=0.1) == "timeout"
        assert page.wait_for_timeout == wait and remote.get(notices[0].id) is None
        monkeypatch.setattr(remote, "announce", lambda win: win.send([{"t":"close"}]))
        assert verification.handoff(page, lambda *a,**k: None, pressed=False, seconds=3) == "closed"
        assert not page.is_closed()


@isolated_browser
def test_before_submit_recheck_requires_controls(app_env, monkeypatch):
    with browser.real_open_page(None, headless=True, url="https://example.test", operation="apply", backend="playwright") as page:
        page.set_content('<p>Verify you are human</p><button disabled>Next</button>')
        assert verification.probe(page)[0]
        monkeypatch.setattr(remote, "announce", lambda win: page.evaluate("()=>document.querySelector('p').remove()"))
        assert verification.handoff(page, lambda *a,**k: None, pressed=False, seconds=.2) == "timeout"
        page.evaluate("()=>document.querySelector('button').disabled=false")
        monkeypatch.setattr(remote, "announce", lambda win: None)
        assert verification.handoff(page, lambda *a,**k: None, pressed=False, seconds=5) == "recheck"


@isolated_browser
def test_persistent_frame_and_private_timeout(app_env, monkeypatch):
    with browser.real_open_page(None, headless=True, url="https://example.test", operation="apply", backend="playwright") as page:
        page.set_content('<iframe title="captcha"></iframe><button disabled>Next</button>')
        assert verification.probe(page)[0]
        monkeypatch.setattr(remote, "announce", lambda win: page.evaluate("()=>document.querySelector('button').disabled=false"))
        assert verification.handoff(page, lambda *a,**k: None, pressed=False, seconds=4) == "recheck"
        assert verification.probe(page) == (False,True,False)
        assert verification.handoff(page, lambda *a,**k: None, pressed=True, stalled=True, seconds=.2) == "timeout"
        assert page._verification_private


def test_background_traffic_without_a_visible_challenge_returns_to_agent(monkeypatch):
    from autoapply.agent import submission
    calls = []
    class Page:
        url = "https://example.test"
        busy = True

        def wait_for_timeout(self, ms):
            import time
            time.sleep(.05)

        def evaluate(self, code):
            if code == submission._STATE:
                busy, self.busy = self.busy, False
                return [True, busy, ""]
            return ""

    def takeover(*args, **kwargs):
        calls.append(kwargs)
        return "timeout"
    monkeypatch.setattr(verification, "handoff", takeover)
    monkeypatch.setattr(submission, "_STALL_SECONDS", 1.3)
    trace = Observation(Page(), lambda *a,**k: None)
    trace.begin(1,"POST",Page.url+"/challenge-platform/")
    trace.headers(1,200)
    trace.complete(1)
    trace.wait(timeout=3)
    assert not calls
    assert trace.decision == "inspect_page" and trace.outcome == "settled"


@isolated_browser
def test_private_report_cannot_login_send_or_snapshot(app_env, tmp_path, monkeypatch):
    from autoapply.agent.run import Desk
    with browser.real_open_page(None, headless=True, url="https://example.test", operation="apply", backend="playwright") as page:
        page.set_content('<textarea data-aa-secret>test-private-content</textarea>')
        hands = Hands(page)
        assert "test-private-content" not in hands.controls()
        desk = Desk(tmp_path, hands, site="local", mode="send")
        page._verification_private = True
        monkeypatch.setattr(desk, "_try_saved_sign_in", lambda: pytest.fail("unexpected login"))
        desk.report("needs_you","test")
        desk.report("submitted","test", sent=True, confirmation={"words":"received","ties_to_posting":"test"})
        assert not desk.reported["sent"] and not desk.reported["url"] and not desk.reported["shot"]
        assert not (tmp_path / "confirmation.png").exists()
