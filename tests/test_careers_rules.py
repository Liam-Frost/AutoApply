import pytest
from autoapply.sources import watch


@pytest.mark.parametrize("folder", ["jobs", "openings", "careers"])
def test_reuses_rules_and_relearns_partial_changes(app_env, monkeypatch, folder):
    calls = []

    def pick(*args, **kwargs):
        calls.append(1)
        return {"postings": [{"n": n, "title": "Intern", "location": ""} for n in range(2)]}

    monkeypatch.setattr(watch.llm, "json", pick)
    for i in range(8):
        first = folder if i < 4 else "new"
        second = folder if i < 6 else "another"
        links = [{"href": f"https://demo.test/{path}/{i*10+n}", "text": "Intern"}
                 for n, path in enumerate([first, second])]
        links.append({"href": "https://demo.test/about", "text": "About"})
        result, method = watch.pick(links, "Demo", "test.rules")
        assert [p["n"] for p in result] == [0, 1]
        assert method == ("model" if i in (0, 4, 6) else "rule")
    assert len(calls) == 3


def test_frame_pagination_structure_and_loop_limit(app_env, monkeypatch):
    class Frame:
        def __init__(self, url):
            self.url = url
            self.index = 0
            self.first = self

        def get_by_role(self, role, name):
            assert role == "button" and name.fullmatch("Load more jobs")
            return self

        def count(self):
            return 1

        def is_enabled(self):
            return True

        def click(self, timeout):
            self.index += 1

        def evaluate(self, script):
            assert self.url.startswith("https://demo.test/") and "JobPosting" in script
            return [{"href": f"https://demo.test/#jobs/{min(self.index, 1)}",
                     "text": "Intern", "structured": True}]

    class Page:
        frames = [Frame("https://demo.test/embed"), Frame("https://other.test/frame")]

        def wait_for_timeout(self, ms):
            pass

    monkeypatch.setattr(watch, "links", lambda f: [{"href": "https://other.test/jobs/1"}])
    e = {"url": "https://demo.test/careers"}
    rows = watch._collect(Page(), e)
    assert [r["href"] for r in rows] == ["https://demo.test/#jobs/0", "https://demo.test/#jobs/1"]
    assert Page.frames[0].index == 2 and e["partial"]
    assert watch._sid(rows[0]["href"]) != watch._sid(rows[1]["href"])


def fake_stream(body, status=200, calls=None):
    import httpx
    from contextlib import contextmanager

    @contextmanager
    def stream(method, url, **kw):
        if calls is not None:
            calls.append((method, url, kw))
        yield httpx.Response(status, content=body)

    return stream


def test_sitemap_rejects_cross_site_and_expansion_has_separate_cache(app_env, monkeypatch):
    import httpx
    from unittest.mock import Mock
    from autoapply.sources import public

    page = Mock()
    page.locator.return_value.count.return_value = 0
    calls = []
    monkeypatch.setattr(httpx, "stream", fake_stream(b"""<urlset>
      <url><loc>https://demo.test/jobs/42</loc></url>
      <url><loc>https://demo.test/jobs/43?utm_source=feed</loc></url>
      <url><loc>https://demo.test/jobs/44;jsessionid=private</loc></url>
      <url><loc>https://other.test/jobs/1</loc></url></urlset>""", calls=calls))
    assert watch._sitemap(page, "https://demo.test/jobs") == [{"href": "https://demo.test/jobs/42", "text": "42"},
                                                              {"href": "https://demo.test/jobs/43", "text": "43"}]
    assert calls == [("GET", "https://demo.test/sitemap.xml", {"timeout": 8, "follow_redirects": False, "headers": public.UA})]
    # A sitemap larger than the limit is not read at all.
    monkeypatch.setattr(watch, "SITEMAP_BYTES", 100)
    monkeypatch.setattr(httpx, "stream", fake_stream(b"<urlset>" + b"<url><loc>https://demo.test/jobs/42</loc></url>" * 10 + b"</urlset>"))
    assert watch._sitemap(page, "https://demo.test/jobs") == []
    watch.db.set_setting("sources.search_terms", ["intern"])
    expand = Mock(return_value={"keywords": ["co-op", "https://other.test"]})
    monkeypatch.setattr(watch.llm, "json", expand)
    assert watch._search_terms() == watch._search_terms() == ["intern", "co-op"]
    assert expand.call_count == 1 and expand.call_args.kwargs["small"]


