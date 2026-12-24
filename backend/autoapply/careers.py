"""Versioned operations on followed employers. No network I/O in write transactions."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from datetime import timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import uuid4

from sqlalchemy import func, text

from . import config, db, employers, intake
from .models import CareerFollow, Job, Notification, Setting, Task, now
from .sources.careers_access import _public_link, inspect_site


class Conflict(Exception):
    def __init__(self, code: int):
        self.code = code


@contextmanager
def edit(*, mine=None):
    if not _FOLDED:
        fold_batches(mine)
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        setting = s.get(Setting, "employers")
        before = setting.value if setting else "[]"
        rows = db._loads(before) or []
        yield s, rows
        after = db._dumps(rows)
        if before != after:
            if setting:
                setting.value = after
            else:
                s.add(Setting(key="employers", value=after))


def _site(url, reason, info):
    ref = {k: v for k, v in info["ref"].items() if k != "search"}
    identity = [info["kind"], ref or url]
    sid = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    return dict(id=sid, url=url, reason=reason, enabled=True, **{k: info[k] for k in ("kind", "ref")})


def initialize(s, e, *, added=False):
    follow = s.get(CareerFollow, e["id"])
    if follow is None:
        if e["kind"] == "greenhouse" and e["ref"].get("board") == "job_board":
            corrected = employers.detect(e["url"])
            if corrected["kind"] == "greenhouse":
                e["ref"] = corrected["ref"]
        follow = CareerFollow(employer=e["id"], generation=uuid4().hex, revision=uuid4().hex,
                              sites=[_site(e.get("url", ""), "configured", e)], upgraded=False)
        s.add(follow)
        s.flush()
    if not follow.upgraded and e.get("enabled", True) and follow.sites[0]["enabled"]:
        follow.upgraded = True
        if e["kind"] == "page":
            _queue(s, follow, "rediscover", "auto-" + follow.revision, None)
        elif added:
            _queue(s, follow, "preview", "auto", None)
    return follow


def _find(s, rows, emp, revision=None):
    e = next((r for r in rows if r["id"] == emp), None)
    if e is None:
        raise Conflict(404)
    f = initialize(s, e)
    if revision is not None and revision != f.revision:
        raise Conflict(409)
    return e, f


_OVER = ("succeeded", "partial", "failed", "superseded")
_FOLDED = False      # has the batch table of an earlier build been folded into its tasks (fold_batches)?


class Batch:
    """One operation on a followed employer (rediscover, preview) is its task in the queue: what was asked is the
    task's payload, what came of it the task's result. There was a table of batches beside the queue, each with a
    status of its own that had to be reconciled with its task's before anything could be said about it."""

    def __init__(self, task):
        self.task = task

    id = task_id = property(lambda b: b.task.id)
    created_at = property(lambda b: b.task.created_at)
    generation = property(lambda b: b.task.ref.split(":")[1])
    revision = property(lambda b: b.task.payload.get("revision"))
    operation = property(lambda b: b.task.payload.get("operation"))
    request_id = property(lambda b: b.task.payload.get("request_id"))
    site_id = property(lambda b: b.task.payload.get("site_id"))

    @property
    def results(self):
        return (self.task.result or {}).get("results") or []

    @results.setter
    def results(self, rows):
        self.task.result = {**(self.task.result or {}), "results": rows}

    @property
    def status(self):
        t, held = self.task, (self.task.result or {}).get("status")
        if t.status == "cancelled":
            return "superseded"
        if t.status == "failed":
            return "failed"
        if held in _OVER:
            return held
        if held == "running" and not (t.status == "queued" and t.attempts):      # (taken up again by the queue: it waits)
            return "running"
        return "queued" if t.status != "done" else "superseded"

    @status.setter
    def status(self, value):
        self.task.result = {**(self.task.result or {}), "status": value}


def _switching() -> bool:
    run = config.DATA / "run"
    if (run / "update-drain").exists():
        return True
    # A tray installed before cold starts used the drain marker can still launch this build.
    # Only the candidate waits. A failed candidate stays staged while the previous release runs.
    if config.ROOT.parent != config.DATA / "releases":
        return False
    try:
        if (run / "next-release").read_text(encoding="utf-8").strip() != config.ROOT.name:
            return False
    except FileNotFoundError:
        return False
    try:
        return (run / "active-release").read_text(encoding="utf-8").strip() != config.ROOT.name
    except FileNotFoundError:
        return True


