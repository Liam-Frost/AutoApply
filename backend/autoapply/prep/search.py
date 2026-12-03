"""Searching the web and reading a page, for the research of a round (research.py) - one interface over the ways the
program can do it.

The ways (the setting ``prep.search.provider``: auto | model | browser | brave | searxng, default auto):
- model: the model's own web search, when the configured AI is the Claude subscription (the bundled CLI with ONLY
  WebSearch and WebFetch allowed - llm_sdk.research; the tool-less entry point stays as it is).
  With this provider research.run lets the model search and fetch itself; ``search()`` / ``read()`` below are the
  program's own and are still used for the program's check of quotes;
- browser: the program's browser on Bing (``prep.search.engine`` = google for Google), a throw-away context with no
  saved sign-ins, paced like a person;
- brave: the Brave Search API with the secret ``prep_brave_key``;
- searxng: a SearXNG instance at ``prep.search.searxng_url``.
``auto`` picks model -> browser -> Brave / SearXNG when the applicant set one up (its key / its address). With
nothing usable there is no web search; the session still works from the invitation, the posting and the applicant's
material, and says so.

Never: the applicant's name, mail, résumé or the invitation's text in a query (``clean_query``); a spoofed user agent;
working around a CAPTCHA, a bot check or a login wall (that page is "blocked", and the engine that showed one is not
used again in the same run).

A research run keeps one browser page for all its searches and reads (``browsing()``); outside one, each call opens
its own and closes it.
"""
from __future__ import annotations

import base64
import contextlib
import html
import ipaddress
import logging
import os
import random
import re
import socket
import sys
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, quote_plus, urljoin, urlparse

from .. import db, net, secrets

log = logging.getLogger("autoapply.prep")

BRAVE_KEY = "prep_brave_key"
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
ENGINES = ("bing", "google")
ENGINE_URLS = {"bing": "https://www.bing.com/search?q={q}&setlang=en", "google": "https://www.google.com/search?q={q}&hl=en"}
PACE = (3.0, 6.0)               # seconds between two loads of the browser: a person's pace, not a crawler's
SETTLE_MS = 2500                # a page's own scripts are given this long after it loaded before it is read
HTTP_TIMEOUT = 15.0
MAX_BYTES = 3_000_000           # a page larger than this is not read
MAX_TEXT = 60_000               # characters of a page's text that are kept
MAX_REDIRECTS = 5
USER_AGENT = "AutoApply (preparation research; one page at a time)"      # an honest name: never another browser's
# What a check page, a challenge or a wall says (the spikes: Glassdoor's "security check", Reddit's, Google's "unusual
# traffic"). Such a page is left as it is - never answered.
CHECK = re.compile(r"unusual traffic|captcha|are you a robot|verify you are (a )?human|not a robot|prove your humanity|press (&|and) hold|just a moment|humans only|"
                   r"checking your browser|access denied|enable javascript and cookies|security check|attention required|"
                   r"正在进行安全验证|请稍候|人机验证", re.I)
REFUSED = (401, 403, 405, 406, 407, 409, 418, 429, 451, 503)      # explicit access failures, handled without an automatic retry
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# A name looked up on a computer behind a proxy tool in "fake IP" mode (Clash, sing-box, Surge - the owner's machine)
# comes back as an address of this range, reserved for network tests and never a host on the internet: the tool connects
# to the real host by its name. Such an address is not a private one. (What the proxy then finds behind the name is not
# known here: a public name that the proxy's own lookup turns into a private address cannot be told apart.)
FAKE_IP = ipaddress.ip_network("198.18.0.0/15")


@dataclass
class Result:
    """One search result: the address (unwrapped from the engine's redirect), its title and the snippet the engine
    showed."""

    url: str
    title: str = ""
    snippet: str = ""


@dataclass
class Page:
    """A page as the program read it.

    ``read``: "ok" (text is the page's readable text), "blocked" (a bot check, a login wall, a refusal - text empty),
    "error" (it could not be fetched: timeout, not HTML, too big, a private address - text empty). ``why``: a short
    reason code when read is not "ok" ("check_page", "http_403", "private_address", "not_http", "not_html", "too_big",
    "timeout", "empty", "no_browser", "error")."""

    final_url: str
    title: str = ""
    text: str = ""
    read: str = "ok"
    why: str = ""
    extra: dict = field(default_factory=dict)      # anything else worth keeping (the engine, the HTTP status, "by": http | browser)
    handoff: Any = field(default=None, repr=False, compare=False)


