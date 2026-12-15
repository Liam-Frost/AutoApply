import pytest

from autoapply import careers, db, discover
from autoapply.models import Job, now
from datetime import timedelta


def test_equal_conflict_and_older_completion_do_not_replace_last_known_result(app_env):
    j = Job(source="page", source_id="x", online=1)
    careers.observe(j, "a", "closed", "2026-12-05")
    careers.observe(j, "b", "open", "2026-12-05")
    assert j.online and j.career_pending == "conflict"
    careers.observe(j, "a", "closed", "2026-12-04")
    assert j.online and j.career_pending == "conflict"
    careers.observe(j, "b", "closed", "2026-12-06")
    assert not j.online and not j.career_pending


@pytest.mark.parametrize("order", [("closed", "open"), ("open", "closed")])
@pytest.mark.parametrize(("online", "status"), [(1, "scored"), (0, "offline")])
def test_a_conflict_restores_the_status_with_the_availability(app_env, order, online, status):
    """Two entries of one employer disagree in one round: the posting is as it was before the round - available and
    grouped alike - whichever entry was read first."""
    j = Job(source="page", source_id="x", online=online, status=status, score=8.0)
    for site, state in zip("ab", order):
        careers.observe(j, site, state, "2026-12-05")
    assert (j.online, j.status, j.career_pending) == (online, status, "conflict")


def _approved(jid):
    """An application approved by the applicant, with its manifest, for the posting as it is now."""
    from autoapply import delivery_review
    from autoapply.models import Application, Draft

    db.set_setting("submit.policy", "approve")
    with db.session() as s:
        app = Application(job_id=jid, status="approved")
        s.add(app)
        s.flush()
        draft = Draft(application_id=app.id, review_status="approved")
        s.add(draft)
        s.flush()
        delivery_review.review(s, delivery_review.record(s, draft), "approved")
        return app.id


def _reapprove(app_id):
    from autoapply import delivery_review
    from autoapply.models import Application, Draft

    with db.session() as s:
        app = s.get(Application, app_id)
        draft = Draft(application_id=app_id, version=len(app.drafts) + 1, review_status="approved")
        s.add(draft)
        s.flush()
        delivery_review.review(s, delivery_review.record(s, draft), "approved")


def _mode_of_next_run(monkeypatch, jid):
    """The mode the next run of this posting gets, without opening a browser (stops at the reservation)."""
    from autoapply.agent import work

    modes = []

    def claim(s, app, task, mode):
        modes.append(mode)
        return False

    monkeypatch.setattr(work.recovery, "claim", claim)
    result = work.work(jid)
    return modes[0] if modes else result


def _listing(site="site"):
    return {"id": site}


def _missing(jid, days=8):
    with db.session() as s:
        s.get(Job, jid).missed_since = now() - timedelta(days=days)
    return discover.upsert([], source="page", scope="site", complete=False, stale_days=5, listing=_listing())


def _failed_recheck(jid, monkeypatch, state="unknown"):
    from autoapply import careers_review
    from autoapply.models import Task

    monkeypatch.setattr(careers_review, "check", lambda url: state)
    monkeypatch.setattr(careers_review, "_permitted", lambda job, allowed: True)
    with db.session() as s:
        rev = careers_review.describe(s, s.get(Job, jid))["revision"]
    tid = careers_review.enqueue(jid, rev, f"check-{rev}")["task_id"]
    with db.session() as s:
        task = s.get(Task, tid)
        status = careers_review.execute(task)["status"]
        task.status = "done"      # (what the worker does after the handler)
        return status


def test_absence_pends_then_follows_the_absence_rule_after_bounded_rechecks(app_env, monkeypatch):
    from autoapply import careers_review

    with db.session() as s:
        j = Job(source="page", tenant="site", source_id="x", online=1, status="new",
                apply_url="https://demo.test/jobs/1")
        s.add(j)
        s.flush()
        jid = j.id
    assert _missing(jid)["offline"] == 0
    with db.session() as s:
        j = s.get(Job, jid)
        assert j.online and j.career_pending == "unavailable" and not j.archived_at
    for n in range(careers_review.RECHECKS):
        assert _failed_recheck(jid, monkeypatch) == "failed"
        with db.session() as s:
            j = s.get(Job, jid)
            # a check without an answer changes nothing but its own count
            assert j.online and j.career_pending == "unavailable" and j.career_evidence["rechecks"] == n + 1
        if n < careers_review.RECHECKS - 1:
            assert _missing(jid)["offline"] == 0
    careers_review.schedule_due()
    with db.session() as s:
        from autoapply.models import Task
        assert not s.query(Task).filter_by(kind="career_recheck", status="queued").count()
    assert _missing(jid)["offline"] == 1
    with db.session() as s:
        j = s.get(Job, jid)
        assert not j.online and j.status == "offline" and not j.career_pending
    # the listing shows it again: it was offline only because it was missing
    row = {"source_id": "x", "title": "Intern", "company": "Demo", "apply_url": "https://demo.test/jobs/1"}
    assert discover.upsert([row], source="page", scope="site", complete=False, stale_days=5, listing=_listing())["back"] == 1
    with db.session() as s:
        j = s.get(Job, jid)
        assert j.online and j.status == "new" and not j.career_pending and "absent_since" not in j.career_evidence


