import httpx
import pytest

from autoapply.sources import bigtech, careers_readers


@pytest.fixture(autouse=True)
def offline_clients(monkeypatch):
    """Reader comparisons supply fixture responses. Any other HTTP request is a test failure."""
    client = httpx.Client

    def offline(**kwargs):
        transport = httpx.MockTransport(lambda _: pytest.fail("Unexpected network request in offline comparison"))
        return client(transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "Client", offline)


@pytest.mark.parametrize(("key","host","domain"), [
    ("microsoft", "apply.careers.microsoft.com", "microsoft.com"),
    ("nvidia", "nvidia.eightfold.ai", "nvidia.com"),
])
@pytest.mark.parametrize("empty", [False, True])
def test_compare_readers_without_cutover(key, host, domain, empty, monkeypatch):
    def get(client, url, params):
        assert params["domain"] == domain
        if url.endswith("position_details"):
            if params["position_id"] == 2:
                raise httpx.ReadTimeout("fixture")
            return httpx.Response(200, json={"data": {"jobDescription": "Text"}})
        page = [] if empty else ([1, 2] if not params["start"] else [2, 3])
        return httpx.Response(200, json={"data": {"count": 0 if empty else 4, "positions": [
            {"id": n, "displayJobId": str(n) if n != 3 else None, "positionUrl": f"/jobs/{n}", "name": "Intern"}
            for n in page]}})

    monkeypatch.setattr(bigtech, "_get", get)
    monkeypatch.setattr(bigtech.time, "sleep", lambda *_: None)
    old = list(getattr(bigtech, key)(["intern"]))
    e = {"name": key, "ref": {"host": host, "domain": domain}}
    new = list(careers_readers.eightfold(e, ["intern"], lambda *a: True))
    assert len(new) == (0 if empty else 3)
    assert {(r["source_id"], r["apply_url"], r["jd_text"]) for r in old} == {
        (r["source_id"].split(":")[-1], r["apply_url"], r["jd_text"]) for r in new}
    assert bool(e.get("partial")) != empty


@pytest.fixture
def old_database(app_env, monkeypatch):
    """A pre-careers SQLite database, including actual unique and foreign key constraints."""
    from sqlalchemy import Column, MetaData, Table, UniqueConstraint, inspect
    from autoapply import config, db
    from autoapply.models import Application, ApplicationEvent, Draft, Job, Setting

    db.reset_engine()
    monkeypatch.setattr(config, "DB_PATH", app_env / "before-careers.sqlite")
    old = MetaData()
    career_columns = {"career_evidence", "career_pending", "career_pairs"}
    Table("jobs", old, *(Column(c.name, c.type, primary_key=c.primary_key, nullable=c.nullable, default=c.default)
                         for c in Job.__table__.columns if c.name not in career_columns),
          UniqueConstraint("source", "source_id"))
    for model in (Application, Draft, ApplicationEvent, Setting):
        model.__table__.to_metadata(old)
    old.create_all(db.get_engine())
    before = inspect(db.get_engine())
    assert "career_follows" not in before.get_table_names()
    assert not {c["name"] for c in before.get_columns("jobs")} & career_columns
    return old.tables


def _seed_approved(old, job, employer):
    from datetime import datetime
    from autoapply import db

    with db.get_engine().begin() as connection:
        connection.execute(old["settings"].insert(), {"key": "employers", "value": db._dumps([employer])})
        connection.execute(old["jobs"].insert(), {**job, "id": 47, "title": "Corrected title",
                                                  "edited": {"title": job["title"]}, "note": "Keep this note"})
        connection.execute(old["applications"].insert(), {"id": 63, "job_id": 47, "status": "approved",
                                                           "channel": "employer site", "auto_approved": 0})
        connection.execute(old["drafts"].insert(), {"id": 81, "application_id": 63, "version": 1,
                                                     "review_status": "superseded"})
        connection.execute(old["drafts"].insert(), {"id": 82, "application_id": 63, "version": 2,
                                                     "review_status": "approved", "approved_at": datetime(2026, 1, 2),
                                                     "answers": [{"field": "location", "value": "Remote"}]})
        connection.execute(old["application_events"].insert(), {"id": 91, "application_id": 63, "source": "user",
                                                                 "old": "draft_ready", "new": "approved"})


