"""Job sources with public JSON endpoints (no browser, no login)."""

from __future__ import annotations

from ..say import say as T

import html
import re
import threading
import time
from contextvars import ContextVar
from typing import Any, Callable, Iterator
from urllib.parse import unquote, urlsplit

import httpx

UA = {"User-Agent": "Mozilla/5.0 (job-search client)"}


def _text(h: str) -> str:
    t = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", html.unescape(h or ""), flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def greenhouse(board: str) -> Iterator[dict[str, Any]]:
    r = httpx.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true", timeout=60, headers=UA)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        yield {
            "source": "greenhouse", "source_id": f"{board}:{j['id']}", "company": j.get("company_name") or board,
            "title": j.get("title", ""), "location": (j.get("location") or {}).get("name", ""),
            "apply_url": f"https://job-boards.greenhouse.io/{board}/jobs/{j['id']}", "ats": "greenhouse", "tenant": board,
            "jd_text": _text(j.get("content", "")), "channel": "employer site",
        }


def lever(company: str) -> Iterator[dict[str, Any]]:
    r = httpx.get(f"https://api.lever.co/v0/postings/{company}?mode=json", timeout=60, headers=UA)
    r.raise_for_status()
    for j in r.json():
        cats = j.get("categories") or {}
        body = "\n".join([j.get("descriptionPlain", "")] + [f"{x.get('text', '')}\n{_text(x.get('content', ''))}" for x in j.get("lists", [])] + [j.get("additionalPlain", "")])
        yield {
            "source": "lever", "source_id": f"{company}:{j['id']}", "company": company, "title": j.get("text", ""),
            "location": cats.get("location", ""), "work_type": cats.get("commitment", ""),
            "apply_url": j.get("applyUrl") or j.get("hostedUrl", ""), "ats": "lever", "tenant": company,
            "jd_text": body.strip(), "channel": "employer site",
        }


def ashby(board: str) -> Iterator[dict[str, Any]]:
    r = httpx.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true", timeout=60, headers=UA)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        yield {
            "source": "ashby", "source_id": f"{board}:{j['id']}", "company": board, "title": j.get("title", ""),
            "location": j.get("location", ""), "work_type": j.get("employmentType", ""), "salary": comp,
            "apply_url": j.get("applyUrl") or j.get("jobUrl", ""), "ats": "ashby", "tenant": board,
            "jd_text": j.get("descriptionPlain") or _text(j.get("descriptionHtml", "")), "channel": "employer site",
        }


class Refused(RuntimeError):
    """The site's protection turned this computer's network away: a security check that wants a browser, not "busy" and not
    a sign-in. Asking again does not help and is not done - not for this address, and not for the others of the same service."""


class Challenged(Refused):
    """The board's own page, opened in the program's browser, shows a check only a person can answer (a puzzle to solve,
    "verify you are human" that does not pass by itself). It is not answered for them; the board is not read."""


class Resting(RuntimeError):
    """The service said "too many requests" (HTTP 429) and is left alone - by the program's own requests - for as long as
    it asked, and longer each time it says it again, also across restarts (it is kept in the settings). Its boards are
    read through the browser only if the page itself has not refused (``workday_in_page``)."""

    def __init__(self, who: str, until: float) -> None:
        self.seconds = max(0.0, until - time.monotonic())
        self.who, self.minutes = who, max(1, round(self.seconds / 60))
        super().__init__(f"{who} asked for fewer requests (HTTP 429); it is left alone for {self.minutes} min")


_last: dict[str, float] = {}        # service -> when the last request to it was sent
_refused: dict[str, float] = {}     # service -> when it turned a request away with its security check
_locks: dict[str, Any] = {}
REFUSED_FOR = 6 * 3600              # seconds a service that refused is left alone
# How fast a service is asked. Workday limits the requests of one network address to all its employers' boards together:
# one board's ten pages at 1.5 s apart, and the eleventh was refused - and then every other board's first, for minutes.
# A service starts at its own pace; each 429 doubles the time between two requests and rests the service (as long as it
# asks with Retry-After, else a minute, then two, four ...); twenty answers in a row bring the pace back by a quarter.
PACE = {"myworkdayjobs.com": 3.0, "myworkdaysite.com": 3.0}
SLOWEST = 20.0                      # seconds between two requests at most
WAIT_IN_SCAN = 90.0                 # a rest up to this long is waited out; a longer one ends the service's turn in this scan
_pace: dict[str, float] = {}        # service -> seconds between two requests now
_rest: dict[str, float] = {}        # service -> not asked before this moment (time.monotonic)
_strikes: dict[str, int] = {}       # service -> 429s in a row
_answered: dict[str, int] = {}      # service -> answers since its pace last changed
CHALLENGE = re.compile(r"security check|enable javascript and cookies|just a moment|attention required|cf-chl|verify you are human", re.I)


