"""Offline boundaries for built-in readers and the Workday browser fallback."""

from contextlib import nullcontext
from unittest.mock import Mock

import httpx
import pytest

from autoapply import browser, db, employers
from autoapply.sources import bigtech, public


@pytest.mark.parametrize("reader", [bigtech.apple, bigtech.amazon])
@pytest.mark.parametrize("other", ["https://different.example/path", "http://{host}/", "https://{host}:444/"])
def test_builtins_check_every_redirect_before_sending(monkeypatch, reader, other):
    sent = []

    def send(request):
        sent.append(request)
        assert len(sent) <= 2
        target = "/next" if len(sent) == 1 else other.format(host=request.url.host)
        return httpx.Response(307, headers={"location": target})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(send), **kw))
    with pytest.raises(httpx.HTTPError):
        list(reader(["intern"]))
    assert len(sent) == 2 and sent[1].url.path == "/next"
    assert sent[1].url.host == sent[0].url.host
    assert sent[0].method == sent[1].method == ("POST" if reader is bigtech.apple else "GET")


def test_meta_drops_foreign_or_mismatched_cards_before_opening_and_publishing(monkeypatch):
    origin = "https://www.metacareers.com"
    detail = origin + "/profile/job_details/12345678/"
    card = {"id": "12345678", "title": "Intern", "rest": "Remote"}
    page = Mock()
    page.evaluate.side_effect = [[
        dict(card, id="87654321", href=detail),
        dict(card, href=detail.replace("www.metacareers.com", "www.metacareers.com.example")),
        dict(card, href=detail.replace("https:", "http:")),
        dict(card, href=detail.replace("/profile/", "/redirect/profile/")),
        dict(card, href=detail + "?ref=list"),
    ], []]
    page.inner_text.return_value = "Role description"
    opened = Mock(return_value=nullcontext(page))
    monkeypatch.setattr(browser, "open_page", opened)
    rows = list(bigtech.meta(["intern & remote"]))
    assert opened.call_args.kwargs["public_only"] is True
    assert [call.args[0] for call in page.goto.call_args_list] == [
        origin + "/jobsearch/?q=intern+%26+remote&page=1", origin + "/jobsearch/?q=intern+%26+remote&page=2", detail]
    assert [(r["apply_url"], r["jd_text"]) for r in rows] == [(detail, "Role description")]
    route = Mock()
    route.request.method, route.request.url = "GET", "https://different.example/frame"
    page.context.route.call_args.args[1](route)
    route.abort.assert_called_once()
    route.fetch.assert_not_called()


HOST = "demo.wd3.myworkdayjobs.com"
ROOT = "https://" + HOST
JOBS = ROOT + "/wday/cxs/demo/External/jobs"
QUERY = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "intern"}


def route_for(url, method="GET", body=None, redirects=()):
    context = Mock()
    public._workday_routes(HOST, "demo", "External")(context)
    route = Mock()
    route.request.url = url
    route.request.method = method
    route.request.headers = {"content-type": "application/json; charset=utf-8"}
    route.request.post_data_json = body
    route.fetch.side_effect = [Mock(status=302, headers={"location": href}) for href in redirects] + [Mock(status=200)]
    context.route.call_args.args[1](route)
    return route


def test_workday_browser_only_allows_the_current_boards_search_post():
    for url, method, body in [
        (JOBS, "DELETE", QUERY),
        (JOBS.replace("External", "Other"), "POST", QUERY),
        (JOBS.replace("/demo/", "/other/"), "POST", QUERY),
        (JOBS.replace("demo.wd3", "other.wd3"), "POST", QUERY),
        (JOBS.replace("/jobs", "/apply"), "POST", QUERY),
        (JOBS + "?redirect=upload", "POST", QUERY),
        (JOBS, "POST", dict(QUERY, submit=True)),
        (JOBS, "POST", "upload"),
        ("https://different.example/frame", "GET", None),
    ]:
        route = route_for(url, method, body)
        route.fetch.assert_not_called()
        route.abort.assert_called_once()
    route = route_for(JOBS, "POST", QUERY)
    route.fetch.assert_called_once_with(url=JOBS, max_redirects=0, timeout=15000)
    route.fulfill.assert_called_once()
    replay = route_for(JOBS, "POST", QUERY, ["/apply"])
    replay.fetch.assert_called_once()
    replay.abort.assert_called_once()


