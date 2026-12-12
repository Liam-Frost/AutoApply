from autoapply import careers, db, employers
from autoapply.models import Job, Task


def test_same_name_and_numbers_across_boards_are_not_enough():
    a = Job(source="lever", source_id="42", company="Demo", tenant="alpha", apply_url="https://demo.test/jobs/42?role=1")
    b = Job(source="ashby", source_id="42", company="Demo", tenant="beta", apply_url="https://demo.test/jobs/42?role=2")
    assert not careers.same_posting(a, b)
    b.apply_url = a.apply_url
    assert careers.same_posting(a, b)
    a.term, b.term = "Fall", "Winter"
    assert not careers.same_posting(a, b)


def test_disabled_source_is_only_upgraded_after_resume(app_env):
    employers.save([{"name": "Demo", "id": "example", "url": "https://demo.test/jobs",
                     "kind": "page", "ref": {}, "enabled": False}])
    assert not careers.sources()
    assert not careers.listing()[0]["rediscover"]
    employers.update("example", enabled=True)
    careers.listing()
    careers.listing()
    with db.session() as s:
        assert s.query(Task).filter_by(kind="careers").count() == 1


def test_disabling_during_upgrade_resumes_once_without_reusing_task(app_env):
    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    old = e["rediscover"]["task_id"]
    employers.update(e["id"], enabled=False)
    assert careers.execute(old)["status"] == "superseded"
    employers.update(e["id"], enabled=True)
    current = careers.listing()[0]["rediscover"]
    assert current["task_id"] != old and current["status"] == "queued"
    assert careers.listing()[0]["rediscover"] == current


def test_pair_snapshot_and_independent_manual_decision(app_env):
    from autoapply import careers_review, discover
    import pytest

    with db.session() as s:
        a, b = [Job(source=source, source_id="team:123", company="Demo", title="Intern",
                    apply_url=f"https://demo.test/jobs/{source}") for source in ("greenhouse", "lever")]
        s.add_all([a, b])
        s.flush()
        ids = a.id, b.id
    discover.link_duplicates()
    with db.session() as s:
        revision = careers_review.describe(s, s.get(Job, ids[0]))["possible_duplicates"][0]["pair_revision"]
        s.get(Job, ids[1]).title = "Intern 2"
    with pytest.raises(careers.Conflict):
        careers_review.decide(*ids, revision, "same")
    with db.session() as s:
        revision = careers_review.describe(s, s.get(Job, ids[0]))["possible_duplicates"][0]["pair_revision"]
    assert careers_review.decide(*ids, revision, "different")["decision"] == "different"
    with pytest.raises(careers.Conflict):
        careers_review.decide(*reversed(ids), revision, "same")


def test_workday_same_host_two_boards_keep_ids_and_stale_scan_cannot_write(app_env):
    from autoapply import discover, careers_review
    from autoapply.models import now

    host = "demo.wd1.myworkdayjobs.com"
    for board in ("Students", "General"):
        employers.add("Demo", f"https://{host}/{board}")
    first, second = careers.sources()
    old = now()

    def scan(entry, title="Intern"):
        source, scope = employers.source_of(entry)
        row = {"source_id": "demo:JR-42", "company": "Demo", "title": title, "tenant": scope,
               "apply_url": f"https://{host}/{entry['ref']['site']}/job/Intern_JR-42"}
        return discover.upsert([row], source=source, scope=scope, listing=entry)

    for entry in (first, second):
        assert scan(entry)["new"] == 1
        assert scan(entry)["new"] == 0
    assert discover.link_duplicates() == 0
    scan({**first, "_observed_at": old}, "Obsolete")
    with db.session() as s:
        a, b = s.query(Job).order_by(Job.id)
        assert a.title == b.title == "Intern" and a.source_id != b.source_id
        assert not careers.same_posting(a, b)
        assert "origin" not in careers_review.describe(s, a)["evidence"]
        ids = a.id, b.id
    assert not careers.blocked(ids[0])
    employers.update(first["id"], enabled=False)
    assert careers.blocked(ids[0]) and not careers.blocked(ids[1])
    assert scan(first, "Disabled")["seen"] == 0
    employers.remove(first["id"])
    employers.add("Demo", first["url"])
    assert careers.blocked(ids[0])
    assert scan(first, "Previous generation")["seen"] == 0
    with db.session() as s:
        assert s.get(Job, ids[0]).title == "Intern"


