"""Discovery: pull every configured source, upsert jobs, track online/offline.

A failing source never fails the scan; its error is reported in the summary.
"""

from __future__ import annotations

from .say import say as T

import logging
import re
from typing import Any, Iterable

from sqlalchemy import text

from . import db, fulltext, intake, messages, notify
from .errors import NeedsHuman
from .models import SENT, UNKNOWN, CareerFollow, Job, now
from .sources import bigtech, public

log = logging.getLogger("autoapply.discover")

FIELDS = ("company", "title", "location", "work_type", "salary", "apply_url", "ats", "tenant", "jd_text", "channel",
          "term", "months", "deadline", "docs_required", "posted")


def _belongs(job, entry):
    """Workday shares one tenant across several independent boards."""
    origin = (job.career_evidence or {}).get("origin")
    if origin:
        return origin["site"] == entry.get("site_id") and origin["employer"] == entry["id"]
    if job.source == "workday" and job.apply_url and entry.get("kind") == "workday":
        from . import employers

        site = employers.detect(job.apply_url)["ref"].get("site")
        return not site or site == entry["ref"]["site"]
    return True


def _older_read(job, observed):
    return any(at and at.replace(tzinfo=None) > observed.replace(tzinfo=None)
               for at in (job.last_seen, job.missed_since)) or (job.career_evidence or {}).get("at", "") > observed.isoformat()


# Where an application goes. A source changing one of these after the draft was approved needs a new approval.
TARGET = ("apply_url", "ats", "channel")


def _still_read(s, job):
    from .careers_review import _active

    return _active(s, job)


def _take_offline(job) -> None:
    job.online = 0
    # keep applied jobs' status; only undecided ones become "offline"
    if job.application is None and job.status in ("new", "scored", "queued"):
        job.status = "offline"


def _seen_again(job, observed, listing) -> int:
    """A followed site's whole listing shows the posting. Pending (D-20261213-careers-hints) is a hint with an exit:
    the posting is no longer missing. One that was offline only because it was missing is open again; one whose own
    page said it closed has its page checked once more. Returns 1 when the posting is open again."""
    if listing.get("partial"):
        return 0      # a partial reading says nothing either way
    evidence = dict(job.career_evidence or {})
    evidence.pop("absent_since", None)
    back = 0
    if job.online:
        if job.career_pending == "unavailable":
            job.career_pending = None
        evidence.pop("reappeared", None)
    elif "closed" in (evidence.get("sites") or {}).values():
        if not evidence.get("reappeared"):
            evidence.update(reappeared=observed.isoformat(), rechecks=0)
            job.career_pending = job.career_pending or "unavailable"
    else:
        job.online = 1
        if job.status == "offline":
            job.status = "scored" if job.score is not None else "new"
        job.note = (f"back online {now().date().isoformat()}; " + (job.note or ""))[:2000]
        if job.career_pending == "unavailable":
            job.career_pending = None
        back = 1
    if evidence != (job.career_evidence or {}):
        job.career_evidence = evidence
    return back


def _absent(s, job, observed) -> int:
    """A followed site's listing has stopped showing the posting for as long as the absence rule allows. Its page is
    checked a few times first (pending); without an answer the absence rule decides, as for any other source.
    Returns 1 when the posting goes offline."""
    from .careers_review import RECHECKS

    evidence = dict(job.career_evidence or {})
    if not evidence.get("absent_since"):
        evidence.update(absent_since=observed.isoformat(), rechecks=0)
        job.career_evidence = evidence
        job.career_pending = job.career_pending or "unavailable"
        return 0
    if job.career_pending == "unavailable" and evidence.get("rechecks", 0) < RECHECKS:
        return 0
    if job.career_pending in ("unavailable", "conflict"):
        job.career_pending = None
    _take_offline(job)
    main = s.get(Job, job.duplicate_of) if job.duplicate_of else None
    if main is not None and main.online and not _still_read(s, main):
        _take_offline(main)
    return 1