class Blocked(Exception):
    """The search engine showed a check page: it is not used again in this run."""


# --- which way ---------------------------------------------------------------------------------------------------------

def _setting(key: str, default: str = "") -> str:
    return str(db.get_setting(key) or default).strip()


def _model_ready() -> tuple[bool, str]:
    """The model's own web search: the configured AI is the Claude subscription and its command line is there."""
    from .. import llm, llm_sdk

    if llm.primary() != "claude_subscription":
        return False, "ai_not_claude_subscription"
    if not llm_sdk.cli_path():
        return False, "claude_cli_missing"
    return True, ""


_playwright_seen: dict[str, bool] = {}


def _playwright_installed() -> bool:
    """Is the program's own browser (Playwright's Chromium) installed? Looked up on disk - starting it to find out is
    not quick."""
    root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or ""
    if root == "0":
        try:
            import playwright

            root = str(Path(playwright.__file__).parent / "driver" / "package" / ".local-browsers")
        except ImportError:
            return False
    if not root:
        if sys.platform.startswith("win"):
            root = str(Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ms-playwright")
        elif sys.platform == "darwin":
            root = str(Path.home() / "Library" / "Caches" / "ms-playwright")
        else:
            root = str(Path.home() / ".cache" / "ms-playwright")
    if root not in _playwright_seen:
        try:
            _playwright_seen[root] = any(p.name.startswith("chromium") for p in Path(root).iterdir())
        except OSError:
            _playwright_seen[root] = False
    return _playwright_seen[root]


def browser_backend() -> str | None:
    """The browser research uses: the ordinary one (nodriver) when the applicant turned it on and it can be started
    here, else the program's own (playwright) when it is installed; None when neither. Settings are only read."""
    if db.get_setting("browser.nodriver_enabled"):
        from .. import browser

        usable = bool(db.get_setting("browser.executable") or browser.find_chrome())
        if usable and not (net.mode() == "custom" and db.get_setting("proxy.username")):      # (nodriver has no authenticated proxy)
            try:
                import nodriver  # noqa: F401

                return "nodriver"
            except ImportError:
                pass
    return "playwright" if _playwright_installed() else None


def _own(setting: str) -> tuple[str, bool, str]:
    """The program's own way of searching (for search() and the browser/API research): (provider, ready, why)."""
    if setting == "brave":
        return ("brave", True, "") if secrets.get(BRAVE_KEY) else ("brave", False, "brave_key_missing")
    if setting == "searxng":
        return ("searxng", True, "") if _setting("prep.search.searxng_url") else ("searxng", False, "searxng_url_missing")
    if browser_backend():
        return "browser", True, ""
    return "browser", False, "no_browser"


def state() -> dict:
    """How the web can be searched now, for the session page and the research.

    Returns {"provider": "model" | "browser" | "brave" | "searxng" | "none" (the one ``auto`` or the setting picks
    now), "ready": bool (it can be used now), "setting": the value of prep.search.provider, "engine": "bing" | "google"
    (for the browser), "why": "" or a short reason code when not ready ("ai_not_claude_subscription",
    "claude_cli_missing", "no_browser", "brave_key_missing", "searxng_url_missing"), "search": the program's own way
    that search() / read() use ("browser" | "brave" | "searxng" | "none"), "browser": "nodriver" | "playwright" | ""}.
    Reads settings only; quick; never searches.

    ``auto``: the model's own web search when the configured AI is the Claude subscription, else the program's browser,
    else Brave or SearXNG when the applicant set one up (its key / its address). ``search`` is what research.run falls
    back to when the model's own search cannot be used."""
    from .. import prep

    setting = _setting("prep.search.provider", "auto")
    setting = setting if setting in prep.SEARCH_PROVIDERS else "auto"
    engine = _setting("prep.search.engine", "bing")
    engine = engine if engine in ENGINES else "bing"
    own_setting = setting if setting in ("brave", "searxng") else "browser"
    own, own_ready, own_why = _own(own_setting)
    if setting == "auto" and not own_ready:
        # (no browser here: a search service the applicant set up is used - its key or its address is their choice of it)
        for alt in ("brave", "searxng"):
            p, ok, _ = _own(alt)
            if ok:
                own, own_ready = p, True
                break
    out = {"setting": setting, "engine": engine, "search": own if own_ready else "none", "browser": browser_backend() or ""}
    if setting in ("auto", "model"):
        ok, why = _model_ready()
        if ok:
            return {**out, "provider": "model", "ready": True, "why": ""}
        if setting == "model":
            return {**out, "provider": "none", "ready": False, "why": why}
        if own_ready:
            return {**out, "provider": own, "ready": True, "why": ""}
        return {**out, "provider": "none", "ready": False, "why": own_why}
    if own_ready:
        return {**out, "provider": own, "ready": True, "why": ""}
    return {**out, "provider": "none", "ready": False, "why": own_why}


# --- the guard on what is searched for -------------------------------------------------------------------------------

def _personal() -> list[str]:
    """What of the applicant's must never be in a query: the e-mail address they sign in with (and its name part) and
    their name from the profile."""
    out: list[str] = []
    email = _setting("account.email")
    if email:
        out.append(email.lower())
        local = email.split("@", 1)[0].lower()
        if len(local) >= 4:
            out.append(local)
    try:
        from .. import knowledge

        profile = knowledge.read("profile")
    except Exception:  # noqa: BLE001 - no profile: nothing of it to keep out
        profile = ""
    for m in re.finditer(r"^\s*[-*]\s*(?:\*\*)?(?:full |legal |preferred |first |last |given |family )?name(?:\*\*)?\s*[:：]\s*(.+)$", profile, re.I | re.M):
        name = re.sub(r"[*_`]", "", m.group(1)).strip()
        if name and not re.match(r"(?i)todo\b", name):
            out.append(name.lower())
            out += [w.lower() for w in re.split(r"[\s,]+", name) if len(w) >= 3]
    return list(dict.fromkeys(x for x in out if x))


def clean_query(q: str, *, allowed: str = "") -> str:
    """A query as it may go to a search engine: made of company, role, stage and topic words only. Raises ValueError
    when it holds an e-mail address, or the applicant's name or e-mail from the settings / the profile - a word of the
    name that is also in ``allowed`` (the company and the role, which come from the posting) is not counted. Returns
    the query with its spaces tidied (at most 200 characters)."""
    text = " ".join(str(q or "").split())[:200]
    if not text:
        raise ValueError("an empty query")
    if EMAIL.search(text):
        raise ValueError("a query must not hold an e-mail address")
    low = text.lower()
    ok = {w.lower() for w in re.split(r"[\s,]+", allowed or "") if w}
    for item in _personal():
        if " " in item or "@" in item:
            if item in low:
                raise ValueError("a query must not hold the applicant's name or e-mail")
        elif item not in ok and re.search(r"(?<!\w)" + re.escape(item) + r"(?!\w)", low):
            raise ValueError("a query must not hold the applicant's name or e-mail")
    return text


# --- reading HTML --------------------------------------------------------------------------------------------------------

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "_Node | None") -> None:
        self.tag, self.attrs, self.children, self.parent = tag, attrs, [], parent

    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def text(self) -> str:
        out: list[str] = []

        def walk(n: Any) -> None:
            for c in n.children:
                if isinstance(c, str):
                    out.append(c)
                elif c.tag not in ("script", "style"):
                    walk(c)
        walk(self)
        return " ".join("".join(out).split())

    def find_all(self, pred: Any) -> Iterator["_Node"]:
        for c in self.children:
            if isinstance(c, _Node):
                if pred(c):
                    yield c
                yield from c.find_all(pred)

    def find(self, pred: Any) -> "_Node | None":
        return next(self.find_all(pred), None)

    def up(self, pred: Any) -> "_Node | None":
        n = self.parent
        while n is not None and not pred(n):
            n = n.parent
        return n


