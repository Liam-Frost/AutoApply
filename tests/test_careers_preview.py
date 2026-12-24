"""Synthetic career follow and request lifecycle."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest

from autoapply import careers, db, employers, notify
from autoapply.models import Job, Notification, Task, now
from autoapply.sources.careers_access import Candidate


def setup_follow():
    row = employers.add("Demo", "https://jobs.lever.co/demo")
    return next(e for e in careers.listing() if e["id"] == row["id"])


def test_atomic_request_and_legacy_change(app_env):
    e = setup_follow()
    body = {"revision": e["revision"], "request_id": "client-1"}
    with ThreadPoolExecutor(2) as pool:
        one, two = pool.map(lambda _: careers.submit(e["id"], "preview", body), range(2))
    assert one == two and one["status"] == "queued"
    with pytest.raises(careers.Conflict) as conflict:
        careers.submit(e["id"], "preview", {**body, "site_id": e["sites"][0]["id"]})
    assert conflict.value.code == 409
    employers.update(e["id"], enabled=False)
    assert careers.execute(one["task_id"])["status"] == "superseded"
    with pytest.raises(careers.Conflict):
        careers.site_change(e["id"], e["sites"][0]["id"], {"revision": e["revision"], "enabled": True})


def test_history_and_privacy(app_env, monkeypatch):
    e = setup_follow()
    monkeypatch.setattr(notify, "quiet_now", lambda *a: True)
    monkeypatch.setattr(employers, "rows_for", lambda *args: (
        dict(source_id=str(n), title="Sample", location="", apply_url="https://example.test/42?secret=private")
        for n in range(30)))
    assert careers.execute(e["preview"]["task_id"])["status"] == "succeeded"
    data = careers.history(e["id"])["items"][0]["results"][0]
    assert data["count"] == 30 and len(data["samples"]) == 20
    # (taken up again after its results were saved - the process ended before the queue marked it done - it gives
    # them back whole: the queue writes what is returned as the task's result)
    again = careers.execute(e["preview"]["task_id"])
    assert again["status"] == "succeeded" and again["results"][0]["count"] == 30
    assert "private" not in str(data)
    with db.session() as s:
        assert s.query(Job).count() == 0
        note = s.query(Notification).filter_by(held=1).one()
        assert "Sample" not in note.text and "Demo" not in note.text
        s.get(Task, e["preview"]["batch_id"]).created_at = now() - timedelta(days=31)
    assert "samples" not in careers.history(e["id"])["items"][0]["results"][0]
    with db.session() as s:
        s.get(Task, e["preview"]["batch_id"]).created_at = now() - timedelta(days=91)
    assert not careers.history(e["id"])["items"]
    employers.remove(e["id"])
    with db.session() as s:
        assert s.query(Notification).filter_by(held=1).count() == 0


def test_unfollowing_empties_what_was_read_of_the_sites(app_env, monkeypatch):
    """The follow's tasks stay as a record of what was done; the postings they read do not outlive the follow."""
    e = setup_follow()
    monkeypatch.setattr(employers, "rows_for", lambda *args: [dict(source_id="42", title="Sample")])
    assert careers.execute(e["preview"]["task_id"])["results"][0]["count"] == 1
    employers.remove(e["id"])
    with db.session() as s:
        kept = s.get(Task, e["preview"]["task_id"]).result
        assert kept["status"] == "succeeded" and "results" not in kept


def test_remove_then_refollow_while_reading(app_env, monkeypatch):
    e = setup_follow()

    def read(*args):
        employers.remove(e["id"])
        setup_follow()
        return []

    monkeypatch.setattr(employers, "rows_for", read)
    assert careers.execute(e["preview"]["task_id"])["status"] == "superseded"
    with db.session() as s:
        assert not s.query(Notification).count()
        assert s.query(Task).filter_by(kind="careers").count() == 2


def test_candidate_requires_current_decision(app_env, monkeypatch):
    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    monkeypatch.setattr(careers, "inspect_site", lambda *a, **kwargs: [
        Candidate("https://jobs.lever.co/demo", "verified"),
        Candidate("https://jobs.ashbyhq.com/demo", "confirm")])
    careers.execute(e["rediscover"]["task_id"])
    current = careers.listing()[0]
    assert [s["kind"] for s in careers.sources()] == ["lever"]
    sid = current["sites"][-1]["id"]
    with pytest.raises(careers.Conflict):
        careers.site_change(e["id"], sid, {"revision": current["revision"], "enabled": True})
    careers.site_change(e["id"], sid, {"revision": current["revision"], "decision": "confirm"})
    assert {s["kind"] for s in careers.sources()} == {"lever", "ashby"}


