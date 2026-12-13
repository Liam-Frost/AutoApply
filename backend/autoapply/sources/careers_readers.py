"""Public readers with isolated sessions and explicit resource and redirect checks."""
from __future__ import annotations

import re
from contextlib import contextmanager
from asyncio import CancelledError
from urllib.parse import urljoin, urlsplit

import httpx
from playwright.sync_api import Error as BrowserError

from .. import browser
from . import bigtech
from .public import _text


def _oracle_asset(target, resource_type):
    return (target.scheme == "https" and target.netloc == "static.oracle.com"
            and resource_type in {"script", "stylesheet", "font", "image"}
            and re.fullmatch(r"/cdn/fa/[a-zA-Z0-9_./-]+\.(?:js|css|woff2?|ttf|svg|png|jpg|webp)", target.path)
            and ".." not in target.path.split("/") and not target.query)


@contextmanager
def public_page(url, clues=None, *, oracle_site=False):
    from .careers_access import _public_link

    origin = urlsplit(url)
    if not _public_link("", url):
        raise ValueError("An HTTPS recruitment site is required")
    with browser.open_page(None, url=url, operation="scan", public_only=True) as page:
        closing = False

        def handle(route):
            try:
                route_request(route)
            except (BrowserError, CancelledError):
                # Navigation can close a tab while a fulfilled response is being handed back.
                if not closing and not page.is_closed():
                    raise

        def route_request(route):
            req = route.request
            target = urlsplit(req.url)
            # Oracle's search shell downloads many font variants synchronously
            # through the isolated router. None are needed for text extraction.
            if oracle_site and req.resource_type in {"font", "image", "media"}:
                route.abort()
                return
            if (oracle_site and origin.hostname.endswith(".oraclecloud.com") and req.method == "GET"
                    and _oracle_asset(target, req.resource_type)):
                for attempt in range(2):
                    try:
                        asset = httpx.get(req.url, timeout=15, follow_redirects=False)
                    except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError):
                        if attempt == 0:
                            continue
                        break
                    except httpx.HTTPError:
                        break
                    if asset.status_code == 200:
                        route.fulfill(body=asset.content, content_type=asset.headers.get("content-type", "application/octet-stream"))
                        return
                    break
                route.abort()
                return
            if (target.scheme, target.netloc) != (origin.scheme, origin.netloc) or req.method not in ("GET", "HEAD"):
                if clues is not None and target.scheme == "https":
                    clues.append((req.url, "indirect"))
                route.abort()
                return
            try:
                # Chromium does not route every hop after a fulfilled redirect.
                current = req.url
                for _ in range(6):
                    response = route.fetch(url=current, max_redirects=0, timeout=45000 if oracle_site else 15000)
                    if not (300 <= response.status < 400 and response.headers.get("location")):
                        break
                    current = _public_link(current, response.headers["location"])
                    if not current or urlsplit(current).netloc != origin.netloc:
                        response = None
                        break
                else:
                    response = None
            except BrowserError:
                response = None
            if response is None:
                route.abort()
            else:
                route.fulfill(response=response)

        page.context.route("**/*", handle)
        page.context.route_web_socket("**/*", lambda ws: ws.close())
        try:
            yield page
        finally:
            # The context closes next. Keep intercepting requests until then, including late redirects.
            closing = True


def rendered_links(url):
    from .careers_access import _Links

    clues = []
    try:
        with public_page(url, clues) as page:
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            for frame in page.frames:
                if urlsplit(frame.url).netloc == urlsplit(url).netloc:
                    parser = _Links()
                    parser.feed(frame.content())
                    clues.extend(parser.links)
    except Exception:
        return clues
    return clues


def eightfold_domains(html):
    return set(re.findall(r"""(?:["'](?:domain|companyDomain)["']\s*:|window\._EF_GROUP_ID\s*=)\s*["']([a-zA-Z0-9.-]+\.[a-zA-Z]+)["']""", html))


def _domain(client, e):
    configured = e["ref"].get("domain")
    if configured:
        return configured
    response = client.get(e["url"])
    response.raise_for_status()
    domains = eightfold_domains(response.text)
    if len(domains) != 1:
        raise ValueError("Unconfirmed Eightfold tenant")
    return domains.pop()