class _Tree(HTMLParser):
    """A small tree of an HTML page (the standard library has no DOM; enough for a result list)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        n = _Node(tag, {k: v or "" for k, v in attrs}, self.cur)
        self.cur.children.append(n)
        if tag not in _VOID:
            self.cur = n

    def handle_endtag(self, tag: str) -> None:
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data: str) -> None:
        self.cur.children.append(data)


def _tree(html_text: str) -> _Node:
    t = _Tree()
    try:
        t.feed(html_text or "")
        t.close()
    except Exception:  # noqa: BLE001 - a broken page gives what was read of it
        pass
    return t.root


def bing_url(href: str) -> str:
    """A Bing result's own address: its link goes through bing.com/ck/a?...&u=a1<base64url of the address>."""
    u = urlparse(href or "")
    if ((u.hostname or "") == "bing.com" or (u.hostname or "").endswith(".bing.com")) and u.path.startswith("/ck/"):
        v = (parse_qs(u.query).get("u") or [""])[0]
        if v.startswith("a1"):
            s = v[2:]
            try:
                got = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode("utf-8")
                if got.startswith(("http://", "https://")):
                    return got
            except (ValueError, UnicodeDecodeError):
                pass
    return href


def google_url(href: str, ping: str = "") -> str:
    """A Google result's own address: its link may be a redirect (/url?q=<address> or url=<address>); the ``ping``
    attribute of the link names it too. A redirect whose address is sealed (/goto?url=<sealed>) is kept as it is: it
    leads to the page when it is opened."""
    for cand in (href, urljoin("https://www.google.com/", ping) if ping else ""):
        u = urlparse(cand or "")
        if re.fullmatch(r"(www\.)?google\.[a-z]{2,3}(\.[a-z]{2})?", u.hostname or "") and u.path in ("/url", "/goto", "/interstitial"):
            q = parse_qs(u.query)
            for key in ("q", "url", "adurl"):
                v = (q.get(key) or [""])[0]
                if v.startswith(("http://", "https://")):
                    return v
    return href