def test_public_routes_and_replay(app_env):
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    client = TestClient(app)
    client.get("/api/employers").raise_for_status()
    row = client.post("/api/employers", json={"url": "https://jobs.lever.co/demo"}).json()
    base = "/api/employers/" + row["id"]
    view = next(v for v in client.get("/api/employers").json()["employers"] if v["id"] == row["id"])
    data = {"revision": view["revision"], "request_id": "one"}
    response = client.post(base + "/previews", json=data)
    assert response.status_code == 202
    assert client.post(base + "/previews", json=data).json() == response.json()
    assert client.get(base + "/previews").json()["items"][0]["batch_id"] == response.json()["batch_id"]
    assert client.post(base + "/rediscover", json=data).status_code == 202
    path = base + "/sites/" + view["sites"][0]["id"]
    change = {"revision": view["revision"], "enabled": False}
    assert client.patch(path, json={**change, "url": "https://other.test"}).status_code == 422
    assert client.patch(path, json=change).status_code == 200
    assert client.patch(path, json=change).status_code == 409
    assert client.delete(base + "?revision=" + data["revision"]).status_code == 409
    assert client.delete(base).status_code == 200
    assert client.get(base + "/previews").status_code == 404


def test_one_budget_across_sites_and_no_sensitive_query(app_env, monkeypatch):
    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    monkeypatch.setattr(careers, "inspect_site", lambda *a, **kw: [
        Candidate("https://jobs.lever.co/demo", "verified"),
        Candidate("https://jobs.ashbyhq.com/demo", "verified")])
    careers.execute(e["rediscover"]["task_id"])
    monkeypatch.setattr(notify, "quiet_now", lambda *a: True)
    monkeypatch.setattr(careers.intake, "check", lambda r, rules: r["title"] == "Other")
    monkeypatch.setattr(employers, "rows_for", lambda site, *_: [
        dict(source_id=f"demo:{n}", title="Other" if site["kind"] == "lever" else "Intern",
             apply_url=f"https://demo.test/open?jobid={n}&token=private") for n in range(25)])
    careers.execute(careers.listing()[0]["preview"]["task_id"])
    left, right = careers.history(e["id"])["items"][0]["results"]
    assert not left["samples"] and len(right["samples"]) == 20
    assert right["samples"][0]["url"] == "https://demo.test/open?jobid=0"
    assert right["samples"][0]["number"] == "0"


def test_attempt_is_checked_before_read_and_again_on_writeback(app_env, monkeypatch):
    from autoapply import tasks

    e = setup_follow()
    db.set_setting("schedule.paused", True)
    assert tasks._claim("background", only_by_hand=True) is None
    assert careers.execute(e["preview"]["task_id"])["status"] == "queued"
    db.set_setting("schedule.paused", False)
    first = tasks._claim("background")
    calls = []

    def read(*args):
        calls.append(1)
        if len(calls) == 1:
            tasks.recover()
            assert careers.listing()[0]["preview"]["status"] == "queued"
            second = tasks._claim("background")
            assert second.id == first.id and second.attempts == first.attempts + 1
            assert careers.execute(first.id, attempt=first.attempts)["status"] == "superseded"
            assert careers.execute(second.id, attempt=second.attempts)["status"] == "succeeded"
            return []
        return [dict(source_id="x", title="Intern")]

    monkeypatch.setattr(employers, "rows_for", read)
    assert careers.execute(first.id, attempt=first.attempts)["status"] == "superseded"
    assert len(calls) == 2
    assert careers.history(e["id"])["items"][0]["results"][0]["count"] == 1
    with db.session() as s:
        assert s.query(Notification).count() == 1


def test_queue_cancellation_and_interrupted_twice_are_terminal(app_env):
    from autoapply import tasks

    e = setup_follow()
    tasks.cancel(e["preview"]["task_id"])
    assert careers.listing()[0]["preview"]["status"] == "superseded"
    retry = careers.submit(e["id"], "preview", {"revision": e["revision"], "request_id": "auto"})
    assert retry["task_id"] != e["preview"]["task_id"]
    for _ in range(2):
        assert tasks._claim("background").id == retry["task_id"]
        tasks.recover()
    assert careers.history(e["id"])["items"][0]["status"] == "failed"
    with db.session() as s:
        assert not s.query(Notification).count()


