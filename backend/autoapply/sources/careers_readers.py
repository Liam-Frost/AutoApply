"""Public readers with isolated sessions and explicit resource and redirect checks."""
from __future__ import annotations

import html
import re
import time
from contextlib import contextmanager
from asyncio import CancelledError
from urllib.parse import urljoin, urlsplit

import httpx
from playwright.sync_api import Error as BrowserError

from .. import browser
from . import bigtech, public
from .public import _text


def _oracle_asset(target, resource_type):
    return (target.scheme == "https" and target.netloc == "static.oracle.com"
            and resource_type in {"script", "stylesheet", "font", "image"}
            and re.fullmatch(r"/cdn/fa/[a-zA-Z0-9_./-]+\.(?:js|css|woff2?|ttf|svg|png|jpg|webp)", target.path)
            and ".." not in target.path.split("/") and not target.query)


# Files a page needs to draw itself, fetched from another site (a CDN) without cookies or a stored sign-in.
_ASSETS = {"script", "stylesheet", "font"}
# Requests whose loss can leave a listing empty: a page that lost one of them is never read as a complete list.
_NEEDED = {"script", "xhr", "fetch"}


def _asset(url):
    """A public file from another site, fetched without the page's cookies (None: not available)."""
    from .careers_access import _public_link

    if not _public_link("", url):
        return None
    try:
        got = httpx.get(url, timeout=15, follow_redirects=False, headers=public.UA)
    except httpx.HTTPError:
        return None
    return got if got.status_code == 200 and len(got.content) <= 10_000_000 else None


@contextmanager
def public_page(url, clues=None, *, oracle_site=False, blocked=None):
    """A fresh public browser page for one recruitment site. Requests to the site itself are checked hop by hop;
    scripts, styles and fonts from other sites are fetched without cookies; everything else that leaves the site, and
    every request that is not GET or HEAD, is refused. Each refused or failed script, XHR or fetch is added to
    ``blocked`` (a list), so that a page that could not load what it needed is not taken for a complete list."""
    from .careers_access import _public_link

    def lost(req):
        if blocked is not None and req.resource_type in _NEEDED:
            blocked.append(req.url)

    secured = url[:7].lower() == "http://" and not _public_link("", url)
    if secured:
        # An address kept without the "s" (an employer followed before only HTTPS was read) is read over HTTPS, where
        # every careers site answers. (It was refused at each scan: "An HTTPS recruitment site is required".)
        url = "https://" + url[7:]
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
                # (Oracle's pages load only the files allowed above.)
                if not oracle_site and req.method == "GET" and req.resource_type in _ASSETS:
                    asset = _asset(req.url)
                    if asset is not None:
                        keep = ("content-type", "access-control-allow-origin", "timing-allow-origin")
                        route.fulfill(status=200, body=asset.content,
                                      headers={k: v for k, v in asset.headers.items() if k.lower() in keep})
                        return
                lost(req)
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
                    if redirects is not None and req.is_navigation_request() and req.frame == page.main_frame:
                        # The caller drives this navigation. An automatic refresh here would race its next
                        # goto, sometimes leaving it without a Response. Let goto fetch the next hop once.
                        redirects.append(current)
                        route.fulfill(status=200, content_type="text/html", headers={"cache-control": "no-store"},
                                      body="<!doctype html>")
                        return
                else:
                    response = None
            except BrowserError:
                response = None
            if response is None:
                lost(req)
                route.abort()
                return
            if response.status >= 400:
                # A list loaded by a script that got an error shows its empty state ("no jobs found"): not a list.
                lost(req)
            if current != req.url and req.is_navigation_request():
                # Answered with the last hop's page, the browser would keep the first address, and links relative to the
                # page - or its own routing - would point elsewhere. It is sent on to the checked address instead, as a
                # new navigation, checked again here. (Chromium does not route the hop after a fulfilled redirect.)
                sent_on.append(current)
                if len(sent_on) > 20:       # (a site that keeps redirecting back and forth)
                    lost(req)
                    route.abort()
                    return
                target = html.escape(current.replace("'", "%27").replace('"', "%22"))
                route.fulfill(status=200, content_type="text/html", headers={"cache-control": "no-store"},
                              body=f'<!doctype html><meta http-equiv="refresh" content="0;url={target}">')
                return
            route.fulfill(response=response)

        redirects, sent_on = None, []      # explicit goto and browser-initiated navigations, respectively

        def goto(target, **kw):
            nonlocal redirects
            if secured and target[:7].lower() == "http://" and urlsplit(target).hostname == origin.hostname:
                target = "https://" + target[7:]      # (the caller still has the address as it was kept)
            try:
                for _ in range(6):
                    redirects = []
                    response = opened(target, **kw)
                    if not redirects:
                        return response
                    final = redirects[0]
                    fragment = urlsplit(target).fragment
                    target = final + ("#" + fragment if fragment and "#" not in final else "")
                raise BrowserError("Too many redirects")
            finally:
                redirects = None

        opened, page.goto = page.goto, goto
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
            try:
                # A list drawn by scripts is not there yet on a slow or cold start: wait for the page to go quiet,
                # for a bounded time, before reading its links.
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:  # noqa: BLE001 - a page that never goes quiet is read as it stands
                pass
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
    # (A redirect within the same site is followed, hop by hop; one to anywhere else is not.)
    response = bigtech._follow(client, client.get(e["url"]))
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
                    url = urljoin(root, p.get("positionUrl") or "")
                    if (not p.get("id") or not p.get("positionUrl") or urlsplit(url).netloc != host
                            or urlsplit(url).scheme != "https"):
                        # One row without a number or with an address elsewhere is left out, not the whole list.
                        e["partial"] = True
                        continue
                    key = str(p.get("displayJobId") or p["id"])
                    if key in seen:
                        continue
                    seen.add(key)
                    title = p.get("name", "")
                    place = "; ".join(p.get("standardizedLocations") or p.get("locations") or [])
                    jd = ""
                    if keep(title, place):
                        try:
                            detail = bigtech._get(client, root + "/api/pcsx/position_details",
                                                  params={"position_id": p["id"], "domain": domain, "hl": "en"})
                            jd = _text(detail.json()["data"].get("jobDescription", ""))
                        except (httpx.HTTPError, ValueError, KeyError, TypeError):
                            e["partial"] = True
                        time.sleep(0.4)      # (paced like the built-in Eightfold reader)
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
                time.sleep(1)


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
_ORACLE_MAX_NEW = 25        # new descriptions read in one scan at most (as watch.MAX_NEW)
_ORACLE_LINKS = """previous => {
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
}"""