def _engine_host(url: str) -> bool:
    h = (urlparse(url).hostname or "").lower()
    return bool(re.search(r"(^|\.)(bing\.com|google\.[a-z.]+|microsoft\.com|msn\.com|gstatic\.com|googleusercontent\.com)$", h))


def parse_bing(html_text: str, base: str = "https://www.bing.com/") -> list[Result]:
    """The results of a Bing page (``li.b_algo``: the link in its h2, the snippet in its caption), in order."""
    out: list[Result] = []
    for li in _tree(html_text).find_all(lambda n: n.tag == "li" and "b_algo" in n.classes()):
        h2 = li.find(lambda n: n.tag == "h2")
        a = h2.find(lambda n: n.tag == "a" and n.attrs.get("href")) if h2 is not None else None
        if a is None:
            continue
        url = bing_url(urljoin(base, a.attrs["href"]))
        cap = li.find(lambda n: n.tag == "p" or "b_caption" in n.classes() or "b_snippet" in n.classes())
        snippet = ""
        if cap is not None:
            p = cap if cap.tag == "p" else (cap.find(lambda n: n.tag == "p") or cap)
            snippet = p.text()
        if url.startswith(("http://", "https://")) and not _engine_host(url):
            out.append(Result(url=url, title=a.text(), snippet=snippet[:500]))
    return out


def parse_google(html_text: str, base: str = "https://www.google.com/") -> list[Result]:
    """The results of a Google page (a link with an h3 in it; the snippet in the result's box), in order."""
    out: list[Result] = []
    for a in _tree(html_text).find_all(lambda n: n.tag == "a" and n.attrs.get("href") and n.find(lambda m: m.tag == "h3") is not None):
        url = google_url(urljoin(base, a.attrs["href"]), a.attrs.get("ping", ""))
        h3 = a.find(lambda m: m.tag == "h3")
        box = a.up(lambda n: n.tag == "div" and bool(n.classes() & {"g", "MjjYud", "tF2Cxc"}))
        snip = box.find(lambda n: bool(n.classes() & {"VwiC3b", "IsZvec", "lEBKkf"}) or "data-sncf" in n.attrs) if box is not None else None
        if url.startswith(("http://", "https://")) and (not _engine_host(url) or "/goto" in url or "/url" in url):
            out.append(Result(url=url, title=h3.text() if h3 is not None else "", snippet=(snip.text() if snip is not None else "")[:500]))
    return out