def upsert(rows: Iterable[dict[str, Any]], *, source: str, scope: str | None = None, complete: bool = True, stale_days: int = 0,
           listing: dict | None = None, rules: dict | None = None, filtered: Iterable[str] = ()) -> dict[str, int]:
    """Store what one listing showed, and take offline what it has stopped showing.

    A followed employer's missing postings are rechecked instead of taken offline. For legacy callers
    a posting goes offline on the word of its own listing. ``scope`` names that listing among the
    ones a source has (a board, a tenant, a watched page); without it the source is one listing (PD Portal).

    - a ``complete`` listing: what it does not show is gone, now;
    - a capped or filtered one (``stale_days``): a posting it has not shown for that many days of looking is taken to
      be gone. The days run from the first reading that did not show it (``missed_since``), not from when it was last
      seen - a listing that could not be read for a week has said nothing in that week;
    - neither: a partial reading, which says nothing about what it does not show.

    Reading board A is not a reading of board B: both rules look only at the postings of this listing. (The second one
    did not: every successful reading of one employer aged out the postings of all the others on the same service,
    whether or not theirs had been read.)"""
    from datetime import timedelta
    from sqlalchemy import text

    from . import onboarding_fields

    new = back = offline = seen_n = 0
    rules = rules or intake.rules()
    seen: set[str] = set(filtered)
    if listing:
        prefix = f"{listing['id']}:{listing['site_id']}" if listing.get("site_id") else scope
        seen |= {f"{prefix}:{sid}" for sid in seen}
    observed = (listing or {}).get("_observed_at") or now()
    rows = list(rows)  # read the source completely first: fetching inside the transaction would lock the database for minutes
    with db.session() as s:
        if listing or rules.get("groups"):
            s.execute(text("BEGIN IMMEDIATE"))
        follow = None
        if listing and listing.get("_revision"):
            follow = s.get(CareerFollow, listing["id"])
            if not follow or follow.revision != listing["_revision"]:
                # The configuration changed while the site was read: nothing was stored, and it is no reading.
                return {"seen": 0, "new": 0, "back": 0, "offline": 0, "superseded": True}
        version = onboarding_fields.rule_version(s, rules) if rules.get("groups") else None
        for r in rows:
            sid = str(r["source_id"])
            j = s.query(Job).filter_by(source=source, source_id=sid).first()
            if listing and j and ((scope and j.tenant and j.tenant != scope) or not _belongs(j, listing)):
                sid = f"{prefix}:{sid}"
                j = s.query(Job).filter_by(source=source, source_id=sid).first()
            seen.add(sid)
            seen_n += 1
            if listing and j and _older_read(j, observed):
                continue
            if j is None:
                if not r.get("title"):
                    continue  # a bare id only keeps a known posting online
                j = Job(source=source, source_id=sid, status="new")
                s.add(j)
                new += 1
            elif listing:
                back += _seen_again(j, observed, listing)
            elif not j.online and not j.career_pending and not j.career_evidence:
                j.online = 1
                if j.status == "offline":
                    j.status = "scored" if j.score is not None else "new"
                j.note = (f"back online {now().date().isoformat()}; " + (j.note or ""))[:2000]
                back += 1
            # A source that gives only a summary lists the posting again at every scan - with the summary. Once the text
            # was read from the posting's own page (fulltext.complete says so on the posting: "whole", or "cut" when the
            # page was longer than is kept), the summary does not replace it. Nothing else is taken for that: a posting
            # from before texts were marked has no mark, and its text may be a teaser like any other.
            if follow:
                origin = {"site": listing["site_id"], "employer": follow.employer, "generation": follow.generation,
                          "number": str(r["source_id"])}
                j.career_evidence = {**(j.career_evidence or {}), "origin": origin}
            partial = str(r.get("jd_partial") or "")
            keep_text = partial == "summary" and j.jd_partial in fulltext.FROM_PAGE and bool((j.jd_text or "").strip())
            edited = dict(j.edited or {})
            app = j.application
            for f in FIELDS:
                v = r.get(f)
                if not v or (f == "jd_text" and keep_text):
                    continue
                if f in edited:      # the applicant corrected it: theirs stays; what the source says now is kept to show them
                    edited[f] = v
                    continue
                if listing and app is not None and f in TARGET and getattr(j, f) and getattr(j, f) != v:
                    if app.status == UNKNOWN:
                        continue      # an outcome not known yet is looked for where it was sent, nowhere else
                    if app.status not in SENT and app.drafts and app.drafts[-1].review_status == "approved":
                        # The approval was given for the old address; it no longer matches the posting (see
                        # material_plans.job_revision), so the application is prepared again and approved anew.
                        j.career_pending = "target"
                setattr(j, f, v)
            if edited != (j.edited or {}):
                j.edited = edited
            if r.get("jd_text") and not keep_text and "jd_text" not in edited:
                j.jd_partial = partial
            if scope and not j.tenant:
                j.tenant = scope        # which listing it belongs to is how it is found again below
            j.last_seen = observed
            j.missed_since = None
            if listing and j.duplicate_of:
                main = s.get(Job, j.duplicate_of)
                if main is not None and not _still_read(s, main):
                    # The main record came from a site that is no longer read (an upgraded careers page): it lives on
                    # through this listing, with its application, approval and edits.
                    main.last_seen, main.missed_since = observed, None
                    back += _seen_again(main, observed, listing)
            if version:
                onboarding_fields.record(s, j, rules, version)
        if complete or stale_days:
            q = s.query(Job).filter(Job.source == source, Job.online == 1)
            if scope:
                q = q.filter(Job.tenant == scope)
            cut = (now() - timedelta(days=stale_days)).replace(tzinfo=None)
            for j in q:
                if j.source_id in seen:
                    continue
                if listing and (not _belongs(j, listing) or listing.get("partial")
                                or _older_read(j, observed)):
                    continue
                if not complete:
                    if j.missed_since is None:
                        j.missed_since = observed
                        continue
                    if j.missed_since.replace(tzinfo=None) > cut:
                        continue
                if listing:
                    offline += _absent(s, j, observed)
                    continue
                j.online = 0
                offline += 1
                # keep applied jobs' status; only undecided ones become "offline"
                if j.application is None and j.status in ("new", "scored", "queued"):
                    j.status = "offline"
            s.flush()
            put_cards_away(s)
    return {"seen": seen_n, "new": new, "back": back, "offline": offline}