def service(host: str) -> str:
    """Whose servers a host is: "myworkdayjobs.com" for every employer's board on Workday. Requests are paced, and a refusal
    counts, for the service - an employer's board is only a name on it."""
    parts = (host or "").lower().split(":")[0].split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


# --- a refusal outlives the process ---------------------------------------------------------------------------------------
# The rest after a 429 lived in the program's memory: a restart forgot it, and the next scan asked again at once - and
# was refused again. The owner's copy restarted often, scanned every hour or two, and every scan's first request was
# refused (2026-11-23). The rest is kept (sources.resting) and grows from one refusal to the next - half an hour, an hour,
# two ... a day at most; one answer forgets it.

RESTING = "sources.resting"
# Rests asked for by requests that are not a regular scan - recognising an employer's boards, a trial read, rechecking one
# posting. They are kept apart: such a request being told to wait must not stop the regular scan of the boards that are
# already followed, nor their reading in the browser. Only these requests read them, and they last as long as the site
# asked (else a short, growing delay) - without the half-hour minimum of a scan's rest.
PROBE_RESTING = "sources.resting_probe"
PROBE_LONGEST = 900.0               # seconds a probe rests at most when the site did not say how long
PROBING: ContextVar[bool] = ContextVar("public_probing", default=False)


def _kept(who: str, *, page: bool = False) -> float:
    """Seconds the service still rests, as kept across restarts (0: it does not)."""
    return _left(RESTING, who, page=page)


def _probe_kept(who: str) -> float:
    """Seconds the service still rests for probes (PROBE_RESTING)."""
    return _left(PROBE_RESTING, who)


def _left(key: str, who: str, *, page: bool = False) -> float:
    from datetime import datetime, timezone

    from .. import db

    got = (db.get_setting(key) or {}).get(who) or {}
    if page and not got.get("page"):
        return 0.0
    try:
        left = (datetime.fromisoformat(str(got.get("until"))) - datetime.now(timezone.utc)).total_seconds()
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, left)