def _assert_approval(job, *, pending=None):
    from datetime import datetime
    from sqlalchemy import text
    from autoapply import db
    from autoapply.models import Application, ApplicationEvent, Draft, Job, Task

    with db.session() as s:
        assert not s.execute(text("PRAGMA foreign_key_check")).all()
        saved = s.get(Job, 47)
        assert (saved.source, saved.source_id, saved.tenant) == (job["source"], job["source_id"], job["tenant"])
        assert saved.apply_url == job["apply_url"] and saved.ats == job["ats"]
        assert saved.title == "Corrected title" and saved.edited == {"title": job["title"]}
        assert saved.note == "Keep this note" and saved.duplicate_of is None
        assert saved.career_pending == pending
        application = s.query(Application).one()
        assert saved.application is application and (application.id, application.job_id) == (63, 47)
        assert application.status == "approved" and not application.auto_approved
        assert s.query(Draft).count() == 2
        first, approved = application.drafts
        assert (first.id, first.version, first.review_status) == (81, 1, "superseded")
        assert (approved.id, approved.version, approved.review_status) == (82, 2, "approved")
        assert approved.approved_at == datetime(2026, 1, 2)
        assert approved.answers == [{"field": "location", "value": "Remote"}]
        event = s.query(ApplicationEvent).one()
        assert (event.id, event.application_id, event.new, event.source) == (91, 63, "approved", "user")
        assert not s.query(Task).filter_by(kind="apply").count()


def _upgrade_twice(job):
    from sqlalchemy import inspect
    from autoapply import careers, db

    for index in range(2):
        db.reset_engine()
        db.init_db()
        current = inspect(db.get_engine())
        assert "career_follows" in current.get_table_names() and "career_batches" not in current.get_table_names()
        assert {"career_evidence", "career_pending", "career_pairs"} <= {c["name"] for c in current.get_columns("jobs")}
        employer, = careers.listing()
        if index == 0:
            original = employer
        else:
            assert employer == original
        _assert_approval(job)
    return employer


def test_old_page_upgrades_once_and_can_retry_without_moving_approval(old_database, monkeypatch):
    from autoapply import careers, db, discover
    from autoapply.models import Job, Task
    from autoapply.sources import watch
    from autoapply.sources.careers_access import Candidate

    employer = dict(id="demo", name="Demo", kind="page", ref={}, enabled=True, url="https://demo.test/jobs")
    url = "https://jobs.lever.co/demo/123456"
    job = dict(source="page", source_id=watch._sid(url), company="Demo", tenant="demo", title="Intern",
               channel="employer site", ats="", apply_url=url)
    _seed_approved(old_database, job, employer)
    upgraded = _upgrade_twice(job)
    assert watch.migrate_ids() == 0
    with db.session() as s:
        assert [careers.Batch(t).status for t in s.query(Task).filter_by(kind="careers") if t.payload["operation"] == "rediscover"] == ["queued"]
    probes = iter([[Candidate(employer["url"], "timeout")], [Candidate("https://jobs.lever.co/demo", "verified")]])
    monkeypatch.setattr(careers, "inspect_site", lambda *a, **kw: next(probes))
    assert careers.execute(upgraded["rediscover"]["task_id"])["status"] == "failed"
    assert careers.sources()[0]["url"] == employer["url"]
    retry = careers.submit("demo", "rediscover", {"revision": upgraded["revision"], "request_id": "retry"})
    assert retry["task_id"] != upgraded["rediscover"]["task_id"]
    assert careers.execute(retry["task_id"])["status"] == "succeeded"
    entry, = careers.sources()
    assert entry["kind"] == "lever"
    row = dict(source_id="demo:123456", title="Intern", tenant="demo", company="Demo", ats="lever", apply_url=url)
    for _ in range(2):
        discover.upsert([row], source="lever", scope="demo", listing=entry)
        discover.link_duplicates()
        _assert_approval(job)
    with db.session() as s:
        alternative = s.query(Job).filter_by(source="lever").one()
        assert alternative.duplicate_of == 47 and alternative.application is None
        assert sum(t.payload["operation"] == "rediscover" for t in s.query(Task).filter_by(kind="careers")) == 2
        # the page is no longer read; its posting is kept up to date through the new board's listing
        assert s.get(Job, 47).last_seen == alternative.last_seen and s.get(Job, 47).online


