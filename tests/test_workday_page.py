"""Workday boards read through their own pages in the program's browser (2026-11-24).

Workday refused the program's requests from the owner's network - "too many requests" or a security check, whatever their
pace - and "read again at the next scan" meant never: every scan's first request was refused, for a week. The same
board is served to a browser. Here the page is a stand-in: what the program asks of it, and at what pace.
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest

from autoapply import db

POSTS = [{"title": f"Software Intern {i}", "externalPath": f"/job/Toronto/Software-Intern_R{i}", "bulletFields": [f"R{i}"], "locationsText": "Toronto"} for i in range(21)]


class Board:
    """As much of a browser page as the reading uses: goto, title, inner_text, wait_for_timeout, evaluate."""

    def __init__(self, posts=POSTS, check_for: int = 0, refuse_after: int | None = None):
        self.posts, self.check_for, self.refuse_after = posts, check_for, refuse_after
        self.visited: list[str] = []
        self.asked: list[tuple[str, str, float]] = []
        self.clock = 0.0

    def goto(self, url, **k):
        self.visited.append(url)

    def title(self):
        return "Just a moment..." if self.clock < self.check_for else "Careers"

    def inner_text(self, sel):
        return "Checking your browser" if self.clock < self.check_for else "Search for jobs"

    def wait_for_timeout(self, ms):
        self.clock += ms / 1000

    def evaluate(self, js, arg):
        self.asked.append((arg["method"], arg["url"], self.clock))
        if self.refuse_after is not None and len(self.asked) > self.refuse_after:
            return {"status": 429, "json": None}
        if arg["method"] == "POST":
            off = arg["body"]["offset"]
            return {"status": 200, "json": {"jobPostings": self.posts[off:off + 20]}}
        rid = arg["url"].rsplit("_", 1)[-1]
        return {"status": 200, "json": {"jobPostingInfo": {"jobReqId": rid, "jobDescription": f"<p>About {rid}</p>"}, "hiringOrganization": {"name": "Acme Bank"}}}


def test_a_board_is_read_through_its_own_page_at_a_persons_pace(app_env):
    from autoapply.models import Job
    from autoapply.sources import public

    with db.session() as s:
        s.add(Job(source="workday", source_id="acme:R0", company="Acme", title="Software Intern 0", jd_text="x" * 300))
    page = Board(check_for=3)      # (its check of the browser passes by itself after three seconds)
    rows = list(public.workday_in_page(page, "acme.wd3.myworkdayjobs.com", "acme", "Careers", search="intern", keep=lambda t, w: not t.endswith("7"), company="Acme"))
    assert page.visited == ["https://acme.wd3.myworkdayjobs.com/en-US/Careers?q=intern"]
    assert len(rows) == 21 and rows[0]["source_id"] == "acme:R0" and "jd_text" not in rows[0]          # known: only "still online"
    r5 = next(r for r in rows if r["source_id"] == "acme:R5")
    assert r5["jd_text"] == "About R5" and r5["company"] == "Acme Bank" and r5["apply_url"].endswith("/en-US/Careers/job/Toronto/Software-Intern_R5")
    details = [u for m, u, _ in page.asked if m == "GET"]
    assert len(details) == 18 and not any(u.endswith("_R7") or u.endswith("_R17") or u.endswith("_R0") for u in details)   # not read: kept out, or known
    assert [u for m, u, _ in page.asked if m == "POST"] == ["/wday/cxs/acme/Careers/jobs"] * 2
    gaps = [b[2] - a[2] for a, b in zip(page.asked, page.asked[1:])]
    assert min(gaps) >= public.PAGE_GAP_MS / 1000                                                    # one request every few seconds


def test_a_check_only_a_person_can_answer_is_not_answered_and_a_429_rests_the_service(app_env):
    from autoapply.sources import public

    with pytest.raises(public.Challenged):
        list(public.workday_in_page(Board(check_for=10**6), "acme.wd3.myworkdayjobs.com", "acme", "Careers"))
    page = Board(refuse_after=2)
    with pytest.raises(public.Resting):
        list(public.workday_in_page(page, "acme.wd3.myworkdayjobs.com", "acme", "Careers"))
    assert db.get_setting(public.RESTING)["myworkdayjobs.com"]["strikes"] == 1


@pytest.fixture
def boards(app_env, monkeypatch):
    from autoapply import browser, employers

    employers.save([{"id": "td", "name": "TD", "kind": "workday", "enabled": True, "priority": False,
                     "ref": {"host": "td.wd3.myworkdayjobs.com", "tenant": "td", "site": "TD_Bank_Careers", "search": ""}, "url": "https://td.wd3.myworkdayjobs.com/TD_Bank_Careers"}])
    opened: list[tuple[str, Board]] = []
    pages = {"next": [Board()]}

    @contextmanager
    def open_page(tenant_key=None, **k):
        page = pages["next"].pop(0) if pages["next"] else Board()
        opened.append((tenant_key, page))
        yield page

    monkeypatch.setattr(browser, "open_page", open_page)
    only = employers.listing()
    only = [e for e in only if e["id"] == "td"]
    monkeypatch.setattr(employers, "listing", lambda: only)          # (the purpose-built sites are not asked here)
    monkeypatch.setattr(employers, "migrate_legacy", lambda: None)
    monkeypatch.setattr(browser, "needs_window", lambda key: not opened or len(opened) < 2)
    return {"opened": opened, "pages": pages}


def test_a_scan_reads_a_refused_board_in_the_browser_in_the_same_scan(boards, monkeypatch):
    """The program's requests are refused (a rest kept from before): not one is sent, and the board is read through its
    page in this scan - not "at the next scan"."""
    from datetime import datetime, timedelta, timezone

    from autoapply import discover
    from autoapply.models import Job
    from autoapply.sources import public

    db.set_setting(public.RESTING, {"myworkdayjobs.com": {"until": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(), "strikes": 2}})
    import httpx

    monkeypatch.setattr(httpx.Client, "request", lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked while it rests")))
    db.set_setting("intake.enabled", False)
    out = discover.run(notify_user=False)
    assert "TD" not in out["errors"] and out["sources"]["TD"]["new"] == 21
    assert [k for k, _ in boards["opened"]] == ["sources:workday"]
    with db.session() as s:
        assert s.query(Job).filter(Job.source == "workday").count() == 21


def test_a_board_page_that_checks_the_hidden_browser_is_opened_once_more_in_a_window(boards):
    from autoapply import employers
    from autoapply.sources import public

    boards["pages"]["next"] = [Board(check_for=10**6), Board()]
    got = employers.read_in_browser(employers.listing(), ["intern"], lambda *a: True)
    assert len(boards["opened"]) == 2 and got[0][2] is None and len(got[0][0]) == 21
    boards["opened"].clear()
    boards["pages"]["next"] = [Board(check_for=10**6), Board(check_for=10**6)]
    got = employers.read_in_browser(employers.listing(), ["intern"], lambda *a: True)
    assert isinstance(got[0][2], public.Challenged) and got[0][0] is None


def test_a_rested_service_s_boards_are_read_in_the_browser_the_policy_chose_not_an_isolated_one(app_env, monkeypatch):
    """Regression (careers-page-sources): with the regular scan's rest kept for Workday - also one stored with the old
    "page" mark - the scan's fallback still opens the boards through browser.open_page as on master: no public-only
    context, and the backend the browser policy selects (here the ordinary browser), not a forced Playwright."""
    from datetime import datetime, timedelta, timezone

    import httpx

    from autoapply import browser, discover, employers, nodriver_backend
    from autoapply.models import Job
    from autoapply.sources import public

    employers.save([{"id": "td", "name": "TD", "kind": "workday", "enabled": True, "priority": False,
                     "ref": {"host": "td.wd3.myworkdayjobs.com", "tenant": "td", "site": "TD_Bank_Careers", "search": ""}, "url": "https://td.wd3.myworkdayjobs.com/TD_Bank_Careers"}])
    only = [e for e in employers.listing() if e["id"] == "td"]
    monkeypatch.setattr(employers, "listing", lambda: only)
    monkeypatch.setattr(employers, "migrate_legacy", lambda: None)
    db.set_setting("browser.nodriver_enabled", True)
    db.set_setting("browser.rules", [{"tenant": employers.BOARD_PAGES, "backend": "nodriver"}])
    monkeypatch.setattr(browser, "find_chrome", lambda: "chrome")
    monkeypatch.setenv("AUTOAPPLY_ORDINARY_HIDDEN", "1")
    until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    db.set_setting(public.RESTING, {"myworkdayjobs.com": {"until": until, "strikes": 2, "page": True}})
    monkeypatch.setattr(httpx.Client, "request", lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked while it rests")))

    asked: list[dict] = []
    stubbed = browser.open_page          # (conftest's: the real open_page, always hidden)

    def open_page(tenant_key=None, **kw):
        asked.append({"tenant": tenant_key, **kw})
        return stubbed(tenant_key, **kw)

    monkeypatch.setattr(browser, "open_page", open_page)
    pages: list[Board] = []

    @contextmanager
    def ordinary(state, *, headless, executable, args, profile=None, away=False):
        pages.append(Board())
        yield pages[-1]

    monkeypatch.setattr(nodriver_backend, "open_page", ordinary)
    db.set_setting("intake.enabled", False)
    out = discover.run(notify_user=False)
    assert "TD" not in out["errors"] and out["sources"]["TD"]["new"] == 21
    assert asked == [{"tenant": employers.BOARD_PAGES, "url": "https://td.wd3.myworkdayjobs.com/", "operation": "scan"}]
    assert len(pages) == 1 and pages[0].visited          # the ordinary browser the policy chose read the board
    with db.session() as s:
        assert s.query(Job).filter(Job.source == "workday").count() == 21


def test_boards_refused_in_one_browser_are_read_in_the_other(app_env, monkeypatch):
    """A check in the hidden browser, then in a window: the boards move to the other browser, and stay there."""
    from contextlib import contextmanager

    from autoapply import browser, browser_policy, db, employers
    from autoapply.sources import public

    db.set_setting("browser.nodriver_enabled", True)
    opened = []

    @contextmanager
    def open_page(tenant, **kw):
        opened.append(browser_policy.select(tenant, kw.get("url", ""), kw.get("operation", "apply")).backend)
        yield object()

    def rows(page, host, tenant, site, **kw):
        if opened[-1] == "playwright":
            raise public.Challenged("a check")
        return iter([{"source": "workday", "source_id": f"{tenant}:1", "company": "Demo", "title": "Intern",
                      "apply_url": f"https://{host}/{site}/job/Intern_1", "jd_text": "x" * 300}])

    monkeypatch.setattr(browser, "open_page", open_page)
    monkeypatch.setattr(public, "workday_in_page", rows)
    board = {"id": "e1", "name": "Demo", "kind": "workday", "ref": {"host": "demo.wd1.myworkdayjobs.com", "tenant": "demo", "site": "External", "search": ""}}
    got = employers.read_in_browser([board], ["intern"], lambda *a: True)
    assert opened == ["playwright", "playwright", "nodriver"]          # hidden, in a window, the other browser
    assert got[0][2] is None                                            # read, not refused
    opened.clear()
    employers.read_in_browser([board], ["intern"], lambda *a: True)
    assert opened == ["nodriver"]                                       # remembered: no refused try first


def test_boards_refused_from_inside_the_page_are_read_in_the_other_browser(app_env, monkeypatch):
    """The page opens, the service answers 429 to its requests: that browser is refused; the other reads the boards."""
    import time
    from contextlib import contextmanager

    from autoapply import browser, browser_policy, db, employers
    from autoapply.sources import public

    db.set_setting("browser.nodriver_enabled", True)
    opened = []

    @contextmanager
    def open_page(tenant, **kw):
        opened.append(browser_policy.select(tenant, kw.get("url", ""), kw.get("operation", "apply")).backend)
        yield object()

    def rows(page, host, tenant, site, **kw):
        if opened[-1] == "playwright":
            raise public.Resting("myworkdayjobs.com", time.monotonic() + 1800)
        return iter([])

    monkeypatch.setattr(browser, "open_page", open_page)
    monkeypatch.setattr(public, "workday_in_page", rows)
    monkeypatch.setattr(employers, "_wait", lambda page, seconds: None)      # (the stand-in page cannot wait)
    boards = [{"id": f"e{i}", "name": f"Demo {i}", "kind": "workday",
               "ref": {"host": f"demo{i}.wd1.myworkdayjobs.com", "tenant": f"demo{i}", "site": "External", "search": ""}} for i in (1, 2)]
    got = employers.read_in_browser(boards, ["intern"], lambda *a: True)
    assert opened == ["playwright", "nodriver"]
    assert [err for _, _, err in got] == [None, None]
    opened.clear()
    monkeypatch.setattr(public, "workday_in_page", lambda *a, **kw: (_ for _ in ()).throw(public.Resting("myworkdayjobs.com", time.monotonic() + 1800)))
    got = employers.read_in_browser(boards, ["intern"], lambda *a: True)
    assert opened == ["nodriver"]                       # refused there too: said so, no moving back and forth
    assert all(isinstance(err, public.Resting) for _, _, err in got)


class Busy(Board):
    """One page for several boards; the boards named in ``refuse`` are answered 429 (with Retry-After ``retry``)."""

    def __init__(self, refuse=(), retry=""):
        super().__init__(posts=POSTS[:2])
        self.refuse, self.retry = set(refuse), retry

    def evaluate(self, js, arg):
        if arg["url"].split("/")[3] in self.refuse:
            self.asked.append((arg["method"], arg["url"], self.clock))
            return {"status": 429, "json": None, "retry": self.retry}
        return super().evaluate(js, arg)


@pytest.fixture
def several(app_env, monkeypatch):
    from autoapply import browser, employers

    pages: list[Board] = []

    @contextmanager
    def open_page(tenant_key=None, **k):
        yield pages[-1]

    monkeypatch.setattr(browser, "open_page", open_page)
    boards = [{"id": f"b{i}", "name": f"Board {i}", "kind": "workday",
               "ref": {"host": f"b{i}.wd1.myworkdayjobs.com", "tenant": f"b{i}", "site": "External", "search": ""}} for i in (1, 2, 3, 4)]
    return boards, pages


def test_a_429_inside_the_page_is_waited_out_once_and_the_next_board_is_read(several):
    """One board's 429 from inside its page: waited out as long as the service asked (at most WAIT_IN_SCAN), and the
    boards after it are still read. A second 429 ends the turn of the boards that are left."""
    from autoapply import employers
    from autoapply.sources import public

    boards, pages = several
    pages.append(Busy(refuse={"b1"}, retry="5"))
    got = employers.read_in_browser(boards, ["intern"], lambda *a: True)
    assert isinstance(got[0][2], public.Resting) and got[0][2].asked == 5.0
    assert [err for _, _, err in got[1:]] == [None, None, None] and all(len(rows) == 2 for rows, _, _ in got[1:])
    first_after = next(t for _, u, t in pages[-1].asked if "/b2/" in u)
    assert 5 <= first_after < public.WAIT_IN_SCAN          # waited as long as asked, not the longest wait

    db.set_setting(employers.LAST_READ, None)
    pages.append(Busy(refuse={"b1", "b2"}, retry="3600"))      # (asked for an hour: waited the longest a scan waits)
    got = employers.read_in_browser(boards, ["intern"], lambda *a: True)
    assert [type(err) for _, _, err in got] == [public.Resting] * 4 and got[2][0] is None
    assert not any("/b3/" in u or "/b4/" in u for _, u, _ in pages[-1].asked)      # not asked after the second refusal
    assert public.WAIT_IN_SCAN <= next(t for _, u, t in pages[-1].asked if "/b2/" in u) < 2 * public.WAIT_IN_SCAN


def test_each_scan_starts_after_the_board_read_last(several):
    """A refusal that ended the reading early does not starve the boards at the end of the list: the next scan starts
    with the board after the one read last."""
    from autoapply import employers

    boards, pages = several
    pages.append(Busy(refuse={"b2", "b3"}))
    employers.read_in_browser(boards, ["intern"], lambda *a: True)
    assert [u.split("//")[1].split(".")[0] for u in pages[-1].visited] == ["b1", "b2", "b3"]     # b4 not reached
    assert db.get_setting(employers.LAST_READ) == "b1"
    pages.append(Busy())
    got = employers.read_in_browser(boards, ["intern"], lambda *a: True)
    assert [u.split("//")[1].split(".")[0] for u in pages[-1].visited] == ["b2", "b3", "b4", "b1"]
    assert [err for _, _, err in got] == [None] * 4 and [rows[0]["tenant"].split(".")[0] for rows, _, _ in got] == ["b1", "b2", "b3", "b4"]
    assert db.get_setting(employers.LAST_READ) == "b1"
