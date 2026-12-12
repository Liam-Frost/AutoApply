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


def test_sitemap_rejects_cross_site_and_expansion_has_separate_cache(app_env, monkeypatch):
    import httpx
    from unittest.mock import Mock

    page = Mock()
    page.locator.return_value.count.return_value = 0
    response = httpx.Response(200, text="""<urlset>
      <url><loc>https://demo.test/jobs/42</loc></url>
      <url><loc>https://other.test/jobs/1</loc></url></urlset>""")
    get = Mock(return_value=response)
    monkeypatch.setattr(httpx, "get", get)
    assert watch._sitemap(page, "https://demo.test/jobs") == [{"href": "https://demo.test/jobs/42", "text": "42"}]
    get.assert_called_once_with("https://demo.test/sitemap.xml", timeout=8, follow_redirects=False)
    watch.db.set_setting("sources.search_terms", ["intern"])
    expand = Mock(return_value={"keywords": ["co-op", "https://other.test"]})
    monkeypatch.setattr(watch.llm, "json", expand)
    assert watch._search_terms() == watch._search_terms() == ["intern", "co-op"]
    assert expand.call_count == 1 and expand.call_args.kwargs["small"]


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
    def open_site(url):
        context = chromium.new_context(service_workers="block")

        def respond(route):
            data = pages.get(route.request.url, 404)
            if isinstance(data, int):
                route.fulfill(status=data, content_type="text/html", body="Error")
            else:
                route.fulfill(content_type="text/html", body=data)

        context.route("**/*", respond)
        page = context.new_page()
        # All synthetic listings update synchronously. Only iframe navigations need to finish.
        page.wait_for_timeout = lambda _: page.wait_for_load_state("load")
        try:
            yield page
        finally:
            context.close()

    monkeypatch.setattr(careers_readers, "public_page", open_site)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(404))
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