def put_cards_away(s) -> int:
    """A posting that went offline takes with it the cards that ask the applicant something about its application
    still unsent (a file, an answer, a failed run): the application is listed as ended and there is nothing left to do
    on them. (They stayed: a card asked for a file for a posting the portal no longer showed.) A posting that comes
    back is listed with its application's own next step again. An application whose outcome is not known keeps its
    cards - a receipt may still come. Returns how many cards were put away."""
    from .models import Application, Todo

    over = (s.query(Application).join(Job, Application.job_id == Job.id)
            .filter((Job.online == 0) | (Job.status == "offline"), Application.status.notin_((*SENT, UNKNOWN))).all())
    refs = {r for a in over for r in (f"application:{a.id}", f"job:{a.job_id}", *(f"draft:{d.id}" for d in a.drafts))}
    if not refs:
        return 0
    # A card is about the application by its reference, one under it ("application:7:resume", a run waiting to go on),
    # or the application named in what it carries (a mail to send: "mail:12"). (Only the three exact references were
    # matched: the card to go on and the mail to send stayed, with their buttons.)
    ids = {a.id for a in over}
    under = tuple(f"application:{i}:" for i in ids)
    n = 0
    for t in s.query(Todo).filter(Todo.status == "open"):
        p = t.payload if isinstance(t.payload, dict) else {}
        if t.ref in refs or t.ref.startswith(under) or p.get("application_id") in ids:
            t.status, t.done_at = "done", now()
            n += 1
    return n


_CORP = re.compile(r"\b(inc|incorporated|corp|corporation|ltd|limited|llc|co|company|canada|ulc|technologies|technology|systems)\b\.?", re.I)


def norm_company(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _CORP.sub(" ", (name or "").lower())).strip()


# A posting's other fields glued to the company's name when a page's text ran together ("Ballard Power Systems" +
# "Department: Research ..." + "Work Term: ..."): the labels a co-op portal and career pages put before them.
_GLUED = re.compile(r"(?:Department|Division|Work Term|Co-op Work Term|Contact|Work Type|Job Title|Title|Job Location|Location|Organization|Address|"
                    r"Salary(?: \(\$\))?|Website|Application Deadline)\s*:", re.I)


def company_name(name: str) -> str:
    """A company as it is shown: the name before the first field of the posting glued to it, as written otherwise.
    What was kept is not changed - this is how it is read."""
    text = " ".join(str(name or "").split())
    m = _GLUED.search(text)
    return (text[: m.start()].strip(" -–—·|,;") if m and m.start() > 0 else text)[:200]


def norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def norm_url(url: str) -> str:
    """Posting address without tracking parameters, for comparing two listings of the same posting."""
    u = (url or "").strip().lower()
    if not u or "pdportal.apsc.ubc.ca" in u:
        return ""
    m = re.search(r"//([^/]+)/.*?(?:[?&]pid=|/careers/job/)(\d{9,})", u)
    if m:  # Eightfold: the search-page link (pid=...) and the posting link (/careers/job/...) name the same position
        return f"{m.group(1)}/job/{m.group(2)}"
    u = re.sub(r"^https?://(www\.)?", "", u)
    u = re.sub(r"[?#].*$", "", u) if not re.search(r"[?&](pid|jobid|career_job_req_id|gh_jid|opportunityid)=", u) else re.sub(r"#.*$", "", u)
    return u.rstrip("/")


REQ_ID = re.compile(r"(?=[A-Za-z0-9-]*\d)[A-Za-z]{0,4}-?\d{5,}(?:-\d+)?", re.I)  # JR2023495, R-31985, 200057714


def archive_old() -> int:
    """A posting leaves the working lists when its story is over and some time has passed:
    closed without an application (offline / past its deadline / skipped), rejected, or applied with no reply
    for a long time. Nothing is deleted - archived rows stay for the analysis page and for
    "you applied to this role before" hints - and they can be brought back from the job page."""
    from datetime import timedelta

    from . import stages

    closed = timedelta(days=int(db.get_setting("archive.closed_after_days") or 30))
    silent = timedelta(days=int(db.get_setting("archive.silent_after_days") or 150))
    n = 0
    with db.session() as s:
        for j in s.query(Job).filter(Job.archived_at.is_(None)):
            a = j.application
            st = stages.stage(j.status, bool(j.online), j.deadline or "", a.status if a else None)
            last = max(x.replace(tzinfo=None) for x in (j.last_seen, a.updated_at if a else None, a.submitted_at if a else None, j.first_seen) if x is not None)
            age = now().replace(tzinfo=None) - last
            if (st in ("offline", "expired", "skipped", "rejected") and age > closed) or (st in ("submitted", "confirmed") and age > silent):
                j.archived_at = now()
                n += 1
    return n


def history(job_id: int) -> list[dict[str, Any]]:
    """Earlier postings at the same employer with the same or a very similar title, and how they went."""
    from . import stages

    with db.session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return []
        company, title = norm_company(j.company), set(norm_title(j.title).split())
        out = []
        for o in s.query(Job).filter(Job.id != j.id, Job.duplicate_of.is_(None)):
            if norm_company(o.company) != company or o.id == j.duplicate_of:
                continue
            ot = set(norm_title(o.title).split())
            sim = len(title & ot) / max(1, len(title | ot))
            if sim < 0.6:
                continue
            a = o.application
            out.append({"id": o.id, "title": o.title, "term": o.term, "first_seen": o.first_seen.date().isoformat(), "same_title": sim == 1.0, "archived": o.archived_at is not None,
                        "applied": bool(a and a.submitted_at), **stages.describe(stages.stage(o.status, bool(o.online), o.deadline or "", a.status if a else None))})
        return sorted(out, key=lambda r: r["first_seen"], reverse=True)[:8]


