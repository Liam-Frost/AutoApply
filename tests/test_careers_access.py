"""Offline checks for public career-site discovery."""

import httpx
import pytest

from autoapply import employers
from autoapply.sources.careers_access import inspect_site


@pytest.mark.parametrize("host", ["boards.greenhouse.io", "job-boards.eu.greenhouse.io"])
def test_embedded_board_uses_tenant_not_widget(host):
    board = employers.detect(f"https://{host}/embed/job_board/?lang=en&for=demo%2Dteam_2")
    assert board == employers.detect(f"https://{host}/demo-team_2/jobs/42")
    assert board["ref"] == {"board": "demo-team_2"}


@pytest.mark.parametrize("query", ["", "for=", "for=a&for=b", "for=a&for=", "for=..%2Fother", "for=a%23b"])
def test_unresolved_embed_never_picks_a_tenant(query):
    assert employers.detect(f"https://boards.greenhouse.io/embed/job_board?{query}")["kind"] == "page"


HOME = "https://example.test/careers"
BOARD = "https://jobs.lever.co/demo"
FRAME = "https://boards.greenhouse.io/embed/job_board?for=demo"


def test_confirmed_home_checks_each_candidate_before_and_after_access():
    calls = []

    def respond(request):
        calls.append(str(request.url))
        assert "cookie" not in request.headers
        if str(request.url) == HOME:
            return httpx.Response(200, headers={"set-cookie": "demo=1"}, text=f"""
                <footer><a class="jobs" href="https://jobs.lever.co/other">Partner</a></footer>
                <section id="jobs"><a href="{BOARD}">Apply</a></section>
                <iframe src="{FRAME}"></iframe>
                <iframe src="https://unknown.test/board"></iframe>
                <script src="https://jobs.ashbyhq.com/script"></script>""")
        owner = "Demo" if str(request.url) == BOARD else "Unrelated"
        return httpx.Response(200, text=f'<meta property="og:site_name" content="{owner}">')

    found = inspect_site(HOME, "Demo", transport=httpx.MockTransport(respond))
    assert calls == [HOME, BOARD, FRAME]
    assert {row.url: row.reason for row in found} == {
        BOARD: "verified", FRAME: "confirm", "https://jobs.lever.co/other": "confirm",
        "https://jobs.ashbyhq.com/script": "confirm",
        "https://unknown.test/board": "confirm",
    }


@pytest.mark.parametrize("destination", ["https://unknown.test/jobs", "https://jobs.lever.co/other",
                                          "https://jobs.ashbyhq.com/demo"])
def test_redirect_cannot_delegate_a_boards_access(destination):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": BOARD if len(calls) == 1 else destination})

    found = inspect_site(HOME, "Demo", transport=httpx.MockTransport(respond))
    assert calls == [HOME, BOARD]
    assert [(row.url, row.reason) for row in found] == [(destination, "confirm")]


@pytest.mark.parametrize(("status", "reason"), [(403, "restricted"), (429, "restricted"), (503, "failed")])
def test_inaccessible_site_is_not_empty(status, reason):
    transport = httpx.MockTransport(lambda request: httpx.Response(status))
    assert inspect_site(HOME, "Demo", transport=transport)[0].reason == reason


def test_cycle_is_reported_without_repeating_a_request():
    calls = []

    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": HOME})

    assert inspect_site(HOME, "Demo", transport=httpx.MockTransport(respond))[0].reason == "redirect_loop"
    assert calls == [HOME]


@pytest.mark.parametrize(("url", "title", "expected"), [
    ("https://jobs.ashbyhq.com/demo/1", "Engineer @ Demo", "verified"),
    ("https://job-boards.greenhouse.io/demo/jobs/42", "Job Application for Engineer at Demo", "verified"),
    ("https://jobs.ashbyhq.com/demo/1", "Engineer @ Demo Systems", "confirm"),
    ("https://jobs.ashbyhq.com/demo/1", "Engineer @ Other", "confirm"),
])
def test_direct_job_action_and_platform_title(url, title, expected):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(200, text=f"""
                <nav><a href="{url}">View <span>open positions</span></a></nav>
                <section id="jobs"><a href="https://jobs.lever.co/demo/login">Log in</a></section>
                <footer><a href="{BOARD}">See all openings</a></footer>""")
        return httpx.Response(200, text=f'<title>{title}</title><meta property="og:site_name" content="Demo">')

    found = inspect_site(HOME, "Demo", transport=httpx.MockTransport(respond))
    assert calls == [HOME, url]
    assert {x.url: x.reason for x in found} == {url: expected, BOARD: "confirm"}