def fold_batches(mine: int | None = None) -> int:
    """The table of batches of an earlier build, folded into the tasks they belonged to: what each asked for goes
    into its task's payload, what came of it into the task's result, and the notices that named a batch name its
    task. Returns how many were folded. ``mine``: the task the caller itself is running.

    Leave the old table and its notices untouched until activation. Earlier upgrades may already have
    folded part of it before switching back. A former worker can then have deleted, retried or finished
    a batch. Once folded, the task owns its results unless the old writer moved the batch on again."""
    from sqlalchemy import inspect

    global _FOLDED
    n = 0
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        if _switching():
            _FOLDED = False
            return 0
        if "career_batches" not in inspect(s.connection()).get_table_names():
            _FOLDED = True
            return 0
        # A careers task that is running and was not written by this build (it names no revision) belongs to a
        # worker of the build before, still on its way out - an update starts the new program before the old one has
        # finished - and reads and writes its batch in the table. The fold waits for it: it is tried again whenever
        # the follows are listed, asked for something, or worked.
        if any(t.id != mine and "revision" not in (t.payload or {})
               for t in s.query(Task).filter(Task.kind == "careers", Task.status == "running")):
            _FOLDED = False
            return 0
        s.execute(text("CREATE TABLE IF NOT EXISTS career_batches_folded (id INTEGER PRIMARY KEY, status VARCHAR)"))
        folded = dict(s.execute(text("SELECT id,status FROM career_batches_folded")).all())
        rows = s.execute(text("SELECT id,generation,revision,operation,request_id,site_id,task_id,status,results FROM career_batches")).all()
        followed = {f.generation: {a["id"] for a in f.sites or []} for f in s.query(CareerFollow)}
        tasks = {t.id: t for t in s.query(Task).filter_by(kind="careers") if t.ref.startswith("career:") and t.ref.count(":") == 2}
        moved = {}
        for bid, generation, revision, operation, request_id, site_id, task_id, status, results in rows:
            task = tasks.get(task_id)
            if task is None or Batch(task).generation != generation:
                continue
            found = json.loads(results) if isinstance(results, str) else (results or [])
            # SQLite can reuse a batch number after an unfollow. Its task and request must match too.
            request = dict(operation=operation, revision=revision, request_id=request_id, site_id=site_id)
            # Earlier folds could mark a retry as copied without clearing the old failure. A completed
            # preview always writes its results key (even when empty), so leave such results alone.
            stale_retry = (operation == "preview" and status == "queued" and task.status in ("queued", "running")
                           and task.result == {"status": "failed"})
            unchanged = (folded.get(bid) == status and not found and not stale_retry
                         and all((task.payload or {}).get(k) == v for k, v in request.items()))
            if operation == "preview":
                moved[generation, revision, str(bid)] = (str(task.id), unchanged)
            if unchanged:
                continue
            task.payload = {**(task.payload or {}), **request}
            # Retrying in the old build resets the batch but leaves the failed result on its task.
            task.result = {"status": status, **({"results": found} if found else {})}
            s.execute(text("INSERT OR REPLACE INTO career_batches_folded (id,status) VALUES (:i,:s)"), {"i": bid, "s": status})
            s.execute(text("UPDATE career_batches SET results='[]' WHERE id=:i"), {"i": bid})
            n += 1
        # Unfollowing in the old build removes the entire batch row. Apply retention to task copies
        # independently of which rows survived, including copies an earlier upgrade already moved.
        for batch in map(Batch, tasks.values()):
            if not batch.results:
                continue
            sites = followed.get(batch.generation)
            if sites is None or (batch.site_id and batch.site_id not in sites):
                batch.task.result = {"status": batch.status, "expired": True}
            else:
                kept = [row for row in batch.results if not row.get("site_id") or row["site_id"] in sites]
                if kept != batch.results:
                    batch.results = kept
        _fold_notices(s, moved, tasks)
        _expire(s)
    _FOLDED = True
    return n


def _fold_notices(s, moved, tasks):
    # A batch number can be another batch's task number. Remember the notice, not just its batch:
    # the old build can write a new notice after finishing a previously folded queued task.
    s.execute(text("CREATE TABLE IF NOT EXISTS career_notices_folded (id INTEGER PRIMARY KEY REFERENCES notifications(id) ON DELETE CASCADE)"))
    known = set(s.execute(text("SELECT id FROM career_notices_folded")).scalars())
    for note in s.query(Notification).filter(Notification.ref.startswith("career:")):
        parts = note.ref.split(":")
        if note.id in known or len(parts) != 5:
            continue
        _, generation, revision, _, number = parts
        match = moved.get((generation, revision, number))
        if match:
            task_id, unchanged = match
            # Previous folds predate the notice ledger. Keep a valid task reference in that case.
            current = tasks.get(int(number))
            if (not unchanged or not current
                    or (Batch(current).generation, Batch(current).revision, Batch(current).operation) != (generation, revision, "preview")):
                note.ref = ":".join([*parts[:4], task_id])
        s.execute(text("INSERT INTO career_notices_folded (id) VALUES (:id)"), {"id": note.id})