def eightfold(e, terms, keep):
    host = e["ref"]["host"]
    # Only explicit comparison runs for these built-ins can reuse their historical job IDs.
    builtin = None
    if e.get("kind") == "builtin":
        builtin = e["ref"]["key"]
        if (builtin, host, e["ref"].get("domain")) not in {
            ("microsoft", "apply.careers.microsoft.com", "microsoft.com"),
            ("nvidia", "nvidia.eightfold.ai", "nvidia.com"),
        }:
            raise ValueError("Unconfirmed built-in Eightfold source")
    root = "https://" + host
    seen = set()
    with httpx.Client(timeout=30, headers=bigtech.HDR, follow_redirects=False) as client:
        domain = _domain(client, e)
        for term in terms:
            start = 0
            while start < bigtech.MAX_PER_TERM:
                data = bigtech._get(client, root + "/api/pcsx/search", params={
                    "domain": domain, "query": term, "start": start, "sort_by": "timestamp"
                }).json()["data"]
                positions = data["positions"]
                for p in positions:
                    key = str(p.get("displayJobId") or p["id"])
                    if key in seen:
                        continue
                    seen.add(key)
                    title = p.get("name", "")
                    place = "; ".join(p.get("standardizedLocations") or p.get("locations") or [])
                    url = urljoin(root, p.get("positionUrl", ""))
                    if urlsplit(url).netloc != host or urlsplit(url).scheme != "https" or not p.get("positionUrl"):
                        raise ValueError("Unconfirmed Eightfold posting")
                    jd = ""
                    if keep(title, place):
                        try:
                            detail = bigtech._get(client, root + "/api/pcsx/position_details",
                                                  params={"position_id": p["id"], "domain": domain, "hl": "en"})
                            jd = _text(detail.json()["data"].get("jobDescription", ""))
                        except httpx.HTTPError:
                            e["partial"] = True
                    if builtin:
                        yield bigtech._row(builtin, key, title, url, location=place, jd=jd, ats="eightfold",
                                           posted=bigtech._ts(p.get("postedTs")), work_type=p.get("workLocationOption", ""))
                        continue
                    yield dict(source="eightfold", source_id=host + ":" + key, company=e["name"], title=title,
                               tenant=host, ats="eightfold", location=place, apply_url=url, jd_text=jd,
                               channel="employer site", posted=bigtech._ts(p.get("postedTs")),
                               work_type=p.get("workLocationOption", ""))
                start += len(positions)
                if start >= int(data["count"]):
                    break
                if not positions or start >= bigtech.MAX_PER_TERM:
                    e["partial"] = True
                    break


def oracle_employer(url, name):
    """Corroborate a tenant-only portal with its rendered employer declaration."""
    from .careers_access import _board, _public_link

    if not name.strip():
        return False
    try:
        with public_page(url, oracle_site=True) as page:
            page.goto(url, wait_until="domcontentloaded", timeout=150000)
            selector = 'a[href*="/job/"]'
            page.locator(selector).first.wait_for(state="attached", timeout=90000)
            listing = _public_link(page.url, page.locator(selector).first.get_attribute("href") or "")
            label = urlsplit(url).hostname.split(".")[0] + " candidate experience page careers"
            if (not listing or _board(listing) != _board(url) or _board(page.url) != _board(url)
                    or page.title().strip().casefold() != "search jobs - " + label):
                return False
            texts = page.locator(".cx-footer.legal:visible").all_inner_texts()
    except (BrowserError, ValueError):
        return False
    if len(texts) != 1:
        return False
    lines = [" ".join(line.split()).casefold() for line in texts[0].splitlines()]
    copyright_lines = [line for line in lines if line.startswith("©")]
    declarations = [line for line in lines if " is an equal opportunity employer" in line]
    for suffix in ("", " & co."):
        owner = name.strip().casefold() + suffix
        if (len(copyright_lines) == len(declarations) == 1
                and re.fullmatch(r"© \d{4} " + re.escape(owner) + r" all rights reserved\.", copyright_lines[0])
                and declarations[0].startswith(owner + " is an equal opportunity employer")):
            return True
    return False


def _oracle_listing(url):
    """Resolve the legacy entry before rendering. The app routes from the browser address."""
    from .careers_access import _board, _public_link

    path = urlsplit(url).path.rstrip("/")
    if not path.endswith("/requisitions"):
        return url
    board = _board(url)
    if not board or board[0] != "oracle" or not _public_link("", url):
        raise ValueError("Invalid Oracle entry")
    response = httpx.get(url, follow_redirects=False, timeout=15)
    if not response.has_redirect_location:
        response.raise_for_status()
        return url
    dest = _public_link(url, response.headers["location"])
    if not dest or _board(dest) != board or urlsplit(dest).path.rstrip("/") != path.removesuffix("requisitions") + "jobs":
        raise ValueError("Unconfirmed Oracle listing redirect")
    return dest


_ORACLE_MAX_PAGES = 320


