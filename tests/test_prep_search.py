"""Preparation research - searching and reading (prep/search.py): which way of searching is used, the guard on what may
be searched for, the engines' result pages (Bing's and Google's links unwrapped), a check page, and reading a page
(public addresses only, the browser when plain HTTP is refused). No network: the HTTP client, the browser page and the
name lookup are replaced."""
from __future__ import annotations

from urllib.parse import urlparse
import base64
import socket

import httpx
import pytest

from autoapply import db

ADDRESSES = {"careers.acme.example": "93.184.216.34", "forum.example": "93.184.216.35", "intranet.acme.example": "10.1.2.3", "proxied.example": "198.18.0.116",
             "search.brave.com": "93.184.216.36", "api.search.brave.com": "93.184.216.36", "searx.example": "93.184.216.37"}


@pytest.fixture()
def lookup(monkeypatch):
    """Names are looked up in ADDRESSES (no DNS in the tests)."""
    from autoapply.prep import search

    def fake(host, port, *a, **k):
        if host not in ADDRESSES:
            raise socket.gaierror("unknown name")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ADDRESSES[host], port))]

    monkeypatch.setattr(search.socket, "getaddrinfo", fake)
    monkeypatch.setattr(search.net, "proxy_url", lambda: "")
    return fake


def _client(monkeypatch, handler):
    """search._http() gives a client whose requests go to ``handler``."""
    from autoapply.prep import search

    monkeypatch.setattr(search, "_http", lambda: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False, headers={"User-Agent": search.USER_AGENT}))
    monkeypatch.setattr(search, "_http_for", lambda url: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))


ARTICLE = "<html><head><title>Acme Robotics early career assessment</title><script>var x = 1;</script></head><body><h1>Assessment</h1>" + \
          "<p>The assessment takes about 70 minutes and has four tasks.</p>" + "<p>" + "More words about the process. " * 20 + "</p></body></html>"
CHECK = "<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing the site. Verify you are human.</body></html>"


# --- the guard on queries ---------------------------------------------------------------------------------------------

def test_a_query_with_an_email_address_or_the_applicants_name_is_refused(app_env):
    from autoapply.prep import search

    db.set_setting("account.email", "t.applicant@mail.example")
    assert search.clean_query("  Acme Robotics   software intern online assessment ") == "Acme Robotics software intern online assessment"
    for q in ("Acme Robotics assessment someone@else.example", "Test Applicant Acme Robotics interview", "acme robotics applicant interview",
              "t.applicant Acme interview", "Acme interview t.applicant@mail.example"):
        with pytest.raises(ValueError):
            search.clean_query(q)
    # a word of the name that is also the company's (it comes from the posting) is not the applicant's
    assert search.clean_query("Applicant Systems online assessment", allowed="Applicant Systems Data Analyst") == "Applicant Systems online assessment"
    with pytest.raises(ValueError):
        search.clean_query("")


def test_search_itself_refuses_an_email_address(app_env):
    from autoapply.prep import search

    with pytest.raises(ValueError):
        search.search("Acme assessment someone@else.example")


# --- the engines' pages -----------------------------------------------------------------------------------------------

def _bing_link(url: str) -> str:
    return "https://www.bing.com/ck/a?!&&p=abc&ptn=3&u=a1" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=") + "&ntb=1"


BING = f"""<html><body><ol id="b_results">
<li class="b_ad"><h2><a href="https://ads.example/x">An advertisement</a></h2></li>
<li class="b_algo"><h2><a href="{_bing_link('https://careers.acme.example/early-career?team=robots')}">Early careers at Acme Robotics</a></h2>
  <div class="b_caption"><p class="b_lineclamp2">Our assessment has four short tasks.</p></div></li>
<li class="b_algo"><h2><a href="https://forum.example/t/acme-oa">Acme OA experience</a></h2><p>I took it last week, 70 minutes.</p></li>
<li class="b_algo"><h2><a href="https://www.bing.com/videos/search?q=acme">Videos</a></h2></li>
</ol></body></html>"""

GOOGLE = """<html><body><div id="search">
<div class="MjjYud"><div class="g"><a href="/url?q=https://careers.acme.example/students&amp;sa=U&amp;ved=x"><h3>Students - Acme Robotics</h3></a>
  <div class="VwiC3b">Internships and graduate roles.</div></div></div>
<div class="MjjYud"><div class="g"><a href="https://www.google.com/goto?url=CAESsealed" ping="/url?sa=t&amp;url=https://forum.example/t/acme-oa&amp;ved=y"><h3>Acme OA thread</h3></a>
  <div class="VwiC3b">Reports from candidates.</div></div></div>
<div class="MjjYud"><div class="g"><a href="https://www.google.com/goto?url=CAESsealedtoo"><h3>Sealed result</h3></a></div></div>
<div class="MjjYud"><div class="g"><a href="https://forum.example/direct"><h3>Direct link</h3></a></div></div>
</div></body></html>"""