def task_result(task) -> dict:
    """What the list of tasks shows of a task's result. Of a careers task only how it ended: the postings it read
    are shown where their keeping time is applied (history), not in every list of tasks."""
    if task.kind != "careers" or not isinstance(task.result, dict):
        return task.result
    return {"status": Batch(task).status} if task.ref.count(":") == 2 else {k: v for k, v in task.result.items() if k != "results"}


def _batch(s, task_id):
    task = s.get(Task, task_id) if task_id is not None else None
    return Batch(task) if task is not None and task.kind == "careers" and task.ref.count(":") == 2 else None


def _batches(s, f, **where):
    """The follow's operations, oldest first."""
    rows = s.query(Task).filter(Task.kind == "careers", Task.ref.startswith("career:" + f.generation + ":")).order_by(Task.id)
    return [b for b in map(Batch, rows) if all(getattr(b, k) == v for k, v in where.items())]


def _same_site(b, sid):
    return not sid or b.site_id in (sid, None)


def _supersede(s, batches):
    for b in batches:
        if b.status not in ("queued", "running"):
            continue
        if b.task.status in ("queued", "held"):
            b.task.status, b.task.finished_at = "cancelled", now()
        else:
            b.status = "superseded"


def _invalidate(s, f):
    f.revision = uuid4().hex
    _supersede(s, _batches(s, f))
    s.query(Notification).filter(Notification.ref.startswith("career:" + f.generation + ":"), Notification.held == 1).update(
        {"held": 0}, synchronize_session=False)


def _changed(s, e, f):
    if e["kind"] == "page" and any(b.request_id in ("auto", "auto-" + f.revision) and b.status in ("queued", "running")
                                   for b in _batches(s, f, operation="rediscover")):
        f.upgraded = False
    _invalidate(s, f)
    initialize(s, e)


def change(emp, body, *, remove=False):
    with edit() as (s, rows):
        e, f = _find(s, rows, emp, body.get("revision"))
        if remove:
            # Legacy jobs predate follow generations. Do not reactivate their queued work on deletion.
            from . import discover
            for site in f.sites:
                if site["reason"] in ("confirm", "rejected", "deferred"):
                    continue
                entry = _entry(e, site)
                src, scope = employers.source_of(entry)
                q = s.query(Job).filter_by(source=src)
                if scope:
                    q = q.filter_by(tenant=scope)
                for job in q:
                    if not (job.career_evidence or {}).get("origin") and discover._belongs(job, entry):
                        job.career_evidence = {**(job.career_evidence or {}), "origin": {
                            "employer": emp, "site": site["id"], "generation": f.generation, "number": job.source_id}}
            rows.remove(e)
            _supersede(s, _batches(s, f))
            s.query(Notification).filter(Notification.ref.startswith("career:" + f.generation + ":")).delete(synchronize_session=False)
            for b in _batches(s, f):      # (what was read of the sites is not kept past the follow: the tasks stay, emptied)
                if b.results or b.status not in ("queued", "running"):
                    b.task.result = {"status": b.status, "expired": True}
            s.delete(f)
            return
        delta = {k: body[k] for k in ("enabled", "name", "priority") if k in body and body[k] != e.get(k)}
        if delta:
            e.update(delta)
            _changed(s, e, f)


def _active(f):
    children = [a for a in f.sites if a["reason"] in ("verified", "confirmed")]
    return [a for a in (children or f.sites[:1]) if a["enabled"]]


def _target(url):
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    keys = {"id", "jobid", "job_id", "pid", "gh_jid", "for", "requisitionid", "positionid"}
    query = urlencode([(k, v) for k, v in parse_qsl(parsed.query)
                       if k.lower() in keys and re.fullmatch(r"[\w.-]{1,100}", v)])
    fragment = parsed.fragment if re.fullmatch(r"/?(?:jobs?|positions?)/[\w.-]+", parsed.fragment) else ""
    return _public_link("", parsed._replace(query=query, fragment=fragment).geturl()) or ""