def test_open_detail_ends_absence_pending_and_listing_presence_clears_it(app_env, monkeypatch):
    with db.session() as s:
        for sid in ("a", "b"):
            s.add(Job(source="page", tenant="site", source_id=sid, online=1, status="new",
                      apply_url=f"https://demo.test/jobs/{sid}"))
        s.flush()
        a, b = (s.query(Job).filter_by(source_id=x).one().id for x in ("a", "b"))
    _missing(a)
    _missing(b)
    assert _failed_recheck(a, monkeypatch, "open") == "succeeded"
    rows = [{"source_id": "b", "title": "Intern", "apply_url": "https://demo.test/jobs/b"}]
    discover.upsert(rows, source="page", scope="site", complete=False, stale_days=5, listing={"id": "site", "partial": True})
    with db.session() as s:
        assert s.get(Job, b).career_pending == "unavailable"      # a partial reading is no evidence
    discover.upsert(rows, source="page", scope="site", complete=False, stale_days=5, listing=_listing())
    with db.session() as s:
        for jid in (a, b):
            j = s.get(Job, jid)
            assert j.online and not j.career_pending


def test_unknown_recheck_of_an_open_posting_changes_nothing(app_env, monkeypatch):
    with db.session() as s:
        j = Job(source="page", source_id="x", online=1, status="scored", score=8.0,
                apply_url="https://demo.test/jobs/1", career_evidence={"verified": "2026-01-01"})
        s.add(j)
        s.flush()
        jid = j.id
    assert _failed_recheck(jid, monkeypatch) == "failed"
    with db.session() as s:
        j = s.get(Job, jid)
        assert j.online and j.status == "scored" and not j.career_pending
        assert j.career_evidence["verified"] == "2026-01-01" and "inactive_target" not in j.career_evidence


def test_closed_posting_shown_again_is_checked_a_bounded_number_of_times(app_env, monkeypatch):
    from autoapply import careers_review

    with db.session() as s:
        j = Job(source="page", tenant="site", source_id="x", online=1, status="new", apply_url="https://demo.test/jobs/1")
        careers.observe(j, "site", "closed", "2026-12-01")
        s.add(j)
        s.flush()
        jid = j.id
        assert not j.online and j.status == "offline"
    row = {"source_id": "x", "title": "Intern", "apply_url": "https://demo.test/jobs/1"}

    def scan():
        return discover.upsert([row], source="page", scope="site", complete=False, stale_days=5, listing=_listing())

    assert scan()["back"] == 0
    with db.session() as s:
        assert s.get(Job, jid).career_pending == "unavailable"
    for _ in range(careers_review.RECHECKS):
        _failed_recheck(jid, monkeypatch)
    with db.session() as s:
        j = s.get(Job, jid)
        # the previous conclusion stands and the hint ends
        assert not j.online and not j.career_pending
    scan()
    with db.session() as s:
        assert not s.get(Job, jid).career_pending       # not asked again until a new conclusion
    assert _failed_recheck(jid, monkeypatch, "open") == "succeeded"
    with db.session() as s:
        j = s.get(Job, jid)
        assert j.online and j.status == "new" and not j.career_pending


def test_applicant_clears_a_pending_state_by_hand(app_env):
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    client = TestClient(app)
    with db.session() as s:
        j = Job(source="lever", source_id="demo:1", title="Intern", company="Demo", online=1,
                apply_url="https://jobs.lever.co/demo/1", career_pending="conflict")
        s.add(j)
        s.flush()
        path = f"/api/jobs/{j.id}"
    rev = client.get(path).json()["revision"]
    assert client.post(path + "/clear-pending", json={"revision": "old"}).status_code == 409
    assert client.post(path + "/clear-pending", json={"revision": rev, "x": 1}).status_code == 422
    assert client.post(path + "/clear-pending", json={"revision": rev}).status_code == 200
    job = client.get(path).json()
    assert not job["pending"] and job["reason"] is None and job["availability"] == "open"