def test_oracle_static_resource_boundary(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    origin = "https://demo.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/DEMO/jobs"
    static = "https://static.oracle.com/cdn/fa/demo/main.js"
    page = Mock()
    monkeypatch.setattr(readers.browser, "open_page", lambda *a, **kw: nullcontext(page))
    get = Mock(return_value=httpx.Response(200, content=b"test"))
    monkeypatch.setattr(httpx, "get", get)

    def visit(url, oracle=True, method="GET", resource="script"):
        with readers.public_page(origin, oracle_site=oracle):
            handle = page.context.route.call_args.args[1]
            route = Mock()
            route.request.url = url
            route.request.method = method
            route.request.resource_type = resource
            route.request.headers = {"cookie": "local-only"}
            handle(route)
            route.fetch.assert_not_called()
            return route

    for url in (static + "?token=private", static.replace("fa/", "other/"), static.replace("demo", ".."),
                static.replace("oracle.com", "oracle.com.example.test"), static.replace("main.js", "api")):
        visit(url).abort.assert_called_once()
    visit(static, method="POST").abort.assert_called_once()
    visit(static, resource="document").abort.assert_called_once()
    get.assert_not_called()
    visit(static).fulfill.assert_called_once()
    get.assert_called_once_with(static, timeout=15, follow_redirects=False)
    get.return_value = httpx.Response(302, headers={"location": HOME})
    visit(static).abort.assert_called_once()
    assert get.call_count == 2


def test_other_sites_get_their_cdn_files_without_cookies_and_count_what_was_refused(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers, public

    cdn = "https://cdn.example.net/app/main.js"
    page = Mock()
    monkeypatch.setattr(readers.browser, "open_page", lambda *a, **kw: nullcontext(page))
    get = Mock(return_value=httpx.Response(200, content=b"code", headers={
        "content-type": "text/javascript", "set-cookie": "a=b", "access-control-allow-origin": "*"}))
    monkeypatch.setattr(httpx, "get", get)
    blocked = []

    def visit(url, method="GET", resource="script"):
        route = Mock()
        route.request.url, route.request.method, route.request.resource_type = url, method, resource
        route.request.headers = {"cookie": "local-only"}
        page.context.route.call_args.args[1](route)
        route.fetch.assert_not_called()
        return route

    with readers.public_page(HOME, blocked=blocked):
        fetched = visit(cdn)
        fetched.fulfill.assert_called_once()
        assert fetched.fulfill.call_args.kwargs["headers"] == {"content-type": "text/javascript",
                                                              "access-control-allow-origin": "*"}
        get.assert_called_once_with(cdn, timeout=15, follow_redirects=False, headers=public.UA)
        visit(cdn.replace("main.js", "style.css"), resource="stylesheet").fulfill.assert_called_once()
        # Another site's data, a page of another site, a form sent anywhere, a file with a token: refused.
        for url, method, resource in [("https://api.example.net/jobs", "GET", "fetch"),
                                      ("https://api.example.net/jobs", "GET", "xhr"),
                                      ("https://other.example.net/", "GET", "document"),
                                      (HOME + "/search", "POST", "fetch"),
                                      (cdn + "?token=private", "GET", "script")]:
            visit(url, method, resource).abort.assert_called_once()
        get.return_value = httpx.Response(404)
        visit(cdn).abort.assert_called_once()
    assert get.call_count == 3
    # Every refused script, XHR or fetch is counted, so that the page is never read as a complete list.
    assert blocked == ["https://api.example.net/jobs", "https://api.example.net/jobs", HOME + "/search",
                       cdn + "?token=private", cdn]


@pytest.mark.parametrize("mode", ["scroll", "timeout", "empty"])
def test_oracle_listing_total_and_infinite_scroll(monkeypatch, mode):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    url = "https://demo.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/DEMO/"
    e = {"name": "Demo", "url": url + "jobs", **employers.detect(url)}
    page = Mock()
    monkeypatch.setattr(readers, "public_page", lambda *a, **kw: nullcontext(page))
    page.get_by_role.return_value.count.return_value = 0
    page.locator.return_value.inner_text.return_value = "No jobs" if mode == "empty" else "Job search results 2"
    first = dict(url=url + "job/1", title="Intern", location="Remote")
    second = dict(first, url=url + "job/2")
    page.evaluate.side_effect = [[]] if mode == "empty" else [
        [first, first, dict(first, url=url.replace("DEMO", "OTHER") + "job/42")], [first, second]]
    if mode == "timeout":
        page.wait_for_function.side_effect = TimeoutError()
    rows = list(readers.oracle(e, lambda *_: False))
    assert [r["source_id"].split(":")[-1] for r in rows] == {
        "empty": [], "scroll": ["1", "2"], "timeout": ["1"]}[mode]
    assert bool(e.get("partial")) == (mode == "timeout")
    if mode != "empty":
        page.locator.return_value.last.scroll_into_view_if_needed.assert_called_once()


@pytest.mark.parametrize(("url", "kind"), [
    ("https://demo.eightfold.ai/careers", "eightfold"),
    ("https://demo.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/DEMO/jobs", "oracle"),
    ("https://demo.wd1.myworkdayjobs.com/External", "workday"),
])
def test_host_based_boards_and_disabled_aliases(url, kind):
    calls = []

    def read(request):
        calls.append(str(request.url))
        html = f'<iframe src="{url}"></iframe>' if str(request.url) == HOME else '<meta property="og:site_name" content="Demo">'
        return httpx.Response(200, text=html)

    assert employers.detect(url)["kind"] == kind
    transport = httpx.MockTransport(read)
    assert inspect_site(HOME, "Demo", transport=transport)[0].reason == "verified"
    calls.clear()
    inspect_site(HOME, "Demo", transport=transport, excluded=[url + "?lang=fr"])
    assert calls == [HOME]


def test_distinct_job_links_confirm_one_board_but_never_an_indirect_reference():
    calls = []
    root = "https://boards.greenhouse.io/demo/jobs/"
    def read(req):
        url = str(req.url)
        calls.append(url)
        if url == HOME:
            return httpx.Response(200, text=f"""
                <main><a href="{root}101">Engineer</a><a href="{root}102">Writer</a></main>
                <footer><a href="{BOARD}/21">Engineer</a><a href="{BOARD}/22">Writer</a></footer>""")
        if url == root + "101":
            return httpx.Response(301, headers={"location": url.replace("boards.", "job-boards.")})
        return httpx.Response(200, text="<title>Jobs at Demo</title>")

    found = inspect_site(HOME, "Demo", transport=httpx.MockTransport(read))
    assert calls == [HOME, root + "101", root.replace("boards.", "job-boards.") + "101"]
    assert sorted(hit.reason for hit in found) == ["confirm", "verified"]


@pytest.mark.parametrize(("owner", "tenant", "reason"), [
    ("Demo", "demo", "verified"), ("Demo Labs", "demo", "confirm"), ("Demo", "other", "confirm")
])
def test_workday_identity_and_filter_retention(owner, tenant, reason):
    from types import SimpleNamespace
    from autoapply import careers

    url = "https://demo.wd3.myworkdayjobs.com/Staff?q=intern"
    def read(req):
        if str(req.url) == HOME:
            return httpx.Response(200, text=f'<a href="{url}">Staff positions</a>')
        return httpx.Response(200, text=f"""<meta property="og:description" content="{owner} is hiring.">
                            <script>const cfg = {{tenant: "{tenant}", siteId: "Staff"}}</script>""")
    found = inspect_site(HOME, "Demo", transport=httpx.MockTransport(read))
    assert [hit.reason for hit in found] == [reason]
    follow = SimpleNamespace(sites=[])
    careers._merge(follow, found)
    assert follow.sites[0]["ref"]["search"] == "intern"


@pytest.mark.parametrize("hidden", ["hidden", "aria-hidden=true", 'style="display: none"', 'class="d-none"'])
def test_inactive_html_cannot_close_an_open_posting(monkeypatch, hidden):
    from autoapply import careers_review

    body = f"<div {hidden}><span>This job is no longer available.</span></div><a>Apply to this position</a>"
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(200, text=body))
    assert careers_review.check("https://demo.test/jobs/123") == "unknown"


@pytest.mark.parametrize("suffix", [";jsessionid=private", "%3Bjsessionid%3Dprivate", "/token/private"])
def test_session_paths_never_reach_samples_or_site_detection(suffix):
    from autoapply import careers
    from autoapply.sources.careers_access import _public_link

    url = "https://demo.test/jobs/123" + suffix
    assert not _public_link("", url)
    assert not careers._target(url)


@pytest.mark.parametrize(("name","title","reason"), [
    ("Demo","Demo jobs","verified"), ("Other","Demo jobs","confirm"), ("Demo","Other jobs","confirm")
])
def test_lever_list_title_must_agree_with_employer_and_metadata(name, title, reason):
    def read(req):
        if str(req.url) == HOME:
            return httpx.Response(200, text=f'<section id="jobs"><a href="{BOARD}">View roles</a></section>')
        return httpx.Response(200, text=f'<title>{name}</title><meta property="og:title" content="{title}">')
    found = inspect_site(HOME, "Demo", transport=httpx.MockTransport(read))
    assert [candidate.reason for candidate in found] == [reason]


def test_redirect_after_a_same_origin_hop_is_checked_before_request(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers
    page = Mock()
    monkeypatch.setattr(readers.browser, "open_page", lambda *a, **kw: nullcontext(page))
    route = Mock()
    route.request.url, route.request.method = HOME, "GET"
    route.fetch.side_effect = [
        Mock(status=302, headers={"location": "/jobs"}),
        Mock(status=302, headers={"location": "https://another.test/jobs"})]
    with readers.public_page(HOME):
        page.context.route.call_args.args[1](route)
    assert [call.kwargs["url"] for call in route.fetch.call_args_list] == [HOME, "https://example.test/jobs"]
    route.abort.assert_called_once()
    route.fulfill.assert_not_called()


def test_late_fetch_disposal_does_not_release_the_request(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    page = Mock()
    page.is_closed.return_value = False
    monkeypatch.setattr(readers.browser, "open_page", lambda *a, **kw: nullcontext(page))
    route = Mock()
    route.request.url, route.request.method = HOME, "GET"
    route.fetch.return_value = Mock(status=200)
    route.fulfill.side_effect = readers.BrowserError("Fetch response has been disposed")
    with readers.public_page(HOME):
        intercept = page.context.route.call_args.args[1]
        with pytest.raises(readers.BrowserError):
            intercept(route)
    intercept(route)
    route.continue_.assert_not_called()


def test_public_hosts_check_dns_labels_separately():
    from autoapply.sources.careers_access import _public_link

    for host in ("jobs.demo-site.test", "a.example.test", "x" * 63 + ".test", "xn--bcher-kva.test"):
        url = "https://" + host + "/careers"
        assert _public_link("", url) == url
    for host in ("-demo.test", "demo-.test", "demo..test", "demo.123", "demo.internal",
                 "a" * 64 + ".test", "a." * 126 + "test", "-" * 20000 + ".test"):
        assert _public_link("", "https://" + host + "/careers") is None


@pytest.mark.parametrize("label", [
    "External candidates", "Search Jobs & Apply", "Search for a job", "Explore careers",
    "Browse or search LAB staff positions", "DEMO Careers", "Apply externally", "FIND YOUR NEXT ROLE",
    "Law faculty openings", "Search Open Staff Positions (External Only)", "Search administrator and staff jobs",
    "Career Opportunities", "Full-time positions", "Part-time positions", "Search for staff opportunities",
])
def test_public_board_actions_need_target_confirmation(label):
    url = "https://demo.wd3.myworkdayjobs.com/en-US/LAB"
    calls = []

    def read(req):
        calls.append(str(req.url))
        if str(req.url) == HOME:
            return httpx.Response(200, text=f'<a href="{url}"><span>{label}</span></a>')
        return httpx.Response(200, text='<meta property="og:site_name" content="Other">')

    assert inspect_site(HOME, "Demo", transport=httpx.MockTransport(read))[0].reason == "confirm"
    assert calls == [HOME, url]


def test_fallback_links_require_explicit_actions_and_concrete_board_roots():
    root = "https://demo.wd3.myworkdayjobs.com/"
    calls = []

    def read(req):
        calls.append(str(req.url))
        if str(req.url) == HOME:
            return httpx.Response(200, text=f"""
                <noscript><a href="{root}Staff">Search for a job</a>
                    <a href="{root}Sponsor">Visit sponsor</a>
                    <iframe src="{root}Frame"></iframe></noscript>
                <footer><noscript><a href="{root}Partner">Search for a job</a></noscript></footer>
                <template><a href="{root}Hidden">Apply externally</a></template>
                <a href="{root}Other/job/42">External candidates</a>
                <a href="{root}login">New applicant portal</a>
                <a href="{root}Third">Another Careers</a>
                <a href="{root}Unknown">Browse or search XYZ staff positions</a>""")
        return httpx.Response(200, text='<meta property="og:site_name" content="Demo">')

    rows = inspect_site(HOME, "Demo", transport=httpx.MockTransport(read))
    assert calls == [HOME, root + "Staff"]
    assert [r.url for r in rows if r.reason == "verified"] == [root + "Staff"]


@pytest.mark.parametrize(("intro", "extra", "expected"), [
    ("As one of the largest colleges, the Demo College creates new opportunities.", "", "verified"),
    ("Located in a large city, Demo College is a school.", "", "verified"),
    ("Welcome. The Demo College creates new opportunities. Visit www.demo.edu.evil.test.", "", "confirm"),
    ("A partner of Demo College. Visit www.demo.edu.", "", "confirm"),
    ("The Demo College is hiring.", 'siteId: "Other"', "confirm"),
    ("The Demo College is hiring.", 'tenant: "other"', "confirm"),
    ("The Demo College is hiring.", '<meta property="og:site_name" content="Other">', "confirm"),
])
def test_workday_intro_requires_consistent_ownership(intro, extra, expected):
    home = "https://hr.demo.edu/jobs"
    url = "https://demo.wd3.myworkdayjobs.com/Staff"

    def read(req):
        if str(req.url) == home:
            return httpx.Response(200, text=f'<a href="{url}">Staff positions</a>')
        return httpx.Response(200, text=f"""<meta property="og:description" content="{intro}">
            <script>const cfg = {{tenant: "demo", siteId: "Staff"}}</script>{extra}""")

    assert inspect_site(home, "Demo College", transport=httpx.MockTransport(read))[0].reason == expected


@pytest.mark.parametrize(("mode", "verified"), [
    ("match", True), ("other", False), ("redirect", False), ("job", False), ("missing", False),
    ("conflict", False), ("title", False), ("timeout", False), ("mixed", False),
])
def test_oracle_portal_requires_a_matching_listing_and_employer(monkeypatch, mode, verified):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    home = "https://demo.test/careers"
    root = "https://ex.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/EXT/"
    page = Mock()
    page.url = root + "jobs" if mode != "redirect" else root.replace("EXT", "OTHER") + "jobs"
    page.title.return_value = "Search Jobs - EX Candidate Experience page Careers" if mode != "title" else "Page not found"
    page.locator.return_value.first.get_attribute.return_value = root.replace("EXT", "OTHER" if mode == "job" else "EXT") + "job/1"
    if mode == "timeout":
        page.locator.return_value.first.wait_for.side_effect = readers.BrowserError("timeout")
    owner = "Other" if mode == "other" else "Demo"
    legal = "© 2026 Demo & Co. All rights reserved.\n" + owner + " & Co. is an equal opportunity employer."
    if mode == "mixed":
        legal += "\nOther is an equal opportunity employer."
    page.locator.return_value.all_inner_texts.return_value = [] if mode == "missing" else [legal]
    monkeypatch.setattr(readers, "public_page", lambda *a, **kw: nullcontext(page))

    def read(url):
        if url == home:
            return httpx.Response(200, text=f'<a href="{root}requisitions">Join our team</a>')
        if url == root + "requisitions":
            return httpx.Response(302, headers={"location": root + "jobs"})
        assert url == root + "jobs"
        name = "Other" if mode == "conflict" else "EX Candidate Experience page"
        return httpx.Response(200, text=f"""<title>EX Candidate Experience page</title>
            <meta property="og:site_name" content="{name}">
            <meta property="og:title" content="EX Candidate Experience page Careers">""")

    def fetch(client, url):
        response = read(url)
        response.request = httpx.Request("GET", url)
        return response

    monkeypatch.setattr(httpx.Client, "get", fetch)
    hit, = inspect_site(home, "Demo", rendered=lambda _: [])
    assert hit.reason == ("verified" if verified else "confirm")
    if mode == "conflict":
        page.goto.assert_not_called()
    else:
        assert hit.url == page.goto.call_args.args[0] == root + "jobs"


def test_discovery_respects_short_persisted_cooldown_and_slower_pace(app_env, monkeypatch):
    from autoapply.sources import public

    service = "myworkdayjobs.com"
    for attr in ("_last", "_refused", "_strikes", "_pace", "_rest", "_answered"):
        monkeypatch.setattr(public, attr, {})
    now = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(public, "_kept", lambda who: max(0, 1030 - now[0]))
    public._pace[service] = 6.0
    times = []

    def request(client, method, url):
        times.append(now[0])
        return httpx.Response(200, text='<meta property="og:site_name" content="Demo">',
                              request=httpx.Request(method, url))

    monkeypatch.setattr(httpx.Client, "request", request)
    for tenant in ("demo", "other"):
        inspect_site(f"https://{tenant}.wd3.myworkdayjobs.com/Staff", "Demo")
    assert times == [1030, 1050]


@pytest.mark.parametrize("change", ["jobs", "tenant", "site", "account", "secret"])
def test_legacy_oracle_listing_redirects_only_to_its_own_jobs(monkeypatch, change):
    from autoapply.sources import careers_readers as readers

    root = "https://ex.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/EXT/"
    dest = {"jobs": "jobs", "site": "../OTHER/jobs", "tenant": root.replace("ex.", "other.") + "jobs",
            "account": "login", "secret": "jobs?token=private"}[change]

    def get(url, **kwargs):
        assert url == root + "requisitions" and not kwargs["follow_redirects"]
        return httpx.Response(302, headers={"location": dest}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    assert readers._oracle_listing(root + "jobs") == root + "jobs"
    if change == "jobs":
        assert readers._oracle_listing(root + "requisitions") == root + "jobs"
    else:
        with pytest.raises(ValueError):
            readers._oracle_listing(root + "requisitions")


@pytest.mark.parametrize("mode", ["matching", "foreign", "unrelated", "no_owner", "mixed", "different_host", "wrong_site"])
def test_workday_department_needs_its_own_contact_and_independent_owner(mode):
    home = "https://hr.demo.edu/careers"
    root = "https://demo.wd1.myworkdayjobs.com/"
    student = root + ("Partner" if mode == "unrelated" else "DemoStudentJobs")
    staff = root.replace("wd1", "wd2" if mode == "different_host" else "wd1") + "DemoStaffJobs"

    def read(req):
        if str(req.url) == home:
            return httpx.Response(200, text=f'<a href="{student}">Student postings</a><a href="{staff}">Staff postings</a>')
        site = req.url.path[1:]
        if str(req.url) == student:
            if mode == "wrong_site":
                site = "Other"
            desc = "We are hiring. Contact https://demo.edu.evil.test" if mode == "foreign" else "We hire students. Contact https://demo.edu/jobs."
        else:
            desc = "Other is hiring." if mode == "no_owner" else "DEMO - Leading school As one of the largest, Demo College is hiring."
        meta = '<meta property="og:site_name" content="Other">' if mode == "mixed" and str(req.url) == student else ""
        return httpx.Response(200, text=f"""<meta property="og:description" content="{desc}">{meta}
            <script>const cfg = {{tenant: "demo", siteId: "{site}"}}</script>""")

    rows = inspect_site(home, "Demo College", transport=httpx.MockTransport(read))
    assert {row.url: row.reason for row in rows} == {
        staff: "confirm" if mode == "no_owner" else "verified",
        student: "verified" if mode == "matching" else "confirm",
    }


@pytest.fixture
def workday_clock(app_env, monkeypatch):
    """Fresh pacing state for Workday and a clock that only moves when the program waits."""
    from autoapply.sources import public

    for attr in ("_last", "_refused", "_strikes", "_pace", "_rest", "_answered"):
        monkeypatch.setattr(public, attr, {})
    now = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda s: now.__setitem__(0, now[0] + s))
    return now


def answers(monkeypatch, reply):
    """Every request of the program's HTTP clients goes to ``reply(url)``; returns the (time, url, user agent) sent."""
    import time

    sent = []

    def request(client, method, url, **kw):
        sent.append((time.monotonic(), str(url), client.headers.get("user-agent")))
        response = reply(str(url))
        response.request = httpx.Request(method, url)
        return response

    monkeypatch.setattr(httpx.Client, "request", request)
    return sent


def test_discovery_waits_out_a_short_limit_and_asks_once_more(workday_clock, monkeypatch):
    from autoapply.sources import public

    replies = iter([httpx.Response(429, headers={"Retry-After": "5"}),
                    httpx.Response(200, text='<meta property="og:site_name" content="Demo">')])
    sent = answers(monkeypatch, lambda url: next(replies))
    hit, = inspect_site("https://demo.wd3.myworkdayjobs.com/Staff", "Demo")
    assert hit.reason != "restricted" and not hit.retry_after
    assert len(sent) == 2 and sent[1][0] - sent[0][0] >= 5
    assert {agent for *_, agent in sent} == {public.UA["User-Agent"]}
    assert not public._kept("myworkdayjobs.com") and not public._probe_kept("myworkdayjobs.com")


def test_a_long_discovery_limit_keeps_scans_and_the_browser_free(workday_clock, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime
    from unittest.mock import Mock
    from autoapply.sources import public

    until = format_datetime(datetime.now(timezone.utc) + timedelta(hours=2), usegmt=True)
    sent = answers(monkeypatch, lambda url: httpx.Response(429, headers={"Retry-After": until})
                   if "/wday/" not in url else httpx.Response(200, json={"jobPostings": []}))
    for tenant in ("demo", "second"):
        hit, = inspect_site(f"https://{tenant}.wd3.myworkdayjobs.com/Staff", "Demo")
        assert hit.reason == "restricted" and 7100 < hit.retry_after <= 7200
    # Asked once: the other tenant waits as long as the site asked, without a request of its own.
    assert len(sent) == 1
    assert public._kept("myworkdayjobs.com") == 0
    # The regular scan of a board already followed is not stopped by it ...
    assert list(public.workday("third.wd5.myworkdayjobs.com", "third", "External")) == []
    assert sent[-1][1] == "https://third.wd5.myworkdayjobs.com/wday/cxs/third/External/jobs"
    # ... and neither is reading a board in the browser.
    page = Mock()
    page.goto.return_value = Mock(status=200)
    page.title.return_value = "Careers"
    page.inner_text.return_value = "Jobs"
    page.evaluate.return_value = {"status": 200, "json": {"jobPostings": []}}
    assert list(public.workday_in_page(page, "third.wd5.myworkdayjobs.com", "third", "External")) == []
    page.goto.assert_called_once()


def test_a_limit_without_retry_after_rests_discovery_briefly_and_longer_each_time(workday_clock, monkeypatch):
    from autoapply.sources import public

    sent = answers(monkeypatch, lambda url: httpx.Response(429))
    hit, = inspect_site("https://demo.wd3.myworkdayjobs.com/Staff", "Demo")
    # 30 s are waited out and the page asked once more; then 60 s, longer than a discovery waits.
    assert len(sent) == 2 and sent[1][0] - sent[0][0] >= 29
    assert hit.reason == "restricted" and hit.retry_after == 60
    assert not public._kept("myworkdayjobs.com")


def test_trial_reads_and_rechecks_keep_their_limit_apart_but_scans_keep_theirs(workday_clock, monkeypatch):
    from autoapply.sources import public

    answers(monkeypatch, lambda url: httpx.Response(429, headers={"Retry-After": "600"}))
    entry = {"kind": "workday", "name": "Demo", "preview_only": True,
             "ref": {"host": "demo.wd3.myworkdayjobs.com", "tenant": "demo", "site": "Staff"}}
    with pytest.raises(public.Resting):
        list(employers.rows_for(entry, [], lambda *_: True))
    assert not public.PROBING.get()
    with httpx.Client() as client, pytest.raises(public.Resting):
        public._send(client, "GET", "https://demo.wd3.myworkdayjobs.com/en-US/Staff/job/X_R1", probe=True)
    assert not public._kept("myworkdayjobs.com") and 500 < public._probe_kept("myworkdayjobs.com") <= 600
    # The regular scan is as before: a long limit rests the service for the scans, at least half an hour.
    entry.pop("preview_only")
    with pytest.raises(public.Resting):
        list(employers.rows_for(entry, [], lambda *_: True))
    assert public._kept("myworkdayjobs.com") >= 1790


def test_a_429_inside_the_board_page_rests_the_scans_half_an_hour(app_env):
    """As on master: the page's own request told to wait rests the service for the regular scans (at least half an
    hour, kept across restarts) and ends the read."""
    from unittest.mock import Mock
    from autoapply import db
    from autoapply.sources import public

    page = Mock()
    page.title.return_value = "Careers"
    page.inner_text.return_value = "Jobs"
    page.evaluate.return_value = {"status": 429, "json": None}
    with pytest.raises(public.Resting):
        list(public.workday_in_page(page, "demo.wd3.myworkdayjobs.com", "demo", "Staff"))
    assert page.evaluate.call_count == 1
    assert public._kept("myworkdayjobs.com") >= 1790
    assert "page" not in db.get_setting(public.RESTING)["myworkdayjobs.com"]


@pytest.mark.parametrize("resource,first,attempts,ok", [
    ("font", 200, 0, False), ("image", 200, 0, False), ("script", 429, 1, False),
    ("script", 302, 1, False), ("script", None, 2, True),
])
def test_oracle_skips_decorations_and_retries_only_interrupted_assets(monkeypatch, resource, first, attempts, ok):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    page = Mock()
    monkeypatch.setattr(readers.browser, "open_page", lambda *a, **kw: nullcontext(page))
    get = Mock(side_effect=[httpx.Response(first) if first else httpx.ReadTimeout("lost"), httpx.Response(200)])
    monkeypatch.setattr(httpx, "get", get)
    with readers.public_page("https://demo.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/DEMO/jobs",
                             oracle_site=True):
        route = Mock()
        ext = {"font": "woff2", "image": "svg"}.get(resource, "js")
        route.request.url = "https://static.oracle.com/cdn/fa/demo/main." + ext
        route.request.method = "GET"
        route.request.resource_type = resource
        page.context.route.call_args.args[1](route)
        assert get.call_count == attempts
        route.fetch.assert_not_called()
        assert route.fulfill.called == ok and route.abort.called != ok


@pytest.mark.parametrize("visible,body", [(False, "No jobs"), (True, "Job search results 25\nNo jobs")])
def test_oracle_hidden_or_contradictory_empty_state_is_not_success(monkeypatch, visible, body):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    url = "https://demo.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/DEMO/jobs"
    page = Mock()
    monkeypatch.setattr(readers, "public_page", lambda *a, **kw: nullcontext(page))
    page.get_by_text.return_value.first.is_visible.return_value = visible
    page.locator.return_value.inner_text.return_value = body
    page.evaluate.return_value = []
    with pytest.raises(ValueError, match="No verifiable Oracle listing"):
        list(readers.oracle({"url": url, **employers.detect(url)}, lambda *_: False))


@pytest.mark.parametrize("limit,complete", [(90, True), (81, False)])
def test_oracle_long_list_stops_at_reported_total_or_before_budget(monkeypatch, limit, complete):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    url = "https://demo.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/DEMO/"
    entry = {"name": "Demo", "url": url + "jobs", **employers.detect(url)}
    page = Mock()
    monkeypatch.setattr(readers, "public_page", lambda *a, **kw: nullcontext(page))
    monkeypatch.setattr(readers, "_ORACLE_MAX_PAGES", limit)
    page.get_by_role.return_value.count.return_value = 0
    page.locator.return_value.inner_text.return_value = "Job search results 83"
    page.evaluate.side_effect = [[dict(url=url + f"job/{i}", title="Staff", location="Remote")] for i in range(83)]
    rows = list(readers.oracle(entry, lambda *_: False))
    assert len(rows) == min(83, limit)
    assert bool(entry.get("partial")) is not complete
    assert page.wait_for_function.call_count == len(rows) - 1


def test_discovery_never_retries_a_rate_limited_challenge(app_env, monkeypatch):
    from autoapply.sources import public

    for attr in ("_last", "_refused", "_strikes", "_pace", "_rest", "_answered"):
        monkeypatch.setattr(public, attr, {})
    monkeypatch.setattr(httpx.Client, "request", lambda *a, **kw: httpx.Response(
        429, html="Verify you are human"))
    hit, = inspect_site("https://demo.wd3.myworkdayjobs.com/Staff", "Demo")
    assert hit.reason == "restricted" and not hit.retry_after
    # Discovery leaves the service alone; the regular scans and the browser keep their own record.
    assert public._probe_kept("myworkdayjobs.com") > public.REFUSED_FOR - 10
    assert not public._kept("myworkdayjobs.com") and not public._refused


ORACLE = "https://demo.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/DEMO/"


def oracle_page(monkeypatch, listings, body):
    """A stand-in Oracle board: ``listings`` are the links each look at the list returns."""
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers

    page = Mock()
    page.url = ORACLE + "jobs"
    monkeypatch.setattr(readers, "public_page", lambda *a, **kw: nullcontext(page))
    page.get_by_role.return_value.count.return_value = 0
    page.locator.return_value.inner_text.return_value = body
    asked = []
    rounds = iter(listings)

    def evaluate(script, arg=None):
        if "find(a => a.href === href)" in script:
            asked.append(("open", arg))
            page.url = arg
            return None
        asked.append(("list", list(arg)))
        return next(rounds, [])

    page.evaluate.side_effect = evaluate
    tab = page.context.new_page.return_value
    tab.goto.side_effect = lambda url, **kw: (setattr(tab, "url", url), Mock(ok=True))[1]
    tab.locator.return_value.first.inner_text.return_value = "Text"
    return page, asked


def test_oracle_skips_stored_descriptions_and_reads_few_new_ones_per_scan(monkeypatch):
    from autoapply.sources import careers_readers as readers

    links = [dict(url=ORACLE + f"job/{n}", title="Intern", location="Remote") for n in range(6)]
    page, _ = oracle_page(monkeypatch, [links], "Job search results 6")
    monkeypatch.setattr(readers, "_ORACLE_MAX_NEW", 3)
    e = {"name": "Demo", "url": ORACLE + "jobs", **employers.detect(ORACLE)}
    tenant = e["ref"]["host"] + "/DEMO"
    rows = list(readers.oracle(e, lambda *_: True, known={tenant + ":0"}))
    assert [r["source_id"] for r in rows] == [f"{tenant}:{n}" for n in range(6)]
    assert "jd_text" not in rows[0]          # (stored with its description: only still listed)
    assert [r["jd_text"] for r in rows[1:]] == ["Text"] * 3 + [""] * 2
    assert page.context.new_page.call_count == 3 and e["partial"]


def test_oracle_list_without_a_total_ends_partial_and_looks_again_at_untitled_tiles(monkeypatch):
    from autoapply.sources import careers_readers as readers

    a, b = (dict(url=ORACLE + f"job/{n}", title="Intern", location="Remote") for n in (1, 2))
    page, asked = oracle_page(monkeypatch, [[a, dict(b, title="")], [dict(b)]], "Jobs")
    calls = []

    def grown(script, arg, timeout):
        calls.append(list(arg))
        if len(calls) > 1:
            raise TimeoutError()

    page.wait_for_function.side_effect = grown
    e = {"name": "Demo", "url": ORACLE + "jobs", **employers.detect(ORACLE)}
    rows = list(readers.oracle(e, lambda *_: False))
    assert [r["apply_url"] for r in rows] == [a["url"], b["url"]]
    # The untitled tile was looked at again (not taken as done) - but waited for.
    assert [arg for kind, arg in asked if kind == "list"] == [[], [a["url"]]]
    assert calls[0] == [a["url"], b["url"]]
    # No total and nothing more after a scroll: the end cannot be told from a stall.
    assert e["partial"]


def test_oracle_a_failed_return_to_the_list_stops_previews_without_failing_the_read(monkeypatch):
    from autoapply.sources import careers_readers as readers

    links = [dict(url=ORACLE + f"job/{n}", title="Intern", location="Remote", tile=True) for n in range(2)]
    page, asked = oracle_page(monkeypatch, [links], "Job search results 2")
    page.go_back.side_effect = readers.BrowserError("closed")
    e = {"name": "Demo", "url": ORACLE + "jobs", **employers.detect(ORACLE)}
    rows = list(readers.oracle(e, lambda *_: True))
    assert len(rows) == 2 and e["partial"]
    assert [arg for kind, arg in asked if kind == "open"] == [links[0]["url"]]


def test_eightfold_paces_skips_a_bad_row_and_follows_a_redirect_on_the_same_site(monkeypatch):
    from autoapply.sources import careers_readers as readers

    root = "https://demo.eightfold.ai"
    rows = [{"id": 1, "displayJobId": "R1", "name": "Intern", "positionUrl": "/careers/job/1"},
            {"name": "No number", "positionUrl": "/careers/job/2"},
            {"id": 3, "name": "Elsewhere", "positionUrl": "https://other.test/careers/job/3"},
            {"id": 4, "name": "No address"}]

    def answer(request):
        if request.url.path == "/careers" and not request.url.query:
            return httpx.Response(302, headers={"location": root + "/careers?start=0"})
        if request.url.path == "/careers":
            return httpx.Response(200, text='<script>var c = {"domain": "demo.com"}</script>')
        if request.url.path == "/api/pcsx/search":
            start = int(request.url.params["start"])
            return httpx.Response(200, json={"data": {"count": 5, "positions": rows if start == 0 else [
                {"id": 5, "name": "Later", "positionUrl": "/careers/job/5"}]}})
        return httpx.Response(200, json={"data": {"jobDescription": "<p>Text</p>"}})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(answer), **kw))
    slept = []
    monkeypatch.setattr(readers.time, "sleep", slept.append)
    e = {"kind": "eightfold", "name": "Demo", "url": root + "/careers", "ref": {"host": "demo.eightfold.ai"}}
    got = list(readers.eightfold(e, ["intern"], lambda *_: True))
    assert [(r["source_id"], r["jd_text"]) for r in got] == [("demo.eightfold.ai:R1", "Text"), ("demo.eightfold.ai:5", "Text")]
    assert e["partial"] and slept == [0.4, 1, 0.4]


@pytest.mark.parametrize("url", ["http://jobs.example.com/careers", "https://jobs.example.com:8443/careers",
                                 "https://Jobs.Example.com/careers", "jobs.example.com/careers"])
def test_adding_an_employer_accepts_the_addresses_it_accepted_before(url):
    row = employers._new([], "Demo", url, True)
    assert row["kind"] == "page" and row["url"].endswith("/careers")
    # The program opens such an address by itself only when it is a plain public HTTPS one (else: "confirm").
    from autoapply.sources.careers_access import _public_link
    assert bool(_public_link("", row["url"])) == (url in ("https://Jobs.Example.com/careers", "jobs.example.com/careers"))


def test_adding_an_employer_still_needs_a_host():
    with pytest.raises(ValueError):
        employers._new([], "Demo", "https://", True)


@pytest.mark.parametrize("quiet", [True, False])
def test_rendered_links_wait_for_a_script_drawn_list(monkeypatch, quiet):
    """The links are read after the page went quiet - or, when it never does, as it stands."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    from autoapply.sources import careers_readers as readers

    steps = []

    class Page:
        frames = []

        def goto(self, url, **kw):
            steps.append("goto")

        def wait_for_load_state(self, state, timeout):
            steps.append((state, timeout))
            if not quiet:
                raise TimeoutError("never idle")

        def wait_for_timeout(self, ms):
            steps.append("pause")

    page = Page()
    board = '<a href="https://job-boards.greenhouse.io/demo">Open roles</a>'
    page.frames = [SimpleNamespace(url="https://demo.example/careers", content=lambda: steps.append("read") or board)]
    monkeypatch.setattr(readers, "public_page", lambda *a, **kw: nullcontext(page))
    links = readers.rendered_links("https://demo.example/careers")
    assert steps == ["goto", ("networkidle", 8000), "pause", "read"]
    assert any("job-boards.greenhouse.io/demo" in str(link) for link in links)


def test_what_was_read_before_only_https_and_exact_addresses_is_still_read(monkeypatch):
    """Three things a followed site did since 2.2.0 that made every scan of it an error or a posting without its
    text: an address kept as http://, a feed that answers with its www address, a posting whose address the site
    rewrites."""
    from contextlib import nullcontext
    from unittest.mock import Mock
    from autoapply.sources import careers_readers as readers, public, watch

    opened = []
    monkeypatch.setattr("autoapply.sources.careers_access._public_link", lambda base, url: url if url.startswith("https://") else None)
    monkeypatch.setattr(readers.browser, "open_page", lambda *a, **kw: opened.append(kw["url"]) or nullcontext(Mock()))
    page = Mock()
    went = page.goto
    went.return_value = None
    monkeypatch.setattr(readers.browser, "open_page", lambda *a, **kw: opened.append(kw["url"]) or nullcontext(page))
    with readers.public_page("http://example.test/careers") as read:
        read.goto("http://example.test/careers")      # (the scan goes to the address it has)
        read.goto("http://another.test/")
    assert opened == ["https://example.test/careers"]
    assert [c.args[0] for c in went.call_args_list] == ["https://example.test/careers", "http://another.test/"]

    same = watch._same_posting_page
    assert same("https://example.test/jobs/123", "https://example.test/jobs/123/")
    assert same("https://example.test/jobs/123", "https://example.test/jobs/123-software-intern")
    assert same("https://example.test/jobs/123", "https://example.test/en-ca/jobs/123")
    assert not same("https://example.test/jobs/123", "https://example.test/jobs")          # sent back to the list
    assert not same("https://example.test/jobs/123", "https://another.test/jobs/123")
    assert not same("https://example.test/jobs?id=123", "https://example.test/jobs?id=456")
    assert not same("https://example.test/jobs/12", "https://example.test/jobs/123")       # another posting
    assert same("https://example.test/jobs/123", "https://example.test/jobs/123/software-intern")
    assert same("https://example.test/jobs/123", "https://example.test/jobs/123/application-engineer")
    assert same("https://example.test/jobs/123", "https://example.test/jobs/123-application-engineer")
    for form in ("/jobs/123/apply", "/jobs/123/apply/", "/jobs/123-software-intern/apply", "/jobs/123/login", "/jobs/123/application/start"):
        assert not same("https://example.test/jobs/123", "https://example.test" + form)    # sent on to its form
    assert not same("https://example.test/careers#/jobs/123", "https://example.test/careers#/jobs/123/apply")
    assert same("https://example.test/#/jobs/123", "https://example.test/#/jobs/123")     # a site of one page
    assert same("https://example.test/careers#/jobs/123", "https://example.test/careers#/jobs/123-intern")
    assert not same("https://example.test/careers#/jobs/123", "https://example.test/careers#/jobs")

    def serve(req):
        if req.url.host == "example.test":
            return httpx.Response(301, headers={"location": "https://www.example.test/jobs/rss"})
        if req.url.host == "www.example.test":
            return httpx.Response(200, text='<?xml version="1.0"?><rss><channel><item><title>Demo: Intern</title>'
                                            '<link>https://www.example.test/jobs/1</link></item></channel></rss>')
        return httpx.Response(200, text="elsewhere")
    real = httpx.Client
    monkeypatch.setattr(public.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(serve), **kw))
    assert [r["title"] for r in public.feed("https://example.test/jobs/rss", "demo", "demo")] == ["Intern"]
