"""Offline boundaries for built-in readers and the Workday browser fallback."""

from contextlib import nullcontext
from unittest.mock import Mock

import httpx
import pytest

from autoapply import browser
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


def test_workday_in_page_skips_a_bad_detail_path_before_fetch(app_env):
    page = Mock()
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