@pytest.mark.parametrize("advertised", ["http://demo.test/links.xml", "/links.xml"])
def test_sitemap_and_its_postings_use_public_https_on_the_same_site(app_env, monkeypatch, advertised):
    from unittest.mock import Mock

    page, calls = Mock(), []
    page.locator.return_value.count.return_value = 1
    link = page.locator.return_value.first.get_attribute
    link.return_value = advertised
    monkeypatch.setattr(watch.httpx, "stream", fake_stream(b"""<urlset>
      <url><loc>http://demo.test/jobs/1?utm_source=feed</loc></url>
      <url><loc>http://demo.test/jobs/2</loc></url>
      <url><loc>https://demo.test/jobs/2</loc></url>
      <url><loc>http://demo.test/jobs/3?sid=hidden</loc></url>
      <url><loc>http://other.test/jobs/4</loc></url>
      <url><loc>http://demo.test:8080/jobs/5</loc></url></urlset>""", calls=calls))
    assert watch._sitemap(page, "http://demo.test/careers") == [
        {"href": f"https://demo.test/jobs/{n}", "text": str(n)} for n in (1, 2)]
    for link.return_value in ("http://other.test/links.xml", "//demo.test:8080/links.xml", "/links.xml?token=private"):
        assert watch._sitemap(page, "https://demo.test/careers") == []
    assert [url for _, url, _ in calls] == ["https://demo.test/links.xml"]


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def site(app_env, chromium, monkeypatch):
    from contextlib import contextmanager
    from autoapply.sources import careers_readers
    import httpx

    pages = {}

    @contextmanager
    def open_site(url, clues=None, *, blocked=None, **kw):
        context = chromium.new_context(service_workers="block")

        def respond(route):
            data = pages.get(route.request.url, 404)
            if data == "abort":
                route.abort()
            elif isinstance(data, int):
                route.fulfill(status=data, content_type="text/html", body="Error")
            else:
                route.fulfill(content_type="text/html", body=data)

        context.route("**/*", respond)
        page = context.new_page()
        if blocked is not None:
            page.on("requestfailed", lambda request: blocked.append(request.url))
        # All synthetic listings update synchronously. Only iframe navigations need to finish.
        page.wait_for_timeout = lambda _: page.wait_for_load_state("load")
        try:
            yield page
        finally:
            context.close()

    monkeypatch.setattr(careers_readers, "public_page", open_site)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(404))
    monkeypatch.setattr(httpx, "stream", fake_stream(b"", 404))
    return pages, {"url": "https://demo.test/careers", "id": "demo", "name": "Demo"}


@pytest.mark.parametrize("layout", ["links", "iframe", "next"])
def test_full_listings_relearn_only_on_partial_and_complete_redesign(site, monkeypatch, layout):
    pages, employer = site
    calls = []

    def select(prompt, schema, **kw):
        calls.append(kw["small"])
        return {"postings": [dict(n=n, title="Intern", location="") for n in range(2)]}

    monkeypatch.setattr(watch.llm, "json", select)
    for i in range(8):
        folders = ["jobs", "jobs"] if i < 4 else ["jobs", "new"] if i < 6 else ["positions", "openings"]
        urls = [f"https://demo.test/{folder}/{i * 10 + n}" for n, folder in enumerate(folders)]
        first, second = [f'<li><a href="{href}">Intern</a><span class="location">Remote</span></li>' for href in urls]
        listing = first + second
        if layout == "iframe":
            pages["https://demo.test/frame"] = listing
            listing = '<iframe src="/frame"></iframe>'
        elif layout == "next":
            pages["https://demo.test/second"] = second
            listing = first + '<a rel="next" href="/second">Next page</a>'
        pages[employer["url"]] = listing
        rows = list(watch.scan(employer, lambda *_: False))
        assert [(r["apply_url"], r["location"]) for r in rows] == [(u, "Remote") for u in urls]
        assert employer["selection_calls"] == int(i in (0, 4, 6))
        assert employer["expansion_calls"] == 0 and not employer["partial"]
    assert calls == [False] * 3


def test_mixed_links_do_not_hide_structured_jobs_or_replace_their_data(site, monkeypatch):
    pages, employer = site
    pages[employer["url"]] = """
      <script type="application/ld+json">{"@graph":[
        {"@type":"JobPosting","title":"Structured intern","url":"/jobs/1","description":"<p>Details</p>",
         "jobLocation":[{"address":{"addressLocality":"Toronto","addressCountry":"CA"}}]},
        {"@type":"JobPosting","title":"Offsite","url":"https://other.test/jobs/3"}]}
      </script>
      <a href="/jobs/1">Read more</a><a href="/jobs/2">Another intern</a>"""

    def offline(*a, **kw):
        raise watch.llm.LLMUnavailable("offline")

    monkeypatch.setattr(watch.llm, "json", offline)
    row, = watch.scan(employer)
    assert (row["title"], row["location"], row["jd_text"]) == ("Structured intern", "Toronto, CA", "Details")
    assert employer["partial"] and employer["method"] == "structured"


