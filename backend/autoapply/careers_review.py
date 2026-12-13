"""Job review snapshots and decisions. An observation never grants submission authority."""

import hashlib
import json
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlsplit

import httpx
from sqlalchemy import func, text

from . import careers, db, employers, intake
from .models import CareerFollow, Job, Setting, Task, now


def _digest(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True).encode()).hexdigest()


def _record(j):
    app = j.application
    return [j.id, j.company, j.title, j.term, j.source, j.source_id, j.apply_url, j.tenant, j.online, j.ats, j.channel,
            j.career_evidence, j.career_pending, j.last_seen, j.duplicate_of, j.edited, j.career_pairs,
            (app.id, app.status, app.updated_at, [(d.id, d.review_status) for d in app.drafts]) if app else None]


def protect_target(job, original):
    evidence = dict(job.career_evidence or {})
    if not evidence.get("target_hash"):
        job.career_evidence = {**evidence, "target_hash": _digest(original)}


def original_target(job):
    expected = (job.career_evidence or {}).get("target_hash")
    return not expected or expected == _digest(job.apply_url)


def _snapshot(s, j):
    entries = s.query(Job).filter_by(duplicate_of=j.id).order_by(Job.id).all()
    jobs = [j, *entries]
    employers_in_use = set()
    for job in jobs:
        origin = (job.career_evidence or {}).get("origin")
        if origin:
            employers_in_use.add(origin["employer"])
        else:
            employers_in_use.update(e["id"] for e, _, _ in _matching(s, job))
    config = [(f.generation, f.revision) for f in s.query(CareerFollow).filter(
        CareerFollow.employer.in_(employers_in_use)).order_by(CareerFollow.employer)] if employers_in_use else []
    return _digest([[_record(job) for job in jobs], config])


def _matching(s, job):
    from . import discover

    setting = s.get(Setting, "employers")
    for entry in (db._loads(setting.value) if setting else []):
        follow = s.get(CareerFollow, entry["id"])
        for site in (follow.sites if follow else [entry]):
            if follow and site["reason"] in ("confirm", "rejected"):
                continue
            e = {**entry, **{k: site[k] for k in ("kind", "ref")}}
            src, scope = employers.source_of(e)
            if src == job.source and (not scope or scope == job.tenant) and discover._belongs(job, e):
                yield entry, follow, site


def _active(s, job):
    """A persisted listing belongs to a particular follow, including after an unfollow/refollow."""
    origin = (job.career_evidence or {}).get("origin")
    if not origin:
        matches = [entry.get("enabled", True) and (not follow or site in careers._active(follow))
                   for entry, follow, site in _matching(s, job)]
        return not matches or any(matches)
    setting = s.get(Setting, "employers")
    entries = db._loads(setting.value) if setting else []
    follow = s.get(CareerFollow, origin["employer"])
    if not follow or follow.generation != origin["generation"]:
        return False
    enabled = any(e["id"] == follow.employer and e.get("enabled", True) for e in entries)
    return enabled and any(site["id"] == origin["site"] for site in careers._active(follow))


def possible(j):
    return {int(k) for k, decision in (j.career_pairs or {}).items() if decision == "possible"}


def applied_peer(s, j):
    return any(other.application for other in (s.get(Job, jid) for jid in possible(j)) if other)