def test_same_number_within_verified_employer_preserves_original_approval(app_env):
    from autoapply import discover
    from autoapply.models import Application, Draft

    first = employers.add("Demo", "https://demo.wd1.myworkdayjobs.com/Students")
    from autoapply.models import CareerFollow

    with db.session() as s:
        f = s.get(CareerFollow, first["id"])
        pages = ["https://demo.wd1.myworkdayjobs.com/" + site for site in ("Students", "General")]
        f.sites = [*f.sites, *(careers._site(url, "verified", employers.detect(url)) for url in pages)]
    original, alternate = careers.sources()
    for entry in (original, alternate):
        discover.upsert([{"source_id": "demo:JR-42", "company": "Demo", "title": "Intern",
                          "apply_url": entry["url"] + "/job/Intern_JR-42"}],
                        source="workday", scope="demo.wd1", listing=entry)
    with db.session() as s:
        a, b = s.query(Job).order_by(Job.id)
        b.title, b.edited = "My correction", {"title": "Intern"}
        app = Application(job_id=b.id, status="draft_ready")
        s.add(app)
        s.flush()
        s.add(Draft(application_id=app.id, review_status="approved"))
        ids = a.id, b.id, app.id
        target = b.apply_url
    assert discover.link_duplicates() == 1
    discover.upsert([{"source_id": "demo:JR-42", "company": "Demo", "title": "Changed",
                      "apply_url": alternate["url"] + "/job/Different_JR-42"}],
                    source="workday", scope="demo.wd1", listing=alternate)
    with db.session() as s:
        a, b = s.get(Job, ids[0]), s.get(Job, ids[1])
        assert a.duplicate_of == b.id and not a.application
        assert b.application.id == ids[2] and b.application.drafts[0].review_status == "approved"
        assert b.title == "My correction" and b.apply_url == target and b.career_pending == "target"
    assert careers.blocked(ids[1])


def test_three_records_pair_decisions_are_independent_and_dual_applications_survive(app_env):
    from autoapply import careers_review, discover
    from autoapply.models import Application

    with db.session() as s:
        rows = [Job(source=source, source_id="team:42", title="Intern", company="Demo",
                    apply_url=f"https://demo.test/jobs/{source}") for source in ("ashby", "lever", "greenhouse")]
        s.add_all(rows)
        s.flush()
        a, b, c = (x.id for x in rows)
        s.add_all([Application(job_id=jid, status="draft_ready") for jid in (a, b)])
    assert discover.link_duplicates() == 0

    def resolve(jid, other, decision):
        with db.session() as s:
            pairs = careers_review.describe(s, s.get(Job, jid))["possible_duplicates"]
            version = next(p["pair_revision"] for p in pairs if p["other_job_id"] == other)
        return careers_review.decide(jid, other, version, decision)["review_blocked"]

    assert resolve(c, a, "different")
    assert not resolve(c, b, "different")
    assert resolve(a, b, "same")
    discover.link_duplicates()
    assert careers.blocked(a) and careers.blocked(b) and not careers.blocked(c)
    with db.session() as s:
        assert s.query(Application).count() == 2
        assert all(j.duplicate_of is None for j in s.query(Job))


def test_same_copy_two_queued_postings_reserve_only_one_application(app_env, monkeypatch):
    import pytest
    from autoapply import discover
    from autoapply.agent import work
    from autoapply.models import Application

    with db.session() as s:
        rows = [Job(source="demo", source_id=str(i), company="Demo", title="Developer", location="Remote",
                    jd_text="Demo description " * 35, status="queued", online=1,
                    apply_url=f"https://demo.test/jobs/{i}") for i in (101, 102)]
        s.add_all(rows)
        s.flush()
        first, second = (row.id for row in rows)
    assert discover.link_duplicates() == 0
    monkeypatch.setattr(work, "folder_of", lambda _: pytest.fail("stop after reservation"))
    with pytest.raises(pytest.fail.Exception, match="stop after reservation"):
        work.work(first)
    assert "skipped" in work.work(second)
    with db.session() as s:
        assert s.query(Application).one().job_id == first
        assert s.get(Job, second).career_pending == "duplicate"