def oracle(e, keep):
    """Read the public candidate experience pages, including paged listings and posting details."""
    host, site = e["ref"]["host"], e["ref"]["site"]
    tenant = host + "/" + site
    seen = set()
    url = _oracle_listing(e["url"])
    with public_page(url, oracle_site=True) as page:
        page.goto(url, wait_until="domcontentloaded", timeout=150000)
        anchors = page.locator('a[href*="/job/"]')
        empty = page.get_by_text(re.compile(r"^no (?:matching )?(?:jobs|results|positions)\b", re.I))
        anchors.or_(empty).first.wait_for(state="visible", timeout=90000)
        # Collect list pages first. Opening a preview can reset the infinite scroll observer.
        postings = []
        expected = None
        previous = []
        for number in range(_ORACLE_MAX_PAGES):
            # Infinite scroll retains thousands of tiles. Extract each title
            # and location once, including on boards that replace a whole page.
            page.wait_for_timeout(1000)
            links = page.evaluate("""previous => {
              const known = new Set(previous)
              return [...document.querySelectorAll('a[href*="/job/"]')]
                .filter(a => !known.has(a.href)).map(a => {
                    const card = a.closest('.job-tile,.job-list-item,li,article,[class*="job-list__item"]')
                    const loc = card?.querySelector('[class*="--locations"]')?.parentElement
                    return {url:a.href, tile:!!card?.matches('.job-tile'),
                        title:card?.querySelector('.job-tile__title')?.innerText.trim() || a.innerText.trim(),
                        location:loc?.querySelector('[class$="__job-info-value"]')?.innerText.trim()
                            || card?.querySelector('[class*=location],[data-qa*=location],[itemprop=jobLocation]')?.innerText.trim() || ''}
                })
            }""", previous)
            fresh = []
            for link in links:
                u = urlsplit(link["url"])
                match = re.search(r"/sites/" + re.escape(site) + r"/job/([\w-]+)(?:/|$)", u.path)
                if not match or u.netloc != host or u.scheme != "https" or not link["title"]:
                    continue
                key = match[1]
                if key not in seen:
                    seen.add(key)
                    fresh.append((key, link))
            if number == 0:
                body = page.locator("body").inner_text()
                total = re.search(r"Job search results\s+([\d,]+)", body, re.I)
                expected = int(total[1].replace(",", "")) if total else None
            if not fresh:
                if not seen and (expected or not empty.first.is_visible()
                                 or not re.search(r"(?im)^no (?:matching )?(?:jobs|results|positions)\b", body)):
                    raise ValueError("No verifiable Oracle listing")
                if seen or links:
                    e["partial"] = True
                break
            postings.extend(fresh)
            nxt = page.get_by_role("button", name=re.compile(r"^(?:next(?: page)?|load more(?: jobs)?|show more jobs)$", re.I))
            if expected is not None and len(seen) >= expected:
                if len(seen) > expected:
                    e["partial"] = True
                break
            if number + 1 == _ORACLE_MAX_PAGES:
                e["partial"] = True
                break
            previous.extend(a["url"] for a in links)
            try:
                if nxt.count() and nxt.first.is_enabled():
                    nxt.first.click()
                elif expected is not None:
                    anchors.last.scroll_into_view_if_needed()
                    page.mouse.wheel(0, 1200)
                else:
                    break
                page.wait_for_function("""previous => {
                    const known = new Set(previous)
                    return [...document.querySelectorAll('a[href*="/job/"]')].some(a => !known.has(a.href))
                }""", arg=previous, timeout=45000)
            except (BrowserError, TimeoutError):
                e["partial"] = True
                break
        for key, link in postings:
            jd = ""
            if not link["location"]:
                e["partial"] = True
            wanted = keep(link["title"], link["location"])
            if wanted and link.get("tile"):
                listing_url = page.url
                try:
                    page.evaluate("""href => {
                        const a = [...document.querySelectorAll('a[href*="/job/"]')].find(a => a.href === href)
                        if (a) a.click()
                    }""", link["url"])
                    page.wait_for_url(re.compile(r"/(?:jobs/preview|job)/" + re.escape(key) + r"/?(?:[?#].*)?$"),
                                      timeout=15000)
                    sections = page.locator(".job-details__description-content")
                    page.wait_for_function("""() => [...document.querySelectorAll('.job-details__description-content')]
                        .some(el => el.innerText.trim())""", timeout=30000)
                    jd = "\n\n".join(t.strip() for t in sections.all_inner_texts() if t.strip())
                    if not jd:
                        e["partial"] = True
                except Exception:
                    e["partial"] = True
                finally:
                    if page.url != listing_url:
                        page.go_back(wait_until="domcontentloaded")
                        page.locator(".job-details__description-content").first.wait_for(state="detached")
                        anchors.first.wait_for(state="attached")
            elif wanted:
                tab = page.context.new_page()
                try:
                    response = tab.goto(link["url"], wait_until="domcontentloaded")
                    if not response or not response.ok or urlsplit(tab.url).path != urlsplit(link["url"]).path:
                        raise ValueError("Oracle detail unavailable")
                    detail = tab.locator("main, [role=main]").first
                    detail.wait_for(state="visible", timeout=30000)
                    jd = detail.inner_text()
                    if not jd.strip():
                        e["partial"] = True
                except Exception:
                    e["partial"] = True
                finally:
                    tab.close()
            yield dict(source="oracle", source_id=tenant + ":" + key, tenant=tenant, ats="oracle",
                       company=e["name"], title=link["title"], location=link["location"], apply_url=link["url"],
                       jd_text=jd, channel="employer site")