def test_manual_check_replays_and_disallows_target_override(app_env, monkeypatch):
    from fastapi.testclient import TestClient
    from autoapply import careers_review, employers
    from autoapply.api.main import app
    from autoapply.models import Task

    client = TestClient(app)
    employers.add("Demo", "https://jobs.lever.co/demo")
    with db.session() as s:
        j = Job(source="lever", source_id="demo:1", title="Intern", company="Demo",
                apply_url="https://jobs.lever.co/demo/1", career_pending="unavailable")
        s.add(j)
        s.flush()
        path = f"/api/jobs/{j.id}"
    rev = client.get(path).json()["revision"]
    data = {"revision": rev, "request_id": "check"}
    assert client.post(path + "/recheck", json={**data, "target": "https://other.test"}).status_code == 422
    t = client.post(path + "/recheck", json=data)
    assert t.status_code == 202 and client.post(path + "/recheck", json=data).json() == t.json()
    monkeypatch.setattr(careers_review, "check", lambda url: "open")
    with db.session() as s:
        assert careers_review.execute(s.get(Task, t.json()["task_id"]))["status"] == "succeeded"
    job = client.get(path).json()
    assert job["availability"] == "open" and not job["pending"]
    assert job["career_evidence"]["verified"] and "review_blocked" not in job
    assert client.post(path + "/recheck", json={**data, "request_id": "another"}).status_code == 409


def test_pending_posting_is_still_applied_to_and_its_deadline_keeps_its_link(app_env):
    import pytest
    from datetime import date
    from autoapply import agenda
    from autoapply.agent import work
    from autoapply.models import Application

    with db.session() as s:
        j = Job(source="page", source_id="pending", title="Intern", company="Demo",
                deadline="2027-02-01", online=0, career_pending="conflict", apply_url="https://demo.test/jobs/7")
        s.add(j)
        s.flush()
        jid = j.id
    event, = agenda.items(date(2027, 2, 1), date(2027, 2, 2), kinds=("deadline",))
    assert "Intern" in event["title"] and event["note"] and event["link"] == "https://demo.test/jobs/7"
    with pytest.MonkeyPatch.context() as m:
        m.setattr(work, "folder_of", lambda _: pytest.fail("reserved"))
        with pytest.raises(pytest.fail.Exception, match="reserved"):
            work.work(jid)
    with db.session() as s:
        assert s.query(Application).one().job_id == jid
        assert s.get(Job, jid).career_pending == "conflict"


def test_pending_and_possible_duplicates_are_scored_and_drafted(app_env, monkeypatch):
    from autoapply import consents, scoring
    from autoapply.models import Task

    with db.session() as s:
        rows = [Job(source="page", source_id=str(i), title="Intern", company="Demo", online=1, status="scored",
                    score=9.0, apply_url=f"https://demo.test/jobs/{i}", jd_text="text " * 60) for i in range(3)]
        rows[0].career_pending = "unavailable"
        s.add_all(rows)
        s.flush()
        rows[1].career_pairs = {str(rows[2].id): "possible"}
        rows[2].career_pairs = {str(rows[1].id): "possible"}
        ids = [r.id for r in rows]
        s.add(Job(source="page", source_id="new", title="Intern", company="Demo", online=1, status="new",
                  career_pending="unavailable", jd_text="text " * 60))
    monkeypatch.setattr(consents, "enabled", lambda *_: True)
    monkeypatch.setattr(scoring, "nobody_to_score_for", lambda **_: False)
    monkeypatch.setattr(scoring, "_applicant", lambda j: True)
    monkeypatch.setattr(scoring, "draft_line", lambda: lambda *_: 7.0)
    assert scoring._start_best(10) == 3
    with db.session() as s:
        assert {int(t.ref.split(":")[1]) for t in s.query(Task).filter_by(kind="apply")} == set(ids)
        assert scoring.unscored_count() == 1


def test_secondary_detail_recheck_obsolete_after_change_and_no_target_transfer(app_env, monkeypatch):
    from autoapply import careers_review, employers
    from autoapply.models import Task

    employers.add("Demo", "https://demo.test/jobs")
    url = "https://demo.test/jobs/"
    with db.session() as s:
        j = Job(source="page", source_id="a", title="Intern", company="Demo", apply_url=url + "123",
                career_pending="unavailable")
        s.add(j)
        s.flush()
        other = Job(source="page", source_id="b", apply_url=url + "456", duplicate_of=j.id)
        s.add(other)
        s.flush()
        jid, oid = j.id, other.id

    def request(key):
        with db.session() as s:
            rev = careers_review.describe(s, s.get(Job, jid))["revision"]
        tid = careers_review.enqueue(jid, rev, key)["task_id"]
        with db.session() as s:
            return s.get(Task, tid)

    def changed(_):
        with db.session() as s:
            s.get(Job, oid).apply_url = url + "789"
        return "closed"

    monkeypatch.setattr(careers_review, "check", changed)
    assert careers_review.execute(request("old"))["status"] == "superseded"
    with db.session() as s:
        assert s.get(Job, jid).online and s.get(Job, jid).career_pending == "unavailable"
    monkeypatch.setattr(careers_review, "check", lambda link: "open" if link == url + "789" else "unknown")
    assert careers_review.execute(request("new"))["status"] == "succeeded"
    with db.session() as s:
        j = s.get(Job, jid)
        # the other listing's open page is evidence for the posting, never a new address for it
        assert j.online and not j.career_pending and j.apply_url == url + "123"
        assert "inactive_target" not in j.career_evidence