def test_edit_and_restore_target_never_reuse_approval(app_env):
    from autoapply.api import main
    from autoapply.models import Application

    with db.session() as s:
        job = Job(source="page", source_id="demo", apply_url="https://demo.test/jobs/1", online=1)
        s.add(job)
        s.flush()
        jid = job.id
        s.add(Application(job_id=jid, status="recon"))
    for body in ({"apply_url": "https://demo.test/jobs/2"}, {"use_source": ["apply_url"]}):
        main.patch_job(jid, body)
        assert careers.blocked(jid)
        with db.session() as s:
            assert s.get(Job, jid).career_pending == "target"
            s.get(Job, jid).career_pending = None


def test_legacy_unfollow_never_reactivates_queued_posting(app_env):
    from autoapply import careers_review

    legacy = {"name": "Demo", "kind": "page", "id": "demo", "enabled": True,
              "ref": {}, "url": "https://demo.test/jobs"}
    employers.save([legacy])
    with db.session() as s:
        job = Job(source="page", tenant="demo", source_id="a", status="queued",
                  apply_url="https://demo.test/jobs/1")
        s.add(job)
        s.flush()
        jid = job.id
    employers.update("demo", enabled=False)
    assert careers.blocked(jid)
    employers.remove("demo")
    assert careers.blocked(jid)
    employers.save([legacy])
    careers.listing()
    with db.session() as s:
        job = s.get(Job, jid)
        assert careers_review.blocked(s, job)
        assert careers_review.blocked_ids(s, [job]) == {jid}


def test_legacy_embed_corrected_in_place_and_upgrade_stays_idempotent(app_env):
    employers.save([dict(id="legacy", name="Demo", enabled=True, kind="greenhouse",
                         url="https://boards.greenhouse.io/embed/job_board?for=demo", ref={"board": "job_board"})])
    for _ in range(2):
        careers.listing()
        entry, = careers.sources()
        assert entry["id"] == "legacy" and entry["ref"]["board"] == "demo"
        assert employers.listing()[0]["ref"] == {"board": "demo"}


def test_workday_number_conflict_on_two_independent_follows_needs_review(app_env):
    from autoapply import discover, careers_review
    from autoapply.models import Application

    for site in ("Students", "General"):
        employers.add("Demo", "https://demo.wd1.myworkdayjobs.com/" + site)
    for entry in careers.sources():
        discover.upsert([{"source_id": "demo:JR-42", "company": "Demo", "title": "Intern",
                          "apply_url": entry["url"] + "/job/Intern_JR-42"}],
                        source="workday", scope="demo.wd1", listing=entry)
    assert discover.link_duplicates() == 0
    with db.session() as s:
        a, b = s.query(Job).order_by(Job.id)
        assert careers_review.possible(a) == {b.id}
        assert careers_review.possible(b) == {a.id}
        s.add(Application(job_id=a.id, status="submitted"))
        jid = b.id
    assert careers.blocked(jid)


def test_other_follow_change_does_not_cancel_review_and_only_original_target_can_recover(app_env, monkeypatch):
    from autoapply import careers_review
    from autoapply.api import main
    from autoapply.models import Application

    original = "https://demo.test/jobs/1"
    demo = employers.add("Demo", "https://demo.test/jobs")
    other = employers.add("Other", "https://other.test/jobs")
    with db.session() as s:
        job = Job(source="page", tenant=demo["id"], source_id="a", apply_url=original)
        s.add(job)
        s.flush()
        jid = job.id
        s.add(Application(job_id=jid, status="recon"))
    monkeypatch.setattr(careers_review, "check", lambda _: "open")
    for index, body in enumerate(({"apply_url": "https://demo.test/jobs/2"}, {"use_source": ["apply_url"]})):
        main.patch_job(jid, body)
        with db.session() as s:
            rev = careers_review.describe(s, s.get(Job, jid))["revision"]
        task_id = careers_review.enqueue(jid, rev, str(index))["task_id"]
        employers.update(other["id"], enabled=bool(index))
        with db.session() as s:
            task = s.get(Task, task_id)
        assert careers_review.execute(task)["status"] == "succeeded"
        assert careers.blocked(jid) == (index == 0)


