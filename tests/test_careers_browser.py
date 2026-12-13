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


def test_meta_keeps_its_existing_reader(monkeypatch):
    """The built-in Meta reader is unchanged: its own search page in the program's browser, as before."""
    origin = "https://www.metacareers.com"
    detail = origin + "/profile/job_details/12345678/"
    page = Mock()
    page.evaluate.side_effect = [[{"id": "12345678", "href": detail + "?ref=list", "title": "Intern", "rest": "Remote"}], []]
    page.inner_text.return_value = "Role description"
    opened = Mock(return_value=nullcontext(page))
    monkeypatch.setattr(browser, "open_page", opened)
    rows = list(bigtech.meta(["intern"]))
    assert opened.call_args.kwargs == {"url": origin, "operation": "scan"}
    assert [call.args[0] for call in page.goto.call_args_list] == [
        origin + "/jobsearch/?q=intern&page=1", origin + "/jobsearch/?q=intern&page=2", detail + "?ref=list"]
    assert [(r["apply_url"], r["jd_text"]) for r in rows] == [(detail, "Role description")]
    page.context.route.assert_not_called()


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
    bad = ["/job/%2e%2e/other", "/job/Intern_R1?x=1", "/job/Intern_R2%23top", "/other/Intern_R3"]
    page.evaluate.return_value = {"status": 200, "json": {"jobPostings": [{"externalPath": path, "title": "Intern"} for path in bad]}}
    report = {}
    # A posting whose address cannot be checked is left out - not the whole board - and never requested.
    assert list(public.workday_in_page(page, HOST, "demo", "External", report=report)) == []
    page.evaluate.assert_called_once()
    assert report["partial"]


def test_workday_skips_one_unsafe_posting_path_and_reads_the_rest(app_env, monkeypatch):
    sent = []

    def answer(request):
        sent.append((request.method, request.url.path))
        if request.method == "POST":
            return httpx.Response(200, json={"jobPostings": [
                {"externalPath": "/job/Remote/Intern_R1?utm=x", "title": "Intern"},
                {"externalPath": "/job/Remote/Intern_R2", "title": "Intern"}]})
        return httpx.Response(200, json={"jobPostingInfo": {"jobReqId": "R2", "jobDescription": "Text"}})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr(public, "PACE", {})
    report = {}
    rows = list(public.workday(HOST, "demo", "External", report=report))
    assert [r["source_id"] for r in rows] == ["demo:R2"] and rows[0]["jd_text"] == "Text"
    assert report["partial"]
    assert sent == [("POST", "/wday/cxs/demo/External/jobs"), ("GET", "/wday/cxs/demo/External/job/Remote/Intern_R2")]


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