def test_workday_browser_checks_intermediate_redirects_before_loading_them():
    entry = ROOT + "/en-US/External"
    route = route_for(entry, redirects=["/next", "//different.example/frame"])
    assert [c.kwargs["url"] for c in route.fetch.call_args_list] == [entry, ROOT + "/next"]
    assert all(c.kwargs["max_redirects"] == 0 for c in route.fetch.call_args_list)
    route.abort.assert_called_once()
    route.fulfill.assert_not_called()
    route_for(entry, redirects=["/next"]).fulfill.assert_called_once()


def test_workday_browser_uses_new_public_contexts_without_saved_identities(app_env, monkeypatch):
    db.set_setting("browser.nodriver_enabled", True)
    db.set_setting("browser.rules", [{"tenant": employers.BOARD_PAGES, "backend": "nodriver"}])
    saved = Mock(return_value={"cookies": [{"name": "private"}]})
    monkeypatch.setattr(browser, "load_state", saved)
    monkeypatch.setattr(browser, "with_identities", saved)
    engine = Mock()
    launch = engine.chromium.launch.return_value
    contexts = [Mock(), Mock()]
    launch.new_context.side_effect = contexts
    monkeypatch.setattr(browser, "sync_playwright", lambda: nullcontext(engine))
    monkeypatch.setattr(public, "workday_in_page", lambda *a, **k: iter(()))
    boards = [dict(kind="workday", ref=dict(host=HOST, tenant="demo", site=site)) for site in ("External", "Staff")]
    results = employers.read_in_browser(boards, [], lambda *_: True)
    assert [r[2] for r in results] == [None, None]
    saved.assert_not_called()
    assert launch.new_context.call_count == 2
    for call, ctx in zip(launch.new_context.call_args_list, contexts):
        assert call.kwargs["storage_state"] is None and call.kwargs["service_workers"] == "block"
        ctx.route_web_socket.assert_called_once()
        ctx.route.assert_called_once()
        ctx.close.assert_called_once()


def test_workday_in_page_rejects_bad_board_or_detail_before_fetch(app_env):
    page = Mock()
    with pytest.raises(ValueError):
        list(public.workday_in_page(page, HOST, "other", "External"))
    page.goto.assert_not_called()
    page.title.return_value = "Careers"
    page.inner_text.return_value = "Search jobs"
    page.evaluate.return_value = {"status": 200, "json": {"jobPostings": [{"externalPath": "/job/%2e%2e/other"}]}}
    with pytest.raises(ValueError):
        list(public.workday_in_page(page, HOST, "demo", "External"))
    page.evaluate.assert_called_once()


def test_subresource_limit_prevents_follow_up_requests_on_workday_page(app_env):
    context = Mock()
    public._workday_routes(HOST, "demo", "External")(context)
    handle = context.route.call_args.args[1]
    first = Mock()
    first.request.url, first.request.method = ROOT + "/config", "GET"
    first.fetch.return_value = Mock(status=429, headers={"retry-after": "7200"})
    handle(first)
    assert 7180 < public._kept("myworkdayjobs.com", page=True) <= 7200
    later = Mock()
    later.request.url, later.request.method = ROOT + "/jobs", "GET"
    handle(later)
    later.fetch.assert_not_called()
    later.fulfill.assert_called_once_with(status=429, body="")
    assert db.get_setting(public.RESTING)["myworkdayjobs.com"]["strikes"] == 1