@pytest.mark.parametrize(("key", "host", "domain"), [
    ("microsoft", "apply.careers.microsoft.com", "microsoft.com"),
    ("nvidia", "nvidia.eightfold.ai", "nvidia.com"),
])
@pytest.mark.parametrize("number", ["JR123456", None])
def test_builtin_comparison_reuses_real_legacy_rows_without_cutover(old_database, monkeypatch, key, host, domain, number):
    from autoapply import careers, db, discover, employers
    from autoapply.models import Job

    def get(client, url, params):
        assert url.startswith("https://" + host + "/") and params["domain"] == domain
        if url.endswith("position_details"):
            return httpx.Response(200, json={"data": {"jobDescription": "Posting body"}})
        item = dict(id=123, displayJobId=number, positionUrl="/jobs/123?pid=123", name="Intern")
        return httpx.Response(200, json={"data": {"count": 1, "positions": [item]}})

    monkeypatch.setattr(bigtech, "_get", get)
    monkeypatch.setattr(bigtech.time, "sleep", lambda *_: None)
    employer = dict(id="original", name=bigtech.NAMES[key], kind="builtin", enabled=True, ref={"key": key},
                    url="https://" + host + "/careers")
    old, = employers.rows_for(employer, ["intern"], lambda *_: True)
    assert old["source_id"] == (number or "123")
    _seed_approved(old_database, old, employer)
    upgraded = _upgrade_twice(old)
    assert not upgraded["rediscover"]
    source, = careers.sources()
    assert source["ref"] == {"key": key} and employers.source_of(source) == (key, None)
    comparison = {**source, "ref": {"key": key, "host": host, "domain": domain}}
    new, = careers_readers.eightfold(comparison, ["intern"], lambda *_: True)
    assert new == old
    for row in [old, new, new]:
        result = discover.upsert([row], source=row["source"], listing=source)
        assert result == {"seen": 1, "new": 0, "back": 0, "offline": 0}
        _assert_approval(old)
    with db.session() as s:
        saved = s.query(Job).one()
        assert saved.career_evidence["origin"]["number"] == old["source_id"]
        assert saved.career_evidence["origin"]["site"] == source["site_id"]
    changed = {**new, "apply_url": new["apply_url"] + "&different=1"}
    discover.upsert([changed], source=key, listing=source)
    # the source moved the address after the approval: the row follows the source and the approval asks to be renewed
    _assert_approval({**old, "apply_url": changed["apply_url"]}, pending="target")
    assert careers.sources()[0]["ref"] == {"key": key}


@pytest.mark.parametrize("mismatch", [{"key": "nvidia"}, {"host": "demo.test"}, {"domain": "demo.test"}])
def test_other_eightfold_tenants_cannot_claim_a_builtin_identity(monkeypatch, mismatch):
    ref = {"key": "microsoft", "host": "apply.careers.microsoft.com", "domain": "microsoft.com", **mismatch}
    monkeypatch.setattr(bigtech, "_get", lambda *a, **kw: pytest.fail("Must fail before reading any site"))
    with pytest.raises(ValueError):
        list(careers_readers.eightfold({"kind": "builtin", "ref": ref}, ["intern"], lambda *_: True))