def test_late_read_cannot_replace_new_preview_or_update_jobs(app_env, monkeypatch):
    from autoapply.models import Application

    e = setup_follow()
    history = {"Demo": {"read": 7}}
    db.set_setting("sources.history", history)
    with db.session() as s:
        job = Job(source="lever", source_id="demo:1", title="Saved", tenant="demo", online=1)
        s.add(job)
        s.flush()
        s.add(Application(job_id=job.id))
    with db.session() as s:
        before = s.query(Job).one().last_seen
    calls = []

    def read(entry, *_):
        assert entry["preview_only"] is True
        calls.append(entry["site_id"])
        if len(calls) == 1:
            newer = careers.submit(e["id"], "preview", {"revision": e["revision"], "request_id": "manual"})
            assert careers.execute(newer["task_id"])["status"] == "succeeded"
            return []
        return [dict(source_id="demo:1", title="New", jd_text="Description must stay out of previews")]

    monkeypatch.setattr(employers, "rows_for", read)
    assert careers.execute(e["preview"]["task_id"])["status"] == "superseded"
    h = careers.history(e["id"])["items"]
    assert [b["status"] for b in h] == ["succeeded", "superseded"]
    assert h[0]["results"][0]["count"] == 1 and "Description" not in str(h)
    assert careers.listing()[0]["sites"][0]["preview"]["count"] == 1
    employers.remove(e["id"])
    assert db.get_setting("sources.history") == history
    with db.session() as s:
        saved = s.query(Job).one()
        assert saved.title == "Saved" and saved.online and saved.last_seen == before
        assert s.query(Application).one().job_id == saved.id
        assert not s.query(Task).filter(Task.kind.in_(("apply", "score", "discover"))).count()
        assert not s.query(Notification).count()


def test_filter_change_during_preview_discards_stale_result(app_env, monkeypatch):
    e = setup_follow()

    def read(*args):
        db.set_setting("sources.search_terms", ["changed"])
        return []

    monkeypatch.setattr(employers, "rows_for", read)
    assert careers.execute(e["preview"]["task_id"])["status"] == "superseded"
    assert careers.listing()[0]["sites"][0]["preview"] is None
    with db.session() as s:
        assert not s.query(Notification).count()


def test_preview_retention_starts_on_completion_and_does_not_expire_waiting_tasks(app_env, monkeypatch):
    from autoapply import handlers, tasks

    assert tasks._handlers["careers"] is handlers._careers
    e = setup_follow()
    with db.session() as s:
        s.get(Task, e["preview"]["batch_id"]).created_at = now() - timedelta(days=100)
    assert careers.listing()[0]["preview"]["status"] == "queued"
    monkeypatch.setattr(employers, "rows_for", lambda *_: [dict(source_id="42", title="Intern")])
    task = tasks._claim("background")
    tasks.run_one(task)
    with db.session() as s:
        finished = s.get(Task, task.id).finished_at
    def history(days):
        monkeypatch.setattr(careers, "now", lambda: finished.replace(tzinfo=timezone.utc) + timedelta(days=days))
        return careers.history(e["id"])["items"]

    assert history(29)[0]["results"][0]["samples"]
    assert "samples" not in history(30)[0]["results"][0]
    assert history(89)[0]["results"][0]["count"] == 1
    assert not history(90)
    assert not careers.listing()[0]["sites"][0]["preview"]


def test_multiple_discovery_signals_and_manual_rejection_do_not_revive_site(app_env, monkeypatch):
    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    links = [Candidate("https://jobs.lever.co/demo", "confirm"),
             Candidate("https://jobs.lever.co/demo/123", "verified"),
             Candidate("https://jobs.ashbyhq.com/demo", "confirm")]
    monkeypatch.setattr(careers, "inspect_site", lambda *a, **kw: links)
    careers.execute(e["rediscover"]["task_id"])
    current = careers.listing()[0]
    assert len(current["sites"]) == 3 and current["sites"][1]["reason"] == "verified"
    response = careers.site_change(e["id"], current["sites"][2]["id"],
                                   {"revision": current["revision"], "decision": "reject"})
    links[2] = Candidate("https://jobs.ashbyhq.com/demo/456", "verified")
    one = careers.submit(e["id"], "rediscover", {"revision": response["revision"], "request_id": "manual"})
    careers.execute(one["task_id"])
    assert careers.listing()[0]["sites"][2]["reason"] == "rejected"
    assert [source["kind"] for source in careers.sources()] == ["lever"]