def link_duplicates() -> int:
    """The same posting often arrives twice: once from PD Portal and once from the employer's own site.
    Public postings require a stable identity. Names, titles and shared list pages are only hints.
    One row stays the main one (the one already applied to, else the PD Portal row, else the older one);
    the others point at it with ``duplicate_of`` and drop out of lists, scoring and drafting."""
    from . import careers
    from .careers_review import detail_key

    n = 0
    window = int(db.get_setting("dedupe.window_days") or 150)
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        # Archiving hides previous applications from the list, not from duplicate protection.
        previous = Job.application.has() & Job.source.notin_(("manual", "pdportal"))
        jobs = (s.query(Job).filter(Job.duplicate_of.is_(None), Job.archived_at.is_(None) | previous)
                .order_by(Job.id).all())
        groups: dict[Any, list[Job]] = {}
        req_ids: dict[tuple[str, str], Job] = {}
        for j in jobs:
            keys = []
            detail = detail_key(j.apply_url)
            if detail:
                keys.append(("detail", detail))
            if j.source == "workday":
                origin = (j.career_evidence or {}).get("origin") or {}
                keys.append(("workday", j.tenant, origin.get("number", j.source_id)))
            if norm_url(j.apply_url):
                keys.append("u:" + norm_url(j.apply_url))
            if norm_company(j.company) and norm_title(j.title):
                # the term is left out on purpose: sources word it differently ("Summer 2027" vs "2027")
                keys.append(f"t:{norm_company(j.company)}|{norm_title(j.title)}")
            description = " ".join((j.jd_text or "").split()).lower()
            if len(description) >= 400 and norm_company(j.company) and norm_title(j.title):
                import hashlib

                keys.append(f"d:{norm_company(j.company)}|{norm_title(j.title)}|{' '.join((j.location or '').split()).lower()}|{hashlib.sha256(description.encode()).hexdigest()}")
            if j.source not in ("pdportal", "manual") and REQ_ID.fullmatch(j.source_id.split(":")[-1] or ""):
                req_ids[(norm_company(j.company), j.source_id.split(":")[-1].lower())] = j
            for k in keys:
                groups.setdefault(k, []).append(j)
        # a requisition number quoted on another row (in its note or link) names the same posting
        for (company, rid), official in req_ids.items():
            pat = re.compile(rf"(?<![a-z0-9]){re.escape(rid)}(?![a-z0-9])", re.I)
            for j in jobs:
                if j is not official and norm_company(j.company) == company and pat.search(f"{j.note or ''} {j.apply_url or ''}"):
                    groups.setdefault(f"r:{company}|{rid}", [official]).append(j)
        from itertools import combinations

        # Resolve concrete identities before looking for weaker hints. Each decision is pair-specific.
        for k, g in sorted(groups.items(), key=lambda item: not isinstance(item[0], tuple)):
            if len(g) < 2:
                continue
            ordered = sorted(g, key=lambda j: (j.application is None, j.source != "pdportal", j.id))
            for main, j in combinations(ordered, 2):
                if j.duplicate_of or main.duplicate_of:
                    continue
                archived = j.archived_at or main.archived_at
                if archived and (j.archived_at and main.archived_at or j.source in ("manual", "pdportal")
                                 or main.source in ("manual", "pdportal")):
                    continue
                # Matching long descriptions justify review even within one board, never a merge on their own.
                same_copy = isinstance(k, str) and k.startswith("d:") and j.source not in ("manual", "pdportal")
                same_number = isinstance(k, tuple) and k[0] == "workday" and bool(k[-1])
                if (j.source == main.source and j.tenant == main.tenant and not same_copy
                        and not same_number and not careers.same_posting(main, j)):
                    continue
                # the term is worded differently by different sources ("Summer 2027" vs "2027")
                if abs((j.first_seen - main.first_seen).days) > window or careers.terms_differ(j.term, main.term):
                    continue
                if j.source not in ("manual", "pdportal") and main.source not in ("manual", "pdportal"):
                    if isinstance(k, str) and k.startswith("u:"):
                        continue  # norm_url is a compatibility key for school and manually entered postings only
                    if (j.career_pairs or {}).get(str(main.id)) in ("different", "same"):
                        continue
                    if archived or not careers.same_posting(main, j) or j.application:
                        # A possible duplicate is only a hint. Identical copy on one board under n numbers is
                        # compared with the first of them, not pairwise: n - 1 hints, not n(n - 1) / 2.
                        if same_copy and j.source == main.source and main is not ordered[0]:
                            continue
                        if same_number or norm_company(main.company) == norm_company(j.company) or (isinstance(k, tuple) and k[0] == "detail"):
                            for left, right in ((j, main), (main, j)):
                                left.career_pairs = {**(left.career_pairs or {}), str(right.id): "possible"}
                        continue
                if j.application is not None:
                    continue
                j.duplicate_of = main.id
                for left, right in ((j, main), (main, j)):
                    if (left.career_pairs or {}).get(str(right.id)) == "possible":
                        left.career_pairs = {k: v for k, v in left.career_pairs.items() if k != str(right.id)}
                n += 1
                # the main row takes whatever the other listing knows better
                edited = main.edited or {}
                if not main.application and not norm_url(main.apply_url) and norm_url(j.apply_url) and "apply_url" not in edited:
                    main.apply_url, main.ats, main.tenant = j.apply_url, j.ats, j.tenant
                if "jd_text" not in edited and len(j.jd_text or "") > len(main.jd_text or ""):
                    main.jd_text = j.jd_text
                for f in ("location", "salary", "work_type", "posted"):
                    if f not in edited and not getattr(main, f) and getattr(j, f):
                        setattr(main, f, getattr(j, f))
    return n


