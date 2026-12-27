from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from autoapply import verification_recovery as recovery
from autoapply.agent import site_wait


ROUTE = "https://apply.example.invalid/company/acme/publication/2b2f1501-625a-4c90-aa02-4919f1830a21"


def test_remember_only_the_route_that_was_blocked():
    assert site_wait.target(ROUTE + "?state=private#token") == ROUTE
    assert site_wait.target("https://example.invalid/jobs/Research%20Engineer/apply") == (
        "https://example.invalid/jobs/Research%20Engineer/apply")
    for url in ("chrome-error://chromewebdata/", "about:blank", "file:///tmp/apply", "https://[invalid",
                "https://user:password@example.invalid/apply", ROUTE + ";jsessionid=private",
                ROUTE + "/user%40example.invalid", ROUTE + "/token/private", ROUTE + "/verify/private"):
        assert not site_wait.target(url)
        assert site_wait.check(None, url)


@pytest.fixture
def ctx():
    state = {}
    token = recovery.current.set(state)
    try:
        yield state
    finally:
        recovery.current.reset(token)


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 524])
def test_temporary_http_response_honors_server_wait(ctx, status):
    def goto(url, **kwargs):
        assert url == ROUTE
        return SimpleNamespace(status=status, headers={"Retry-After": "7200"})

    page = SimpleNamespace(goto=goto, wait_for_timeout=lambda ms: None, evaluate=lambda *args: "")
    assert not site_wait.check(page, ROUTE + "?state=private")
    assert ctx["network"] and ctx["transient_http"]
    assert ctx["retry_after"] == 7200


def test_no_connection_waits_but_an_invalid_link_returns_to_the_agent(ctx):
    def goto(*args, **kwargs):
        raise RuntimeError("net::ERR_CONNECTION_RESET")

    page = SimpleNamespace(goto=goto, url="chrome-error://chromewebdata/", evaluate=lambda *args: True)
    assert not site_wait.check(page, ROUTE)
    assert ctx["network"]
    ctx.clear()

    # The browser interrupted the original request, but its redirect loaded a usable form.
    page.url = ROUTE
    assert site_wait.check(page, ROUTE)
    assert not ctx

    def stale(*args, **kwargs):
        return SimpleNamespace(status=410, headers={})

    page = SimpleNamespace(goto=stale, wait_for_timeout=lambda ms: None, evaluate=lambda *args: "")
    assert site_wait.check(page, ROUTE)
    assert not ctx


def test_only_read_the_application_page_until_it_recovers(app_env):
    from playwright.sync_api import sync_playwright

    def run():
        calls = []

        def respond(route):
            calls.append((route.request.method, route.request.url))
            route.fulfill(content_type="text/html", body=body, headers=headers)

        with sync_playwright() as driver:
            browser = driver.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/*", respond)
            state = {}
            token = recovery.current.set(state)
            try:
                for body, headers, ready, expected in [
                    ("<div id='app'></div>", {}, False, {"network": True}),
                    ("<p>Site is under maintenance</p>", {"Retry-After": "1000"}, False,
                     {"network": True, "maintenance": True, "retry_after": 1000}),
                    ("""<button>Apply</button><script>setTimeout(() => document.body.innerHTML =
                        '<iframe title="captcha" srcdoc="Access is temporarily restricted"></iframe>', 100)</script>""",
                     {"Retry-After": "7200"}, False, {"handoff": "restricted", "retry_after": 7200}),
                    ('<iframe title="captcha" srcdoc="Verify you are human"></iframe>', {}, True, {}),
                    ('<form method="post"><input><button>Apply</button></form>', {}, True, {}),
                ]:
                    state.clear()
                    assert site_wait.check(page, ROUTE) is ready
                    assert expected.items() <= state.items()
                    if ready:
                        assert not state
                assert calls == [("GET", ROUTE)] * 5
                state.clear()
                body = "<button>Apply</button><script>setTimeout(()=>location='/down', 100)</script>"
                headers = {}
                page.route("**/down", lambda route: route.fulfill(
                    status=429, body="<button>Retry</button>", headers={"Retry-After": "7200"}))
                assert not site_wait.check(page, ROUTE)
                assert state["network"] and state["retry_after"] == 7200
            finally:
                recovery.current.reset(token)
                browser.close()

    # A UI test may already own an event loop on the main thread.
    with ThreadPoolExecutor(max_workers=1) as worker:
        worker.submit(run).result()


@pytest.mark.parametrize("engine", ["playwright", "nodriver", "new_tab"])
def test_only_clicks_navigating_the_main_document_set_the_site_delay(app_env, engine):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from autoapply import browser, nodriver_backend

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                body = '<iframe src="/frame"></iframe><a href="/form">Apply</a>'
                if engine == "new_tab":
                    body = body.replace("<a ", "<a target=_blank ")
                self.send_response(200)
            else:
                body = "Please wait"
                self.send_response(429)
                self.send_header("Retry-After", "7200" if self.path == "/form" else "9999")
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

    def visit(page, url):
        state = {"mode": "send"}
        token = recovery.current.set(state)
        try:
            stop = site_wait.observe_documents(page)
            assert stop
            try:
                page.goto(url)
                assert state == {"mode": "send"}
                page.evaluate("() => document.querySelector('a').click()")
                page.wait_for_timeout(500)
                assert state["network"] and state["retry_after"] == 7200
                assert state["blocked_url"] == url + "form"
            finally:
                stop()
        finally:
            recovery.current.reset(token)

    def check(url):
        if engine == "nodriver":
            with nodriver_backend.open_page(None, headless=True, executable=browser.find_chrome(), args=[]) as page:
                visit(page, url)
        else:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as driver:
                chromium = driver.chromium.launch(headless=True)
                visit(chromium.new_page(), url)
                chromium.close()

    if engine == "nodriver" and not browser.find_chrome():
        pytest.skip("Chrome unavailable")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with ThreadPoolExecutor(max_workers=1) as worker:
                worker.submit(check, f"http://127.0.0.1:{server.server_port}/").result()
        finally:
            server.shutdown()


def test_a_retry_button_on_a_gateway_error_is_not_a_recovered_form(ctx):
    from autoapply.agent import verification

    page = SimpleNamespace(url=ROUTE, evaluate=lambda *args: None)
    assert recovery.navigation(ctx, SimpleNamespace(status=503), page)
    verification.clear_wait_if_ready(ctx, page, (False, True, False))
    assert ctx["network"]
    assert not recovery.navigation(ctx, SimpleNamespace(status=200), page)
    verification.clear_wait_if_ready(ctx, page, (False, True, False))
    assert not ctx.get("network")