def html_text(raw: str) -> tuple[str, str]:
    """(title, readable text) of an HTML page: scripts, styles and tags taken out, blocks kept apart by new lines."""
    m = re.search(r"<title[^>]*>(.*?)</title>", raw or "", re.I | re.S)
    title = " ".join(html.unescape(m.group(1)).split())[:300] if m else ""
    body = re.sub(r"(?is)<(script|style|noscript|template|svg|head)\b.*?</\1\s*>", " ", raw or "")
    body = re.sub(r"(?is)<!--.*?-->", " ", body)
    body = re.sub(r"(?i)<(br|/p|/div|/li|/h[1-6]|/tr|/section|/article|/blockquote|/pre)\b[^>]*>", "\n", body)
    body = html.unescape(re.sub(r"(?s)<[^>]+>", " ", body))
    lines = [" ".join(ln.split()) for ln in body.splitlines()]
    return title, "\n".join(ln for ln in lines if ln)[:MAX_TEXT]


CHECK_URL = re.compile(r"bot-detection|captcha|/challenge|cdn-cgi/|/sorry/|/blocked\b|perimeterx|px-captcha|datadome", re.I)
LOGIN_URL = re.compile(r"/(log-?in|sign-?in|signin|auth|sso|account/login|member/profile/login)\b", re.I)


def checked(text: str, title: str = "", url: str = "") -> bool:
    """Is this a check page (a CAPTCHA, a challenge, a "security check") rather than the page? From its address, its
    title or the start of its text (a long page that merely mentions a CAPTCHA is not one)."""
    if url and CHECK_URL.search(urlparse(url).path + "?" + urlparse(url).query):
        return True
    if title and CHECK.search(title):
        return True
    return bool(CHECK.search((text or "")[:3000])) and len(text or "") < 6000


def walled(asked: str, final: str) -> bool:
    """Did the page lead to a sign-in page (a login wall) that the address asked for was not?"""
    return bool(final) and bool(LOGIN_URL.search(urlparse(final).path)) and not LOGIN_URL.search(urlparse(asked).path)


# --- the browser of one run ------------------------------------------------------------------------------------------

class Browsing:
    """One run's browser: one page kept open for all its searches and reads, the engines that showed a check, the
    time of the last load (for the pace)."""

    def __init__(self) -> None:
        self.page: Any = None
        self.opened: Any = None
        self.blocked: set[str] = set()
        self.last = 0.0
        self.failed = ""

    def pace(self) -> None:
        if self.last:
            wait = self.last + random.uniform(*PACE) - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        self.last = time.monotonic()

    def get(self) -> Any:
        """The page (opened the first time it is needed). RuntimeError when no browser can be used."""
        if self.page is not None:
            return self.page
        if self.failed:
            raise RuntimeError(self.failed)
        backend = browser_backend()
        if not backend:
            self.failed = "no browser can be used"
            raise RuntimeError(self.failed)
        from .. import browser

        try:
            # no tenant: a fresh context, no site's saved session; and whatever sign-in of a provider the program adds to
            # every fresh context (identity.share) is taken out again before anything is loaded
            self.opened = browser.open_page(None, headless=True, operation="read", backend=backend)
            page = self.opened.__enter__()
            _forget_sign_ins(page)
        except Exception as e:  # noqa: BLE001
            self.close()
            self.failed = f"the browser could not be opened: {type(e).__name__}: {str(e)[:200]}"
            raise RuntimeError(self.failed) from e
        self.page = page
        return page

    def close(self) -> None:
        opened, self.opened, self.page = self.opened, None, None
        if opened is not None:
            try:
                opened.__exit__(None, None, None)
            except Exception:  # noqa: BLE001 - closing is housekeeping
                log.debug("could not close the research browser", exc_info=True)


def _forget_sign_ins(page: Any) -> None:
    """No cookie in the research browser: a search or a page must not be read as the applicant."""
    ctx = getattr(page, "context", None)
    if ctx is not None and hasattr(ctx, "clear_cookies"):
        ctx.clear_cookies()
        return
    from nodriver import cdp

    page.send(cdp.network.clear_browser_cookies())


