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


def test_overdue_missing_listing_does_not_close_job(app_env):
    with db.session() as s:
        j = Job(source="page", tenant="site", source_id="x", online=1, missed_since=now()-timedelta(days=8))
        s.add(j)
        s.flush()
        jid = j.id
    result = discover.upsert([], source="page", scope="site", complete=False, stale_days=5, listing={"id": "site"})
    assert result["offline"] == 0 and careers.blocked(jid)
    with db.session() as s:
        j = s.get(Job, jid)
        assert j.online == 1 and not j.archived_at
        careers.observe(j, "site", "open", (now()+timedelta(minutes=1)).isoformat())
    assert not careers.blocked(jid)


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
    assert client.get(path).json()["availability"] == "open"
    assert client.post(path + "/recheck", json={**data, "request_id": "another"}).status_code == 409


def test_pending_deadline_stays_visible_and_retry_stops_before_application(app_env):
    from datetime import date
    from autoapply import agenda
    from autoapply.agent.work import work
    from autoapply.models import Application

    with db.session() as s:
        j = Job(source="page", source_id="pending", title="Intern", company="Demo",
                deadline="2027-02-01", online=0, career_pending="conflict", apply_url="https://demo.test/jobs/7")
        s.add(j)
        s.flush()
        jid = j.id
    for _ in range(2):
        assert work(jid)["skipped"] == "posting needs verification"
    with db.session() as s:
        assert not s.query(Application).count()
    event, = agenda.items(date(2027, 2, 1), date(2027, 2, 2), kinds=("deadline",))
    assert "Intern" in event["title"] and event["title"] != "Intern"
    assert event["note"] and not event["link"]


def test_closed_requires_specific_detail_without_conflicting_or_hidden_evidence(monkeypatch):
    import httpx
    from autoapply import careers_review

    url = "https://demo.test/jobs/1234"
    closed = "<h1>This job is no longer available.</h1>"
    live = '<script type="application/ld+json">{"@type":"JobPosting"}</script><button>Apply</button>'
    for status, page, expected in (
        (404, closed, "unknown"),
        (302, closed, "unknown"),
        (200, "<template>" + closed + "</template>", "unknown"),
        (200, live + closed, "unknown"),
        (200, live + live, "unknown"),
        (200, live, "open"),
        (200, closed, "closed"),
    ):
        monkeypatch.setattr(httpx, "get", lambda *args, **kwargs: httpx.Response(status, text=page))
        assert careers_review.check(url) == expected
        assert careers_review.check("https://demo.test/jobs/search") == "unknown"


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
        assert j.online and not j.career_pending and j.apply_url == url + "123"
        assert careers_review.blocked(s, j)
    monkeypatch.setattr(careers_review, "check", lambda _: "open")
    assert careers_review.execute(request("recovered"))["status"] == "succeeded"
    assert not careers.blocked(jid)


def test_due_checks_rotate_past_active_tasks_and_keep_original_time(app_env):
    from autoapply import careers_review
    from autoapply.models import Task

    with db.session() as s:
        for i in range(3):
            j = Job(source="page", source_id=str(i))
            careers.observe(j, "one", "open", "2026-01-01")
            careers.observe(j, "one", "unknown", "2026-02-01")
            s.add(j)
    for _ in range(4):
        careers_review.schedule_due(limit=1)
    with db.session() as s:
        assert s.query(Task).filter_by(kind="career_recheck").count() == 3
        assert all(j.online and j.career_evidence["verified"] == "2026-01-01" for j in s.query(Job))


def test_guard_rechecks_each_action_and_email_when_state_changes_after_checkpoint(app_env, tmp_path, monkeypatch):
    import pytest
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
    desk.target = url
    actions_done = []

    def steps(actions):
        for action in actions:
            actions_done.append(action)
            with db.session() as s:
                s.get(Job, jid).career_pending = "unavailable"

    def change_target(tool):
        with db.session() as s:
            j = s.get(Job, jid)
            j.career_pending, j.apply_url = None, "https://demo.test/jobs/456"
        return True

    steps_tool, click = desk.guard([llm.Tool("steps", "", {}, steps), llm.Tool("click", "", {}, lambda: actions_done.append("sent"))])
    with pytest.raises(RuntimeError, match="verification"):
        steps_tool.fn(actions=["form", "send"])
    assert actions_done == ["form"]
    desk.on_checkpoint = change_target
    with pytest.raises(RuntimeError, match="verification"):
        click.fn()
    desk.mail_out = lambda *args: actions_done.append("email")
    assert "verification" in desk.email_application("recipient", "subject", "body")
    assert "verification" in desk.sending()
    assert actions_done == ["form"]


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


def test_same_public_form_preserves_both_applications_and_honors_pair_decision(app_env):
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
        assert a.career_pending == b.career_pending == "duplicate"
        assert not s.get(Job, manual).career_pending
        revision = careers_review.describe(s, a)["possible_duplicates"][0]["pair_revision"]
    assert work.work(first)["skipped"] == work.work(second)["skipped"] == "posting needs verification"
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


def test_first_unanswered_press_is_only_verified_after_public_job_reopens(app_env, monkeypatch):
    import json
    from autoapply.agent import work, run
    from autoapply.models import Application, Draft, Task, UNKNOWN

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
    assert work.work(jid, page=object())["status"] == UNKNOWN
    with db.session() as s:
        job = s.get(Job, jid)
        assert job.application.status == UNKNOWN and job.career_pending == "unavailable"
        assert job.application.drafts[0].review_status == "approved"
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert task.payload["job_id"] == jid and task.due_at is not None
        careers.observe(job, "original", "open", now().isoformat())
    assert work.work(jid, page=object())["status"] == UNKNOWN
    assert work.work(jid, page=object())["status"] == "not_sent"
    assert modes == ["send", "verify", "verify"]
    assert presses == ["https://demo.test/jobs/123"]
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


def test_unknown_cannot_be_resolved_by_checking_another_posting(app_env, monkeypatch):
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

    def unexpected(*args, **kwargs):
        raise AssertionError("checking a different posting cannot resolve the original submission")

    monkeypatch.setattr(work.run, "apply", unexpected)
    assert work.work(jid, page=object())["status"] == UNKNOWN
    with db.session() as s:
        assert s.get(Job, jid).application.status == UNKNOWN


def test_automatic_review_includes_inactive_original_but_not_manual_conflicts(app_env):
    from autoapply import careers_review
    from autoapply.models import Task

    with db.session() as s:
        for i, reason in enumerate((None, "conflict", "duplicate", "target", None)):
            s.add(Job(source="page", source_id=str(i), online=int(i != 4),
                      career_pending=reason, career_evidence={"inactive_target": True}))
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

    def resting(client, method, link):
        calls.append(link)
        raise public.Resting("myworkdayjobs.com", time.monotonic() + 120)

    monkeypatch.setattr(public, "_send", resting)
    assert careers_review.check(url) == "unknown"
    assert calls == [url]