def _public(site, active):
    return {"id": site["id"], "target": _target(site["url"]), "kind": site["kind"],
            "reason": site["reason"], "enabled": site["enabled"], "active": site in active,
            "preview": site.get("preview")}


def site_change(emp, site_id, body):
    with edit() as (s, rows):
        e, f = _find(s, rows, emp, body["revision"])
        sites = [dict(a) for a in f.sites]
        a = next((a for a in sites if a["id"] == site_id), None)
        if not a:
            raise Conflict(404)
        if "decision" in body:
            if a["reason"] != "confirm":
                raise Conflict(409)
            a["enabled"] = body["decision"] == "confirm"
            a["reason"] = "confirmed" if a["enabled"] else "rejected"
        else:
            if a["reason"] in ("confirm", "rejected", "deferred"):
                raise Conflict(409)
            a["enabled"] = body["enabled"]
        f.sites = sites
        _changed(s, e, f)
        return {"revision": f.revision, "site": _public(a, _active(f) if e["enabled"] else [])}


def _queue(s, f, op, request_id, sid, *, probe_failure=None):
    # (the operation is the batch's; kept on the task too so that the task list can name it - humanize.task_label)
    payload = {"operation": op, "revision": f.revision, "request_id": request_id, "site_id": sid,
               **({"probe_failure": probe_failure} if probe_failure else {})}
    task = Task(kind="careers", ref="career:" + f.generation + ":" + uuid4().hex, priority=90, payload=payload)
    s.add(task)
    s.flush()
    return Batch(task)


def _status(b):
    return {"batch_id": b.id, "task_id": b.task_id, "status": b.status, "site_id": b.site_id,
            "created_at": b.created_at.replace(tzinfo=timezone.utc).isoformat()}


def submit(emp, op, body):
    with edit() as (s, rows):
        e, f = _find(s, rows, emp)
        sid = body.get("site_id")
        q = _batches(s, f, operation=op)
        request_id = "client-" + hashlib.sha256(body["request_id"].encode()).hexdigest()
        old = next((b for b in q if b.request_id == request_id), None)
        if old:
            if (old.revision, old.site_id) != (body["revision"], sid):
                raise Conflict(409)
            return _status(old)
        if f.revision != body["revision"] or not e["enabled"]:
            raise Conflict(409)
        if op == "rediscover" and not f.sites[0]["enabled"]:
            raise Conflict(409)
        if sid and not any(a["id"] == sid for a in f.sites):
            raise Conflict(404)
        if op == "preview" and not any(not sid or a["id"] == sid for a in _active(f)):
            raise Conflict(409)
        _supersede(s, [b for b in q if _same_site(b, sid)])
        return _status(_queue(s, f, op, request_id, sid))


def resume_batch(s, task):
    """Resume only an interrupted attempt, never replay a committed or superseded result."""
    _expire(s)
    batch = _batch(s, task.id)
    held = task.result or {}
    if task.status != "failed" or not batch or batch.results or held.get("expired") or held.get("status") in ("succeeded", "partial", "superseded"):
        raise Conflict(409)
    follow = s.query(CareerFollow).filter_by(generation=batch.generation).first()
    if not follow or follow.revision != batch.revision:
        raise Conflict(409)
    if any(b.id > batch.id and _same_site(b, batch.site_id) for b in _batches(s, follow, operation=batch.operation)):
        raise Conflict(409)
    task.result = {}


def _finished(b):
    at = b.task.finished_at or b.task.created_at
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _expire(s):
    cutoff = now() - timedelta(days=90)
    for f in s.query(CareerFollow):
        sites = []
        for site in f.sites:
            preview = site.get("preview")
            if preview and preview["at"] <= cutoff.isoformat():
                site = {k: v for k, v in site.items() if k != "preview"}
            elif preview and preview.get("last_success") and preview["last_success"] <= cutoff.isoformat():
                site = {**site, "preview": {**preview, "last_success": None, "last_count": None}}
            sites.append(site)
        if sites != f.sites:
            f.sites = sites
    # A paused queue can retain a task for longer than the lifetime of its eventual samples.
    s.query(Notification).filter(Notification.ref.startswith("career:"), Notification.created_at <= cutoff).delete(synchronize_session=False)
    old = s.query(Task).filter(Task.kind == "careers", func.coalesce(Task.finished_at, Task.created_at) <= now() - timedelta(days=30))
    for b in map(Batch, old):
        if b.status in ("queued", "running"):
            continue
        if _finished(b) <= cutoff:
            if b.results or not (b.task.result or {}).get("expired"):      # (what it found is no longer kept, nor listed)
                b.task.result = {"status": b.status, "expired": True}
        elif any("samples" in row for row in b.results):
            b.results = [{k: v for k, v in row.items() if k != "samples"} for row in b.results]