_run: ContextVar[Browsing | None] = ContextVar("prep_browsing", default=None)


@contextlib.contextmanager
def browsing() -> Iterator[Browsing]:
    """A research run's browser: search() and read() inside use one page (opened when first needed) and one list of
    engines that showed a check; it is closed at the end."""
    b = _run.get()
    if b is not None:      # (already inside one)
        yield b
        return
    b = Browsing()
    token = _run.set(b)
    try:
        yield b
    finally:
        _run.reset(token)
        b.close()


# --- searching -----------------------------------------------------------------------------------------------------------

def _http() -> Any:
    import httpx

    kw: dict[str, Any] = {"timeout": HTTP_TIMEOUT, "follow_redirects": False, "trust_env": False, "headers": {"User-Agent": USER_AGENT, "Accept-Language": "en"}}
    proxy = net.proxy_url()
    if proxy:
        kw["proxy"] = proxy
    return httpx.Client(**kw)


def _http_for(url: str) -> Any:
    """An HTTP client for ``url``: through the proxy unless the setting says to reach that host directly."""
    import httpx

    if net.bypassed(urlparse(url).hostname or ""):
        return httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=True, trust_env=False, headers={"User-Agent": USER_AGENT})
    c = _http()
    c.follow_redirects = True
    return c


def _brave(query: str, limit: int) -> list[Result]:
    key = secrets.get(BRAVE_KEY)
    if not key:
        return []
    with _http_for(BRAVE_URL) as c:
        r = c.get(BRAVE_URL, params={"q": query, "count": max(1, min(20, limit))}, headers={"X-Subscription-Token": key, "Accept": "application/json"})
    if r.status_code != 200:
        raise RuntimeError(f"Brave Search answered HTTP {r.status_code}")
    items = ((r.json() or {}).get("web") or {}).get("results") or []
    strip = lambda s: " ".join(html.unescape(re.sub(r"<[^>]+>", "", str(s or ""))).split())  # noqa: E731
    return [Result(url=str(i.get("url")), title=strip(i.get("title")), snippet=strip(i.get("description"))[:500]) for i in items if str(i.get("url") or "").startswith("http")][:limit]


def _searxng(query: str, limit: int) -> list[Result]:
    base = _setting("prep.search.searxng_url").rstrip("/")
    if not base:
        return []
    url = base + "/search"
    with _http_for(url) as c:
        r = c.get(url, params={"q": query, "format": "json"}, headers={"Accept": "application/json"})
    if r.status_code != 200:
        raise RuntimeError(f"SearXNG answered HTTP {r.status_code}" + (" (its JSON output may be turned off: search.formats)" if r.status_code == 403 else ""))
    items = (r.json() or {}).get("results") or []
    return [Result(url=str(i.get("url")), title=str(i.get("title") or "")[:300], snippet=" ".join(str(i.get("content") or "").split())[:500])
            for i in items if str(i.get("url") or "").startswith("http")][:limit]


def _engine_search(b: Browsing, engine: str, query: str, limit: int) -> list[Result]:
    """One search on one engine in the run's page. Raises Blocked on a check page."""
    page = b.get()
    url = ENGINE_URLS[engine].format(q=quote_plus(query))
    tries = 2 if engine == "google" else 1      # (Google's first load timed out once in the spike: it is tried again once)
    for n in range(tries):
        b.pace()
        try:
            page.goto(url, timeout=30000)
            break
        except Exception:  # noqa: BLE001
            if n + 1 >= tries:
                raise
    page.wait_for_timeout(SETTLE_MS)
    raw = page.content() or ""
    where = str(page.url or "")
    results = parse_google(raw) if engine == "google" else parse_bing(raw)
    title, body = html_text(raw)
    if (len(results) < 3 and checked(body, title)) or (where and CHECK_URL.search(urlparse(where).path)):
        raise Blocked(f"{engine} showed a check page")
    return results[:limit]