def blocked_ids(s, jobs):
    """Use one configuration snapshot for a whole page, including pre-upgrade postings."""
    from . import discover
    from .models import Application

    setting = s.get(Setting, "employers")
    entries = db._loads(setting.value) if setting else []
    follows = {f.employer: f for f in s.query(CareerFollow)}
    applied = {jid for jid, in s.query(Application.job_id)}
    enabled, legacy = set(), {}
    for e in entries:
        f = follows.get(e["id"])
        for site in (f.sites if f else [e]):
            if f and site["reason"] in ("confirm", "rejected"):
                continue
            active = e.get("enabled", True) and (not f or site in careers._active(f))
            if f and active:
                enabled.add((e["id"], f.generation, site["id"]))
            entry = {**e, "kind": site["kind"], "ref": site["ref"]}
            legacy.setdefault(employers.source_of(entry), []).append((entry, active))
    result = set()
    for j in jobs:
        if j.duplicate_of or j.review_reason or not j.online:
            result.add(j.id)
            continue
        if j.source in ("manual", "pdportal"):
            continue
        origin = (j.career_evidence or {}).get("origin")
        if origin:
            paused = (origin["employer"], origin["generation"], origin["site"]) not in enabled
        else:
            matches = [active for key in ((j.source, j.tenant), (j.source, None))
                       for e, active in legacy.get(key, []) if discover._belongs(j, e)]
            paused = bool(matches) and not any(matches)
        if paused or possible(j) & applied:
            result.add(j.id)
    return result


def blocked(s, j):
    """Use the caller's transaction when reserving a posting or starting its application."""
    if j.duplicate_of or j.career_pending:
        return True
    if j.source in ("manual", "pdportal"):
        return False
    if not j.online or not _active(s, j):
        return True
    if (j.career_evidence or {}).get("inactive_target"):
        return True
    return applied_peer(s, j)