def _rested(who: str, at_least: float, *, page: bool = False) -> float:
    """The service refused once more: it rests at least ``at_least`` seconds, and longer than the last time. Returns how
    many seconds."""
    from datetime import datetime, timedelta, timezone

    from .. import db

    kept = dict(db.get_setting(RESTING) or {})
    n = int((kept.get(who) or {}).get("strikes") or 0) + 1
    seconds = max(at_least, min(86400.0, 1800.0 * 2 ** min(n - 1, 6)))
    kept[who] = {"until": (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds"), "strikes": n, "page": page}
    db.set_setting(RESTING, kept)
    return seconds


def _probe_rested(who: str, asked: float | None) -> float:
    """A probe (see PROBE_RESTING) was told to wait: as long as the site asked, else 30 s, a minute, two ... at most
    PROBE_LONGEST. Kept apart from a scan's rest. Returns how many seconds."""
    from datetime import datetime, timedelta, timezone

    from .. import db

    kept = dict(db.get_setting(PROBE_RESTING) or {})
    n = int((kept.get(who) or {}).get("strikes") or 0) + 1
    seconds = asked if asked is not None else min(PROBE_LONGEST, 30.0 * 2 ** min(n - 1, 5))
    kept[who] = {"until": (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(), "strikes": n}
    db.set_setting(PROBE_RESTING, kept)
    return seconds


def _probe_answered(who: str) -> None:
    from .. import db

    kept = db.get_setting(PROBE_RESTING) or {}
    if who in kept:
        db.set_setting(PROBE_RESTING, {k: v for k, v in kept.items() if k != who})


def _kept_names() -> set[str]:
    from .. import db

    return set(db.get_setting(RESTING) or {})


def _answered_again(who: str) -> None:
    """The service answered: what was kept of its refusals is forgotten."""
    from .. import db

    kept = db.get_setting(RESTING) or {}
    if who in kept:
        db.set_setting(RESTING, {k: v for k, v in kept.items() if k != who})


def _retry_after(value: str) -> float | None:
    """Retry-After can be a delay or an HTTP date."""
    from datetime import datetime, timezone
    from email.utils import parsedate_to_datetime

    value = value.strip()
    if re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", value):
        return min(float(value), 315_360_000.0)  # keep malformed delays within datetime range
    try:
        until = parsedate_to_datetime(value)
        return min(315_360_000.0, max(0.0, (until - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


def _asked(r: httpx.Response) -> float | None:
    return _retry_after(r.headers.get("Retry-After", ""))


def _page_limit(who: str, header: str) -> Resting:
    # The router sees the response before the page does. Count it only once.
    with _locks.setdefault(who, threading.RLock()):
        seconds = _kept(who, page=True) or _rested(who, _retry_after(header) or 0.0, page=True)
        return Resting(who, time.monotonic() + seconds)


def _probe(c: httpx.Client, method: str, url: str, *, gap: float, **kw: Any) -> httpx.Response:
    """One request that is not part of a regular scan (recognition, a trial read, a recheck): paced like the scan's
    requests to the same service, and waiting for any rest the service is in - but a "too many requests" it gets is
    kept apart (PROBE_RESTING). A rest up to WAIT_IN_SCAN is waited out and the request sent once more; a longer one
    raises Resting for as long as the site asked. A security check raises Refused; the probes leave the service alone
    for REFUSED_FOR."""
    from urllib.parse import urlparse

    who = service(urlparse(url).netloc)
    lock = _locks.setdefault(who, threading.RLock())
    base = max(gap, PACE.get(who, 0.0))
    for attempt in range(2):
        with lock:
            now = time.monotonic()
            resting = max(_rest.get(who, 0.0) - now, _kept(who), _probe_kept(who))
            if resting > WAIT_IN_SCAN:
                raise Resting(who, now + resting)
            wait = max(resting, _last.get(who, 0.0) + max(base, _pace.get(who, base)) - now)
            if wait > 0:
                time.sleep(wait)
            r = c.request(method, url, **kw)
            _last[who] = time.monotonic()
        if r.status_code in (403, 429, 503) and "html" in r.headers.get("content-type", "") and CHALLENGE.search(r.text[:4000]):
            _probe_rested(who, max(REFUSED_FOR, _asked(r) or 0.0))
            raise Refused(f"{who} answers with a security check (HTTP {r.status_code})")
        if r.status_code == 429:
            seconds = _probe_rested(who, _asked(r))
            if attempt == 0 and seconds <= WAIT_IN_SCAN:
                continue                              # (waited out above)
            raise Resting(who, time.monotonic() + seconds)
        if r.status_code < 400:
            _probe_answered(who)
        return r
    raise AssertionError("unreachable")


def _send(c: httpx.Client, method: str, url: str, *, gap: float = 0.5, probe: bool | None = None, **kw: Any) -> httpx.Response:
    """One request, sent the way a site can live with: not sooner than its pace after the previous one to the same
    service (``gap``, or the service's own, slower after it said 429) - also when several sources are fetched side by side.

    "Too many requests" (429) is about this computer and the whole service, not one board: the service rests (as long as
    it asks, else a minute, two, four ...) and is asked more slowly from then on. A rest of up to a minute and a half is
    waited out; a longer one raises Resting - for this board and, without a request, for the service's other boards in
    this scan. Asking again at once is what kept Workday refusing every board, scan after scan. "Busy" (503): wait as
    long as it asks, or longer each time, three times at most. A security check in place of an answer raises Refused at
    once, and the service is left alone for six hours.

    ``probe`` (default: the PROBING context): a request that is not part of a regular scan - see ``_probe``."""
    from urllib.parse import urlparse

    who = service(urlparse(url).netloc)
    since = _refused.get(who)
    if since is not None and time.monotonic() - since < REFUSED_FOR:
        raise Refused(f"{who} turned this computer's network away with a security check earlier; it is not asked again for a few hours")
    if PROBING.get() if probe is None else probe:
        return _probe(c, method, url, gap=gap, **kw)
    left = _kept(who)
    if left > WAIT_IN_SCAN:      # (a rest kept from before: not a single request until it is over)
        raise Resting(who, time.monotonic() + left)
    lock = _locks.setdefault(who, threading.RLock())
    base = max(gap, PACE.get(who, 0.0))
    r = None
    for attempt in range(4):
        with lock:
            now = time.monotonic()
            resting = _rest.get(who, 0.0) - now
            if resting > WAIT_IN_SCAN:
                raise Resting(who, now + max(resting, _kept(who)))
            wait = max(resting, _last.get(who, 0.0) + _pace.get(who, base) - now)
            if wait > 0:
                time.sleep(wait)
            r = c.request(method, url, **kw)
            _last[who] = time.monotonic()
            if r.status_code == 429:
                n = _strikes[who] = _strikes.get(who, 0) + 1
                asked = _asked(r)
                _rest[who] = _last[who] + (asked if asked is not None else min(1800.0, 60.0 * 2 ** (n - 1)))
                _pace[who] = min(SLOWEST, max(_pace.get(who, base), base) * 2)
                _answered[who] = 0
            elif r.status_code < 400:
                if _strikes.get(who) or who in _kept_names():
                    _answered_again(who)
                _strikes[who] = 0
                _answered[who] = _answered.get(who, 0) + 1
                if _answered[who] >= 20 and _pace.get(who, base) > base:
                    _pace[who], _answered[who] = max(base, _pace[who] * 0.75), 0
        if r.status_code in (403, 429, 503) and "html" in r.headers.get("content-type", "") and CHALLENGE.search(r.text[:4000]):
            _refused[who] = time.monotonic()
            raise Refused(f"{who} answers with a security check (HTTP {r.status_code}) instead of its listing: its protection does not accept requests "
                          "from this computer's network address (often a proxy or VPN exit). This is not a sign-in problem and not a busy server")
        if r.status_code == 429:
            if attempt == 3 or _rest[who] - time.monotonic() > WAIT_IN_SCAN:
                raise Resting(who, time.monotonic() + _rested(who, _rest[who] - time.monotonic()))
            continue                                  # (a short rest is waited out above)
        if r.status_code != 503 or attempt == 3:
            break
        asked = _asked(r)
        time.sleep(min(90.0, asked if asked is not None else 6.0 * 2 ** attempt))
    return r


def _workday_base(host: str, tenant: str, site: str) -> str:
    board = re.fullmatch(r"([a-z0-9-]+)\.wd\d+\.myworkday(?:jobs|site)\.com", host)
    if not board or board[1] != tenant or not re.fullmatch(r"[A-Za-z0-9_-]+", site):
        raise ValueError("Unconfirmed Workday board")
    return f"/wday/cxs/{tenant}/{site}"


def workday(host: str, tenant: str, site: str, *, search: str = "", limit: int = 200, keep=lambda *a: True, company: str = "", report: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:  # noqa: ANN001
    """Workday candidate-experience JSON API (the same one the careers page calls).

    The list costs one request per twenty postings; a description costs one request each. Descriptions are fetched only
    for postings that are new here and that the intake rules would keep - a posting already in the library (with its
    description) is only marked as still online. A scan used to fetch all two hundred descriptions every time, back to
    back, and sites answered 429."""
    base = f"https://{host}" + _workday_base(host, tenant, site)
    hdr = {**UA, "Accept": "application/json", "Content-Type": "application/json"}
    with httpx.Client(timeout=60, headers=hdr) as c:
        def listing(body: dict[str, Any]) -> dict[str, Any]:
            r = _send(c, "POST", f"{base}/jobs", json=body)
            r.raise_for_status()
            return r.json()

        def detail(path: str) -> dict[str, Any] | None:
            d = _send(c, "GET", f"{base}{path}")
            return d.json() if d.status_code == 200 else None

        yield from _workday_rows(listing, detail, host, tenant, site, search=search, limit=limit, keep=keep, company=company, report=report)


def _workday_rows(listing: Any, detail: Any, host: str, tenant: str, site: str, *, search: str, limit: int, keep: Any, company: str, report: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    """A board's postings, whichever way its listing is asked for (``listing(body)`` -> the page of postings,
    ``detail(path)`` -> one posting, or None): the list twenty at a time; a description only for a posting new here that
    the applicant's rules would keep - one already in the library is only marked as still online."""
    from .. import db
    from ..models import Job

    with db.session() as s:
        known = {j.source_id for j in s.query(Job.source_id).filter(Job.source == "workday", Job.source_id.like(f"{tenant}:%"), Job.jd_text != "")}
    offset = 0
    while offset < limit:
        posts = (listing({"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": search}) or {}).get("jobPostings", [])
        if not posts:
            break
        for p in posts:
            path = p.get("externalPath", "")
            if (not path.startswith("/job/") or re.search(r"[\\?#]", unquote(path))
                    or any(part in {".", ".."} for part in unquote(path).split("/"))):
                # One posting whose address cannot be checked is left out, not the whole board; the read is partial.
                if report is not None:
                    report["partial"] = True
                continue
            tail = path.rsplit("_", 1)[-1]
            ids = [f"{tenant}:{x}" for x in (*(str(b) for b in p.get("bulletFields") or []), tail, re.sub(r"-\d+$", "", tail)) if x]
            row = {"source": "workday", "title": p.get("title", ""), "location": p.get("locationsText", ""),
                   "apply_url": f"https://{host}/en-US/{site}{path}", "ats": "workday", "tenant": host.split(".myworkday")[0], "channel": "employer site"}
            have = next((i for i in ids if i in known), None)
            if have:      # already read: it is still online, and that is all a scan has to find out
                yield {**row, "source_id": have}
                continue
            if not keep(row["title"], row["location"]):      # not a posting the applicant's rules would take: no request for its text
                yield {**row, "source_id": ids[0] if ids else f"{tenant}:{path}", "company": company or tenant}
                continue
            d = detail(path) or {}
            info = d.get("jobPostingInfo", {}) or {}
            yield {
                **row, "source_id": f"{tenant}:{info.get('jobReqId') or tail}",
                "company": (d.get("hiringOrganization") or {}).get("name") or company or tenant,
                "work_type": info.get("timeType", ""), "jd_text": _text(info.get("jobDescription", "")),
            }
        if len(posts) < 20:      # (a page that is not full is the last: no request for an empty one after it)
            break
        offset += 20


# The board's own page, in the program's browser: the way a person reads it. Workday answers the program's requests from
# some networks with "too many requests" or a security check, whatever their pace, and serves the same board to a browser:
# the page loads, its own check of the browser passes by itself, and the page asks its own API for the postings. That is
# what is done here, at a person's pace - one request every few seconds. A check only a person can answer is not
# answered: the board is reported as not read (Challenged).
PAGE_GAP_MS = 3000
_ASK = """async ({method, url, body}) => {
  const r = await fetch(url, {method, credentials: 'same-origin', headers: {'Accept': 'application/json', 'Content-Type': 'application/json'},
                              body: body ? JSON.stringify(body) : undefined});
  let json = null; try { json = await r.json() } catch (e) {}
  return {status: r.status, json, retryAfter: r.headers.get("Retry-After")};
}"""


def challenged(page: Any) -> bool:
    """Is the page a check of the browser instead of the board?"""
    try:
        return bool(CHALLENGE.search(page.title() or "") or CHALLENGE.search((page.inner_text("body") or "")[:1500]))
    except Exception:  # noqa: BLE001 - a page that cannot be read yet is not a check
        return False


def _workday_routes(host: str, tenant: str, site: str) -> Callable:
    """Scope a fresh browser context to one board before its first navigation."""
    from .careers_access import _public_link

    base = _workday_base(host, tenant, site)

    def allowed(request, url):
        if not _public_link("", url) or urlsplit(url).netloc != host:
            return False
        if request.method in ("GET", "HEAD"):
            return True
        if request.method != "POST" or url != f"https://{host}{base}/jobs":
            return False
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return False
        try:
            body = request.post_data_json
        except Exception:
            return False
        return (isinstance(body, dict) and set(body) == {"appliedFacets", "limit", "offset", "searchText"}
                and body["appliedFacets"] == {} and type(body["offset"]) is int and body["offset"] >= 0
                and type(body["limit"]) is int and 0 < body["limit"] <= 20 and isinstance(body["searchText"], str))

    limited = False

    def route_request(route):
        nonlocal limited
        request = route.request
        current = request.url
        for _ in range(6):
            if not current or not allowed(request, current):
                break
            try:
                if limited:
                    route.fulfill(status=429, body="")
                    return
                response = route.fetch(url=current, max_redirects=0, timeout=15000)
            except Exception:
                break
            if response.status == 429:
                limited = True
                _page_limit(service(host), response.headers.get("retry-after", ""))
            if not (300 <= response.status < 400 and response.headers.get("location")):
                route.fulfill(response=response)
                return
            # Never replay a query body at another endpoint or let Chromium follow an unchecked hop.
            if request.method == "POST":
                break
            current = _public_link(current, response.headers["location"])
        route.abort()

    def install(context):
        context.route("**/*", route_request)
        context.route_web_socket("**/*", lambda ws: ws.close())

    return install


def workday_in_page(page: Any, host: str, tenant: str, site: str, *, search: str = "", limit: int = 200, keep=lambda *a: True, company: str = "", report: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:  # noqa: ANN001
    """A Workday board read through its own page in the program's browser (see above); the same rows as ``workday``."""
    from urllib.parse import quote

    base = _workday_base(host, tenant, site)
    who = service(host)
    remaining = _kept(who, page=True)
    if remaining:
        raise Resting(who, time.monotonic() + remaining)
    response = page.goto(f"https://{host}/en-US/{site}" + (f"?q={quote(search)}" if search else ""), wait_until="domcontentloaded", timeout=60000)
    if getattr(response, "status", None) == 429:
        raise _page_limit(who, response.headers.get("retry-after", ""))
    for _ in range(20):           # (a check that passes by itself is given the time it takes)
        if not challenged(page):
            break
        page.wait_for_timeout(1000)
    else:
        raise Challenged(f"{who} shows a check only a person can answer, also in the browser")

    def ask(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any] | None:
        page.wait_for_timeout(PAGE_GAP_MS)
        remaining = _kept(who, page=True)
        if remaining:
            raise Resting(who, time.monotonic() + remaining)
        got = page.evaluate(_ASK, {"method": method, "url": base + path, "body": body}) or {}
        status = int(got.get("status") or 0)
        if status == 429:
            raise _page_limit(who, got.get("retryAfter") or "")
        if status == 200:
            return got.get("json") or {}
        if method == "POST":
            raise RuntimeError(f"the board's page could not list its postings (HTTP {status})")
        return None

    yield from _workday_rows(lambda body: ask("POST", "/jobs", body), lambda path: ask("GET", path), host, tenant, site,
                             search=search, limit=limit, keep=keep, company=company, report=report)


def smartrecruiters(company: str, keep=lambda *a: True, limit: int = 300) -> Iterator[dict[str, Any]]:  # noqa: ANN001
    """SmartRecruiters' public postings API. Descriptions are fetched only for postings the intake rules would keep."""
    base = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
    offset = 0
    with httpx.Client(timeout=60, headers=UA) as c:
        while offset < limit:
            r = c.get(base, params={"limit": 100, "offset": offset})
            r.raise_for_status()
            rows = r.json().get("content", [])
            if not rows:
                break
            for p in rows:
                loc = p.get("location") or {}
                where = ", ".join(x for x in (loc.get("city"), loc.get("region"), (loc.get("country") or "").upper()) if x)
                row = {"source": "smartrecruiters", "source_id": f"{company}:{p['id']}", "company": (p.get("company") or {}).get("name") or company, "title": p.get("name", ""),
                       "location": where, "apply_url": f"https://jobs.smartrecruiters.com/{company}/{p['id']}", "ats": "smartrecruiters", "tenant": company,
                       "channel": "employer site", "posted": (p.get("releasedDate") or "")[:10]}
                if keep(row["title"], where):
                    d = c.get(f"{base}/{p['id']}")
                    if d.status_code == 200:
                        sec = (d.json().get("jobAd") or {}).get("sections") or {}
                        row["jd_text"] = "\n\n".join(_text((v or {}).get("text", "")) for v in sec.values() if isinstance(v, dict))
                yield row
            offset += 100


# --- job feeds (RSS / Atom) -------------------------------------------------------------------
# Many field job boards (academic, medical, design, public job banks) publish their newest postings as a feed.
# A feed is read without a browser and without AI; one feed carries postings of many employers.

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


FEED_TEXT = 30000        # characters kept of a feed item's text
_TRAILS_OFF = re.compile(r"(\.\.\.|…|\[\s*(\.\.\.|…)\s*\]|read more|continue reading|(view|see|read) (the )?full [a-z ]{3,30})\W*$", re.I)


def teaser(text: str, *, from_content: bool) -> str:
    """Is a feed item's text the posting, or what a board shows of it? "summary": it trails off ("...", "Read more"), or
    it is the item's description and too short to be a posting; "cut": it is longer than is kept; "": the whole text."""
    if len(text) > FEED_TEXT:
        return "cut"
    if _TRAILS_OFF.search(text.strip()) or (not from_content and len(text) < 1200):
        return "summary"
    return ""


def parse_feed(xml_text: str) -> list[dict[str, str]]:
    """Items of an RSS or Atom document: title, link, summary (plain text), date (YYYY-MM-DD or ''), author, id."""
    import hashlib
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime

    root = ET.fromstring(xml_text.lstrip().encode("utf-8"))
    out = []
    for it in root.iter():
        if _local(it.tag) not in ("item", "entry"):
            continue
        d: dict[str, str] = {}
        for c in it:
            k = _local(c.tag)
            if k == "link":
                d.setdefault("link", (c.text or "").strip() or c.attrib.get("href", ""))
            elif k in ("title", "guid", "id", "pubdate", "published", "updated", "date", "description", "summary", "content", "encoded", "creator", "location"):
                d.setdefault(k, (c.text or "").strip())
            elif k == "author":
                d.setdefault("author", (c.text or "").strip() or next(((x.text or "").strip() for x in c if _local(x.tag) == "name"), ""))
        when = d.get("pubdate") or d.get("published") or d.get("updated") or d.get("date") or ""
        try:
            day = parsedate_to_datetime(when).date().isoformat() if when and not re.match(r"\d{4}-\d{2}-\d{2}", when) else when[:10]
        except (TypeError, ValueError):
            day = ""
        link = d.get("link", "")
        if not d.get("title") or not link.startswith("http"):
            continue
        whole = d.get("encoded") or d.get("content") or ""           # the item's own content, when the feed carries it
        text = _text(whole or d.get("description") or d.get("summary") or "")
        out.append({"title": re.sub(r"\s+", " ", html.unescape(d["title"])).strip(), "link": link, "date": day, "author": d.get("creator") or d.get("author") or "",
                    "summary": text[:FEED_TEXT], "partial": teaser(text, from_content=bool(whole)), "location": d.get("location", ""),
                    "id": hashlib.sha1((d.get("guid") or d.get("id") or link).encode()).hexdigest()[:16]})
    return out


def split_title(title: str, style: str) -> tuple[str, str]:
    """(employer, job title) from a feed item's title. ``style`` says how the board writes it:
    "employer: title" (most boards), "title, employer", "employer is hiring title", or "" when the title is only the job."""
    if style == "employer: title" and ": " in title:
        emp, _, job = title.partition(": ")
        if 1 < len(emp) <= 90 and job:
            return emp.strip(), job.strip()
    if style == "title, employer" and ", " in title:
        job, _, emp = title.rpartition(", ")
        if job and 1 < len(emp) <= 90:
            return emp.strip(), job.strip()
    if style == "employer is hiring title":
        m = re.match(r"^(.{2,90}?) is (?:hiring|seeking|looking for)(?: for)?(?: an?| the)?(?: position of)? (.+)$", title, re.I)
        if m:
            return m.group(1).strip(), m.group(2).strip()
    return "", title


def feed(url: str, board: str, scope: str, style: str = "employer: title") -> Iterator[dict[str, Any]]:
    from urllib.parse import urlparse

    with httpx.Client(timeout=40, follow_redirects=False, headers={**UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}) as c:
        r = c.get(url)
        for _ in range(5):
            redirect = getattr(r, "next_request", None)
            if not redirect or redirect.url.host != urlparse(url).hostname or redirect.url.scheme != "https":
                break
            r = c.get(redirect.url)
        r.raise_for_status()
    body = r.text.lstrip()
    if not re.match(r"<\?xml|<rss|<feed|<rdf", body[:300], re.I):
        raise RuntimeError(T("server.sources.public.thisAddressDoesNot"))
    host = urlparse(url).netloc.removeprefix("www.")
    for it in parse_feed(body):
        emp, job = split_title(it["title"], style)
        yield {"source": "feed", "source_id": f"{scope}:{it['id']}", "company": emp or it["author"] or board, "title": job, "location": it["location"], "apply_url": it["link"],
               "tenant": scope, "channel": f"job board ({board or host})", "posted": it["date"], "jd_text": it["summary"], "jd_partial": it["partial"]}
