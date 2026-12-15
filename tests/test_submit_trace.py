from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import time

import pytest

from autoapply import browser, db
from autoapply.agent.hands import Hands
from autoapply.agent.submission import Observation


@pytest.mark.parametrize("backend", ["playwright", "nodriver"])
def test_trace_watches_non_candidate_and_disconnect(backend, app_env):
    db.set_setting("browser.nodriver_enabled", True)
    received = []

    class Server(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<button disabled>Apply</button>')

        def do_POST(self):
            received.append(self.path)
            if self.path == "/lost":
                self.close_connection = True
                return
            time.sleep(1.5)
            self.send_response(422)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b'{"error":"invalid email private@example.test"}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Server) as first, ThreadingHTTPServer(("127.0.0.1", 0), Server) as second:
        for srv in (first, second):
            Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{first.server_port}"
        other = f"http://127.0.0.1:{second.server_port}/form?secret"
        try:
            with browser.real_open_page(None, headless=True, url=url, operation="apply", backend=backend) as page:
                page.goto(url)
                entries = []
                watcher = Observation(page, lambda kind, **data: entries.append(data))
                with pytest.raises(ValueError):
                    watcher.arm(17, 15, False)
                page.evaluate("()=>{window.__aaAt=document.querySelector('button')}")
                with pytest.raises(ValueError):
                    watcher.arm(17, 15, True)
                page.evaluate("""()=>{document.body.insertAdjacentHTML('beforeend',
                    '<div id="cover" style="position:fixed;inset:0"></div>')}""")
                with pytest.raises(ValueError):
                    watcher.arm(17, 15, True)
                page.evaluate("()=>document.querySelector('#cover').remove()")
                page.evaluate("()=>document.querySelector('button').disabled=false")
                with pytest.raises(ValueError):
                    watcher.arm(17, 15, False)
                page.evaluate("""url=>{
                    const b=document.querySelector('button'); b.disabled=false;
                    b.onclick=async()=>{
                      b.disabled=true;
                      await fetch('/lost',{method:'POST'}).catch(()=>{});
                      await fetch(url,{method:'POST'});
                      b.disabled=false; b.innerText='Unable to apply';
                    }
                }""", other)
                watcher.start()
                hands = Hands(page)
                hands.final_observation = watcher
                hands.click(selector="button")
                watcher.finish()
                assert len(entries) == 1 and entries[0]["click_seen"]
                assert entries[0]["outcome"] == "page_signal"
                lost, cross = entries[0]["writes"]
                assert lost["state"] == "failed"
                assert not cross["candidate"] and cross["status"] == 422 and cross["reason"] == "validation"
                assert "private" not in str(entries) and "secret" not in str(entries)
                assert received == ["/lost", "/form?secret"]
        finally:
            first.shutdown()
            second.shutdown()


def test_pending_cancel_and_timeout():
    class Page:
        url = "https://example.test"

        def evaluate(self, code):
            return ""

    entries = []
    trace = Observation(Page(), lambda kind, **data: entries.append(data))
    trace.begin(1, "POST", Page.url)
    trace.complete(1, failure="ERR_ABORTED private")
    trace.begin(2, "PUT", Page.url)
    trace.headers(2, 200)
    trace.wait(timeout=0)
    assert entries[0]["outcome"] == "timeout"
    assert [w["state"] for w in entries[0]["writes"]] == ["cancelled", "pending"]
    assert "private" not in str(entries)


@pytest.mark.parametrize("busy,message,status", [(True, "Application received", 200),
                                               (False, "Please try again later", 422)])
def test_terminal_quiet_period(busy, message, status):
    class Page:
        url = "https://example.test"

        def evaluate(self, code):
            return [True, busy, message] if "s?.clicked" in code else message

        def wait_for_timeout(self, ms):
            time.sleep(ms / 1000)

    trace = Observation(Page(), lambda *a, **kw: None)
    trace.begin(1, "POST", Page.url)
    trace.headers(1, status)
    trace.complete(1)
    trace.wait(timeout=3)
    assert trace.outcome == "page_signal"


def test_auto_click_does_not_repeat_on_uncertainty(app_env, tmp_path):
    from autoapply.agent import run, work

    class Page:
        url = "https://example.test"

        def on(self, *args):
            pass

    hands = Hands(Page())
    presses = []
    hands.click = lambda **kw: presses.append(kw) or "waiting"
    desk = run.Desk(tmp_path, hands, site="local", mode="auto")
    token = work._initial_draft.set(None)
    try:
        assert desk.sending().startswith("noted")
        click = next(t.fn for t in desk.guard(hands.tools()) if t.name == "click")
        click(selector="button")
        with pytest.raises(ValueError):
            click(selector="button")
        assert len(presses) == 1
    finally:
        work._initial_draft.reset(token)


def test_a_press_refused_before_the_page_does_not_spend_the_one_press(app_env, tmp_path):
    """A real run: the final button was covered when the press was checked, nothing was clicked, and every later
    action was refused - the application, filled in full, stopped unsent. The refused press is not the press."""
    from autoapply.agent import run, work
    from autoapply.agent.submission import NotPressed

    class Page:
        url = "https://example.test"

        def on(self, *args):
            pass

    hands = Hands(Page())
    presses = []

    def press(**kw):
        if not presses:
            presses.append("refused")
            raise NotPressed("Final button disabled, covered or moved. Nothing was pressed.")
        presses.append("pressed")
        return "waiting"

    hands.click = press
    desk = run.Desk(tmp_path, hands, site="local", mode="auto")
    token = work._initial_draft.set(None)
    try:
        assert desk.sending().startswith("noted")
        click = next(t.fn for t in desk.guard(hands.tools()) if t.name == "click")
        with pytest.raises(NotPressed):
            click(selector="button")
        click(selector="button")
        with pytest.raises(ValueError):
            click(selector="button")      # ... and the press that did go through is the only one
        assert presses == ["refused", "pressed"]
    finally:
        work._initial_draft.reset(token)