def oracle(e, keep, known=frozenset()):
    """Read the public candidate experience pages, including paged listings and posting details.

    ``known``: source ids already stored with a description - those postings are only marked as still listed. At most
    _ORACLE_MAX_NEW descriptions are read in one scan; the rest wait for the next one (the read is partial)."""
    host, site = e["ref"]["host"], e["ref"]["site"]
    tenant = host + "/" + site
    seen = set()
    url = _oracle_listing(e["url"])
    blocked = []        # scripts and data requests that failed or were refused
    with public_page(url, oracle_site=True, blocked=blocked) as page:
        response = page.goto(url, wait_until="domcontentloaded", timeout=150000)
        if response is not None and not response.ok and response.status >= 400:
            httpx.Response(response.status, request=httpx.Request("GET", url)).raise_for_status()

        def failed():
            # Only the board's own requests: other sites' files are refused by design, and the board reads without them.
            return [u for u in blocked if urlsplit(u).netloc == urlsplit(url).netloc]

        anchors = page.locator('a[href*="/job/"]')
        empty = page.get_by_text(re.compile(r"^no (?:matching )?(?:jobs|results|positions)\b", re.I))
        anchors.or_(empty).first.wait_for(state="visible", timeout=90000)
        # Collect list pages first. Opening a preview can reset the infinite scroll observer.
        postings = []
        expected = None
        done = []           # links taken, or never to be taken: not extracted again
        waiting = []        # links whose title has not rendered yet: looked at again
        for number in range(_ORACLE_MAX_PAGES):
            # Infinite scroll retains thousands of tiles. Extract each title
            # and location once, including on boards that replace a whole page.
            page.wait_for_timeout(1000)
            links = page.evaluate(_ORACLE_LINKS, done)
            fresh = []
            waiting = []
            for link in links:
                u = urlsplit(link["url"])
                match = re.search(r"/sites/" + re.escape(site) + r"/job/([\w-]+)(?:/|$)", u.path)
                if not match or u.netloc != host or u.scheme != "https":
                    done.append(link["url"])
                    continue
                if not link["title"]:
                    waiting.append(link["url"])
                    continue
                done.append(link["url"])
                key = match[1]
                if key not in seen:
                    seen.add(key)
                    fresh.append((key, link))
            if number == 0:
                body = page.locator("body").inner_text()
                total = re.search(r"Job search results\s+([\d,]+)", body, re.I)
                expected = int(total[1].replace(",", "")) if total else None
            if not fresh:
                # ("No jobs" shown by a page that could not load its data is no empty list.)
                if not seen and (expected or failed() or not empty.first.is_visible()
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
            try:
                if nxt.count() and nxt.first.is_enabled():
                    nxt.first.click()
                else:
                    anchors.last.scroll_into_view_if_needed()
                    page.mouse.wheel(0, 1200)
                page.wait_for_function("""previous => {
                    const known = new Set(previous)
                    return [...document.querySelectorAll('a[href*="/job/"]')].some(a => !known.has(a.href))
                }""", arg=done + waiting, timeout=45000)
            except (BrowserError, TimeoutError):
                # No Next and nothing more after a scroll: without a total shown, the end of the list cannot be told
                # from a list that stopped loading.
                e["partial"] = True
                break
        if waiting or failed():     # (tiles whose title never rendered; requests of the list that failed)
            e["partial"] = True
        reads = 0
        broken = False      # the listing could not be restored after a preview: no more previews
        for key, link in postings:
            sid = tenant + ":" + key
            row = dict(source="oracle", source_id=sid, tenant=tenant, ats="oracle", company=e["name"],
                       title=link["title"], location=link["location"], apply_url=link["url"], channel="employer site")
            if sid in known:        # (already read: it is still listed, and that is all a scan has to find out)
                yield row
                continue
            jd = ""
            if not link["location"]:
                e["partial"] = True
            wanted = keep(link["title"], link["location"])
            if wanted and (broken or reads >= _ORACLE_MAX_NEW):
                e["partial"] = True
                wanted = False
            if wanted:
                reads += 1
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
                    try:
                        if page.url != listing_url:
                            page.go_back(wait_until="domcontentloaded")
                            page.locator(".job-details__description-content").first.wait_for(state="detached")
                            anchors.first.wait_for(state="attached")
                    except Exception:
                        e["partial"] = True
                        broken = True
            elif wanted:
                tab = None
                try:
                    tab = page.context.new_page()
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
                    try:
                        if tab is not None:
                            tab.close()
                    except Exception:
                        e["partial"] = True
            yield {**row, "jd_text": jd}