def test_filter_and_expand_first_then_reuse_without_writing_preview_state(site, monkeypatch):
    pages, employer = site
    watch.db.set_setting("sources.search_terms", ["intern"])
    watch.db.set_setting("intake.countries", ["CA"])
    watch.db.set_setting("intake.title_any", ["Intern"])
    watch.db.set_setting("intake.title_role_any", ["Software"])
    pages[employer["url"]] = """
      <script>
        function showListing(value) {
          if (value) document.querySelector('article').innerHTML = '<a href="/jobs/'+ value +'">Intern</a>'
        }
      </script>
      <article><a href="/jobs/0">Intern</a></article>
      <select name="region" onchange="showListing(this.value)"><option value="">All</option><option value="CA">Canada</option></select>
      <select name="category" onchange="showListing(this.value)"><option value="">All</option><option value="2">Software</option></select>
      <select name="jobType" onchange="showListing(this.value)"><option value="">All</option><option value="3">Internship</option></select>
      <input type="search" onkeydown="if(event.key === 'Enter') showListing(this.value)">"""

    def ask(prompt, schema, **kw):
        if kw["small"]:
            return {"keywords": ["co-op"]}
        return {"postings": [dict(n=n, title="Intern", location="") for n in range(6)]}

    monkeypatch.setattr(watch.llm, "json", ask)
    for preview, calls in [(True, 1), (False, 1), (False, 0)]:
        employer["preview_only"] = preview
        rows = list(watch.scan(employer, lambda *_: False))
        assert {r["apply_url"].rsplit("/", 1)[1] for r in rows} == {"0", "CA", "2", "3", "intern", "co-op"}
        assert employer["selection_calls"] == employer["expansion_calls"] == calls


def test_access_failure_empty_and_unrecognized_are_distinct(site):
    import httpx

    pages, employer = site
    pages[employer["url"]] = 429
    with pytest.raises(httpx.HTTPStatusError) as err:
        list(watch.scan(employer))
    assert err.value.response.status_code == 429
    pages[employer["url"]] = "<main>No open positions</main>"
    assert list(watch.scan(employer)) == [] and not employer["partial"]
    pages[employer["url"]] = "<main>Careers</main>"
    with pytest.raises(RuntimeError):
        list(watch.scan(employer))
    assert employer["unrecognized"]


def test_failed_detail_is_not_treated_as_a_full_description_and_can_be_retried(site, monkeypatch):
    pages, employer = site
    href = "https://demo.test/jobs/1"
    pages[employer["url"]] = f'<a href="{href}">Intern</a>'
    monkeypatch.setattr(watch.llm, "json", lambda *a, **k: {"postings": [dict(n=0, title="Intern", location="")]})
    row, = watch.scan(employer)
    assert employer["partial"] and not row["jd_text"]
    with watch.db.session() as s:
        s.add(watch.Job(**row))
    pages[href] = "<main>Details</main>"
    retry, = watch.scan(employer)
    assert retry["jd_text"] == "Details" and not employer["partial"]
    assert not employer["selection_calls"]


def test_expand_load_more_and_report_a_drop_without_marking_failure_as_empty(site, monkeypatch):
    from autoapply import discover

    pages, employer = site
    pages[employer["url"]] = """
      <details><summary>Open jobs</summary>
      <button type="button" onclick="showMore(this)">Load more jobs</button>
      </details><article></article>
      <script>
        function showMore(button) {
          button.remove()
          for (let n=0;n<5;n++) document.querySelector('article').innerHTML +=
            '<a href="/openings/'+n+'">Intern</a>'
        }
      </script>"""
    monkeypatch.setattr(watch.llm, "json", lambda *a, **k: {
        "postings": [dict(n=n, title="Intern", location="") for n in range(5)]})
    for count in [5, 1]:
        rows = list(watch.scan(employer, lambda *_: False))
        assert len(rows) == count and not employer["partial"]
        discover.remember({"intake": {"Demo": {"read": len(rows), "method": employer["method"]}}})
        pages[employer["url"]] = '<a href="/openings/6">Intern</a>'
    assert not employer["selection_calls"]
    discover.remember({"errors": {"Demo": "timeout"}})
    stat = watch.db.get_setting("sources.history")["Demo"]
    assert stat["read"] == 1 and stat["decline"] and stat["fails"] == 1