def test_bings_links_are_decoded_and_its_snippets_read(app_env):
    from autoapply.prep import search

    got = search.parse_bing(BING)
    assert [r.url for r in got] == ["https://careers.acme.example/early-career?team=robots", "https://forum.example/t/acme-oa"]
    assert got[0].title == "Early careers at Acme Robotics" and got[0].snippet == "Our assessment has four short tasks."
    assert got[1].snippet == "I took it last week, 70 minutes."
    assert search.bing_url("https://www.bing.com/ck/a?u=a1!!notbase64") == "https://www.bing.com/ck/a?u=a1!!notbase64"


def test_googles_links_are_unwrapped(app_env):
    from autoapply.prep import search

    got = search.parse_google(GOOGLE)
    assert [r.url for r in got] == ["https://careers.acme.example/students", "https://forum.example/t/acme-oa",
                                    "https://www.google.com/goto?url=CAESsealedtoo", "https://forum.example/direct"]
    assert got[0].title == "Students - Acme Robotics" and got[0].snippet == "Internships and graduate roles."


class FakePage:
    """A browser page: each address answers with the HTML that ``sites`` gives for the first match."""

    def __init__(self, sites: dict[str, str]):
        self.sites, self.loaded, self._url, self._html = sites, [], "", ""

    def goto(self, url, timeout=None, **_):
        self.loaded.append(url)
        self._url = url
        self._html = next((h for k, h in self.sites.items() if k in url), "<html><body>nothing</body></html>")
        if self._html == "TIMEOUT":
            raise TimeoutError("nodriver operation timed out")

    def wait_for_timeout(self, ms):
        pass

    def content(self):
        return self._html

    @property
    def url(self):
        return self._url


@pytest.fixture()
def fake_browser(monkeypatch):
    """The research browser is a FakePage (no window, no pace)."""
    from autoapply.prep import search

    page = FakePage({})
    monkeypatch.setattr(search, "PACE", (0.0, 0.0))
    monkeypatch.setattr(search, "browser_backend", lambda: "playwright")
    monkeypatch.setattr(search, "_playwright_installed", lambda: True)
    monkeypatch.setattr(search.Browsing, "get", lambda self: page)
    return page


def test_a_check_page_blocks_that_engine_for_the_run_and_the_other_is_tried(app_env, fake_browser):
    from autoapply.prep import search

    fake_browser.sites = {"bing.com/search": CHECK, "google.com/search": GOOGLE}
    with search.browsing():
        first = search.search("Acme Robotics online assessment", limit=3)
        assert [r.url for r in first] == ["https://careers.acme.example/students", "https://forum.example/t/acme-oa", "https://www.google.com/goto?url=CAESsealedtoo"]
        search.search("Acme Robotics online assessment experience")
    assert sum(urlparse(u).hostname == "www.bing.com" for u in fake_browser.loaded) == 1          # (Bing showed a check: not asked again in this run)
    assert sum(urlparse(u).hostname == "www.google.com" for u in fake_browser.loaded) == 2
    fake_browser.sites = {"bing.com/search": CHECK, "google.com/search": CHECK}
    fake_browser.loaded.clear()
    with pytest.raises(search.Blocked):
        search.search("Acme Robotics online assessment")


def test_google_is_the_engine_when_chosen_and_its_first_load_is_tried_again(app_env, fake_browser):
    from autoapply.prep import search

    db.set_setting("prep.search.engine", "google")
    calls = {"n": 0}

    class Slow(FakePage):
        def goto(self, url, timeout=None, **_):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("nodriver operation timed out")
            super().goto(url)

    page = Slow({"google.com/search": GOOGLE, "bing.com/search": BING})
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(search.Browsing, "get", lambda self: page)
        got = search.search("Acme Robotics online assessment")
    assert calls["n"] == 2 and got[0].url == "https://careers.acme.example/students"


# --- reading a page -----------------------------------------------------------------------------------------------------

def test_a_private_address_is_not_read_not_even_after_a_redirect(app_env, lookup, monkeypatch):
    from autoapply.prep import search

    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.host == "careers.acme.example":
            return httpx.Response(302, headers={"location": "http://intranet.acme.example/secret"})
        return httpx.Response(200, html=ARTICLE)

    _client(monkeypatch, handler)
    for url in ("http://127.0.0.1/x", "http://localhost:8000/api", "http://10.0.0.5/", "http://[::1]/", "http://169.254.169.254/latest", "file:///etc/passwd",
                "http://intranet.acme.example/"):
        p = search.read(url)
        assert p.read == "error" and p.why in ("private_address", "not_http") and p.text == "", url
    p = search.read("https://careers.acme.example/go")
    assert p.read == "error" and p.why == "private_address"
    assert seen == ["https://careers.acme.example/go"]          # (the address it led to was never asked)
    # a name a proxy tool answers with its stand-in address (fake IP, 198.18.0.0/15) is a public name; that address
    # written as such is not
    assert search.public("https://proxied.example/page") == (True, "")
    assert search.public("http://198.18.0.116/page") == (False, "private_address")