def search(query: str, *, limit: int = 8) -> list[Result]:
    """Search the web with the program's provider (the browser, Brave or SearXNG - as state() picks; with provider
    "model", the first of the others that is usable). ``query`` is made by the caller from company, role title, stage and
    topic words only (clean_query). Returns at most ``limit`` results, in the engine's order, addresses unwrapped from
    the engine's redirects ([] when nothing usable is configured or nothing was found). Raises Blocked when the engine
    shows a check page - in the browser after the other engine was tried too (an engine that showed one is not used
    again in this run)."""
    if EMAIL.search(query or ""):
        raise ValueError("a query must not hold an e-mail address")
    st = state()
    own = st["search"]
    if own == "brave":
        return _brave(query, limit)
    if own == "searxng":
        return _searxng(query, limit)
    if own != "browser":
        return []
    first = st["engine"]
    order = [first] + [e for e in ENGINES if e != first]
    with browsing() as b:
        last: Exception | None = None
        for engine in order:
            if engine in b.blocked:
                continue
            try:
                return _engine_search(b, engine, query, limit)
            except Blocked as e:
                b.blocked.add(engine)
                log.info("research search: %s", e)
                last = e
        raise last if last is not None else Blocked("every search engine showed a check page in this run")


# --- reading a page ----------------------------------------------------------------------------------------------------

def public(url: str) -> tuple[bool, str]:
    """May the program read this address: http(s), and a host that is on the public internet - not this computer, not
    a private or link-local network. (ok, why)."""
    try:
        u = urlparse(url or "")
        port = u.port
    except ValueError:
        return False, "not_http"
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        return False, "not_http"
    host = u.hostname.lower().rstrip(".")
    if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        return False, "private_address"
    literal = True
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        literal = False
        try:
            ips = list({ipaddress.ip_address(i[4][0].split("%", 1)[0]) for i in socket.getaddrinfo(host, port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)})
        except (socket.gaierror, UnicodeError, OSError):
            # (a name this computer cannot look up: where the proxy looks names up, it may still be reached through it)
            return (True, "") if net.proxy_url() else (False, "error")
    for ip in ips:
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if not literal and ip in FAKE_IP:
            continue        # (a proxy's stand-in for the name: the proxy connects to the real host)
        if not ip.is_global or ip.is_multicast:
            return False, "private_address"
    return True, ""


def _get(url: str) -> Page:
    """Read anonymously, distinguishing an explicit refusal from an empty JavaScript shell."""
    import httpx

    current = url
    try:
        with _http() as c:
            for _ in range(MAX_REDIRECTS + 1):
                ok, why = public(current)
                if not ok:
                    return Page(final_url=current, read="error", why=why, extra={"by": "http"})
                with c.stream("GET", current) as r:
                    if r.is_redirect and r.headers.get("location"):
                        current = urljoin(current, r.headers["location"])
                        continue
                    status = r.status_code
                    if r.headers.get("cf-mitigated", "").lower() == "challenge":
                        return Page(final_url=current, read="blocked", why="check_page", extra={"by": "http", "status": status})
                    if status in REFUSED:
                        return Page(final_url=current, read="blocked", why=f"http_{status}", extra={"by": "http", "status": status})
                    if status >= 400:
                        return Page(final_url=current, read="error", why=f"http_{status}", extra={"by": "http", "status": status})
                    kind = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
                    if kind and kind not in ("text/html", "application/xhtml+xml", "text/plain"):
                        return Page(final_url=current, read="error", why="not_html", extra={"by": "http", "status": status, "type": kind})
                    if int(r.headers.get("content-length") or 0) > MAX_BYTES:
                        return Page(final_url=current, read="error", why="too_big", extra={"by": "http", "status": status})
                    data = bytearray()
                    for chunk in r.iter_bytes():
                        data += chunk
                        if len(data) > MAX_BYTES:
                            return Page(final_url=current, read="error", why="too_big", extra={"by": "http", "status": status})
                    raw = bytes(data).decode(r.encoding or "utf-8", errors="replace")
                break
            else:
                return Page(final_url=current, read="error", why="too_many_redirects", extra={"by": "http"})
    except httpx.TimeoutException:
        return Page(final_url=current, read="error", why="timeout", extra={"by": "http"})
    except Exception as e:  # noqa: BLE001 - a page that cannot be had is said, not raised
        return Page(final_url=current, read="error", why="error", extra={"by": "http", "error": f"{type(e).__name__}: {str(e)[:200]}"})
    title, text = html_text(raw) if kind != "text/plain" else ("", raw[:MAX_TEXT])
    if checked(text, title, current):
        return Page(final_url=current, title=title, read="blocked", why="check_page", extra={"by": "http", "status": status})
    if walled(url, current):
        return Page(final_url=current, title=title, read="blocked", why="login_wall", extra={"by": "http", "status": status})
    if len(text) < 200 or re.search(r"enable javascript|requires javascript|javascript is (disabled|required)", text[:2000], re.I):
        return Page(final_url=current, title=title, read="blocked", why="empty", extra={"by": "http", "status": status})
    return Page(final_url=current, title=title, text=text, extra={"by": "http", "status": status})