def test_reload_after_a_partial_redesign_does_not_abandon_learned_links(app_env, monkeypatch):
    state = {}
    original = [{"text": "Intern", "href": "https://demo.test/jobs/42"}]
    monkeypatch.setattr(watch.llm, "json", lambda *a, **kw: {"postings": [dict(n=0, title="Intern", location="")]})
    watch.pick(original, "Demo", "demo-rule", state)

    def unavailable(*a, **kw):
        raise watch.llm.LLMUnavailable("offline")

    monkeypatch.setattr(watch.llm, "json", unavailable)
    changed = original + [dict(text="Another opening", href="https://demo.test/job/2")]
    rows, method = watch.pick(changed, "Demo", "demo-rule", state)
    assert method == "rule" and state["partial"] and [p["n"] for p in rows] == [0]


def test_page_migration_only_changes_legacy_hashes_and_keeps_site_scope(app_env):
    href = "https://demo.test/jobs#job/42"
    with watch.db.session() as s:
        for n, sid in enumerate((watch._sid(href.partition("#")[0]), "site:" + watch._sid(href))):
            s.add(watch.Job(source="page", source_id=sid, apply_url=href, tenant=f"site{n}"))
    assert watch.migrate_ids() == 1 and watch.migrate_ids() == 0
    with watch.db.session() as s:
        assert {j.source_id for j in s.query(watch.Job)} == {watch._sid(href), "site:" + watch._sid(href)}


def test_partial_scan_never_resets_last_complete_count_or_time(app_env):
    from autoapply import discover

    for read, partial in [(10, False), (2, True), (3, True)]:
        discover.remember({"sources": {"Demo": {"seen": read}}, "intake": {"Demo": {"partial": partial}}})
        stat = watch.db.get_setting("sources.history")["Demo"]
        if not partial:
            last = stat["ok_at"]
        else:
            assert stat["ok_at"] == last and stat["decline"] and stat["read"] == read


@pytest.mark.parametrize("path,title,count,extra,expected", [
    ("/jobs/123", "Intern", 1, "", True),
    ("/careers", "Intern", 1, "", False),
    ("/jobs/123", "Other", 1, "", False),
    ("/jobs/123", "Intern", 2, "", False),
    ("/jobs/123", "Intern", 1, ',"url":"https://other.test/jobs/4"', False),
])
def test_implicit_structured_address_requires_one_matching_detail(site, path, title, count, extra, expected):
    from autoapply.sources import careers_readers

    pages, employer = site
    url = employer["url"] = "https://demo.test" + path
    ld = '<script type="application/ld+json">{"@type":"JobPosting","title":"Intern"' + extra + '}</script>'
    pages[url] = "<title>Demo | " + title + "</title>" + ld * count
    with careers_readers.public_page(url) as page:
        page.goto(url)
        postings = [r["href"] for r in watch._collect(page, employer) if r.get("structured")]
    assert postings == ([url] if expected else [])


@pytest.mark.parametrize("path,title,number", [
    ("/jobs/internships", "Internships - Demo", "JR0"),
    ("/jobs/internships", "Intern - Demo", "JR1"),
    ("/jobs/123", "Internships - Demo", "123"),
    ("/jobs/123", "Intern - Demo", "456"),
    ("/jobs/year-2026", "Intern - Demo", "2026"),
])
def test_category_or_conflicting_id_is_never_an_implicit_job_target(site, path, title, number):
    from autoapply.sources import careers_readers

    pages, employer = site
    url = employer["url"] = "https://demo.test" + path
    pages[url] = ("<title>" + title + "</title>" +
                  '<script type="application/ld+json">{"@type":"JobPosting","title":"Intern",'
                  '"identifier":{"value":"' + number + '"}}</script>')
    with careers_readers.public_page(url) as page:
        page.goto(url)
        assert not watch._structured(page)