def detail_key(url):
    """Compare only specific public detail addresses. A filter or a campaign tag is not a posting ID."""
    if not url or not careers._public_link("", url):
        return None
    u = urlsplit(url)
    query = tuple((k, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
                  if not k.casefold().startswith("utm_") and k.casefold() not in {"gclid", "fbclid"})
    ids = {"pid", "jobid", "job_id", "career_job_req_id", "gh_jid", "opportunityid", "positionid", "requisitionid"}
    path = u.path.rstrip("/")
    specific = re.search(r"/(?:jobs?|position|posting|openings?)/(?!(?:all|search|results|list|apply|open|index)(?:/|$))[^/]+", path, re.I)
    board_job = (u.hostname in {"jobs.lever.co", "jobs.ashbyhq.com", "jobs.smartrecruiters.com"}
                 and re.fullmatch(r"/[\w-]+/(?!search|apply|application)[\w-]+(?:/apply|/application)?", path))
    if not (specific or board_job or any(k.lower() in ids and v for k, v in query)
            or re.search(r"(?:^|/)(?:jobs?|positions?)/[\w-]+", u.fragment)
            or re.fullmatch(r"/[\w-]+/[0-9a-f-]{30,}(?:/apply|/application)?", path, re.I)):
        return None
    return u.hostname, path, query, u.fragment


def _pair(s, a, b):
    return _digest(sorted((_snapshot(s, a), _snapshot(s, b))))


def _get(s, jid):
    j = s.get(Job, jid)
    if not j:
        raise careers.Conflict(404)
    if j.source in ("pdportal", "manual"):
        raise careers.Conflict(409)
    return j


def _task(s, j):
    return s.query(Task).filter_by(kind="career_recheck", ref=f"review:{j.id}").order_by(Task.id.desc()).first()


def describe(s, j):
    if j.source in ("pdportal", "manual"):
        return {}
    task = _task(s, j)
    pairs = []
    for other in (j.career_pairs or {}):
        if j.career_pairs[other] == "possible":
            b = s.get(Job, int(other))
            if b:
                pairs.append({"other_job_id": b.id, "title": b.title, "company": b.company,
                              "application_id": j.application.id if j.application else None,
                              "other_application_id": b.application.id if b.application else None,
                              "reason": "duplicate", "pair_revision": _pair(s, j, b)})
    evidence = j.career_evidence or {}
    return {"revision": _snapshot(s, j), "possible_duplicates": pairs,
            "evidence": {k: evidence[k] for k in ("at", "sites", "verified") if k in evidence},
            "recheck": {"task_id": task.id, "status": (task.result or {}).get("status", task.status)} if task else None}


def decide(jid, other, version, decision):
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        a, b = _get(s, jid), _get(s, other)
        if (a.id == b.id or a.duplicate_of or b.duplicate_of or version != _pair(s, a, b)
                or b.id not in possible(a) or a.id not in possible(b)):
            raise careers.Conflict(409)
        for x, y in ((a, b), (b, a)):
            x.career_pairs = {**(x.career_pairs or {}), str(y.id): decision}
            if x.career_pending == "duplicate" and not applied_peer(s, x):
                x.career_pending = None
        if decision == "same":
            primary, secondary = sorted([a, b], key=lambda j: (j.application is None, j.id))
            if secondary.application or not careers.same_posting(primary, secondary):
                a.career_pending = b.career_pending = "conflict"
            else:
                secondary.duplicate_of = primary.id
        return {"decision": decision, "review_blocked": blocked(s, a)}


def enqueue(jid, revision, request_id):
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        j = _get(s, jid)
        ref = f"review:{jid}"
        for t in s.query(Task).filter_by(kind="career_recheck", ref=ref):
            if t.payload["request_id"] == request_id:
                if t.payload["revision"] != revision:
                    raise careers.Conflict(409)
                return {"task_id": t.id, "status": t.result.get("status", t.status)}
        if _snapshot(s, j) != revision:
            raise careers.Conflict(409)
        task = Task(kind="career_recheck", ref=ref, payload={"job_id": jid, "revision": revision, "request_id": request_id})
        s.add(task)
        s.flush()
        return {"task_id": task.id, "status": "queued"}


def schedule_due(limit=20):
    with db.session() as s:
        latest = dict(s.query(Task.ref, func.max(Task.id)).filter_by(kind="career_recheck").group_by(Task.ref).all())
        pending = s.query(Job).filter(Job.review_reason == "unavailable", Job.duplicate_of.is_(None)).order_by(
            Job.missed_since, Job.id)
        due = []
        for j in sorted(pending, key=lambda x: latest.get(f"review:{x.id}", 0)):
            if len(due) >= limit:
                break
            previous = latest.get(f"review:{j.id}")
            if previous and s.get(Task, previous).status in ("queued", "running", "held"):
                continue
            if _active(s, j):
                due.append((j.id, _snapshot(s, j), previous or 0))
    for jid, revision, previous in due:
        try:
            enqueue(jid, revision, f"auto-{previous}-{revision}")
        except careers.Conflict:
            continue


class _VisibleLabels(HTMLParser):
    """Ignore inactive templates and markup explicitly hidden from the applicant."""

    def __init__(self):
        super().__init__()
        self.hidden = []
        self.labels = []
        self.headings = []
        self.in_heading = False
        self.styled = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "style" or (tag == "link" and "stylesheet" in (attributes.get("rel") or "").lower()):
            self.styled = True
        hidden = (self.hidden or tag in {"script", "style", "template", "noscript", "aside", "footer", "nav", "dialog"}
                  or "hidden" in attributes or attributes.get("aria-hidden") == "true"
                  or re.search(r"(display\s*:\s*none|visibility\s*:\s*hidden)", attributes.get("style") or "", re.I)
                  or re.search(r"\b(?:hidden|d-none|sr-only)\b", attributes.get("class") or "", re.I))
        if not hidden and "disabled" not in attributes and attributes.get("aria-disabled") != "true":
            if tag in {"button", "a", "input"}:
                self.labels.append(attributes.get("aria-label") or "")
            if tag == "input" and (attributes.get("type") or "").lower() in {"button", "submit"}:
                self.labels.append(attributes.get("value") or "")
        if tag in {"br", "img", "input", "link", "meta", "hr", "source", "wbr", "area", "base", "embed", "param", "track", "col"}:
            return
        if hidden or "disabled" in attributes or attributes.get("aria-disabled") == "true":
            self.hidden.append(tag)
        elif tag == "h1":
            self.in_heading = True
            self.headings.append("")

    def handle_endtag(self, tag):
        if tag in self.hidden:
            del self.hidden[len(self.hidden) - 1 - self.hidden[::-1].index(tag):]
        elif tag == "h1":
            self.in_heading = False

    def handle_data(self, data):
        if not self.hidden and data.strip():
            label = " ".join(data.split())
            self.labels.append(label)
            if self.in_heading:
                self.headings[-1] += " " + label


def check(url):
    if not detail_key(url):
        return "unknown"
    try:
        if employers.detect(url)["kind"] == "workday":
            from .sources import public
            with httpx.Client(timeout=12, follow_redirects=False) as client:
                try:
                    r = public._send(client, "GET", url)
                except (public.Refused, public.Resting):
                    return "unknown"
        else:
            r = httpx.get(url, timeout=12, follow_redirects=False)
        if r.status_code != 200:
            return "unknown"
        parser = _VisibleLabels()
        parser.feed(r.text)
        parser.close()
        labels = parser.labels
        apply = any(re.match(r"^(?:Apply(?:$| now| for | to )|(?:Submit|Start) (?:your )?application\b)", label, re.I) for label in labels)
        closed = any(intake.CLOSED_POSTING.fullmatch(label.rstrip(".!。")) for label in labels)
        postings = len(re.findall(r'"@type"\s*:\s*"JobPosting"', r.text))
        if postings > 1 or (closed and apply):
            return "unknown"
        if closed:
            # Static HTML cannot establish the visibility of styled notices or related job cards.
            if (not parser.styled and not postings and len(parser.headings) == 1
                    and intake.CLOSED_POSTING.fullmatch(parser.headings[0].strip().rstrip(".!。"))):
                return "closed"
            return "unknown"
        if postings and apply:
            return "open"
    except httpx.HTTPError:
        pass
    return "unknown"


def _permitted(job, allowed):
    url = job.apply_url
    if not url or not careers._public_link("", url):
        return False
    origin = (job.career_evidence or {}).get("origin")
    target = employers.detect(url)
    for entry in allowed:
        if origin and entry.get("site_id") != origin["site"]:
            continue
        kind = entry["kind"]
        if kind == "builtin" and target["kind"] == "workday":
            source = employers.workday_board(entry)
            if source and employers.workday_board(target)[:3] == source[:3]:
                return True
        elif kind in ("page", "feed", "eightfold"):
            host = entry["ref"]["host"] if kind == "eightfold" else urlsplit(entry["url"]).hostname
            if host == urlsplit(url).hostname:
                return True
        elif target["kind"] == kind and all(target["ref"].get(k) == v for k, v in entry["ref"].items() if k != "search"):
            return True
    return False


def _current(s, j, task):
    return j is not None and _snapshot(s, j) == task.payload["revision"] and _task(s, j).id == task.id


def execute(task):
    jid = task.payload["job_id"]
    allowed = careers.sources()
    with db.session() as s:
        j = s.get(Job, jid)
        if not _current(s, j, task):
            return {"status": "superseded"}
        targets = [(x.source, x.id, x.apply_url if _active(s, x) and _permitted(x, allowed) else None)
                   for x in [j, *s.query(Job).filter_by(duplicate_of=jid).order_by(Job.id)]
                   if x.source not in ("manual", "pdportal")]
    instant = now().isoformat()
    results = {}
    observations = []
    for src, job_id, url in targets:
        if url and url not in results:
            results[url] = check(url)
        observations.append((f"{src}:{job_id}", results.get(url, "unknown")))
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        j = s.get(Job, jid)
        if not _current(s, j, task):
            return {"status": "superseded"}
        for source, state in observations:
            careers.observe(j, source, state, instant)
        if (j.career_evidence or {}).get("at") == instant and observations:
            inactive = observations[0][1] != "open"
            j.career_evidence = {**j.career_evidence, "inactive_target": inactive}
            if (j.career_pending == "target" and not inactive and not task.payload["request_id"].startswith("auto-")
                    and j.career_evidence.get("target_hash") == _digest(j.apply_url)
                    and all(state != "closed" for _, state in observations)):
                j.career_pending = "duplicate" if applied_peer(s, j) else None
        return {"status": "failed" if all(v == "unknown" for _, v in observations) else "succeeded"}