def test_quiet_flush_rebuilds_one_safe_summary_and_rechecks_channel_preferences(app_env, monkeypatch):
    from autoapply import i18n

    e = setup_follow()
    employers.add("Other", "https://jobs.lever.co/other")
    db.set_setting("sources.search_terms", ["private"])
    db.set_setting("intake.enabled", False)
    telegram, discord = [], []
    monkeypatch.setattr(notify, "_channels", lambda: [
        SimpleNamespace(name="telegram", send=telegram.append),
        SimpleNamespace(name="discord", send=discord.append)])
    monkeypatch.setattr(notify, "quiet_now", lambda *args: True)
    monkeypatch.setattr(employers, "rows_for", lambda *args: [
        dict(source_id="private", title="Confidential", apply_url="https://demo.test/1?token=private")])
    for row in careers.listing():
        assert careers.execute(row["preview"]["task_id"])["status"] == "succeeded"
    assert not telegram and not discord and notify.flush_held() == 0
    with db.session() as s:
        notes = s.query(Notification).filter_by(held=1).all()
        assert len(notes) == 2
        assert all("private" not in note.ref for note in notes)
        notes[0].text = "Local note that must not be sent"
    db.set_setting("notify.channel_categories", {"telegram": ["task_result"], "discord": ["todo"]})
    monkeypatch.setattr(notify, "quiet_now", lambda *args: False)
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(lambda _: notify.flush_held(), range(2))) == 2
    assert not discord
    assert telegram == [i18n.tr(notify.career_summary("succeeded", [dict(count=2, matched=2, outcome="matched")]))]
    assert not any(word in telegram[0] for word in ("Demo", "Other", "private", "Confidential", "https:", "Local note"))
    assert careers.execute(e["preview"]["task_id"])["status"] == "succeeded"
    assert notify.flush_held() == 0 and len(telegram) == 1
    with db.session() as s:
        assert s.query(Notification).filter_by(held=0, sent=1).count() == 2


@pytest.mark.parametrize("change", ["remove", "disable", "retry", "filter", "unsubscribe"])
def test_pending_push_only_sends_for_current_configuration(app_env, monkeypatch, change):
    e = setup_follow()
    sent = []
    monkeypatch.setattr(notify, "_channels", lambda: [SimpleNamespace(name="telegram", send=sent.append)])
    monkeypatch.setattr(notify, "quiet_now", lambda *args: True)
    monkeypatch.setattr(employers, "rows_for", lambda *_: [])
    assert careers.execute(e["preview"]["task_id"])["status"] == "succeeded"
    if change == "remove":
        employers.remove(e["id"])
        setup_follow()
    elif change == "disable":
        employers.update(e["id"], enabled=False)
        employers.update(e["id"], enabled=True)
    elif change == "retry":
        careers.submit(e["id"], "preview", {"revision": e["revision"], "request_id": "new"})
    elif change == "filter":
        db.set_setting("sources.search_terms", ["changed"])
    else:
        db.set_setting("notify.task_result", False)
    monkeypatch.setattr(notify, "quiet_now", lambda *args: False)
    notify.flush_held()
    db.set_setting("notify.task_result", True)
    assert notify.flush_held() == 0
    assert not sent
    with db.session() as s:
        assert s.query(Notification).count() == int(change != "remove")
        assert not s.query(Notification).filter_by(held=1).count()


def test_failed_delivery_does_not_fail_preview_or_save_raw_error(app_env, monkeypatch, caplog):
    e = setup_follow()
    sent = []

    def fail(message):
        sent.append(message)
        raise RuntimeError("secret from upstream")

    monkeypatch.setattr(notify, "_channels", lambda: [SimpleNamespace(name="telegram", send=fail)])
    monkeypatch.setattr(notify, "quiet_now", lambda *args: False)
    monkeypatch.setattr(employers, "rows_for", lambda *_: [])
    assert careers.execute(e["preview"]["task_id"])["status"] == "succeeded"
    assert len(sent) == 1 and "Demo" not in sent[0]
    assert careers.history(e["id"])["items"][0]["results"][0]["outcome"] == "empty"
    with db.session() as s:
        note = s.query(Notification).one()
        assert note.error and not note.held and not note.sent
        assert "secret" not in str((note.error, note.text, caplog.text))


def test_monitor_reports_outcomes_and_keeps_last_complete_count_across_failures(app_env, monkeypatch):
    from autoapply.sources.public import Refused

    e = setup_follow()
    monkeypatch.setattr(notify, "quiet_now", lambda *args: True)
    monkeypatch.setattr(careers.intake, "check", lambda r, rules: "country")

    def read(entry, *_):
        entry.update(selection_calls=1, expansion_calls=2)
        if outcome == "timeout":
            raise TimeoutError("secret")
        if outcome == "restricted":
            raise Refused("secret")
        if outcome in ("failed", "unrecognized"):
            entry["unrecognized"] = outcome == "unrecognized"
            raise RuntimeError("secret")
        entry["partial"] = outcome == "partial"
        return [dict(source_id=str(i), title="Example") for i in range(10 if outcome == "unmatched" else 2)]

    monkeypatch.setattr(employers, "rows_for", read)
    for outcome in ("unmatched", "timeout", "restricted", "unrecognized", "failed", "partial", "drop"):
        task = careers.submit(e["id"], "preview", {"revision": e["revision"], "request_id": outcome})
        status = careers.execute(task["task_id"])["status"]
        expected = {"unmatched": "succeeded", "drop": "succeeded", "partial": "partial"}
        assert status == expected.get(outcome, "failed")
        p = careers.listing()[0]["sites"][0]["preview"]
        assert p["outcome"] == ("unmatched" if outcome == "drop" else outcome)
        assert p["selection_calls"] == 1 and p["expansion_calls"] == 2
        if outcome == "unmatched":
            successful = p["at"]
        if outcome == "drop":
            assert p["decline"] and p["last_count"] == 2 and p["last_success"] == p["at"]
        else:
            assert p["last_count"] == 10 and p["last_success"] == successful
    assert "secret" not in str(careers.history(e["id"]))
    with db.session() as s:
        assert all("secret" not in n.text for n in s.query(Notification))