def test_a_learned_shape_does_not_take_new_pages_of_the_site_for_postings(app_env, monkeypatch):
    asked = []

    def model(prompt, schema, **kw):
        asked.append(prompt)
        # Only the postings are postings; the site's own pages are not.
        lines = prompt.split("Links:\n", 1)[1].splitlines()
        return {"postings": [{"n": n, "title": line.split(". ", 1)[1].split(" [", 1)[0], "location": ""}
                             for n, line in enumerate(lines) if "Intern" in line or "Co-op" in line]}

    monkeypatch.setattr(watch.llm, "json", model)
    site = "https://acme.test/careers/"
    day1 = [{"href": site + "software-engineer-intern-2027", "text": "Software Engineer Intern"},
            {"href": site + "data-analyst-co-op", "text": "Data Analyst Co-op"},
            {"href": "https://acme.test/about", "text": "About"}]
    assert [p["n"] for p in watch.pick(day1, "Acme", "acme")[0]] == [0, 1]
    day2 = [day1[0],
            {"href": site + "life-at-acme", "text": "Life at Acme"},
            {"href": site + "benefits-and-perks", "text": "Benefits and perks"},
            {"href": site + "hardware-intern-r12345", "text": "Hardware Intern"},
            day1[2]]
    picked, method = watch.pick(day2, "Acme", "acme")
    # The posting taken before and the one with a posting number are taken by the rule; only the two new pages
    # without a number are put to the model, which leaves them out.
    assert [p["n"] for p in picked] == [0, 3] and method == "model"
    assert len(asked) == 2 and "Life at Acme" in asked[1] and "Software Engineer Intern" not in asked[1]
    # Its answer is remembered: the next scan asks nothing.
    assert [p["n"] for p in watch.pick(day2, "Acme", "acme")[0]] == [0, 3] and len(asked) == 2


def test_three_scans_with_rotating_numbered_postings_need_no_model(app_env, monkeypatch):
    calls = []
    monkeypatch.setattr(watch.llm, "json", lambda *a, **kw: calls.append(1) or {
        "postings": [{"n": n, "title": "Intern", "location": ""} for n in range(2)]})
    for scan in range(4):
        links = [{"href": f"https://acme.test/careers/intern-jr{scan * 1000 + n}", "text": "Intern"} for n in range(2)]
        links.append({"href": "https://acme.test/about", "text": "About"})
        picked, method = watch.pick(links, "Acme", "acme.ids")
        assert [p["n"] for p in picked] == [0, 1] and method == ("model" if scan == 0 else "rule")
    assert len(calls) == 1


def test_a_page_that_lost_its_scripts_is_never_an_empty_list(site, monkeypatch):
    pages, employer = site
    pages[employer["url"]] = '<main>No open positions</main><script src="/app.js"></script>'
    pages["https://demo.test/app.js"] = "abort"
    with pytest.raises(RuntimeError):
        list(watch.scan(employer))
    assert employer["unrecognized"] and employer["partial"]
    pages[employer["url"]] = '<a href="/jobs/1">Intern</a><script src="/app.js"></script>'
    monkeypatch.setattr(watch.llm, "json", lambda *a, **k: {"postings": [dict(n=0, title="Intern", location="")]})
    row, = watch.scan(employer, lambda *_: False)
    assert employer["partial"]


def test_telemetry_can_fail_without_losing_the_listing_but_an_unknown_request_still_matters(site):
    pages, employer = site
    pages[employer["url"]] = """
        <script type="application/ld+json">{"@type":"JobPosting","title":"Intern",
            "url":"/jobs/123","description":"Details"}</script>
        <script src="https://www.googletagmanager.com/gtm.js?id=demo"></script>"""
    pages["https://www.googletagmanager.com/gtm.js?id=demo"] = "abort"
    row, = watch.scan(employer)
    assert row["jd_text"] == "Details" and not employer["partial"]
    pages[employer["url"]] += '<script src="https://api.demo.test/listings.js"></script>'
    pages["https://api.demo.test/listings.js"] = "abort"
    row, = watch.scan(employer)
    assert row["jd_text"] == "Details" and employer["partial"]


def test_posting_redirects_preserve_origin_route_and_parameters():
    same = watch._same_posting_page
    site = "https://demo.test"
    for path in ("/jobs/123", "/careers#/jobs/123"):
        asked = site + path
        for ending in ("-apply", "_login", "/%6cogin", "/application-form", "/456", "-456", "/other/123",
                       "/title%2Fapply", "?id=456", "?action=apply"):
            assert not same(asked, asked + ending), ending
        assert same(asked + "?id=123", asked + "-application-engineer?id=123&utm_source=board")
        assert not same(asked + "?id=123", asked + "?id=456")
    for other in ("http://demo.test", "https://demo.test:9000", site + "/other-tenant", site + "/login"):
        assert not same(site + "/jobs/123", other + "/jobs/123")
    assert same(site + "/jobs/123", site + "/en-CA/jobs/123/intern?gh_src=board")
    # a link written as http:// is opened as https:// on the same site: the same posting (it was kept with no description)
    assert same("http://demo.test/jobs/123", site + "/jobs/123") and same("http://demo.test/jobs/123", site + "/jobs/123-intern")
    assert not same("http://demo.test/jobs/123", "https://other.test/jobs/123") and not same("http://demo.test:8080/jobs/123", site + "/jobs/123")
    for form in ("/job-application", "/job-apply", "-job-application"):
        assert not same(site + "/jobs/123", site + "/jobs/123" + form), form