def listing():
    with edit() as (s, rows):
        _expire(s)
        out = []
        for e in rows:
            f = initialize(s, e)
            active = _active(f) if e["enabled"] else []
            data = {**e, "revision": f.revision, "sites": [_public(a, active) for a in f.sites]}
            for op in ("rediscover", "preview"):
                last = [b for b in _batches(s, f, operation=op) if not (b.task.result or {}).get("expired")]
                data[op] = _status(last[-1]) if last else None
            out.append(data)
        return out


def history(emp, site_id=None, batch_id=None, cursor=None):
    with edit() as (s, rows):
        _expire(s)
        _, f = _find(s, rows, emp)
        if site_id and not any(a["id"] == site_id for a in f.sites):
            raise Conflict(404)
        q = [b for b in _batches(s, f, operation="preview") if not (b.task.result or {}).get("expired")
             and (batch_id is None or b.id == batch_id) and (cursor is None or b.id < cursor)]
        items = []
        for b in reversed(q):
            results = [r for r in b.results if not site_id or r["site_id"] == site_id]
            if site_id and not results and b.site_id != site_id:
                continue
            items.append({**_status(b), "results": results})
            if len(items) > 20:
                break
        return {"items": items[:20], "next_cursor": items[19]["batch_id"] if len(items) > 20 else None}


def _merge(f, found):
    sites = {a["id"]: a for a in f.sites}
    for hit in found:
        deferred = hit.reason == "restricted" and hit.retry_after > 0
        if hit.reason not in ("verified", "confirm") and not deferred:
            continue
        target = _public_link("", hit.url)
        if not target:
            continue
        info = hit.info or employers.detect(target)
        if deferred and info["kind"] == "page":
            continue      # only a known board is retried on its own; the employer's page is the whole rediscovery
        a = _site(target, "deferred" if deferred else hit.reason, info)
        previous = sites.get(a["id"])
        if not previous or (previous["reason"] in ("confirm", "deferred") and a["reason"] == "verified") or (
                previous["reason"] == "deferred" and a["reason"] == "confirm"):
            sites[a["id"]] = a
    if list(sites.values()) != f.sites:
        f.sites = list(sites.values())
        return True
    return False


def _retry_deferred(s, f, found, current):
    """A board that was rate limited is kept and read again later by itself, whatever else was verified."""
    delays = {_public_link("", hit.url): hit.retry_after for hit in found}
    live = {x.site_id for x in _batches(s, f, operation="rediscover") if x.status in ("queued", "running")}
    for site in f.sites:
        if site["reason"] != "deferred" or site["id"] in live or site["id"] == current.site_id:
            continue
        batch = _queue(s, f, "rediscover", f"deferred-{site['id']}-{current.id}", site["id"])
        batch.task.due_at = now() + timedelta(seconds=max(delays.get(site["url"]) or 0, 60))


def _entry(e, site):
    return {**e, **{key: site[key] for key in ("url", "kind", "ref")}, "site_id": site["id"],
            "report_name": e["name"] if site["reason"] == "configured" else
            f"{e['name']} · {site['kind']} · {site['id'][:6]}"}


def entries():
    """Every watched site that can hold postings, paused or not. Read only: no lock, nothing initialized."""
    with db.session() as s:
        setting = s.get(Setting, "employers")
        follows = {f.employer: f for f in s.query(CareerFollow)}
        result = []
        for e in (db._loads(setting.value) if setting else []) or []:
            f = follows.get(e["id"])
            for site in (f.sites if f else [e]):
                if f and site["reason"] in ("confirm", "rejected", "deferred"):
                    continue
                result.append(_entry(e, site) if f else e)
        return result


