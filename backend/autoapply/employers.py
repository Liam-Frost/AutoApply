"""The employers the user wants watched - their own list, not a fixed one.

An employer is added by name and careers-page address. From the address the program works out how to
read that employer's postings:

* one of the career sites with a purpose-built reader (``builtin``);
* a public job-board API: Greenhouse, Lever, Ashby, SmartRecruiters, Workday (``board``);
* anything else: the careers page is opened and the model picks the postings out of its links (``page``).

Employers can be marked as priority: their postings are starred, sorted first, and get an application
draft at a lower score than the rest.
"""

from __future__ import annotations

from .say import say as T

import hashlib
import re
from typing import Any, Callable, Iterator
from urllib.parse import parse_qs, urlparse

from . import db

BUILTIN_HOSTS = {  # host suffix -> reader in sources/bigtech.py
    "amazon.jobs": "amazon", "jobs.apple.com": "apple", "google.com/about/careers": "google", "careers.google.com": "google",
    "careers.microsoft.com": "microsoft", "jobs.careers.microsoft.com": "microsoft", "metacareers.com": "meta",
    "nvidia.eightfold.ai": "nvidia", "nvidia.com": "nvidia", "careers.amd.com": "amd", "amd.com": "amd", "jobs.intel.com": "intel", "intel.com": "intel",
}
BUILTIN_NAMES = {"amazon": "Amazon", "apple": "Apple", "google": "Google", "microsoft": "Microsoft", "meta": "Meta", "nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}
KIND_LABEL = {"builtin": T("server.employers.companyWebsiteFullySupported"), "greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "smartrecruiters": "SmartRecruiters", "workday": "Workday",
              "page": T("server.employers.careersPageReadBy"), "feed": T("server.employers.jobSiteFeedRss"),
              "eightfold": "Eightfold", "oracle": "Oracle Cloud HCM"}
FEED_URL = re.compile(r"(/jobsrss/?|/rss/?|/feed/?|\.rss|\.atom|[?&](format|display)=rss|rss--|job-?feed|rssfeed)([?#]|$)", re.I)


def detect(url: str) -> dict[str, Any]:
    """How to read the postings behind a careers-page address: {"kind", "ref"}."""
    u = urlparse(url if "//" in url else "https://" + url)
    host, path = u.netloc.lower().removeprefix("www."), u.path.strip("/")
    parts = [p for p in path.split("/") if p]
    for suffix, key in BUILTIN_HOSTS.items():
        h, _, p = suffix.partition("/")
        if (host == h or host.endswith("." + h)) and (not p or path.startswith(p)):
            return {"kind": "builtin", "ref": {"key": key}}
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io") and parts:
        if parts[0] == "embed":
            boards = parse_qs(u.query, keep_blank_values=True).get("for", [])
            if len(boards) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]+", boards[0]):
                return {"kind": "page", "ref": {}}
            return {"kind": "greenhouse", "ref": {"board": boards[0]}}
        return {"kind": "greenhouse", "ref": {"board": parts[0]}}
    if re.fullmatch(r"[a-z0-9-]+\.eightfold\.ai", host) and parts and parts[0] in ("careers", "jobs"):
        return {"kind": "eightfold", "ref": {"host": host}}
    if host.endswith(".oraclecloud.com") and "sites" in parts:
        pos = parts.index("sites") + 1
        if pos < len(parts) and re.fullmatch(r"[a-zA-Z0-9_-]+", parts[pos]):
            return {"kind": "oracle", "ref": {"host": host, "site": parts[pos]}}
    if host == "jobs.lever.co" and parts:
        return {"kind": "lever", "ref": {"company": parts[0]}}
    if host == "jobs.ashbyhq.com" and parts:
        return {"kind": "ashby", "ref": {"board": parts[0]}}
    if host in ("careers.smartrecruiters.com", "jobs.smartrecruiters.com") and parts:
        return {"kind": "smartrecruiters", "ref": {"company": parts[0]}}
    m = re.match(r"^([a-z0-9-]+)\.(wd\d+)\.myworkday(?:jobs|site)\.com$", host)
    if m:
        site = next((p for p in parts if not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", p) and p != "recruiting"), "")
        if site:
            return {"kind": "workday", "ref": {"host": host, "tenant": m.group(1), "site": site, "search": (parse_qs(u.query).get("q") or [""])[0]}}
    if FEED_URL.search(u.path + ("?" + u.query if u.query else "")):
        return {"kind": "feed", "ref": {"url": url if "//" in url else "https://" + url}}
    return {"kind": "page", "ref": {}}


def _catalog_rows() -> list[dict[str, Any]]:
    import json
    from pathlib import Path

    data = json.loads((Path(__file__).parent / "catalog.json").read_text(encoding="utf-8"))
    return [*data["employers"], *data.get("boards", [])]


def recommendations(p: dict) -> dict:
    from . import persona

    fields = [g["field"] for g in p.get("groups", [])] or ([p["field"]] if p.get("field") else [])
    return {"field": p.get("field") or "", "fields": fields, "names": {f: persona.FIELDS[f]["name"] for f in fields if f in persona.FIELDS},
            "employers": catalog(fields, db.get_setting("intake.countries") if p.get("groups") else p.get("countries") or [])}


def catalog(field: str | list[str] = "", countries: list[str] | None = None) -> list[dict[str, Any]]:
    """Employers whose postings this program is known to be able to read (each address was checked against the employer's
    public job API on the date in catalog.json), best matches for the user first. Ones already on the list are left out."""
    fields = [field] if isinstance(field, str) else field
    rows = _catalog_rows()
    have = {(r["kind"], r["ref"].get("url") if r["kind"] == "feed" else str(sorted(r["ref"].items()))) for r in listing()}
    want = {c.upper() for c in countries or []}
    out = []
    for r in rows:
        d = detect(r["url"])
        if (d["kind"], d["ref"].get("url") if d["kind"] == "feed" else str(sorted(d["ref"].items()))) in have:
            continue
        matches = [f for f in fields if f and f in r["fields"]]
        fit = (2 if matches else 0) + (1 if not want or want & set(r["regions"]) else 0)
        out.append({**r, "kind_label": KIND_LABEL.get(d["kind"], d["kind"]), "fit": fit, "match": bool(matches),
                    "matched_fields": matches, "board": d["kind"] == "feed"})
    return sorted(out, key=lambda r: (-r["fit"], r["name"].lower()))


def _id(name: str, url: str) -> str:
    return hashlib.sha1(f"{name.lower()}|{url}".encode()).hexdigest()[:10]


def listing() -> list[dict[str, Any]]:
    return list(db.get_setting("employers") or [])


def save(rows: list[dict[str, Any]]) -> None:
    db.set_setting("employers", rows)


def add(name: str, url: str, *, priority: bool = True) -> dict[str, Any]:
    from . import careers

    with careers.edit() as (s, rows):
        row = _new(rows, name, url, priority)
        rows.append(row)
        careers.initialize(s, row, added=True)
        return row


def _new(rows: list, name: str, url: str, priority: bool) -> dict[str, Any]:
    name, url = name.strip(), url.strip()
    if url and "//" not in url:
        url = "https://" + url
    # (As before: any address with a host. Whether the program may open it by itself - HTTPS, a public host name, no
    # port - is decided where it is read; an address that does not qualify is left for the person to confirm.)
    if not url or not urlparse(url).netloc:
        raise ValueError(T("server.employers.enterTheUrlOf"))
    d = detect(url)
    if not name:
        name = BUILTIN_NAMES.get(d["ref"].get("key", ""), "") or next(iter(d["ref"].values()), "") if d["kind"] != "page" else ""
        name = str(name or urlparse(url).netloc.removeprefix("www.").split(".")[0]).replace("-", " ").title()
    for r in rows:
        if r["kind"] == d["kind"] and (r["ref"].get("url") == d["ref"].get("url") if d["kind"] == "feed" else r["ref"] == d["ref"]) and (d["kind"] != "page" or r["url"] == url):
            raise ValueError(T("server.employers.isAlreadyOnThe", p0=r['name']))
    if d["kind"] == "feed":   # how this board writes its titles, when the catalog knows it
        d["ref"]["style"] = next((r.get("style", "employer: title") for r in _catalog_rows() if r["url"] == url), "employer: title")
    row = {"id": _id(name, url), "name": name, "url": url, "kind": d["kind"], "ref": d["ref"], "priority": bool(priority), "enabled": True}
    return row


def update(emp_id: str, **changes: Any) -> None:
    from . import careers

    careers.change(emp_id, changes)


def remove(emp_id: str, revision: str | None = None) -> None:
    from . import careers

    careers.change(emp_id, {"revision": revision}, remove=True)


def source_of(e: dict[str, Any]) -> tuple[str, str | None]:
    """(source, scope) under which this employer's postings are stored. The scope is the listing among the ones its
    source has - a board, a tenant, a watched page - as it is written on the postings (``Job.tenant``). None: the
    source is one listing and its postings are found by the source alone. That is so for the purpose-built sites:
    their postings carry whatever tenant applying needs (Intel's are Workday's, "intel.wd1"), not the site's key."""
    k, ref = e["kind"], e["ref"]
    if k == "builtin":
        return ref["key"], None
    if k == "workday":
        return "workday", ref["host"].split(".myworkday")[0]
    if k == "oracle":
        return k, ref["host"] + "/" + ref["site"]
    if k in ("page", "feed"):
        return k, e["id"]
    return k, next(iter(ref.values()))


def rows_for(e: dict[str, Any], terms: list[str], keep: Callable[..., bool]) -> Iterator[dict[str, Any]]:
    if e.get("preview_only"):
        return _probing(_rows_for(e, terms, keep))
    return _rows_for(e, terms, keep)


def _probing(rows: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """A trial read's rows: its requests are probes (public.PROBING) - a "too many requests" they get is kept apart
    and does not pause the regular scans."""
    from .sources import public

    rows = iter(rows)
    while True:
        token = public.PROBING.set(True)
        try:
            row = next(rows)
        except StopIteration:
            return
        finally:
            public.PROBING.reset(token)
        yield row


def _rows_for(e: dict[str, Any], terms: list[str], keep: Callable[..., bool]) -> Iterator[dict[str, Any]]:
    from .sources import bigtech, public, watch

    k, ref = e["kind"], e["ref"]
    if k == "builtin":
        return bigtech.scan(ref["key"], terms, keep)
    if k == "eightfold":
        from .sources.careers_readers import eightfold
        return eightfold(e, terms, keep)
    if k == "oracle":
        from .models import Job
        from .sources.careers_readers import oracle
        with db.session() as s:      # (postings already read: their descriptions are not read again)
            known = {sid for (sid,) in s.query(Job.source_id).filter(
                Job.source == "oracle", Job.tenant == ref["host"] + "/" + ref["site"], Job.jd_text != "")}
        return oracle(e, keep, known=known)
    if k == "greenhouse":
        return public.greenhouse(ref["board"])
    if k == "lever":
        return public.lever(ref["company"])
    if k == "ashby":
        return public.ashby(ref["board"])
    if k == "smartrecruiters":
        return public.smartrecruiters(ref["company"], keep)
    if k == "workday":
        return public.workday(ref["host"], ref["tenant"], ref["site"], search=ref.get("search", ""), keep=keep, company=e.get("name", ""), report=e)
    if k == "feed":
        return public.feed(ref["url"], e["name"], e["id"], ref.get("style", "employer: title"))
    return watch.scan(e, keep)


def workday_board(e: dict[str, Any]) -> tuple[str, str, str, str | None] | None:
    """(host, tenant, site, search) of an employer whose postings are on a Workday board - search None: the applicant's
    search terms (Intel's purpose-built source); None for any other kind of source."""
    k, ref = e["kind"], e["ref"]
    if k == "workday":
        return ref["host"], ref["tenant"], ref["site"], ref.get("search", "")
    if k == "builtin" and ref.get("key") == "intel":
        return "intel.wd1.myworkdayjobs.com", "intel", "External", None
    return None


BOARD_PAGES = "sources:workday"      # (the browser's record for the boards' pages: whether they need a window)
LAST_READ = "sources.workday_last_read"      # the board read last in the browser: the next scan starts after it


def _wait(page: Any, seconds: float) -> None:
    """Wait in the board's page (it stays open and is used again), as long as asked."""
    page.wait_for_timeout(seconds * 1000)


def _rotated(boards: list[dict[str, Any]]) -> list[int]:
    """The boards' positions in the order they are read: from the one after the board read last time, so that the boards
    at the end of the list get their turn when a refusal ends a scan's reading early."""
    from . import db

    last = db.get_setting(LAST_READ)
    ids = [e.get("id") for e in boards]
    start = ids.index(last) + 1 if last in ids else 0
    return [(start + i) % len(boards) for i in range(len(boards))]


def read_in_browser(boards: list[dict[str, Any]], terms: list[str], keep: Callable[..., bool]) -> list[tuple[list[dict[str, Any]] | None, dict[str, Any], BaseException | None]]:
    """Workday boards whose service refused the program's requests, read through their own pages in the program's
    browser instead - one after the other, in one browser. (rows, intake stats, error) for each board, in the order given.

    A page that shows a check while the browser is hidden is opened once more in a window (it opens and closes by
    itself); a check there too ends the turn of the boards that are left. A 429 from inside the page is waited out once -
    as long as the service asked, WAIT_IN_SCAN at most - and the next board is read; a second one ends the turn of the
    boards that are left. Each scan starts after the board read last (LAST_READ), so a refusal does not starve the end
    of the list."""
    from . import browser, db, intake
    from .sources import public

    order = _rotated(boards)

    def each(page: Any) -> list[tuple[list[dict[str, Any]] | None, dict[str, Any], BaseException | None]]:
        out: list[tuple[list[dict[str, Any]] | None, dict[str, Any], BaseException | None] | None] = [None] * len(boards)
        stop: BaseException | None = None
        waited = False
        for n, i in enumerate(order):
            e = boards[i]
            stats: dict[str, Any] = {}
            if stop is not None:
                out[i] = (None, stats, stop)
                continue
            host, tenant, site, search = workday_board(e) or ("", "", "", "")
            try:
                if search is None:      # (by the applicant's search terms, each once)
                    seen: set[str] = set()
                    rows = []
                    for q in terms:
                        for r in public.workday_in_page(page, host, tenant, site, search=q, limit=200, keep=keep, company=e.get("name", ""), report=e):
                            if r["source_id"] not in seen:
                                seen.add(r["source_id"])
                                rows.append({**r, "source": e["ref"]["key"], "company": e.get("name") or r.get("company", "")})
                else:
                    rows = list(public.workday_in_page(page, host, tenant, site, search=search, keep=keep, company=e.get("name", ""), report=e))
                stats["_filtered"] = []
                out[i] = (list(intake.apply(iter(rows), stats, getattr(keep, "rules", None))), stats, None)
            except public.Challenged:
                raise
            except public.Resting as err:
                out[i] = (None, stats, err)
                if waited:
                    stop = err
                    continue
                waited = True      # (the board itself waits for the next scan; the next one is read after the wait)
                if n + 1 < len(order):
                    _wait(page, min(err.asked if err.asked is not None else public.WAIT_IN_SCAN, public.WAIT_IN_SCAN))
                continue
            except public.Refused as err:
                stop = err
                out[i] = (None, stats, err)
                continue
            except Exception as err:  # noqa: BLE001 - reported for this board; the others are still read
                out[i] = (None, stats, err)
            db.set_setting(LAST_READ, e.get("id"))
        return [got for got in out if got is not None]

    if not boards:
        return []
    first = workday_board(boards[0]) or ("", "", "", "")
    url = f"https://{first[0]}/"
    refused: BaseException | None = None
    for _ in range(3):
        try:
            with browser.open_page(BOARD_PAGES, url=url, operation="scan") as page:
                got = each(page)
        except public.Challenged as err:
            refused = err
            # Shown a check while hidden: its pages open in a window from now on. Shown one in a window too: the
            # boards are read in the other browser from now on (as an application moves when a site refuses one).
            if not browser.needs_window(BOARD_PAGES) and not _other_browser(url):
                break
            continue
        # The page opened, and the service still refused every board from inside it: it refuses this browser, not
        # the board. The other one is tried, once, and kept if it is the one that is let in.
        if all(isinstance(err, (public.Resting, public.Refused)) for _, _, err in got) and _other_browser(url):
            continue
        return got
    return [(None, {}, refused) for _ in boards] if refused is not None else got


def _other_browser(url: str) -> bool:
    """The boards' pages move to the browser they have not been refused in; False when there is none to move to."""
    from . import browser_policy, db

    if not db.get_setting("browser.nodriver_enabled"):
        return False
    if browser_policy.select(BOARD_PAGES, url, "scan").backend != "playwright":
        return False                                   # (already in the browser of last resort: nothing to move to)
    return browser_policy.remember(BOARD_PAGES, "nodriver") and browser_policy.select(BOARD_PAGES, url, "scan").backend == "nodriver"


def priority_names() -> set[str]:
    from .discover import norm_company

    return {norm_company(e["name"]) for e in listing() if e.get("priority") and e.get("enabled", True)}


def is_priority(company: str, source: str = "", names: set[str] | None = None) -> bool:
    from .discover import norm_company

    names = priority_names() if names is None else names
    c = norm_company(company or "")
    return bool(c) and (c in names or any(n and (c.startswith(n + " ") or n.startswith(c + " ")) for n in names))


def ensure_builtin(keys: list[str]) -> None:
    """Make sure these purpose-built sites are on the list (used by the first-run guide)."""
    rows = listing()
    have = {r["ref"].get("key") for r in rows if r["kind"] == "builtin"}
    urls = {"amazon": "https://www.amazon.jobs", "apple": "https://jobs.apple.com", "google": "https://www.google.com/about/careers/applications/", "microsoft": "https://jobs.careers.microsoft.com",
            "meta": "https://www.metacareers.com/jobs", "nvidia": "https://nvidia.eightfold.ai/careers", "amd": "https://careers.amd.com", "intel": "https://jobs.intel.com"}
    for k in keys:
        if k in BUILTIN_NAMES and k not in have:
            rows.append({"id": _id(BUILTIN_NAMES[k], urls[k]), "name": BUILTIN_NAMES[k], "url": urls[k], "kind": "builtin", "ref": {"key": k}, "priority": True, "enabled": True})
    save(rows)
    db.set_setting("employers.migrated", True)


def migrate_legacy() -> int:
    """Once: turn the old fixed switches and per-system lists into entries of the one list."""
    if db.get_setting("employers") is not None and db.get_setting("employers.migrated"):
        return 0
    st = db.all_settings()
    rows = listing()
    have = {(r["kind"], str(sorted(r["ref"].items()))) for r in rows}

    def put(name: str, url: str, kind: str, ref: dict[str, Any], priority: bool) -> None:
        if (kind, str(sorted(ref.items()))) in have:
            return
        rows.append({"id": _id(name, url), "name": name, "url": url, "kind": kind, "ref": ref, "priority": priority, "enabled": True})

    urls = {"amazon": "https://www.amazon.jobs", "apple": "https://jobs.apple.com", "google": "https://www.google.com/about/careers/applications/", "microsoft": "https://jobs.careers.microsoft.com",
            "meta": "https://www.metacareers.com/jobs", "nvidia": "https://nvidia.eightfold.ai/careers", "amd": "https://careers.amd.com", "intel": "https://jobs.intel.com"}
    for key, on in (st.get("sources.bigtech") or {}).items():
        if on and key in BUILTIN_NAMES:
            put(BUILTIN_NAMES[key], urls[key], "builtin", {"key": key}, True)
    for b in st.get("sources.greenhouse") or []:
        put(b.replace("-", " ").title(), f"https://job-boards.greenhouse.io/{b}", "greenhouse", {"board": b}, False)
    for c in st.get("sources.lever") or []:
        put(c.replace("-", " ").title(), f"https://jobs.lever.co/{c}", "lever", {"company": c}, False)
    for b in st.get("sources.ashby") or []:
        put(b.replace("-", " ").title(), f"https://jobs.ashbyhq.com/{b}", "ashby", {"board": b}, False)
    for w in st.get("sources.workday") or []:
        put(w["tenant"].title(), f"https://{w['host']}/{w['site']}", "workday", {"host": w["host"], "tenant": w["tenant"], "site": w["site"], "search": w.get("search", "")}, False)
    save(rows)
    db.set_setting("employers.migrated", True)
    return len(rows)


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two readings of one board (a Workday search words are how it is read, not which board it is)."""
    return a["kind"] == b["kind"] and {k: v for k, v in a["ref"].items() if k != "search"} == {k: v for k, v in b["ref"].items() if k != "search"}


def follows(job: Any) -> bool:
    """Is the employer of this posting followed (and not paused)? By the board its addresses belong to; failing that,
    by the very same name. (Not by a name's first words: following "Acme" is not following "Acme Robotics", a board of
    its own - the action to follow it was greyed out.)"""
    from .discover import norm_company

    rows = [e for e in listing() if e.get("enabled", True)]
    app = getattr(job, "application", None)
    for u in (job.apply_url, (app.evidence or {}).get("url") if app is not None else None):
        if not u:
            continue
        d = detect(u)
        if d["kind"] != "page" and any(_same(r, detect(_board(d, u))) for r in rows):
            return True
    c = norm_company(job.company or "")
    return bool(c) and any(norm_company(r["name"]) == c for r in rows)


def _board(d: dict[str, Any], url: str) -> str:
    """The address of the whole board a posting's address belongs to (a posting's own page is not the board)."""
    r = d["ref"]
    return {"greenhouse": lambda: f"https://job-boards.greenhouse.io/{r['board']}",
            "lever": lambda: f"https://jobs.lever.co/{r['company']}",
            "ashby": lambda: f"https://jobs.ashbyhq.com/{r['board']}",
            "smartrecruiters": lambda: f"https://careers.smartrecruiters.com/{r['company']}",
            "workday": lambda: f"https://{r['host']}/{r['site']}"}.get(d["kind"], lambda: url)()


def follow_posting(job_id: int) -> dict[str, Any]:
    """Follow the employer of a posting the applicant came across (a link they pasted, a posting of a portal): its
    name is the posting's company, and its board is read off the addresses the posting is known by - the one it was
    found at, the page the application was sent on, the pages the agent worked on (a careers page often hands the form
    to a hiring service whose board can be read: Neuralink's own page sends it to Greenhouse). An address no service
    is known for is followed as a page. Already on the list: that one is returned, nothing is added."""
    import json

    from .agent.work import folder_of
    from .models import Job

    with db.session() as s:
        j = s.get(Job, job_id)
        if j is None:
            raise KeyError(job_id)
        name, urls = j.company, [j.apply_url]
        a = j.application
        if a is not None:
            urls.append((a.evidence or {}).get("url"))
            journal = folder_of(a.id) / "journal.jsonl"
            if journal.exists():
                for ln in journal.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        u = json.loads(ln).get("url")
                    except (ValueError, AttributeError):
                        continue
                    if isinstance(u, str) and u.startswith("http") and u not in urls:
                        urls.append(u)
    urls = [u for u in urls if u]
    if not urls:
        raise ValueError(T("server.employers.enterTheUrlOf"))
    found = [(detect(u), u) for u in urls]
    d, url = next(((d, u) for d, u in found if d["kind"] != "page"), found[0])
    url = _board(d, url)
    for r in listing():
        if r["url"] == url if d["kind"] in ("page", "feed") else _same(r, detect(url)):
            if not r.get("enabled", True):      # (paused before: following it again is reading it again)
                update(r["id"], enabled=True)
                r = {**r, "enabled": True}
            return {**r, "already": True}
    return add(name, url)