def test_due_checks_rotate_past_active_tasks_keep_original_time_and_stop_at_the_limit(app_env, monkeypatch):
    from autoapply import careers_review
    from autoapply.models import Task

    with db.session() as s:
        for i in range(3):
            j = Job(source="page", source_id=str(i), apply_url=f"https://demo.test/jobs/{i}", career_pending="unavailable")
            careers.observe(j, "one", "open", "2026-01-01")
            j.career_pending = "unavailable"
            careers.observe(j, "one", "unknown", "2026-02-01")
            s.add(j)
    for _ in range(4):
        careers_review.schedule_due(limit=1)
    with db.session() as s:
        assert s.query(Task).filter_by(kind="career_recheck").count() == 3
        assert all(j.online and j.career_evidence["verified"] == "2026-01-01" for j in s.query(Job))
        ids = [t.id for t in s.query(Task).filter_by(kind="career_recheck")]
    monkeypatch.setattr(careers_review, "check", lambda url: "unknown")
    for _ in range(careers_review.RECHECKS):
        for tid in ids:
            with db.session() as s:
                careers_review.execute(s.get(Task, tid))
            with db.session() as s:
                s.get(Task, tid).status = "done"
        careers_review.schedule_due()
        with db.session() as s:
            ids = [t.id for t in s.query(Task).filter_by(kind="career_recheck", status="queued")]
    assert not ids
    with db.session() as s:
        assert all(j.online and j.career_evidence["rechecks"] == careers_review.RECHECKS for j in s.query(Job))