def sources():
    stored = {r["id"] for r in db.get_setting("employers") or []}
    listed = employers.listing()      # (read before the write lock is taken: nothing else is waited on while it is held)
    with edit() as (s, rows):
        _expire(s)
        current = {r["id"]: r for r in rows}
        result = []
        for e in listed:
            # An employer paused, changed or removed after the list was read is taken as it is now, under the lock:
            # its old settings would otherwise go out with the revision of its new ones and pass as current.
            if e["id"] in current:
                e = json.loads(json.dumps(current[e["id"]]))     # (a copy: nothing read here is saved)
            elif e["id"] in stored:
                continue
            if not e.get("enabled", True):
                continue
            follow = s.get(CareerFollow, e["id"])
            if not follow and (e["id"] in current or e["kind"] == "page"):
                follow = initialize(s, e)
            if follow:
                result.extend({**_entry(e, a), "_revision": follow.revision} for a in _active(follow))
            else:
                result.append(e)
        labels = [e.get("report_name", e["name"]) for e in result]
        for e in result:
            label = e.get("report_name", e["name"])
            if labels.count(label) > 1:
                e["report_name"] = label + " · " + e["id"]
        return result


_SEASONS = {"spring": "spring", "summer": "summer", "fall": "fall", "autumn": "fall", "winter": "winter"}


def terms_differ(a, b):
    """Sources word one term differently ("Summer 2027", "2027", "May 2027 - Aug 2027"): only a year or a season
    that both name and that disagree makes two terms different."""
    if not a or not b:
        return False
    words = [re.findall(r"[a-z]+|\d{4}", t.casefold()) for t in (a, b)]
    years = [{w for w in ws if w.isdigit()} for ws in words]
    seasons = [{_SEASONS[w] for w in ws if w in _SEASONS} for ws in words]
    if all(years) and years[0] != years[1]:
        return True
    if all(seasons) and seasons[0] != seasons[1]:
        return True
    return not any(years + seasons) and a.strip().casefold() != b.strip().casefold()


def same_posting(a, b):
    from .careers_review import detail_key

    first = (a.career_evidence or {}).get("origin") or {}
    second = (b.career_evidence or {}).get("origin") or {}
    if first and second and first["employer"] != second["employer"]:
        return False
    if (not first or not second or "feed" in (a.source, b.source)) and (
            not (a.company or "").strip() or a.company.strip().casefold() != (b.company or "").strip().casefold()):
        return False
    if terms_differ(a.term, b.term):
        return False
    if a.source == b.source and a.source not in ("page", "feed"):
        if not a.tenant or a.tenant != b.tenant:
            return False
        aid = first.get("number", a.source_id)
        bid = second.get("number", b.source_id)
        if not aid or aid != bid:
            return False
        if a.source == "workday":
            return bool(re.fullmatch(r"[A-Za-z0-9_-]+:[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*", aid))
        return True
    key = detail_key(a.apply_url or "")
    return bool(key and key == detail_key(b.apply_url or ""))


def observe(job, site, state, at):
    """Only equally recent authoritative details can contradict one another. ``unknown`` changes nothing."""
    evidence = dict(job.career_evidence or {})
    if at < evidence.get("at", ""):
        return
    if at != evidence.get("at"):
        # A new round of details starts a new absence episode; a posting shown again after it closed stays known.
        evidence = {"origin": evidence.get("origin"), "target_hash": evidence.get("target_hash"),
                    "reappeared": evidence.get("reappeared"), "at": at, "sites": {},
                    "verified": evidence.get("verified"), "prior_verified": evidence.get("verified")}
    evidence["sites"] = {**evidence["sites"], site: state}
    states = set(evidence["sites"].values())
    if {"open", "closed"} <= states:
        if job.career_pending != "target":
            job.career_pending = "conflict"
        job.online = evidence.get("previous", job.online)
        # The first detail of the round may have moved the status with the availability: both go back together, or a
        # posting kept online stays grouped as closed and is never prepared.
        if "previous_status" in evidence and job.status in ("offline", "new", "scored"):
            job.status = evidence["previous_status"]
        evidence["verified"] = evidence.get("prior_verified")
    elif "open" in states or "closed" in states:
        evidence.setdefault("previous", job.online)
        evidence.setdefault("previous_status", job.status)
        job.online = int("open" in states)
        if job.online and job.status == "offline":
            job.status = "scored" if job.score is not None else "new"
        elif not job.online and job.application is None and job.status in ("new", "scored", "queued"):
            job.status = "offline"
        if job.online:
            # An open page outweighs absence: the absence rule counts again from now.
            evidence.pop("reappeared", None)
            job.missed_since = None
        evidence["verified"] = at
        if job.career_pending != "target":
            job.career_pending = None
    job.career_evidence = evidence


def _preferences():
    settings = db.all_settings()
    terms = [term for term in settings.get("sources.search_terms") or [] if term.strip()]
    return terms, intake.rules(settings)