def test_session_links_are_dropped_and_tracking_does_not_make_a_new_posting(site, monkeypatch):
    pages, employer = site
    monkeypatch.setattr(watch.llm, "json", lambda *a, **k: {"postings": [dict(n=0, title="Intern", location="")]})
    stored = "https://demo.test/jobs/1?utm_source=board"
    with watch.db.session() as s:      # (stored with its tracking parameter, as before)
        s.add(watch.Job(source="page", source_id=watch._sid(stored), apply_url=stored, tenant="demo", jd_text="Text"))
    pages[employer["url"]] = f'<a href="{stored}">Intern</a><a href="/jobs/2;jsessionid=abc">Intern</a><a href="/jobs/3?sid=abc">Intern</a>'
    row, = watch.scan(employer, lambda *_: True)
    assert (row["source_id"], row["apply_url"]) == (watch._sid(stored), stored)
    pages[employer["url"]] = '<a href="/jobs/4?utm_campaign=a&amp;id=4">Intern</a>'
    first, = watch.scan(employer, lambda *_: False)
    pages[employer["url"]] = '<a href="/jobs/4?utm_campaign=b&amp;id=4">Intern</a>'
    second, = watch.scan(employer, lambda *_: False)
    assert first["source_id"] == second["source_id"] and first["apply_url"] == "https://demo.test/jobs/4?id=4"


@pytest.mark.parametrize("source", ["structured", "sitemap"])
def test_a_stored_http_posting_keeps_its_number_and_reads_its_description_over_https(site, source, monkeypatch):
    pages, employer = site
    old = "http://demo.test/jobs/18"
    secure = "https://demo.test/jobs/18"
    with watch.db.session() as s:
        s.add(watch.Job(source="page", source_id=watch._sid(old), apply_url=old, tenant="demo"))
    if source == "structured":
        pages[employer["url"]] = ('<script type="application/ld+json">'
                                  '{"@type":"JobPosting","title":"Intern","url":"http://demo.test/jobs/18"}</script>')
    else:
        pages[employer["url"]] = "<main>Careers</main>"
        monkeypatch.setattr(watch.httpx, "stream", fake_stream(b"<urlset><url><loc>http://demo.test/jobs/18</loc></url></urlset>"))
        monkeypatch.setattr(watch.llm, "json", lambda *_a, **_kw: {"postings": [dict(n=0, title="Intern", location="")]})
    pages[secure] = "<main>Intern duties</main>"
    row, = watch.scan(employer)
    assert (row["source_id"], row["apply_url"], row["jd_text"]) == (watch._sid(old), secure, "Intern duties")


def test_sitemap_is_read_only_when_the_page_shows_no_postings_and_expired_postings_are_left_out(site, monkeypatch):
    import httpx

    pages, employer = site
    calls = []
    monkeypatch.setattr(httpx, "stream", fake_stream(b"<urlset><url><loc>https://demo.test/jobs/9</loc></url></urlset>", calls=calls))
    monkeypatch.setattr(watch.llm, "json", lambda *a, **k: {"postings": [dict(n=0, title="Intern", location="")]})
    pages[employer["url"]] = '<a href="/jobs/1">Intern</a>'
    assert [r["apply_url"] for r in watch.scan(employer, lambda *_: False)] == ["https://demo.test/jobs/1"]
    assert not calls
    pages[employer["url"]] = """<main>Careers</main><script type="application/ld+json">[
        {"@type":"JobPosting","title":"Old","url":"/jobs/5","validThrough":"2020-01-31"},
        {"@type":"JobPosting","title":"Open","url":"/jobs/6","validThrough":"2999-01-31T00:00:00Z"}]</script>"""
    assert [r["apply_url"] for r in watch.scan(employer, lambda *_: False)] == ["https://demo.test/jobs/6"]
    assert not calls
    pages[employer["url"]] = "<main>Careers</main>"
    assert [r["apply_url"] for r in watch.scan(employer, lambda *_: False)] == ["https://demo.test/jobs/9"]
    assert len(calls) == 1