def run(*, notify_user: bool = True) -> dict[str, Any]:
    st = db.all_settings()
    rules = intake.rules(st)
    summary: dict[str, Any] = {"sources": {}, "errors": {}}
    if notify_user:
        from . import employers as _emp

        _emp.migrate_legacy()
        n_src = sum(1 for e in _emp.listing() if e.get("enabled", True)) + (1 if _school_scan(st) else 0)
        notify.send("task_started", messages.discover_started(n_src), ref="discover")

    summary["intake"] = {}

    def one(name: str, source: str, rows_fn, scope: str | None, _stats: dict[str, Any] | None = None, **kw: Any) -> None:  # noqa: ANN001
        try:
            # Filtered listings cannot tell "taken down" from "no longer matches the rules": age them out instead.
            kw.setdefault("complete", False)
            kw.setdefault("stale_days", 5)
            stats = _stats if _stats is not None else {"_filtered": []}
            rows = rows_fn() if _stats is not None else list(intake.apply(rows_fn(), stats, rules))
            stored = upsert(rows, source=source, scope=scope, rules=rules, filtered=stats.pop("_filtered", []), **kw)
            if stored.pop("superseded", False):
                return      # read under a configuration that has changed since: nothing was stored, nothing to report
            summary["sources"][name] = stored
            summary["intake"][name] = stats
        except NeedsHuman:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("source %s failed: %s", name, e)
            summary["errors"][name] = f"{type(e).__name__}: {str(e)[:200]}"

    from . import employers

    employers.migrate_legacy()
    terms = [t for t in (st["sources.search_terms"] or []) if t.strip()] or ["intern"]
    keep = intake.keeper(rules)
    # Fetching a listing is waiting for its site, and the sites are different ones: several are fetched at once
    # (sources.parallel). Storing what came back is done here, one source after the other - the database has one writer.
    from concurrent.futures import ThreadPoolExecutor

    from . import context

    from . import careers
    todo = careers.sources()

    def fetch(e: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, dict[str, Any], BaseException | None]:
        stats: dict[str, Any] = {"_filtered": []}
        e["_observed_at"] = now()
        try:
            return list(intake.apply(employers.rows_for(e, terms, keep), stats, rules)), stats, None
        except BaseException as err:  # noqa: BLE001 - reported per source below
            return None, stats, err

    workers = max(1, min(8, int(st.get("sources.parallel") or 1)))
    if workers > 1 and len(todo) > 1:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="source") as pool:
            fetched = list(pool.map(context.carried(fetch), todo))
    else:
        fetched = [fetch(e) for e in todo]
    # Workday boards whose service refused the program's requests (429, a security check) - now or still resting from
    # before: read through their own pages in the browser instead, in this scan. "At the next scan" alone left them unread
    # for good: every scan's first request was refused.
    from .sources.public import Refused, Resting

    again = [i for i, (e, got) in enumerate(zip(todo, fetched)) if isinstance(got[2], (Refused, Resting)) and employers.workday_board(e)]
    if again:
        try:
            for i, got in zip(again, employers.read_in_browser([todo[i] for i in again], terms, keep)):
                fetched[i] = got
        except Exception:  # noqa: BLE001 - the browser could not be started: the boards stay as the requests left them
            log.exception("the Workday boards could not be read in the browser")
    needs_someone: NeedsHuman | None = None
    for e, (rows, stats, err) in zip(todo, fetched):
        e = {**e, "name": e.get("report_name", e["name"])}
        source, scope = employers.source_of(e)
        if isinstance(err, NeedsHuman):
            needs_someone = needs_someone or err
            continue
        if err is not None:
            log.warning("source %s failed: %s", e["name"], err)
            if isinstance(err, Refused):       # the same answer for every board of that service: said once
                who = str(err).split(" ", 1)[0]
                summary.setdefault("refused", {}).setdefault(who, []).append(e["name"])
                summary["errors"][e["name"]] = T("server.discover.theSitesSecurityCheck", p0=who)
            elif isinstance(err, Resting):     # the service asked for fewer requests: its boards wait for the next scan
                summary.setdefault("resting", {}).setdefault(err.who, []).append(e["name"])
                summary["errors"][e["name"]] = T("server.discover.theServiceAskedFor", p0=err.who)
            else:
                summary["errors"][e["name"]] = f"{type(err).__name__}: {str(err)[:200]}"
            continue
        # a feed shows only a board's newest postings: one that has scrolled off it is usually still open, so it is given much longer
        extra = {"stale_days": 45} if e["kind"] == "feed" else {}
        stats.update(method=e.get("method", e["kind"]), partial=bool(e.get("partial")),
                     selection_calls=e.get("selection_calls", 0), expansion_calls=e.get("expansion_calls", 0))
        one(e["name"], source, lambda rows=rows: rows, scope, _stats=stats, listing=e, **extra)
    if needs_someone is not None:
        raise needs_someone
    if _school_scan(db.all_settings()):
        try:
            from .sources import pdportal

            summary["sources"]["pdportal"] = upsert(pdportal.scan(), source="pdportal", rules=rules)
        except NeedsHuman as e:
            summary["errors"]["pdportal"] = f"needs login: {e.reason}"
        except Exception as e:  # noqa: BLE001
            log.warning("pdportal failed: %s", e)
            summary["errors"]["pdportal"] = f"{type(e).__name__}: {str(e)[:200]}"

    summary["duplicates"] = link_duplicates()
    from . import careers_review
    careers_review.schedule_due()
    summary["archived"] = archive_old()
    remember(summary)
    tot = {k: sum(v[k] for v in summary["sources"].values()) for k in ("seen", "new", "back", "offline")}
    tot["read"] = sum(v.get("read", 0) for v in summary["intake"].values())
    summary["total"] = tot
    if tot["new"] or tot["back"]:
        from . import tasks

        tasks.enqueue("score", ref="unscored", priority=150)
    if notify_user:
        notify.send("task_result", messages.discover_done(tot, {k: v["new"] for k, v in summary["sources"].items()}, summary["errors"]), ref="discover")
    return summary