def _preference_key(generation, preferences):
    # Quiet-hours delivery rechecks the inputs without keeping a copy of the applicant's filters.
    encoded = json.dumps([generation, preferences], sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()[:24]


def _read(e, terms, rules, result):
    e["preview_only"] = True
    seen = set()
    samples = []
    matched = 0
    for row in employers.rows_for(e, terms or ["intern"], intake.keeper(rules)):
        sid = row["source_id"]
        if sid in seen:
            continue
        ok = not intake.check(row, rules)
        if len(samples) < 20 or (ok and matched < 20):
            url = row.get("apply_url") or ""
            sample = {"title": (row.get("title") or "")[:250], "location": (row.get("location") or "")[:250],
                      "url": _target(url) if url.startswith("https://") else ""}
            number = str(sid).split(":")[-1]
            if e["kind"] not in ("feed", "page") and re.fullmatch(r"[\w.-]{1,100}", number):
                sample["number"] = number
            if ok:
                samples.insert(matched, sample)
            else:
                samples.append(sample)
            del samples[20:]
        seen.add(sid)
        matched += int(ok)
        # Preserve validated rows if a later page is interrupted.
        result.update(count=len(seen), matched=matched, samples=samples)
    if not seen:
        result.update(count=0, matched=0, samples=[])
    result["outcome"] = "partial" if e.get("partial") else "matched" if matched else "unmatched" if seen else "empty"


def _preview(entry, preferences, probe_failure):
    import httpx
    from playwright.sync_api import TimeoutError as BrowserTimeout
    from .sources.public import Refused, Resting

    result = {"outcome": probe_failure}
    try:
        if not probe_failure:
            _read(entry, *preferences, result)
    except (httpx.TimeoutException, BrowserTimeout, TimeoutError):
        result["outcome"] = "timeout"
    except (Refused, Resting):
        result["outcome"] = "restricted"
    except httpx.HTTPStatusError as exc:
        result["outcome"] = "restricted" if exc.response.status_code in (401, 403, 429) else "failed"
    except Exception:
        result["outcome"] = "unrecognized" if entry.get("unrecognized") else "failed"
    return {"site_id": entry["site_id"], "method": entry.get("method", entry["kind"]),
            **{k: entry[k] for k in ("selection_calls", "expansion_calls") if k in entry}, **result}


def _still_running(s, batch_id, task_id, attempt):
    batch = _batch(s, task_id)
    return (batch and batch.status == "running"
            and batch.task.attempts == attempt and batch.task.status == ("running" if attempt else "queued"))


_COMPLETE = {"matched", "unmatched", "empty"}


def _latest(site, result, at):
    previous = site.get("preview") or {}
    summary = {k: v for k, v in result.items() if k != "samples"}
    last_count = previous.get("last_count")
    if "count" in result:
        summary["decline"] = result["count"] * 2 < (last_count or 0)
    complete = result["outcome"] in _COMPLETE
    summary.update(at=at, last_success=at if complete else previous.get("last_success"),
                   last_count=result["count"] if complete else last_count)
    return {**site, "preview": summary}


def execute(task_id, *, attempt=0):
    from . import i18n, notify

    with edit(mine=task_id) as (s, rows):
        _expire(s)
        b = _batch(s, task_id)
        if b and not _FOLDED and (_switching() or b.revision is None):
            # its batch is still in the earlier build's table, which waits for that build's worker: a minute later
            b.task.due_at, b.task.started_at, b.task.status = now() + timedelta(seconds=60), None, "queued"
            return {"status": "queued"}
        if not b or b.status not in ("queued", "running"):
            # (as it was saved: a task taken up again after its results were committed must not lose them - what
            # stands on the task stays, see tasks._run_one)
            return {**(b.task.result or {}), "status": b.status, "_stored": True} if b else {"status": "superseded"}
        task = s.get(Task, task_id)
        if not attempt and task and task.status == "queued" and task.due_at and task.due_at.replace(tzinfo=timezone.utc) > now():
            return {"status": "queued"}
        if not task or task.attempts != attempt or task.status != ("running" if attempt else "queued"):
            return {"status": "superseded"}
        if not attempt and db.get_setting("schedule.paused"):
            return {"status": "queued"}
        f = s.query(CareerFollow).filter_by(generation=b.generation).one()
        e = next((r for r in rows if r["id"] == f.employer), None)
        if not e or f.revision != b.revision or not e["enabled"]:
            b.status = "superseded"
            return {"status": b.status}
        b.status = "running"
        op, bid = b.operation, b.id
        excluded = [a["url"] for a in f.sites if not a["enabled"]]
        entries = [_entry(e, a) for a in _active(f) if not b.site_id or a["id"] == b.site_id]
        # A board that asked to be read later is rediscovered on its own, from its own address.
        start = next((a["url"] for a in f.sites if a["id"] == b.site_id), e["url"]) if op == "rediscover" else None
        probe_failure = task.payload.get("probe_failure")
    results = []
    found = []
    if op == "rediscover":
        try:
            from .sources.careers_readers import rendered_links
            found = inspect_site(start, e["name"], rendered=rendered_links, excluded=excluded)
            status = "succeeded"
            if found and all(a.reason in ("failed", "restricted", "timeout", "redirect_loop") for a in found):
                status = "failed"
            elif not found or any(a.reason != "verified" for a in found):
                status = "partial"
        except Exception:
            status = "failed"
    else:
        preferences = _preferences()
        for entry in entries:
            with db.session() as s:
                if not _still_running(s, bid, task_id, attempt):
                    return {"status": "superseded"}
            results.append(_preview(entry, preferences, probe_failure))
        # Each site orders matches first. Allocate the shared budget across all matches before other rows.
        remaining = 20
        for r in results:
            if "samples" in r:
                n = min(remaining, r["matched"])
                remaining -= n
                r["samples"], r["_others"] = r["samples"][:n], r["samples"][r["matched"]:]
        for r in results:
            if "samples" in r:
                extra = r.pop("_others")[:remaining]
                r["samples"].extend(extra)
                remaining -= len(extra)
        status = "failed" if not any("count" in r for r in results) else "partial" if any(
            r["outcome"] not in _COMPLETE for r in results) else "succeeded"
    ref = ""
    with edit() as (s, rows):
        b = _batch(s, bid)
        if not _still_running(s, bid, task_id, attempt):
            return {"status": "superseded"}
        f = s.query(CareerFollow).filter_by(generation=b.generation).one()
        if (f.revision != b.revision or not any(r["id"] == f.employer for r in rows)
                or (op == "preview" and _preferences() != preferences)):
            b.status = "superseded"
            return {"status": b.status}
        if op == "rediscover" and not any(hit.reason == "verified" for hit in found):
            delay = max((hit.retry_after for hit in found), default=0)
            task = s.get(Task, task_id)
            retries = task.payload.get("_discovery_retries", 0)
            if delay and retries < 2:
                # Keep the same cancellable request and revision. The worker
                # finalizes only running attempts, so no success is reported.
                task.due_at = now() + timedelta(seconds=delay)
                task.payload = {**task.payload, "_discovery_retries": retries + 1}
                task.started_at = None
                task.status = b.status = "queued"
                return {"status": b.status}
        b.status = status
        if op == "rediscover":
            changed = _merge(f, found)
            if changed:
                _invalidate(s, f)
            if b.site_id is None or changed:
                _retry_deferred(s, f, found, b)
            if (b.site_id is None or changed) and _active(f) and not any(
                    x.id > b.id and x.revision == f.revision for x in _batches(s, f, operation="preview")):
                failure = None
                if status == "failed" and _active(f) == f.sites[:1] and e["kind"] == "page":
                    # A broken third-party board does not rule out postings on the configured page itself.
                    origin = urlsplit(e["url"]).hostname
                    failure = next((a.reason if a.reason in ("restricted", "timeout") else "failed"
                                    for a in found if urlsplit(a.url).hostname == origin), None)
                _supersede(s, _batches(s, f, operation="preview"))
                _queue(s, f, "preview", "after-" + str(b.id), None, probe_failure=failure)
        else:
            b.results = results
            latest = {r["site_id"]: r for r in results}
            at = now().isoformat()
            f.sites = [_latest(a, latest[a["id"]], at) if a["id"] in latest else a for a in f.sites]
            ref = f"career:{f.generation}:{f.revision}:{_preference_key(f.generation, preferences)}:{b.id}"
            summary = notify.career_summary(status, results)
            s.add(Notification(category="task_result", text=f"#{b.id} · {i18n.tr(summary)}", ref=ref,
                               held=int(bool(db.get_setting("notify.task_result")))))
        # The result is on the task. The queue leaves it there: between here and the queue's own write the
        # notices go out, and an unfollow in that time empties the result - a copy written back would restore it.
        final = {**b.task.result, "_stored": True}
    if ref:
        notify.flush_careers()
    return final