def test_a_page_is_read_as_text(app_env, lookup, monkeypatch):
    from autoapply.prep import search

    _client(monkeypatch, lambda req: httpx.Response(200, html=ARTICLE))
    p = search.read("https://careers.acme.example/early-career")
    assert p.read == "ok" and p.title == "Acme Robotics early career assessment"
    assert "takes about 70 minutes" in p.text and "var x" not in p.text and "<p>" not in p.text
    _client(monkeypatch, lambda req: httpx.Response(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"}))
    assert search.read("https://careers.acme.example/guide.pdf").why == "not_html"


def test_an_empty_shell_can_use_the_browser_but_a_refusal_or_challenge_is_not_retried(app_env, lookup, monkeypatch, fake_browser):
    from autoapply.prep import search

    _client(monkeypatch, lambda req: httpx.Response(200, html="<html>Enable JavaScript</html>"))
    fake_browser.sites = {"forum.example/t/ok": ARTICLE, "forum.example/t/checked": CHECK}
    p = search.read("https://forum.example/t/ok")
    assert p.read == "ok" and p.extra["by"] == "browser" and p.extra["http"] == "empty" and "70 minutes" in p.text
    p = search.read("https://forum.example/t/checked")
    assert p.read == "blocked" and p.why == "check_page" and p.text == ""
    # A known refusal or challenge is returned without trying the browser.
    _client(monkeypatch, lambda req: httpx.Response(200, html=CHECK))
    assert search.read("https://forum.example/t/ok").extra["by"] == "http"
    _client(monkeypatch, lambda req: httpx.Response(403, headers={"cf-mitigated": "challenge"}))
    assert search.read("https://forum.example/t/ok").why == "check_page"
    _client(monkeypatch, lambda req: httpx.Response(403, html="Forbidden"))
    assert search.read("https://forum.example/t/ok").why == "http_403"
    # without any browser, what HTTP said stands
    monkeypatch.setattr(search, "browser_backend", lambda: None)
    _client(monkeypatch, lambda req: httpx.Response(429, html="slow down"))
    p = search.read("https://forum.example/t/ok")
    assert p.read == "blocked" and p.why == "http_429"


def test_a_check_known_by_its_title_or_address_and_a_login_wall_are_blocked(app_env, lookup, monkeypatch):
    from autoapply.prep import search

    _client(monkeypatch, lambda req: httpx.Response(200, html="Enable JavaScript"))
    long_text = "<html><head><title>Just a moment...</title></head><body>" + "<p>Humans only. We use advanced security systems.</p>" * 3 + "x " * 400 + "</body></html>"

    class Went(FakePage):
        def __init__(self, to, html_text):
            super().__init__({"": html_text})
            self.to = to

        @property
        def url(self):
            return self.to

    monkeypatch.setattr(search, "PACE", (0.0, 0.0))
    monkeypatch.setattr(search, "browser_backend", lambda: "playwright")
    for to, body, why in (("https://forum.example/member/profile/login?reason=bot-detection", long_text, "check_page"),
                          ("https://forum.example/account/login?next=/t/1", ARTICLE, "login_wall")):
        page = Went(to, body)
        monkeypatch.setattr(search.Browsing, "get", lambda self, page=page: page)
        p = search.read("https://forum.example/t/1")
        assert (p.read, p.why, p.text) == ("blocked", why, ""), to


def test_the_browser_does_not_keep_a_page_that_led_to_a_private_address(app_env, lookup, monkeypatch, fake_browser):
    from autoapply.prep import search

    _client(monkeypatch, lambda req: httpx.Response(200, html="Enable JavaScript"))

    class Moved(FakePage):
        @property
        def url(self):
            return "http://intranet.acme.example/inside"

    page = Moved({"forum.example": ARTICLE})
    monkeypatch.setattr(search.Browsing, "get", lambda self: page)
    p = search.read("https://forum.example/t/ok")
    assert p.read in ("error", "blocked") and p.text == ""


# --- which way of searching -------------------------------------------------------------------------------------------

def test_the_state_for_each_configuration(app_env, monkeypatch):
    from autoapply import llm_openai, llm_sdk, secrets
    from autoapply.prep import search

    monkeypatch.setattr(llm_sdk, "cli_path", lambda: "C:/claude/claude.exe")
    monkeypatch.setattr(search, "browser_backend", lambda: "playwright")
    st = search.state()
    assert st == {**st, "provider": "model", "ready": True, "setting": "auto", "engine": "bing", "search": "browser", "why": ""}

    other = next(iter(llm_openai.PRESETS))
    db.set_setting("llm.provider", other)        # an AI service that has no web search of its own: the program's browser
    st = search.state()
    assert (st["provider"], st["ready"], st["search"]) == ("browser", True, "browser")
    db.set_setting("prep.search.provider", "model")
    assert (search.state()["provider"], search.state()["ready"], search.state()["why"]) == ("none", False, "ai_not_claude_subscription")

    db.set_setting("prep.search.provider", "auto")
    monkeypatch.setattr(search, "browser_backend", lambda: None)
    assert (search.state()["provider"], search.state()["ready"], search.state()["why"]) == ("none", False, "no_browser")

    db.set_setting("prep.search.provider", "brave")
    assert (search.state()["provider"], search.state()["ready"], search.state()["why"]) == ("none", False, "brave_key_missing")
    secrets.put("prep_brave_key", "test-brave-key")
    assert (search.state()["provider"], search.state()["ready"], search.state()["search"]) == ("brave", True, "brave")

    db.set_setting("prep.search.provider", "searxng")
    assert search.state()["why"] == "searxng_url_missing"
    db.set_setting("prep.search.searxng_url", "https://searx.example")
    assert (search.state()["provider"], search.state()["ready"]) == ("searxng", True)

    db.set_setting("llm.provider", "claude_subscription")
    db.set_setting("prep.search.provider", "auto")
    monkeypatch.setattr(llm_sdk, "cli_path", lambda: None)
    # automatic, no model's search and no browser: a search service the applicant set up - Brave first, then SearXNG
    assert (search.state()["provider"], search.state()["search"]) == ("brave", "brave")
    secrets.delete("prep_brave_key")
    assert (search.state()["provider"], search.state()["search"]) == ("searxng", "searxng")
    db.set_setting("prep.search.searxng_url", "")
    assert search.state()["provider"] == "none" and search.state()["why"] == "no_browser" and search.state()["search"] == "none"


def test_the_browser_used_is_the_ordinary_one_only_when_it_is_turned_on(app_env, monkeypatch):
    from autoapply import browser
    from autoapply.prep import search

    backend = search.real_browser_backend       # (the tests' own is "no browser": conftest)
    monkeypatch.setattr(search, "_playwright_installed", lambda: True)
    monkeypatch.setattr(browser, "find_chrome", lambda: "C:/chrome.exe")
    assert backend() == "playwright"
    db.set_setting("browser.nodriver_enabled", True)
    try:
        import nodriver  # noqa: F401
        assert backend() == "nodriver"
    except ImportError:
        assert backend() == "playwright"
    monkeypatch.setattr(search, "_playwright_installed", lambda: False)
    db.set_setting("browser.nodriver_enabled", False)
    assert backend() is None
    assert db.get_setting("browser.nodriver_enabled") is False        # (read, never written)


def test_brave_and_searxng(app_env, lookup, monkeypatch):
    from autoapply import secrets
    from autoapply.prep import search

    asked = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(req)
        if req.url.host == "api.search.brave.com":
            return httpx.Response(200, json={"web": {"results": [{"url": "https://forum.example/t/1", "title": "<strong>Acme</strong> OA", "description": "Four <b>tasks</b>"}]}})
        return httpx.Response(200, json={"results": [{"url": "https://forum.example/t/2", "title": "Acme OA", "content": "It took 70 minutes"}]})

    _client(monkeypatch, handler)
    db.set_setting("prep.search.provider", "brave")
    secrets.put("prep_brave_key", "test-brave-key")
    got = search.search("Acme Robotics online assessment", limit=5)
    assert [(r.url, r.title, r.snippet) for r in got] == [("https://forum.example/t/1", "Acme OA", "Four tasks")]
    assert asked[-1].headers["X-Subscription-Token"] == "test-brave-key" and asked[-1].url.params["q"] == "Acme Robotics online assessment"

    db.set_setting("prep.search.provider", "searxng")
    db.set_setting("prep.search.searxng_url", "https://searx.example/")
    got = search.search("Acme Robotics online assessment")
    assert got[0].url == "https://forum.example/t/2" and asked[-1].url.path == "/search" and asked[-1].url.params["format"] == "json"


def test_without_any_way_of_searching_search_finds_nothing(app_env, monkeypatch):
    from autoapply.prep import search

    monkeypatch.setattr(search, "browser_backend", lambda: None)
    db.set_setting("llm.provider", "anthropic")
    assert search.search("Acme Robotics online assessment") == []