def remember(summary: dict[str, Any]) -> None:
    """Keep, per source, what this scan read from it and why the rest was not taken in - and when it could last be read.

    The result of a scan lived in the task that ran it: the page showed the latest scan and nothing else, so a source
    that fails today showed an error and no sign of when it last worked or what it gave then. "It read a lot and there
    is nothing to apply for" could not be traced to a reason beyond the latest run either. Counts only: the postings
    that were dropped are not kept."""
    at = now().isoformat()
    hist = dict(db.get_setting("sources.history") or {})
    for name in set(summary.get("sources", {})) | set(summary.get("errors", {})) | set(summary.get("intake", {})):
        row = dict(hist.get(name) or {})
        err = summary.get("errors", {}).get(name, "")
        row["last_at"] = at
        if err:
            row.update(error=str(err)[:300], error_at=at, fails=int(row.get("fails", 0)) + 1)
        else:
            st, ik = summary.get("sources", {}).get(name, {}), summary.get("intake", {}).get(name, {})
            read = int(ik.get("read", st.get("seen", 0)))
            baseline = row.get("last_complete", row.get("read") if not row.get("partial") else None)
            row.update(method=ik.get("method"), partial=bool(ik.get("partial")),
                       decline=read * 2 < int(baseline or 0))
            if not row["partial"]:
                row.update(ok_at=at, last_complete=read)
            # (a source that is always partial still shows when it was last read)
            row.update(read_at=at, error="", error_at="", fails=0, read=read, kept=int(ik.get("kept", st.get("seen", 0))),
                       new=int(st.get("new", 0)), dropped={k: int(v) for k, v in (ik.get("dropped") or {}).items()}, screened="read" in ik)
        hist[name] = row
    # a source that is gone from the list and was not read for a month is forgotten
    from datetime import timedelta

    old = (now() - timedelta(days=30)).isoformat()
    db.set_setting("sources.history", {k: v for k, v in hist.items() if str(v.get("last_at") or "") >= old})


def _school_scan(settings):
    return settings["sources.pdportal"] and (settings.get("persona") or {}).get("portal") == "ubc"