def test_custom_eightfold_uses_verified_reader_and_preserves_partial_results(app_env, monkeypatch):
    import httpx
    from autoapply.sources import careers_readers

    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    db.set_setting("sources.search_terms", ["intern"])
    db.set_setting("intake.enabled", False)
    monkeypatch.setattr(notify, "quiet_now", lambda *a: True)
    monkeypatch.setattr(careers_readers, "rendered_links", lambda _: [])
    requests = []

    def respond(request):
        requests.append((request.url.host, request.url.path))
        if request.url.path == "/jobs":
            return httpx.Response(200, text='<title>Careers at Demo</title><script>pcsx={"domain":"demo.test"}</script>')
        if request.url.path.endswith("/position_details"):
            return httpx.Response(200, json={"data": {"jobDescription": "<p>Private full description</p>"}})
        if request.url.params["start"] == "0":
            position = dict(id="1", name="Intern", positionUrl="/jobs/1?pid=1&token=private")
            return httpx.Response(200, json={"data": {"count": 2, "positions": [position]}})
        raise httpx.ReadTimeout("Private network error")

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(**{**kw, "transport": httpx.MockTransport(respond)}))
    assert careers.execute(e["rediscover"]["task_id"])["status"] == "succeeded"
    current = careers.listing()[0]
    source, = careers.sources()
    assert source["kind"] == "eightfold" and source["_revision"] == current["revision"]
    assert "_revision" not in current
    assert careers.execute(current["preview"]["task_id"])["status"] == "partial"
    result, = careers.history(e["id"])["items"][0]["results"]
    assert result["outcome"] == "timeout" and result["count"] == result["matched"] == 1
    assert result["samples"] == [dict(title="Intern", location="", number="1", url="https://demo.test/jobs/1?pid=1")]
    assert "Private" not in str(result)
    assert all(host == "demo.test" for host, _ in requests)
    assert not careers.listing()[0]["sites"][-1]["preview"]["last_success"]


def test_configured_site_can_resume_interrupted_upgrade_and_block_redundant_reads(app_env, monkeypatch):
    from autoapply import tasks

    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    site_id = e["sites"][0]["id"]
    task_id = e["rediscover"]["task_id"]
    tasks.hold(task_id)
    off = careers.site_change(e["id"], site_id, {"revision": e["revision"], "enabled": False})
    assert not careers.sources()
    with db.session() as s:
        assert s.get(Task, task_id).status == "cancelled"
    careers.site_change(e["id"], site_id, {"revision": off["revision"], "enabled": True})
    new_id = careers.listing()[0]["rediscover"]["task_id"]
    assert new_id != task_id
    monkeypatch.setattr(careers, "inspect_site", lambda url, *a, **kw: [Candidate(url, "restricted")])
    assert careers.execute(new_id)["status"] == "failed"
    reads = []
    monkeypatch.setattr(employers, "rows_for", lambda *_: reads.append(1))
    preview = careers.listing()[0]["preview"]
    assert careers.execute(preview["task_id"])["status"] == "failed"
    assert not reads
    assert careers.history(e["id"], site_id)["items"][0]["results"][0]["outcome"] == "restricted"