def test_pending_state_change_does_not_interrupt_a_running_application(app_env, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from autoapply import llm, secrets
    from autoapply.agent.run import Desk

    monkeypatch.setattr(secrets, "get_password", lambda site: "")
    url = "https://demo.test/jobs/123"
    with db.session() as s:
        j = Job(source="page", source_id="demo", apply_url=url)
        s.add(j)
        s.flush()
        jid = j.id
    desk = Desk(tmp_path, SimpleNamespace(files={}, page=SimpleNamespace()), site="demo", mode="auto", job_id=jid)
    actions_done = []

    def steps(actions):
        for action in actions:
            actions_done.append(action)
            with db.session() as s:
                s.get(Job, jid).career_pending = "unavailable"

    steps_tool, click = desk.guard([llm.Tool("steps", "", {}, steps), llm.Tool("click", "", {}, lambda: actions_done.append("sent"))])
    steps_tool.fn(actions=["form", "send"])
    click.fn()
    desk.mail_out = lambda *args: actions_done.append("email") or {"sent": True}
    desk.email_application("recipient", "subject", "body")
    assert actions_done == ["form", "send", "sent", "email"]


def test_unknown_submission_on_pending_job_enters_original_verification_only(app_env, monkeypatch):
    import pytest
    from autoapply.agent import work
    from autoapply.models import Application, UNKNOWN

    with db.session() as s:
        job = Job(source="page", source_id="demo", career_pending="conflict", apply_url="https://demo.test/jobs/42")
        s.add(job)
        s.flush()
        jid = job.id
        s.add(Application(job_id=jid, status=UNKNOWN))
    modes = []

    def verify(*args, **kwargs):
        modes.append(kwargs["mode"])
        raise RuntimeError("end before browser")

    monkeypatch.setattr(work.run, "apply", verify)
    with pytest.raises(RuntimeError, match="end before browser"):
        work.work(jid, page=object())
    assert modes == ["verify"]
    with db.session() as s:
        assert s.get(Job, jid).application.status == UNKNOWN


def test_source_target_change_after_approval_is_a_note_and_sends_without_a_queue_loop(app_env, monkeypatch):
    from autoapply import chain, employers
    from autoapply.models import Task

    entry = employers.add("Demo", "https://jobs.lever.co/demo")
    from autoapply import careers
    source, = careers.sources()
    row = {"source_id": "demo:1", "title": "Intern", "company": "Demo", "tenant": "demo", "ats": "lever",
           "apply_url": "https://jobs.lever.co/demo/1"}
    discover.upsert([row], source="lever", scope="demo", listing=source)
    with db.session() as s:
        jid = s.query(Job).one().id
    app_id = _approved(jid)
    assert _mode_of_next_run(monkeypatch, jid) == "send"
    discover.upsert([{**row, "title": "Intern"}], source="lever", scope="demo", listing=source)
    with db.session() as s:
        assert not s.get(Job, jid).career_pending       # seen again unchanged: nothing to approve
    discover.upsert([{**row, "apply_url": "https://jobs.lever.co/demo/2"}], source="lever", scope="demo", listing=source)
    with db.session() as s:
        job = s.get(Job, jid)
        assert job.apply_url == "https://jobs.lever.co/demo/2" and job.career_pending == "target"
    # The changed address is a note beside the posting; it holds nothing up. Whether the approval still covers the
    # application is the approval's own business (delivery_review), not this note's.
    assert _mode_of_next_run(monkeypatch, jid) == "send"
    # what the chain queues for the approved application is worked, not skipped and queued again
    chain.mend(settled=jid)
    chain.mend(settled=jid)
    with db.session() as s:
        assert s.query(Task).filter_by(kind="apply", ref=f"job:{jid}", status="queued").count() <= 1
    assert _mode_of_next_run(monkeypatch, jid) == "send"
    _reapprove(app_id)
    assert _mode_of_next_run(monkeypatch, jid) == "send"
    with db.session() as s:
        assert not s.get(Job, jid).career_pending
    assert employers.listing()[0]["id"] == entry["id"]


def test_user_edit_of_the_address_is_no_source_change(app_env):
    from autoapply.api import main

    with db.session() as s:
        job = Job(source="lever", source_id="demo:1", tenant="demo", title="Intern", company="Demo", online=1,
                  apply_url="https://jobs.lever.co/demo/1")
        s.add(job)
        s.flush()
        jid = job.id
    _approved(jid)
    main.patch_job(jid, {"apply_url": "https://jobs.lever.co/demo/1/apply"})
    listing = {"id": "demo"}
    row = {"source_id": "demo:1", "title": "Intern (Summer)", "company": "Demo", "apply_url": "https://jobs.lever.co/demo/1"}
    for _ in range(2):
        discover.upsert([row], source="lever", scope="demo", listing=listing)
        with db.session() as s:
            job = s.get(Job, jid)
            # the source's value is compared with what the source said before, not with the applicant's edit
            assert job.apply_url == "https://jobs.lever.co/demo/1/apply" and not job.career_pending
            assert job.title == "Intern (Summer)" and job.edited == {"apply_url": "https://jobs.lever.co/demo/1"}
    discover.upsert([{**row, "apply_url": "https://jobs.lever.co/demo/9"}], source="lever", scope="demo", listing=listing)
    with db.session() as s:
        job = s.get(Job, jid)
        assert job.apply_url == "https://jobs.lever.co/demo/1/apply" and not job.career_pending
        assert job.edited == {"apply_url": "https://jobs.lever.co/demo/9"}


def test_same_public_form_preserves_both_applications_and_honors_pair_decision(app_env, monkeypatch):
    from autoapply import careers_review
    from autoapply.agent import work
    from autoapply.models import Application, Draft

    with db.session() as s:
        ids = []
        versions = []
        for source in ("page", "greenhouse", "manual"):
            j = Job(source=source, source_id=source, title="Intern", company="Demo",
                    apply_url=f"https://demo.test/jobs/{source}")
            s.add(j)
            s.flush()
            ids.append(j.id)
            app = Application(job_id=j.id, status="approved")
            s.add(app)
            s.flush()
            d = Draft(application_id=app.id, review_status="approved",
                      schema={"url": f"https://demo.test/apply?role=72&utm_source={source}#/team"})
            s.add(d)
            s.flush()
            versions.append((app.id, d.id))
    first, second, manual = ids
    assert work.same_forms(only=versions[1][0]) == []
    assert work.same_forms() == []
    with db.session() as s:
        a, b = s.get(Job, first), s.get(Job, second)
        assert careers_review.possible(a) == {second} and careers_review.possible(b) == {first}
        assert not a.career_pending and not b.career_pending and not s.get(Job, manual).career_pending
        revision = careers_review.describe(s, a)["possible_duplicates"][0]["pair_revision"]
    # only a hint: both are worked
    assert _mode_of_next_run(monkeypatch, first) == _mode_of_next_run(monkeypatch, second) == "prepare"
    careers_review.decide(first, second, revision, "different")
    assert work.same_forms() == []
    with db.session() as s:
        for jid, (aid, did) in zip(ids, versions):
            j = s.get(Job, jid)
            assert not j.duplicate_of and not j.career_pending and not careers_review.possible(j)
            assert j.application.id == aid and j.application.status == "approved"
            assert j.application.drafts[0].id == did and j.application.drafts[0].review_status == "approved"


def test_distinct_form_queries_and_fragment_routes_are_not_pair_evidence(app_env):
    from autoapply.agent import work
    from autoapply.models import Application, Draft

    with db.session() as s:
        for suffix in ("?team=1#/a", "?team=2#/a", "?team=2#/b"):
            job = Job(source="page", source_id=suffix, company="Demo", title="Intern")
            s.add(job)
            s.flush()
            app = Application(job_id=job.id, status="draft_ready")
            s.add(app)
            s.flush()
            s.add(Draft(application_id=app.id, schema={"url": "https://demo.test/apply" + suffix}))
    assert work.same_forms() == []
    with db.session() as s:
        assert all(not j.duplicate_of and not j.career_pairs and not j.career_pending for j in s.query(Job))
        assert s.query(Application).filter_by(status="draft_ready").count() == 3


def test_unanswered_press_on_an_employer_site_is_taken_up_again(app_env, monkeypatch):
    import json
    from autoapply.agent import work, run
    from autoapply.models import Application, Draft, Task

    from autoapply import delivery_review

    db.set_setting("submit.policy", "approve")
    with db.session() as s:
        job = Job(source="page", source_id="form", title="Intern", company="Demo", apply_url="https://demo.test/jobs/123")
        s.add(job)
        s.flush()
        jid = job.id
        app = Application(job_id=jid, status="approved")
        s.add(app)
        s.flush()
        draft = Draft(application_id=app.id, review_status="approved")
        s.add(draft)
        s.flush()
        delivery_review.review(s, delivery_review.record(s, draft), "approved")
    modes = []
    presses = []

    def simulate(page, posting, applicant, folder, *, mode, **kwargs):
        folder.mkdir(parents=True, exist_ok=True)
        modes.append(mode)
        events = [{"kind": "run", "mode": mode}]
        if mode == "send":
            presses.append(posting.url)
            events.extend([{"kind": "sending"}, {"kind": "tool", "tool": "click", "ok": True}])
            with db.session() as s:
                careers.observe(s.get(Job, jid), "original", "unknown", now().isoformat())
        outcome = "ready" if modes.count("verify") == 2 else "cannot"
        events.append({"kind": "report", "outcome": outcome})
        with (folder / "journal.jsonl").open("a", encoding="utf-8") as journal:
            for event in events:
                journal.write(json.dumps(event) + "\n")
        return run.Result(outcome=outcome, record={"summary": "Draft still on file" if outcome == "ready" else "No confirmation"})

    monkeypatch.setattr(run, "apply", simulate)
    # A press with no answer on a web form is taken up again, for an employer's site as for every source (resubmitting
    # a web application is fine); its outcome is not set to unknown.
    assert work.work(jid, page=object())["status"] == "pressed_no_answer"
    with db.session() as s:
        job = s.get(Job, jid)
        # a detail check without a conclusion changes nothing
        assert job.application.status == "approved" and job.career_pending is None
        assert job.application.drafts[0].review_status == "approved"
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert task.payload["job_id"] == jid and task.due_at is not None
        careers.observe(job, "original", "open", now().isoformat())
    assert work.work(jid, page=object())["status"] == "pressed_no_answer"
    assert modes == ["send", "send"]
    assert presses == ["https://demo.test/jobs/123"] * 2
    with db.session() as s:
        job = s.get(Job, jid)
        assert job.application.status == "approved" and not job.career_pending


def test_secondary_notices_and_submit_controls_never_prove_closure(monkeypatch):
    import httpx
    from autoapply import careers_review

    heading = "<h1>This job is no longer available.</h1>"
    for html in (
        "<dialog>" + heading + "</dialog>",
        "<aside>" + heading + "</aside><a href='/apply'>Submit application</a>",
        "<style>h1 { display:none }</style>" + heading,
        "<link rel='stylesheet' href='/site.css'>" + heading,
        heading + "<input type='submit' value='Apply now'>",
        heading + "<button aria-label='Start application'></button>",
        heading + "<a href='/apply'>Submit application</a>",
        "<h1>Developer</h1>" + heading,
        "<p>This job is no longer available.</p>",
    ):
        monkeypatch.setattr(httpx, "get", lambda *args, **kwargs: httpx.Response(200, text=html))
        assert careers_review.check("https://demo.test/jobs/123") == "unknown"


def test_an_unknown_outcome_is_looked_for_where_the_posting_is_and_a_source_does_not_move_it(app_env, monkeypatch):
    """A source that names another address does not move an application whose outcome is not known. The applicant's
    own correction of the address is theirs: the outcome is looked for there (a verifying run, not a stop)."""
    import pytest
    from autoapply.agent import work
    from autoapply.api import main
    from autoapply.models import Application, UNKNOWN

    with db.session() as s:
        j = Job(source="page", source_id="one", apply_url="https://demo.test/jobs/123")
        s.add(j)
        s.flush()
        jid = j.id
        s.add(Application(job_id=jid, status=UNKNOWN))
    main.patch_job(jid, {"apply_url": "https://demo.test/jobs/456"})
    # nor by a source that now names another address
    discover.upsert([{"source_id": "one", "title": "Intern", "apply_url": "https://demo.test/jobs/789"}],
                    source="page", listing={"id": "demo"})
    with db.session() as s:
        assert s.get(Job, jid).apply_url == "https://demo.test/jobs/456"

    looked = []

    def verify(page, posting, *args, **kwargs):
        looked.append((kwargs["mode"], posting.url))
        raise RuntimeError("end before browser")

    monkeypatch.setattr(work.run, "apply", verify)
    with pytest.raises(RuntimeError, match="end before browser"):
        work.work(jid, page=object())
    assert looked == [("verify", "https://demo.test/jobs/456")]
    with db.session() as s:
        assert s.get(Job, jid).application.status == UNKNOWN


def test_automatic_review_takes_unavailable_postings_only_and_within_the_limit(app_env):
    from autoapply import careers_review
    from autoapply.models import Task

    with db.session() as s:
        for i, reason in enumerate(("unavailable", "conflict", "duplicate", "target", None, "unavailable")):
            s.add(Job(source="page", source_id=str(i), online=1, career_pending=reason,
                      career_evidence={"rechecks": careers_review.RECHECKS} if i == 5 else None))
        s.flush()
        original = s.query(Job).filter_by(source_id="0").one().id
    careers_review.schedule_due()
    with db.session() as s:
        assert s.query(Task).filter_by(kind="career_recheck").one().ref == f"review:{original}"


def test_builtin_review_uses_the_configured_workday_board_and_its_cooldown(app_env, monkeypatch):
    import time
    from autoapply import careers_review
    from autoapply.sources import public

    entry = {"kind": "builtin", "ref": {"key": "intel"}, "site_id": "current"}
    url = "https://intel.wd1.myworkdayjobs.com/en-US/External/job/Example/Engineer_123"
    job = Job(source="intel", apply_url=url, career_evidence={"origin": {"site": "current"}})
    assert careers_review._permitted(job, [entry])
    assert not careers_review._permitted(job, [{**entry, "site_id": "old"}])
    assert not careers_review._permitted(job, [{**entry, "ref": {"key": "other"}}])
    for other in (url.replace("External", "Internal"), url.replace("intel.", "other.")):
        job.apply_url = other
        assert not careers_review._permitted(job, [entry])
    calls = []

    def resting(client, method, link, **kw):
        assert kw == {"probe": True} and client.headers["user-agent"] == public.UA["User-Agent"]
        calls.append(link)
        raise public.Resting("myworkdayjobs.com", time.monotonic() + 120)

    monkeypatch.setattr(public, "_send", resting)
    assert careers_review.check(url) == "unknown"
    assert calls == [url]


def test_scan_read_under_a_changed_configuration_is_no_reading(app_env):
    from autoapply import employers

    employers.add("Demo", "https://jobs.lever.co/demo")
    source, = careers.sources()
    result = discover.upsert([{"source_id": "demo:1", "title": "Intern"}], source="lever", scope="demo",
                             listing={**source, "_revision": "stale"})
    assert result["superseded"] and result["seen"] == 0
    with db.session() as s:
        assert not s.query(Job).count()


@pytest.mark.parametrize("change", ["pause", "remove"])
def test_an_employer_paused_while_the_sources_are_listed_is_not_read(app_env, monkeypatch, change):
    """The person pauses (or removes) an employer between the list being read and the sources being made: no source
    comes out of the old list carrying the revision of the new configuration."""
    from autoapply import employers

    entry = employers.add("Demo", "https://jobs.lever.co/demo")
    assert careers.sources()
    listing = employers.listing

    def changed_meanwhile():
        listed = listing()
        careers.change(entry["id"], {"enabled": False}, remove=change == "remove")
        return listed

    monkeypatch.setattr(employers, "listing", changed_meanwhile)
    assert careers.sources() == []


def test_upgraded_site_keeps_the_approved_application_workable_and_refreshed(app_env, monkeypatch):
    from autoapply import careers_review, employers
    from autoapply.models import CareerFollow

    entry = employers.add("Demo", "https://demo.test/careers")
    with db.session() as s:
        job = Job(source="page", tenant=entry["id"], source_id="p:1", company="Demo", title="Intern", online=1,
                  status="scored", score=9.0, apply_url="https://jobs.lever.co/demo/1")
        s.add(job)
        s.flush()
        jid = job.id
    app_id = _approved(jid)
    with db.session() as s:
        f = s.get(CareerFollow, entry["id"])
        url = "https://jobs.lever.co/demo"
        f.sites = [*f.sites, careers._site(url, "verified", employers.detect(url))]
    source, = careers.sources()
    assert source["kind"] == "lever"
    row = {"source_id": "demo:1", "title": "Intern", "company": "Demo", "tenant": "demo", "ats": "lever",
           "apply_url": "https://jobs.lever.co/demo/1"}
    discover.upsert([row], source="lever", scope="demo", listing=source)
    assert discover.link_duplicates() == 1
    with db.session() as s:
        main, copy = s.get(Job, jid), s.query(Job).filter_by(source="lever").one()
        assert copy.duplicate_of == jid and main.application.id == app_id
        assert not careers_review._active(s, main) and not main.career_pending
        copy_id = copy.id
    # still sent on its approval
    assert _mode_of_next_run(monkeypatch, jid) == "send"
    later = {**source, "_observed_at": now() + timedelta(hours=1)}
    discover.upsert([row], source="lever", scope="demo", listing=later)
    with db.session() as s:
        assert s.get(Job, jid).last_seen == s.get(Job, copy_id).last_seen
        s.get(Job, copy_id).missed_since = now() - timedelta(days=8)
    # gone from the new board: its listing - the one still read - is rechecked by the scheduler like any other, and
    # the absence rule then reaches the main record through it
    from autoapply.models import Task

    def missing(hours):
        discover.upsert([], source="lever", scope="demo", complete=False, stale_days=5,
                        listing={**source, "_observed_at": now() + timedelta(hours=hours)})

    missing(2)
    for _ in range(careers_review.RECHECKS + 1):
        careers_review.schedule_due()
        with db.session() as s:
            for task in s.query(Task).filter_by(kind="career_recheck", status="queued"):
                assert task.payload["job_id"] == copy_id
                assert careers_review.execute(task)["status"] == "failed"
                task.status = "done"      # (what the worker does after the handler)
    with db.session() as s:
        copy = s.get(Job, copy_id)
        assert copy.online and copy.career_evidence["rechecks"] == careers_review.RECHECKS
    missing(3)
    with db.session() as s:
        assert not s.get(Job, copy_id).online and not s.get(Job, jid).online
        assert s.get(Job, jid).application.status == "approved"



def test_a_board_found_closed_on_recheck_closes_the_posting_of_the_old_site(app_env, monkeypatch):
    """After an upgrade the old site's record stays the main one and is no longer read; the board's record checks the
    posting. A check that finds it closed closes the main record too."""
    from autoapply import careers_review, employers
    from autoapply.models import CareerFollow, Task

    entry = employers.add("Demo", "https://demo.test/careers")
    with db.session() as s:
        main = Job(source="page", tenant=entry["id"], source_id="p:1", company="Demo", title="Intern", online=1,
                   status="scored", score=9.0, apply_url="https://jobs.lever.co/demo/1")
        s.add(main)
        s.flush()
        jid = main.id
        f = s.get(CareerFollow, entry["id"])
        url = "https://jobs.lever.co/demo"
        f.sites = [*f.sites, careers._site(url, "verified", employers.detect(url))]
    source, = careers.sources()
    row = {"source_id": "demo:1", "title": "Intern", "company": "Demo", "tenant": "demo", "ats": "lever",
           "apply_url": "https://jobs.lever.co/demo/1"}
    discover.upsert([row], source="lever", scope="demo", listing=source)
    assert discover.link_duplicates() == 1
    with db.session() as s:
        copy = s.query(Job).filter_by(source="lever").one()
        copy.missed_since = now() - timedelta(days=8)
    discover.upsert([], source="lever", scope="demo", complete=False, stale_days=5,
                    listing={**source, "_observed_at": now() + timedelta(hours=1)})
    monkeypatch.setattr(careers_review, "check", lambda url: "closed")
    careers_review.schedule_due()
    with db.session() as s:
        task, = s.query(Task).filter_by(kind="career_recheck", status="queued")
        assert careers_review.execute(task)["status"] == "succeeded"
    with db.session() as s:
        assert not s.query(Job).filter_by(source="lever").one().online
        assert not s.get(Job, jid).online and s.get(Job, jid).status == "offline"

def test_pd_portal_and_employer_listing_merge_when_only_the_term_wording_differs(app_env):
    with db.session() as s:
        s.add(Job(source="pdportal", source_id="149001", company="Beta Inc", title="Backend Co-op", term="Summer 2027",
                  online=1, status="new"))
        s.add(Job(source="lever", source_id="beta:abc", tenant="beta", company="Beta", title="Backend Co-op", term="2027",
                  online=1, status="new", apply_url="https://jobs.lever.co/beta/abc"))
        s.add(Job(source="pdportal", source_id="149002", company="Gamma", title="QA Co-op", term="Fall 2027",
                  online=1, status="new"))
        s.add(Job(source="lever", source_id="gamma:x", tenant="gamma", company="Gamma", title="QA Co-op", term="Summer 2027",
                  online=1, status="new", apply_url="https://jobs.lever.co/gamma/x"))
    assert discover.link_duplicates() == 1
    with db.session() as s:
        rows = {j.source_id: j for j in s.query(Job)}
        assert rows["beta:abc"].duplicate_of == rows["149001"].id
        assert rows["gamma:x"].duplicate_of is None
    assert not careers.terms_differ("Summer 2027", "May - August 2027")
    assert careers.terms_differ("Fall", "Winter") and careers.terms_differ("2026", "Summer 2027")


def test_identical_copy_on_one_board_gives_hints_against_the_first_only(app_env):
    from autoapply import careers_review

    text = "Same description of the internship. " * 20
    with db.session() as s:
        for i in range(5):
            s.add(Job(source="workday", source_id=f"acme.wd5:R-10{i}", tenant="acme.wd5", company="Acme",
                      title="Software Intern", location="Vancouver", online=1, status="new", jd_text=text,
                      apply_url=f"https://acme.wd5.myworkdayjobs.com/en-US/Ext/job/Vancouver/Software-Intern_R-10{i}"))
    assert discover.link_duplicates() == 0
    with db.session() as s:
        first, *others = s.query(Job).order_by(Job.id)
        assert careers_review.possible(first) == {j.id for j in others}
        assert all(careers_review.possible(j) == {first.id} for j in others)
        assert not any(j.career_pending for j in s.query(Job))