def browser_result(url: str, final: str, raw: str, status: int) -> Page:
    ok, why = public(final)
    extra = {"by": "browser", "status": status}
    if not ok:
        return Page(final_url=final, read="error", why=why, extra=extra)
    if len(raw) > MAX_BYTES:
        return Page(final_url=final, read="error", why="too_big", extra=extra)
    title, text = html_text(raw)
    if checked(text, title, final):
        return Page(final_url=final, title=title, read="blocked", why="check_page", extra=extra)
    if walled(url, final):
        return Page(final_url=final, title=title, read="blocked", why="login_wall", extra=extra)
    if status >= 400:
        return Page(final_url=final, title=title, read="blocked" if status in REFUSED else "error", why=f"http_{status}", extra=extra)
    if len(text) < 200:
        return Page(final_url=final, title=title, read="blocked", why="empty", extra=extra)
    return Page(final_url=final, title=title, text=text, extra=extra)


def _in_browser(url: str) -> Page:
    """The page read in the run's browser (no saved sign-in)."""
    try:
        with browsing() as b:
            page = b.get()
            b.pace()
            try:
                response = page.goto(url, timeout=30000)
            except Exception as e:  # noqa: BLE001
                if "timeout" in f"{type(e).__name__} {e}".lower():
                    return Page(final_url=url, read="error", why="timeout", extra={"by": "browser"})
                raise
            page.wait_for_timeout(SETTLE_MS)
            final = str(page.url or url)
            ok, why = public(final)
            if not ok:      # (it led somewhere the program does not read: what is there is not kept)
                return Page(final_url=final, read="error", why=why, extra={"by": "browser"})
            raw = page.content() or ""
    except RuntimeError as e:
        if "no browser" in str(e) or "could not be opened" in str(e):
            return Page(final_url=url, read="error", why="no_browser", extra={"by": "browser", "error": str(e)[:300]})
        return Page(final_url=url, read="error", why="error", extra={"by": "browser", "error": str(e)[:300]})
    except Exception as e:  # noqa: BLE001
        return Page(final_url=url, read="error", why="error", extra={"by": "browser", "error": f"{type(e).__name__}: {str(e)[:200]}"})
    status = getattr(response, "status", 0)
    return browser_result(url, final, raw, status if isinstance(status, int) else 0)


_source_reader: ContextVar[Any] = ContextVar("prep_source_reader", default=None)


@contextlib.contextmanager
def source_reader(reader: Any) -> Iterator[None]:
    token = _source_reader.set(reader)
    try:
        yield
    finally:
        _source_reader.reset(token)


def read(url: str) -> Page:
    """Read one public page: an anonymous HTTP GET first (through net's proxy setting, a short timeout, HTML only, size
    limited, public http(s) addresses only - no private / loopback address, checked again on every redirect). An empty
    shell that needs scripts is read in the program's browser, using a fresh context without saved sign-ins.
    An explicit refusal or challenge is returned to the caller without an automatic retry. A page that cannot be read has read "blocked" or "error"
    and why."""
    ok, why = public(url)
    if not ok:
        return Page(final_url=url, read="error", why=why)
    got = _get(url)
    if got.read != "blocked" or got.why != "empty":
        return got
    if not browser_backend():
        return got
    reader = _source_reader.get()
    seen = (reader or _in_browser)(got.final_url or url)
    if seen.read == "error" and seen.why in ("no_browser", "error"):
        return got          # (the browser could not be used: what HTTP said stands)
    seen.extra = {**seen.extra, "http": got.why}
    return seen