@pytest.fixture
def served(app_env, chromium, monkeypatch):
    """The real reader's page and request checks, in front of a local site (the only site it may reach here)."""
    import threading
    from contextlib import contextmanager
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urljoin

    from autoapply.sources import careers_access, careers_readers

    answers = {}

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            status, headers, body = answers.get(self.path, (404, {}, "Not found"))
            self.send_response(status)
            for name, value in {"content-type": "text/html", **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = f"http://127.0.0.1:{server.server_port}"

    def local_only(base, href):
        url = urljoin(base, href)
        return url if url.startswith(root + "/") else None

    @contextmanager
    def open_page(*a, **kw):
        context = chromium.new_context(service_workers="block")
        try:
            yield context.new_page()
        finally:
            context.close()

    monkeypatch.setattr(careers_access, "_public_link", local_only)
    monkeypatch.setattr(careers_readers.browser, "open_page", open_page)
    try:
        yield root, answers
    finally:
        server.shutdown()
        server.server_close()


def test_a_page_reached_through_a_redirect_has_the_address_it_was_redirected_to(served):
    """The careers entry redirects to its own folder: the browser shows that address, so that links relative to the
    page and the page's own routing point where the site means them to - also after a link that is redirected."""
    from autoapply.sources import careers_readers

    root, answers = served
    answers["/careers"] = (302, {"location": "/en/careers/"}, "")
    answers["/en/careers/"] = (200, {}, '<a id="job" href="jobs/1">Intern</a><a id="old" href="/old">Old</a>'
                                        '<p id="route"></p><script>route.textContent = location.pathname</script>')
    answers["/old"] = (301, {"location": "/en/careers/next"}, "")
    answers["/en/careers/next"] = (200, {}, "<p>Next</p>")
    with careers_readers.public_page(root + "/careers") as page:
        response = page.goto(root + "/careers", wait_until="domcontentloaded")
        assert response.status == 200 and page.url == root + "/en/careers/"
        assert page.locator("#job").evaluate("a => a.href") == root + "/en/careers/jobs/1"
        assert page.locator("#route").inner_text() == "/en/careers/"
        page.locator("#old").click()
        page.wait_for_url(root + "/en/careers/next")
        assert page.locator("p").inner_text() == "Next"


def test_explicit_navigation_follows_each_checked_hop_once_and_returns_the_final_status(served, monkeypatch):
    from playwright.sync_api import Route
    from autoapply.sources import careers_readers

    root, answers = served
    answers["/start"] = (302, {"location": "/next"}, "")
    answers["/next"] = (301, {"location": "/gone"}, "")
    answers["/gone"] = (410, {}, "Closed")
    urls = []
    fetch = Route.fetch

    def record(route, **kw):
        urls.append(kw["url"])
        return fetch(route, **kw)

    monkeypatch.setattr(Route, "fetch", record)
    with careers_readers.public_page(root + "/start") as page:
        response = page.goto(root + "/start#jobs", wait_until="domcontentloaded")
        assert response.status == 410 and page.url == root + "/gone#jobs"
        assert urls == [root + path for path in ("/start", "/next", "/gone")]


def test_rejected_telemetry_stays_blocked_and_cannot_hide_a_failed_data_read(served):
    from autoapply.sources import careers_readers

    root, answers = served
    beacon = "https://region1.google-analytics.com/g/collect?x=1"
    answers["/careers"] = (200, {}, f'<main>No jobs found</main><script>fetch("{beacon}", {{method:"POST"}})</script>')
    blocked = []
    with careers_readers.public_page(root + "/careers", blocked=blocked) as page:
        with page.expect_event("requestfailed", predicate=lambda r: r.url == beacon, timeout=5000):
            page.goto(root + "/careers")
        assert blocked == [beacon]
    employer = {"url": root + "/careers", "id": "demo", "name": "Demo"}
    assert list(watch.scan(employer)) == [] and not employer["partial"]
    assert not watch._measurement_request("https://fake-google-analytics.com/g/collect")
    assert not watch._measurement_request("https://www.google-analytics.com/jobs")
    answers["/careers"] = (200, {}, answers["/careers"][2] + '<script>fetch("https://api.demo.test/jobs")</script>')
    with pytest.raises(RuntimeError):
        list(watch.scan(employer))
    assert employer["partial"]


def test_a_list_whose_data_request_failed_is_not_an_empty_list(served):
    """The page asks its own site for the postings and gets an error: it then shows its "no jobs" text. That is a
    failed read, not an empty list - nothing is taken offline because of it."""
    root, answers = served
    answers["/careers"] = (200, {}, '<main id="list">No jobs found</main><script>fetch("/api/jobs")'
                                    '.then(r => r.json()).then(jobs => { if (jobs.length) list.textContent = jobs.length + " jobs" })</script>')
    answers["/api/jobs"] = (503, {"content-type": "application/json"}, "{}")
    employer = {"url": root + "/careers", "id": "demo", "name": "Demo"}
    with pytest.raises(RuntimeError):
        list(watch.scan(employer))
    assert employer["partial"]
    answers["/api/jobs"] = (200, {"content-type": "application/json"}, "[]")
    assert list(watch.scan(employer)) == [] and not employer["partial"]


def test_a_learned_rule_does_not_take_a_view_job_button_for_the_title(site, monkeypatch):
    """The cards' links say "View job"; the title is beside them. The rule learned from the model keeps finding the
    postings, but a known posting keeps its title, and a new one is asked about - never called "View job"."""
    pages, employer = site
    named = {"/jobs/101": "Software Engineer Intern", "/jobs/102": "Data Analyst Co-op"}
    asked = []

    def model(prompt, schema, **kw):
        lines = prompt.split("Links:\n", 1)[1].splitlines()
        asked.append(len(lines))
        return {"postings": [{"n": n, "title": named[line.rsplit("<", 1)[1].rstrip(">")], "location": ""}
                             for n, line in enumerate(lines) if line.rsplit("<", 1)[1].rstrip(">") in named]}

    monkeypatch.setattr(watch.llm, "json", model)

    def card(path):
        return f'<li><h3>{named[path]}</h3><a href="{path}">View job</a></li>'

    pages[employer["url"]] = "<ul>" + card("/jobs/101") + "</ul><a href='/about'>About us</a>"
    for links, calls in [(["/jobs/101"], 1), (["/jobs/101", "/jobs/102"], 1), (["/jobs/101", "/jobs/102"], 0)]:
        pages[employer["url"]] = "<ul>" + "".join(card(p) for p in links) + "</ul><a href='/about'>About us</a>"
        rows = list(watch.scan(employer, lambda *_: False))
        assert [r["title"] for r in rows] == [named[p] for p in links]
        assert employer["selection_calls"] == calls
        with watch.db.session() as s:
            for row in rows:
                if not s.query(watch.Job).filter_by(source_id=row["source_id"]).count():
                    s.add(watch.Job(**row))
    assert asked[1] == 1        # (only the new link was asked about)


@pytest.mark.parametrize("failing", ["data", "page", None])
def test_an_oracle_board_that_could_not_load_its_list_is_not_an_empty_board(served, failing):
    """The board's page or its own request for the postings gets an error, and the page shows "No jobs found": a read
    that failed, never a board without postings. With both answered, the same page is an empty board."""
    import httpx
    from autoapply.sources import careers_readers

    root, answers = served
    path = "/hcmUI/CandidateExperience/en/sites/DEMO/jobs"
    answers[path] = (503 if failing == "page" else 200, {},
                     '<main id="list">No jobs found</main><script>fetch("/hcmRestApi/jobs").then(r => r.json())</script>')
    answers["/hcmRestApi/jobs"] = (503 if failing == "data" else 200, {"content-type": "application/json"}, "{}")
    e = {"name": "Demo", "url": root + path, "ref": {"host": root.split("//")[1], "site": "DEMO"}}
    if failing:
        with pytest.raises((ValueError, httpx.HTTPStatusError)):
            list(careers_readers.oracle(e, lambda *_: False))
    else:
        assert list(careers_readers.oracle(e, lambda *_: False)) == [] and not e.get("partial")


def test_a_posting_link_written_as_http_on_the_employers_site_is_collected(monkeypatch):
    """The employer's page is read over https and writes its postings' links as http://: they are postings' links (each
    is opened as https). They are read at their https address. They used to be dropped before any rule was asked, and the page read as having none."""
    class Frame:
        url = "https://demo.test/careers"
        first = None

        def get_by_role(self, role, name):
            return self

        def locator(self, selector):
            return self

        def count(self):
            return 0

    class Page:
        frames = [Frame()]

    monkeypatch.setattr(watch, "_structured", lambda f: [])
    monkeypatch.setattr(watch, "links", lambda f: [{"href": "http://demo.test/jobs/1", "text": "Intern"},
                                                   {"href": "http://demo.test/jobs/2", "text": "Analyst"},
                                                   {"href": "http://other.test/jobs/3", "text": "Elsewhere"}])
    rows = watch._collect(Page(), {"url": "https://demo.test/careers"})
    assert [(r["href"], r["raw"]) for r in rows] == [("https://demo.test/jobs/1", "http://demo.test/jobs/1"),
                                                     ("https://demo.test/jobs/2", "http://demo.test/jobs/2")]