def test_history_cursor_and_site_filters_do_not_repeat_or_mix_results(app_env, monkeypatch):
    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    monkeypatch.setattr(careers, "inspect_site", lambda *a, **kw: [
        Candidate("https://jobs.lever.co/demo", "verified"),
        Candidate("https://jobs.ashbyhq.com/demo", "verified")])
    careers.execute(e["rediscover"]["task_id"])
    e = careers.listing()[0]
    a, b = [s["id"] for s in e["sites"] if s["active"]]
    monkeypatch.setattr(employers, "rows_for", lambda *_: [])
    monkeypatch.setattr(notify, "quiet_now", lambda *args: True)
    assert careers.execute(e["preview"]["task_id"])["status"] == "succeeded"
    first = e["preview"]["batch_id"]
    for n in range(21):
        careers.submit(e["id"], "preview", {"request_id": str(n), "revision": e["revision"], "site_id": a})
    page = careers.history(e["id"], a)
    assert len(page["items"]) == 20 and page["next_cursor"]
    tail = careers.history(e["id"], a, cursor=page["next_cursor"])
    assert len(tail["items"]) == 2 and tail["next_cursor"] is None
    ids = [item["batch_id"] for item in page["items"] + tail["items"]]
    assert ids == sorted(set(ids), reverse=True)
    assert ids[-1] == first
    other, = careers.history(e["id"], b)["items"]
    assert other["batch_id"] == first and [r["site_id"] for r in other["results"]] == [b]
    assert not careers.history(e["id"], b, batch_id=ids[0])["items"]


@pytest.mark.parametrize("state", ["interrupted", "newer", "disabled", "expired", "written"])
def test_activity_retry_recovers_only_the_current_interrupted_batch(app_env, monkeypatch, state):
    from autoapply import tasks

    e = setup_follow()
    tid = e["preview"]["task_id"]
    for _ in range(2):
        assert tasks._claim("background").id == tid
        tasks.recover()
    assert careers.history(e["id"])["items"][0]["status"] == "failed"
    if state == "newer":
        careers.submit(e["id"], "preview", {"revision": e["revision"], "request_id": "newer"})
    if state == "disabled":
        employers.update(e["id"], enabled=False)
    if state in ("expired", "written"):
        with db.session() as s:
            batch = careers.Batch(s.get(Task, e["preview"]["batch_id"]))
            if state == "written":
                batch.results = [{"outcome": "failed"}]
            else:
                batch.task.created_at = batch.task.finished_at = now() - timedelta(days=100)
    if state != "interrupted":
        with pytest.raises(tasks.NothingToRetry):
            tasks.retry(tid)
        with db.session() as s:
            assert s.get(Task, tid).status == "failed"
        return
    calls = []
    monkeypatch.setattr(notify, "quiet_now", lambda *a: True)
    monkeypatch.setattr(employers, "rows_for", lambda *args: calls.append(1) or iter(()))
    tasks.retry(tid)
    assert careers.history(e["id"])["items"][0]["status"] == "queued"
    claimed = tasks._claim("background")
    assert claimed.id == tid
    assert careers.execute(tid, attempt=claimed.attempts)["status"] == "succeeded"
    assert calls == [1]
    assert careers.history(e["id"])["items"][0]["results"][0]["outcome"] == "empty"


@pytest.mark.parametrize("next_step", ["recover", "cancel", "exhaust", "replace"])
def test_rate_limited_discovery_keeps_one_cancellable_batch(app_env, monkeypatch, next_step):
    from autoapply import handlers, tasks

    monkeypatch.setitem(tasks._handlers, "careers", handlers._careers)
    employers.add("Demo", "https://demo.test/jobs")
    e = careers.listing()[0]
    tid = e["rediscover"]["task_id"]
    url = "https://demo.wd3.myworkdayjobs.com/Staff"
    calls = []

    def inspect(*args, **kwargs):
        calls.append(1)
        if next_step == "recover" and len(calls) == 2:
            return [Candidate(url, "verified")]
        return [Candidate(url, "restricted", retry_after=1800)]

    monkeypatch.setattr(careers, "inspect_site", inspect)
    initial = tasks._claim("background")
    assert initial.id == tid
    tasks.run_one(initial)
    assert tasks._claim("background") is None
    assert careers.execute(tid)["status"] == "queued" and len(calls) == 1
    assert careers.listing()[0]["rediscover"]["status"] == "queued"
    with db.session() as s:
        task = s.get(Task, tid)
        assert task.due_at.replace(tzinfo=timezone.utc) > now() + timedelta(minutes=29)
        assert task.status == "queued" and not task.finished_at
        assert not s.query(Notification).count()
        assert s.query(Task).filter_by(kind="careers").count() == 1
    if next_step in ("cancel", "replace"):
        if next_step == "cancel":
            employers.update(e["id"], enabled=False)
        else:
            careers.submit(e["id"], "rediscover", {"revision": e["revision"], "request_id": "new"})
        assert careers.execute(tid)["status"] == "superseded" and len(calls) == 1
        return
    for _ in range(2 if next_step == "exhaust" else 1):
        with db.session() as s:
            s.get(Task, tid).due_at = now() - timedelta(seconds=1)
        task = tasks._claim("background")
        assert task.id == tid
        tasks.run_one(task)
    row = careers.listing()[0]
    assert len(row["sites"]) == 2
    assert row["preview"]["status"] == "queued"
    if next_step == "recover":
        assert row["rediscover"]["status"] == "succeeded" and row["sites"][1]["reason"] == "verified"
        return
    # the rate-limited board is kept and read again later on its own
    with db.session() as s:
        assert careers.Batch(s.get(Task, tid)).status == "failed"
        retry, = [careers.Batch(t) for t in s.query(Task).filter(Task.kind == "careers", Task.id != tid)
                  if t.payload["operation"] == "rediscover"]
        assert retry.site_id == row["sites"][1]["id"] and retry.status == "queued"
        assert s.get(Task, retry.task_id).due_at.replace(tzinfo=timezone.utc) > now() + timedelta(minutes=29)
        s.get(Task, retry.task_id).due_at = now() - timedelta(seconds=1)
        retry_task = retry.task_id
    assert row["sites"][1]["reason"] == "deferred" and not row["sites"][1]["active"]
    starts = []
    monkeypatch.setattr(careers, "inspect_site", lambda start, *a, **kw: starts.append(start) or [Candidate(url, "verified")])
    assert careers.execute(retry_task)["status"] == "succeeded" and starts == [url]
    row = careers.listing()[0]
    assert [a["reason"] for a in row["sites"]] == ["configured", "verified"] and row["sites"][1]["active"]
    assert row["preview"]["status"] == "queued"