def report() -> dict[str, Any]:
    """For every source that is read: when it last could be read, what it gave then, why the rest was dropped, and where
    the postings it gave stand now - enough for the line, not enough, ruled out, not scored yet."""
    from . import employers, intake

    st = db.all_settings()
    hist = dict(st["sources.history"] or {})
    from . import scoring

    line = scoring.draft_line()      # the queue's own line, posting by posting: what is counted here is what gets a draft there
    with db.session() as s:
        # (source, listing, score, status, ruled out, the line this posting is held to)
        jobs = [(j.source, j.tenant or "", j.score, j.status, bool(j.exclusion), line(j.company, j.source),
                 ((j.career_evidence or {}).get("origin") or {}).get("site"))
                for j in s.query(Job).filter(Job.online == 1, Job.duplicate_of.is_(None), Job.archived_at.is_(None))]

    def stand(mine: list[tuple[Any, ...]]) -> dict[str, int]:
        return {"total": len(mine), "unscored": sum(1 for j in mine if j[2] is None), "excluded": sum(1 for j in mine if j[2] is not None and (j[4] or j[3] == "skipped")),
                "below": sum(1 for j in mine if j[2] is not None and not (j[4] or j[3] == "skipped") and j[2] < j[5]),
                "above": sum(1 for j in mine if j[2] is not None and not (j[4] or j[3] == "skipped") and j[2] >= j[5])}

    def row(name: str, label: str, mine: list[tuple[Any, ...]], own: float, **more: Any) -> dict[str, Any]:
        """``own``: the line a posting of this employer is held to - what the row says when it has no postings now."""
        h = hist.get(name) or {}
        dropped = [{"key": k, "label": intake.REASONS.get(k, k), "n": n} for k, n in sorted((h.get("dropped") or {}).items(), key=lambda kv: -kv[1])]
        lines = sorted({j[5] for j in mine}) or [own]      # more than one on a board that lists several employers, some of them priority
        return {"name": name, "label": label, "ok_at": h.get("ok_at") or None, "error": h.get("error") or "", "error_at": h.get("error_at") or None, "fails": int(h.get("fails", 0)),
                "read": h.get("read"), "kept": h.get("kept"), "new": h.get("new"), "screened": bool(h.get("screened")), "dropped": dropped, "now": stand(mine),
                "method": h.get("method"), "partial": h.get("partial"), "decline": h.get("decline"), "read_at": h.get("read_at") or None,
                "line": lines[0], "lines": lines, **more}

    rows = []
    from . import careers
    for e in careers.sources():
        if not e.get("enabled", True):
            continue
        src, scope = employers.source_of(e)
        mine = [j for j in jobs if j[0] == src and (scope is None or j[1] == scope)
                and (not j[6] or j[6] == e.get("site_id"))]
        rows.append(row(e.get("report_name", e["name"]), employers.KIND_LABEL.get(e["kind"], e["kind"]), mine, line(e["name"], src), priority=bool(e.get("priority"))))
    if _school_scan(st):
        rows.append(row("pdportal", "UBC PD Portal", [j for j in jobs if j[0] == "pdportal"], line("", "pdportal"), priority=False, exempt=True))
    last = max((str(h.get("last_at") or "") for h in hist.values()), default="") or None
    total: dict[str, int] = {}
    for r in rows:
        for d in r["dropped"]:
            total[d["key"]] = total.get(d["key"], 0) + d["n"]
    return {"at": last, "sources": rows,
            "total": {"read": sum(int(r["read"] or 0) for r in rows), "kept": sum(int(r["kept"] or 0) for r in rows), "new": sum(int(r["new"] or 0) for r in rows),
                      "dropped": [{"key": k, "label": intake.REASONS.get(k, k), "n": n} for k, n in sorted(total.items(), key=lambda kv: -kv[1])],
                      "now": {k: sum(r["now"][k] for r in rows) for k in ("total", "unscored", "excluded", "below", "above")}}}


def add_manual(url: str, *, company: str = "", title: str = "", jd_text: str = "") -> int:
    """Paste-a-link intake."""
    from . import sites

    system, tenant = sites.where(url)
    with db.session() as s:
        j = s.query(Job).filter_by(source="manual", source_id=url).first()
        if j is None:
            j = Job(source="manual", source_id=url, status="new")
            s.add(j)
        j.apply_url, j.company, j.title, j.jd_text, j.channel = url, company or j.company, title or j.title, jd_text or j.jd_text, "employer site"
        j.ats, j.tenant = system or "generic", tenant
        s.flush()
        return j.id