def test_alternate_only_online_blocks_list_detail_and_retains_last_known_open(app_env):
    from autoapply.api import main

    with db.session() as s:
        job = Job(source="page", tenant="demo", source_id="one", title="Intern", company="Demo",
                  apply_url="https://demo.test/jobs/1", career_evidence={"inactive_target": True}, online=1)
        s.add(job)
        s.flush()
        jid = job.id
    for item in (main.get_job(jid), next(a for a in main.list_jobs()["jobs"] if a["id"] == jid)):
        assert item["online"] and item["review_blocked"] and item["availability"] == "pending"
        assert item["reason"] == "unavailable"


def test_counts_exclude_unverified_targets_and_separate_boards(app_env):
    from autoapply.api import main

    db.set_setting("employers.migrated", True)
    main.add_contact({"company": "Demo", "name": "Test"})
    for site in ("Students", "General"):
        employers.add("Demo", "https://demo.wd1.myworkdayjobs.com/" + site)
    with db.session() as s:
        for site in ("Students", "General"):
            s.add(Job(source="workday", tenant="demo.wd1", source_id=site, company="Demo",
                      apply_url=f"https://demo.wd1.myworkdayjobs.com/{site}/job/Intern_JR-1",
                      career_evidence={"inactive_target": site == "Students"}, online=1))
    assert main.list_contacts()[0]["open_jobs"] == 1
    counts = {e["ref"]["site"]: e["open_jobs"] for e in main.list_employers()["employers"]}
    assert counts == {"Students": 0, "General": 1}


def test_archiving_an_application_does_not_allow_reapplying_on_another_board(app_env):
    from autoapply import careers_review, discover
    from autoapply.models import Application, now

    for site in ("Students", "General"):
        employers.add("Demo", "https://demo.wd1.myworkdayjobs.com/" + site)
    for index, entry in enumerate(careers.sources()):
        discover.upsert([{"source_id": "demo:JR-42", "company": "Demo", "title": "Intern",
                          "apply_url": entry["url"] + "/job/Intern_JR-42"}],
                        source="workday", scope="demo.wd1", listing=entry)
        if index == 0:
            with db.session() as s:
                first = s.query(Job).one()
                first.archived_at = now()
                s.add(Application(job_id=first.id, status="submitted"))
    assert discover.link_duplicates() == 0
    with db.session() as s:
        old, new = s.query(Job).order_by(Job.id)
        assert old.archived_at and old.application.status == "submitted"
        assert not new.archived_at and not new.duplicate_of and not new.application
        assert careers_review.possible(new) == {old.id} and careers_review.blocked(s, new)


def test_unconfirmed_and_rejected_links_never_claim_legacy_job(app_env):
    from autoapply import careers_review
    from autoapply.models import CareerFollow

    entry = employers.add("Demo", "https://demo.test/jobs")
    for reason in ("confirm", "rejected"):
        with db.session() as s:
            f = s.get(CareerFollow, entry["id"])
            url = "https://jobs.lever.co/other"
            f.sites = [f.sites[0], careers._site(url, reason, employers.detect(url))]
            if reason == "confirm":
                s.add(Job(source="lever", tenant="other", source_id="other:1", apply_url=url + "/1"))
            j = s.query(Job).one()
            assert not careers_review.blocked(s, j)
            assert not careers_review.blocked_ids(s, [j])
    employers.remove(entry["id"])
    with db.session() as s:
        j = s.query(Job).one()
        assert not (j.career_evidence or {}).get("origin")