def test_the_batch_table_of_an_earlier_build_is_folded_into_its_tasks(app_env):
    """What a batch asked for and what came of it is on its task afterwards, and a notice that named the batch names the
    task. The table stays for the build before - an update that is switched back reads its work from it - without what
    the batches found; a batch that build has moved on since is folded again. Of an employer unfollowed before the
    fold, nothing that was read is brought back."""
    from sqlalchemy import inspect, text
    from autoapply import careers, db
    from autoapply.models import CareerFollow, Notification, Task

    with db.session() as s:
        s.add(CareerFollow(employer="acme", generation="gen", revision="rev", sites=[{"id": "site-1"}]))
        left = Task(kind="careers", ref="career:left:one", status="done", payload={"operation": "preview"})
        s.add(left)
        s.flush()
        left_id = left.id
        s.execute(text("CREATE TABLE career_batches (id INTEGER PRIMARY KEY, generation VARCHAR, revision VARCHAR, operation VARCHAR, "
                       "request_id VARCHAR, site_id VARCHAR, task_id INTEGER, status VARCHAR, results JSON, created_at DATETIME)"))
        done = Task(kind="careers", ref="career:gen:one", status="done", payload={"operation": "preview"}, result={"status": "partial"})
        waiting = Task(kind="careers", ref="career:gen:two", payload={"operation": "rediscover"})
        s.add_all([done, waiting])
        s.flush()
        s.execute(text("INSERT INTO career_batches VALUES (41,'gen','rev','preview','client-a','site-1',:t,'partial',:r,'2026-12-01')"),
                  {"t": done.id, "r": '[{"site_id": "site-1", "outcome": "matched", "count": 3}]'})
        s.execute(text("INSERT INTO career_batches VALUES (42,'gen','rev','rediscover','auto',NULL,:t,'queued','[]','2026-12-01')"), {"t": waiting.id})
        s.add(Notification(category="task_result", text="#41", ref="career:gen:rev:key:41"))
        # (a batch whose number is another batch's task's number: each notice is renamed once)
        other = Task(kind="careers", ref="career:gen:three", status="done", payload={"operation": "preview"})
        s.add(other)
        s.flush()
        s.execute(text("INSERT INTO career_batches VALUES (:b,'gen','rev','preview','client-b',NULL,:t,'succeeded','[]','2026-12-02')"),
                  {"b": done.id, "t": other.id})
        s.add(Notification(category="task_result", text="#x", ref=f"career:gen:rev:key:{done.id}"))
        s.execute(text("INSERT INTO career_batches VALUES (900,'left','rev','preview','client-c','site-9',:t,'succeeded',:r,'2026-12-02')"),
                  {"t": left_id, "r": '[{"site_id": "site-9", "outcome": "matched", "count": 2, "samples": [{"title": "Intern"}]}]'})
        ids, crossed = (done.id, waiting.id), other.id
    assert careers.fold_batches() == 4 and careers.fold_batches() == 0
    with db.session() as s:
        first, second = (careers.Batch(s.get(Task, i)) for i in ids)
        assert (first.operation, first.revision, first.request_id, first.site_id, first.status) == ("preview", "rev", "client-a", "site-1", "partial")
        assert first.results[0]["count"] == 3
        assert (second.operation, second.request_id, second.status) == ("rediscover", "auto", "queued")
        assert sorted(n.ref for n in s.query(Notification)) == sorted([f"career:gen:rev:key:{ids[0]}", f"career:gen:rev:key:{crossed}"])
        assert careers.Batch(s.get(Task, left_id)).results == []
        assert "career_batches" in inspect(s.connection()).get_table_names()
        assert {r for (r,) in s.execute(text("SELECT results FROM career_batches"))} == {"[]"}
        # the build before, back after an update that was switched off, works the waiting batch
        s.execute(text("UPDATE career_batches SET status='succeeded' WHERE id=42"))
    careers._FOLDED = False
    assert careers.fold_batches() == 1
    with db.session() as s:
        assert careers.Batch(s.get(Task, ids[1])).status == "succeeded"
        assert sorted(n.ref for n in s.query(Notification)) == sorted([f"career:gen:rev:key:{ids[0]}", f"career:gen:rev:key:{crossed}"])


def test_the_fold_waits_for_a_worker_of_the_build_before(app_env):
    """An update starts the new program while the old one finishes its task: that task reads and writes its batch in
    the table. The table stays until it is done; a task of this build does not hold the fold back."""
    from sqlalchemy import inspect, text
    from autoapply import careers, db
    from autoapply.models import Task

    with db.session() as s:
        s.execute(text("CREATE TABLE career_batches (id INTEGER PRIMARY KEY, generation VARCHAR, revision VARCHAR, operation VARCHAR, "
                       "request_id VARCHAR, site_id VARCHAR, task_id INTEGER, status VARCHAR, results JSON, created_at DATETIME)"))
        old = Task(kind="careers", ref="career:gen:one", status="running", payload={"operation": "preview"})
        new = Task(kind="careers", ref="career:gen:two", status="running", payload={"operation": "preview", "revision": "rev"})
        s.add_all([old, new])
        s.flush()
        s.execute(text("INSERT INTO career_batches VALUES (7,'gen','rev','preview','auto',NULL,:t,'running','[]','2026-12-01')"), {"t": old.id})
        old_id = old.id
    careers._FOLDED = False
    assert careers.fold_batches() == 0 and not careers._FOLDED
    with db.session() as s:
        assert "career_batches" in inspect(s.connection()).get_table_names()
        s.get(Task, old_id).status = "done"
    assert careers.fold_batches() == 1 and careers._FOLDED