def test_an_unfollow_while_the_notices_go_out_is_not_undone_by_the_queue(app_env, monkeypatch):
    """The results are on the task before the notices go out. Unfollowed in that moment, they are emptied - and the
    queue, finishing the task, leaves what stands on it instead of writing the handler's copy back."""
    from autoapply import handlers, tasks

    assert tasks._handlers["careers"] is handlers._careers

    e = setup_follow()
    monkeypatch.setattr(employers, "rows_for", lambda *args: [dict(source_id="42", title="Sample")])
    monkeypatch.setattr(notify, "flush_careers", lambda *a: employers.remove(e["id"]))
    task = tasks._claim("background")
    assert task.id == e["preview"]["task_id"]
    tasks.run_one(task)
    with db.session() as s:
        row = s.get(Task, task.id)
        assert row.status == "done" and row.result["status"] == "succeeded" and "results" not in row.result


def test_the_list_of_tasks_shows_how_a_site_check_ended_not_what_it_read(app_env, monkeypatch):
    """The postings a check read are shown in the previews, where their keeping time is applied - the list of tasks
    shows only how the task ended."""
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    e = setup_follow()
    monkeypatch.setattr(employers, "rows_for", lambda *args: [dict(source_id="42", title="Sample")])
    assert careers.execute(e["preview"]["task_id"])["results"][0]["count"] == 1
    shown, = TestClient(app).get("/api/tasks", params={"task_id": e["preview"]["task_id"]}).json()
    assert shown["result"] == {"status": "succeeded"}
    assert careers.history(e["id"])["items"][0]["results"][0]["count"] == 1


def test_the_fold_is_held_while_an_update_switches_programs(app_env):
    from sqlalchemy import inspect, text
    from autoapply import config

    with db.session() as s:
        s.execute(text("CREATE TABLE career_batches (id INTEGER PRIMARY KEY, generation VARCHAR, revision VARCHAR, operation VARCHAR, "
                       "request_id VARCHAR, site_id VARCHAR, task_id INTEGER, status VARCHAR, results JSON, created_at DATETIME)"))
    mark = config.DATA / "run" / "update-drain"
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.touch()
    careers._FOLDED = False
    careers.listing()
    with db.session() as s:
        assert not careers._FOLDED and "career_batches_folded" not in inspect(s.connection()).get_table_names()      # (the old program still reads it)
        s.add(Notification(category="task_result", text="#1", ref="career:gen:rev:key:1", held=1))
    assert notify.flush_careers() == 0      # (the notices wait for the fold: they name batches until then)
    with db.session() as s:
        assert s.query(Notification).filter_by(held=1).count() == 1
    mark.unlink()
    careers.listing()
    with db.session() as s:
        # (folded now; the table itself stays for a way back to the build before)
        assert careers._FOLDED and {"career_batches", "career_batches_folded"} <= set(inspect(s.connection()).get_table_names())


@pytest.fixture
def legacy_preview(app_env):
    from sqlalchemy import text

    e = setup_follow()
    with db.session() as s:
        t = s.get(Task, e["preview"]["task_id"])
        generation = careers.Batch(t).generation
        t.payload = {"operation": "preview"}
        s.execute(text("CREATE TABLE career_batches (id INTEGER PRIMARY KEY, generation VARCHAR, revision VARCHAR, operation VARCHAR, "
                       "request_id VARCHAR, site_id VARCHAR, task_id INTEGER, status VARCHAR, results JSON, created_at DATETIME)"))
        s.execute(text("INSERT INTO career_batches VALUES (77,:g,:r,'preview','auto',NULL,:t,'queued','[]',CURRENT_TIMESTAMP)"),
                  {"g": generation, "r": e["revision"], "t": t.id})
    key = careers._preference_key(generation, careers._preferences())
    return e, t.id, f"career:{generation}:{e['revision']}:{key}:"


def _old_preview_finishes(s, tid, prefix):
    from sqlalchemy import text

    s.get(Task, tid).status = "done"
    s.execute(text("UPDATE career_batches SET status='succeeded', results=:r"),
              {"r": '[{"outcome":"matched","count":1,"matched":1,"samples":[{"title":"Sample"}]}]'})
    s.add(Notification(category="task_result", text="#77", ref=prefix + "77", held=1))


def test_a_failed_cold_start_leaves_legacy_history_and_notices_intact(legacy_preview, monkeypatch):
    from sqlalchemy import text
    from autoapply import config

    e, tid, prefix = legacy_preview
    with db.session() as s:
        _old_preview_finishes(s, tid, prefix)
    run = config.DATA / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "next-release").write_text("candidate", encoding="utf-8")
    (run / "active-release").write_text("previous", encoding="utf-8")
    # A legacy tray removes update-drain before launching the candidate.
    monkeypatch.setattr(config, "ROOT", config.DATA / "releases" / "candidate")
    db.init_db()
    assert not careers._FOLDED and notify.flush_careers() == 0
    with db.session() as s:
        assert "Sample" in s.execute(text("SELECT results FROM career_batches")).scalar()
        assert "revision" not in s.get(Task, tid).payload
        assert s.query(Notification).filter_by(held=1).one().ref == prefix + "77"
    (run / "active-release").write_text("candidate", encoding="utf-8")
    assert careers.history(e["id"])["items"][0]["results"][0]["count"] == 1
    assert careers.fold_batches() == 0


def test_an_unfollow_after_a_previous_fold_removes_the_task_copy_too(legacy_preview):
    from sqlalchemy import text
    from autoapply.models import CareerFollow

    e, tid, prefix = legacy_preview
    with db.session() as s:
        _old_preview_finishes(s, tid, prefix)
    assert careers.fold_batches() == 1
    with db.session() as s:
        assert careers.Batch(s.get(Task, tid)).results[0]["samples"]
        s.execute(text("DELETE FROM career_batches"))
        s.delete(s.get(CareerFollow, e["id"]))
        s.query(Notification).delete()
    db.init_db()
    with db.session() as s:
        assert s.get(Task, tid).result == {"status": "succeeded", "expired": True}


@pytest.mark.parametrize("already_marked", [False, True])
def test_a_retry_in_the_previous_release_runs_once_after_reactivation(legacy_preview, monkeypatch, already_marked):
    from sqlalchemy import text

    _, tid, _ = legacy_preview
    with db.session() as s:
        s.get(Task, tid).status = "failed"
        s.execute(text("UPDATE career_batches SET status='failed'"))
    assert careers.fold_batches() == 1
    with db.session() as s:
        assert s.get(Task, tid).result["status"] == "failed"
        s.get(Task, tid).status = "queued"
        s.execute(text("UPDATE career_batches SET status='queued'"))
        if already_marked:
            # An earlier fold advanced its ledger but left the task's stale failure in place.
            s.execute(text("UPDATE career_batches_folded SET status='queued'"))
    calls = []
    monkeypatch.setattr(employers, "rows_for", lambda *_: calls.append(1) or [])
    monkeypatch.setattr(notify, "quiet_now", lambda *_: True)
    db.init_db()
    assert careers.execute(tid)["status"] == "succeeded"
    db.init_db()
    assert careers.execute(tid)["status"] == "succeeded" and calls == [1]


def test_a_held_notice_written_after_the_first_fold_follows_the_task_once(legacy_preview, monkeypatch):
    _, tid, prefix = legacy_preview
    assert careers.fold_batches() == 1
    with db.session() as s:
        _old_preview_finishes(s, tid, prefix)
    db.init_db()
    db.init_db()
    sent = []
    monkeypatch.setattr(notify, "_channels", lambda: [SimpleNamespace(name="telegram", send=sent.append)])
    monkeypatch.setattr(notify, "quiet_now", lambda *_: False)
    assert notify.flush_careers() == 1 and len(sent) == 1
    assert notify.flush_careers() == 0
    with db.session() as s:
        assert s.query(Notification).filter_by(sent=1).one().ref == prefix + str(tid)
