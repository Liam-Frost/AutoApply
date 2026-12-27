from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from autoapply import db, lifecycle, tasks, verification_recovery as r
from autoapply.agent import approval
from autoapply.models import Application, Draft, Job, Task, UNKNOWN
from autoapply.agent import approval as _approval


@pytest.fixture
def scenario(app_env, monkeypatch):
    clock = [datetime(2030, 1, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(r, "now", lambda: clock[0])
    db.set_setting("browser.nodriver_enabled", True)
    with db.session() as s:
        job = Job(source="manual", source_id="mock", apply_url="https://example.invalid/apply")
        a = Application(job=job, status="approved")
        draft = Draft(application=a, review_status="approved")
        s.add(draft)
        s.flush()
        ctx = dict(app_id=a.id, task=None, backend="playwright", mode="send", snapshot=r.signature(a))
        token = r.current.set(ctx)
    yield ctx, clock
    r.current.reset(token)


def state():
    with db.session() as s:
        return r.view(s, s.get(Application, r.current.get()["app_id"]))


def take(ctx):
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        a = s.get(Application, ctx["app_id"])
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        if not r.claim(s, a, task, "send"):
            return False
        task.status = "running"
        return True


def test_network_retries_survive_restart(scenario):
    ctx, clock = scenario
    for seconds in (900, 3600):
        assert r.remember("network")
        due = clock[0] + timedelta(seconds=seconds)
        db.reset_engine()
        assert state()["due"] == due.isoformat()
        with db.session() as s:
            job_id = s.get(Application, ctx["app_id"]).job_id
        tasks.enqueue("apply", ref=f"job:{job_id}", payload={"job_id": job_id})
        assert not take(ctx)
        clock[0] = due
        assert take(ctx)
    r.remember("network")
    assert state()["why"] == "network"
    assert state()["due"] == (clock[0] + timedelta(hours=1)).isoformat()


def test_timeout_before_submission_can_resume_verification(scenario):
    ctx, clock = scenario
    assert r.handoff(False, False)
    ctx.update(handoff="timeout")
    assert r.finish()["status"] == "cooldown"
    assert state()["next_backend"] == "nodriver"
    clock[0] += timedelta(hours=1)
    assert take(ctx)
    assert ctx["check"]
    assert r.handoff(False, False)
    ctx.update(handoff="timeout", prior=True, exposed=True)
    assert r.finish()["status"] == "cooldown"
    clock[0] += timedelta(hours=1)
    assert take(ctx)


def test_disabled_driver_never_falls_back(scenario):
    ctx, clock = scenario
    ctx.update(pinned=True)
    r.remember("cooldown", 3600)
    clock[0] += timedelta(hours=1)
    db.set_setting("browser.nodriver_enabled", False)
    assert not take(ctx)
    assert state()["why"] == "unavailable"
    with db.session() as s:
        other = Application(job=Job(source="manual", source_id="other"))
        s.add(other)
        s.flush()
        assert r.view(s, other) is None


def test_cancel_and_stale_card(scenario):
    ctx, clock = scenario
    r.remember("network")
    version = state()["generation"]
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(lambda _: r.action(ctx["app_id"], version, "pause"), range(2))) == 1
    assert not r.action(ctx["app_id"], version + 1, "continue")
    clock[0] += timedelta(hours=1)
    assert r.action(ctx["app_id"], version + 1, "continue")
    assert not r.action(ctx["app_id"], version + 1, "continue")
    assert take(ctx)


def test_deadline(scenario):
    ctx, clock = scenario
    with db.session() as s:
        s.get(Application, ctx["app_id"]).job.deadline = (clock[0] + timedelta(minutes=80)).isoformat()
    r.remember("cooldown", 3600)
    clock[0] += timedelta(minutes=60)
    assert take(ctx)
    ctx.update(network=True, retry_after=1200)
    assert r.finish()["status"] == "deadline"
    with db.session() as s:
        job = s.get(Application, ctx["app_id"]).job
        assert r.unsafe(job, clock[0] + timedelta(minutes=20))
        assert not r.unsafe(job, clock[0] + timedelta(minutes=19))
    assert state()["why"] == "deadline"
    assert state()["due"] is None


def rejection():
    return dict(role="possible_submission", candidate=True, reason="verification", error_code="CAPTCHA_FAILED",
                status=401, state="finished", retry_after=4500)


@pytest.mark.parametrize("risk", ["prior", "exposed", "missing", "mixed", "partial"])
def test_verification_evidence_distinguishes_rejection_from_uncertainty(scenario, risk):
    ctx, _ = scenario
    writes = [rejection()]
    if risk == "mixed":
        writes.append(dict(rejection(), state="pending"))
    if risk == "partial":
        writes[0].pop("error_code")
    ctx.update(intent=True, diagnostic=dict(click_seen=True, writes=writes))
    ctx[risk] = True
    if risk == "prior":
        assert r.finish()["status"] == "rejected"
        assert state()["due"] is not None
        return
    assert r.finish()["status"] == "unknown"
    assert not r.action(ctx["app_id"], state()["generation"], "continue")
    with db.session() as s:
        assert s.get(Application, ctx["app_id"]).status == UNKNOWN
        assert not s.query(Task).filter_by(kind="apply").count()


def test_complete_rejection_is_tried_again_after_the_cool_down(scenario):
    """The site refused the human verification. After its cool-down the application is tried again by itself - the
    applicant is not left with a reminder to press "continue". (A new verification is handed to them if the site asks.)"""
    ctx, clock = scenario
    token = (ctx["app_id"], ctx["snapshot"]["draft"], "approved")
    approval.reserve(token, {})
    ctx.update(diagnostic=dict(click_seen=True, writes=[rejection()]))
    assert r.finish()["status"] == "rejected"
    clock[0] += timedelta(hours=1)
    assert not take(ctx)
    clock[0] += timedelta(minutes=15)
    assert not take(ctx)              # (the cool-down is over: the recovery schedules the next try at once)
    assert state()["why"] == "resume" and state()["phase"] == "retry"
    with db.session() as s:
        assert not _approval.pressed(s.get(Draft, ctx["snapshot"]["draft"]))
        assert s.query(Task).filter_by(kind="mail", ref=f"confirm:{ctx['app_id']}").count() == 1
        retry = s.query(Task).filter_by(kind="apply", status="queued").one()
        with tasks.request_context(retry):
            assert not tasks.asked_now()
    assert take(ctx)
    approval.reserve(token, {})
    with pytest.raises(ValueError):
        approval.reserve(token, {})
    tasks.recover()
    assert state()["why"] == "unknown"


def test_complete_rejection_with_a_later_press_is_looked_into_first(scenario):
    from autoapply.agent.work import folder_of

    ctx, clock = scenario
    approval.reserve((ctx["app_id"], ctx["snapshot"]["draft"], "approved"), {})
    ctx.update(diagnostic=dict(click_seen=True, writes=[rejection()]))
    assert r.finish()["status"] == "rejected"
    folder = folder_of(ctx["app_id"])
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "journal.jsonl", "a", encoding="utf-8") as f:      # something was pressed after the refusal
        f.write('{"at": "2030-01-01T00:10:00", "kind": "sending"}\n')
    clock[0] += timedelta(hours=2)
    assert not take(ctx)
    assert state()["why"] == "ready"


def test_receipt_cancels_pending_once(scenario):
    ctx, _ = scenario
    r.remember("network")
    for _ in range(2):
        lifecycle.move(ctx["app_id"], "submitted", source="site")
    assert state() is None
    with db.session() as s:
        assert not s.query(Task).filter_by(kind="apply", status="queued").count()


def test_retry_header():
    assert r.retry_seconds({"Retry-After": "5400"}) == 5400
    assert not r.retry_seconds({"retry-after": "bad"})


def test_the_applicants_own_edit_keeps_the_approval_and_the_retry_time(scenario):
    """Their edit is their word on the record: the approval stays, and the recovery goes on with the edited version
    at the time it had (it used to need a fresh approval)."""
    from autoapply import drafts
    from autoapply.models import Draft

    ctx, clock = scenario
    did = ctx["snapshot"]["draft"]
    with db.session() as s:
        d = s.get(Draft, did)
        d.answers = [dict(id="q1", label="Availability", value="April")]
        ctx["snapshot"] = r.signature(d.application)
    ctx["pinned"] = True
    r.remember("cooldown", 7200)
    due = state()["due"]
    assert r.action(ctx["app_id"], state()["generation"], "pause")
    stale = state()["generation"]
    drafts.edit_answer(did, "q1", "May")
    assert state()["approved"]
    assert not r.action(ctx["app_id"], stale, "continue")
    with pytest.raises(drafts.AlreadyApproved):
        drafts.approve(did)
    assert state()["why"] == "resume" and state()["due"] == due
    assert state()["next_backend"] == "nodriver"
    with db.session() as s:
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert task.payload["approved_draft"] == did and task.payload["_recovery"] == state()["generation"]
        d = s.get(Draft, did)
        assert approval.unchanged(d)
        assert d.answers[0]["value"] == "May"
    assert not take(ctx)
    clock[0] += timedelta(hours=2)
    assert take(ctx)
    approval.reserve((ctx["app_id"], did, "approved"), {})


def test_radio_approval_matches_group_and_preserves_unused_permit(scenario):
    # The page layout suite keeps a Playwright loop on the main thread.
    with ThreadPoolExecutor(1) as pool:
        pool.submit(_check_radio_approval, scenario[0]).result()


def _check_radio_approval(ctx):
    from playwright.sync_api import sync_playwright
    from autoapply.models import Draft

    did = ctx["snapshot"]["draft"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content("""
            <fieldset><legend>Available?</legend>
              <label><input name=a type=radio data-aa="2" required>Yes</label>
              <label><input name=a type=radio checked>No</label>
            </fieldset>
            <div role=radiogroup aria-label="Relocate?" aria-required=true>
              <span role=radio aria-checked=true>Yes</span><span role=radio>No</span>
            </div>""")
        assert approval.radio_question(page, 2) == ["Available?", ["Yes", "No"]]
        with db.session() as s:
            d = s.get(Draft, did)
            d.answers = [dict(label="Available?", value="No"), dict(label="Relocate?", value="Yes")]
            d.schema = dict(url=page.url)
            assert approval.check_page(page, d) == []
        token = (ctx["app_id"], did, "approved")
        page.locator('[data-aa="2"]').check()
        # the form now differs from the record: a note for the run's record, not a stop
        notes = approval.reserve(token, {}, preflight=page)
        assert notes == ['The record says "No" for "Available?"; the form has "Yes".']
        with db.session() as s:
            assert _approval.pressed(s.get(Draft, did))
        approval.reserve(token, {}, page=page)
        browser.close()


def test_navigation_detaches_response_callback():
    import asyncio
    from collections import defaultdict
    from types import SimpleNamespace
    from nodriver import cdp
    from autoapply.nodriver_backend import Page

    handlers = defaultdict(list)

    async def send(command):
        if next(command)["method"] == "Page.navigate":
            for callback in handlers[cdp.network.ResponseReceived]:
                callback(SimpleNamespace(loader_id="doc", type_=cdp.network.ResourceType.DOCUMENT,
                                         response=SimpleNamespace(status=429, headers={"Retry-After": "60"})))
            return "frame", "doc", None

    tab = SimpleNamespace(send=send, handlers=handlers, add_handler=lambda key, fn: handlers[key].append(fn))
    with ThreadPoolExecutor(1) as pool:
        worker = SimpleNamespace(call=lambda coro, timeout: pool.submit(asyncio.run, coro).result(timeout))
        page = Page(SimpleNamespace(worker=worker), tab)
        for _ in range(3):
            result = page.goto("https://example.invalid", wait_until="commit")
            assert result.status == 429 and result.headers["retry-after"] == "60"
            assert not any(handlers.values())


@pytest.mark.parametrize("pressed", [False, True])
def test_verification_wait_credits_budget_on_both_sides_of_click(app_env, tmp_path, monkeypatch, pressed):
    from types import SimpleNamespace
    from autoapply.agent import run, verification
    from autoapply.agent.hands import Hands

    clock = [run.time.monotonic()]
    monkeypatch.setattr(run, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(verification, "probe", lambda page: (True, False, False))

    def wait(page, write, **options):
        assert options["pressed"] is pressed
        clock[0] += 45
        return "timeout" if pressed else "recheck"

    monkeypatch.setattr(verification, "handoff", wait)
    page = SimpleNamespace(url="https://example.invalid", on=lambda *args: None, remove_listener=lambda *args: None,
                           wait_for_timeout=lambda ms: None, evaluate=lambda js: (True, False, "unable to apply"))
    hands = Hands(page)
    desk = run.Desk(tmp_path, hands, site="local", mode="auto")
    desk.budget = run._Budget(10, 3, tmp_path)
    deadline = desk.budget.deadline
    hands.click = lambda **kw: hands.final_observation.wait() or "done"
    click = next(t.fn for t in desk.guard(hands.tools()) if t.name == "click")
    if pressed:
        desk.sending()
        click(selector="button")
    else:
        with pytest.raises(ValueError, match="recheck"):
            click(selector="button")
    assert desk.human_seconds == 45 and desk.budget.deadline == deadline + 45
    desk.budget.spend()


@pytest.mark.parametrize("path,visible,status,body,expected", [
    ("/api/jobs/123/apply", False, 200, "{}", "awaiting_receipt"),
    ("/api/jobs/123/apply", True, 200, "{}", "visible_challenge"),
    ("/api/jobs/123/apply", False, 401, "{}", "inspect_page"),
    ("/api/jobs/123/apply", False, 200, '{"error":"verification failed"}', "inspect_page"),
    ("/api/application/save", False, 200, "{}", "inspect_page"),
])
def test_background_challenge_after_application_response(scenario, monkeypatch, path, visible, status, body, expected):
    from autoapply.agent import submission, verification

    ctx, _ = scenario
    calls = []
    monkeypatch.setattr(submission, "_STALL_SECONDS", 0)
    monkeypatch.setattr(verification, "probe", lambda page: (visible, False, False))
    monkeypatch.setattr(verification, "handoff", lambda *args, **kw: calls.append(kw) or "timeout")

    class Page:
        url = "https://example.invalid/apply"

        def evaluate(self, code):
            return (True, False, "") if code == submission._STATE else ""

        def wait_for_timeout(self, ms):
            pass

    trace = submission.Observation(Page(), lambda kind, **event: ctx.update(diagnostic=event))
    for key, route, code, payload in [(1, path, status, body),
                                      (2, "/cdn-cgi/challenge-platform/abc", 200, "{}")]:
        trace.begin(key, "POST", "https://example.invalid" + route)
        trace.headers(key, code)
        trace.complete(key, payload)
    trace.wait(timeout=1)
    assert trace.decision == expected
    if expected == "awaiting_receipt":
        assert not calls and not trace.receipt_seen
        ctx.update(mode="auto", intent=True)
        assert r.finish()["status"] == "unknown"
        with db.session() as s:
            assert s.get(Application, ctx["app_id"]).status == UNKNOWN
            assert s.query(Task).filter_by(kind="mail", ref=f"confirm:{ctx['app_id']}").count() == 1
            assert not s.query(Task).filter_by(kind="apply", status="queued").count()
    elif visible:
        assert len(calls) == 1 and calls[0]["pressed"]
    else:
        assert not calls


def test_real_handoff_timeout(scenario, monkeypatch):
    from types import SimpleNamespace
    from autoapply.agent import verification, work
    from autoapply import remote

    ctx, _ = scenario
    calls = []
    monkeypatch.setattr(remote, "announce", lambda w: calls.append(w.id))

    class Writer:
        folder = work.folder_of(ctx["app_id"])

        def write(self, kind, **kwargs):
            pass

    page = SimpleNamespace(context=SimpleNamespace(_native_handoff=True), is_closed=lambda: False,
                           wait_for_timeout=lambda ms: None)
    assert verification.handoff(page, Writer().write, pressed=False, seconds=0) == "timeout"
    assert len(calls) == 1
    assert r.finish()["status"] == "cooldown"


@pytest.mark.parametrize("already_shown", [False, True])
def test_direct_native_control_without_card_click(scenario, monkeypatch, already_shown):
    from types import SimpleNamespace
    from autoapply import remote
    from autoapply.agent import verification, native_handoff as native, work

    ctx, _ = scenario
    events = []
    monkeypatch.setattr(remote, "announce", lambda w: None)
    monkeypatch.setattr(verification, "probe", lambda page: (False, True, False))
    monkeypatch.setattr(native, "_ForegroundWatch", lambda pid: SimpleNamespace(active=lambda: pid == 123, close=lambda: None))

    class Writer:
        folder = work.folder_of(ctx["app_id"])

        def write(self, kind, **event):
            events.append(event["state"])

    def give_back(ms):
        card, = native.windows()
        if card["phase"] != "shown":
            return      # (given back already: the loop may wait once more before it reads the command - slow CI runners do)
        assert native.command(card["id"], "finish")
        monkeypatch.setattr(native.time, "time", lambda: start + 1)

    start = native.time.time()
    context = SimpleNamespace(_native_handoff=True, _native_shown=already_shown,
                              browser=SimpleNamespace(_process=SimpleNamespace(pid=123)))
    page = SimpleNamespace(context=context, is_closed=lambda: False, wait_for_timeout=give_back)
    assert verification.handoff(page, Writer().write, pressed=False, seconds=5) == "recheck"
    assert events == ["waiting", "native_control", "recheck"]
    assert r.finish() is None and not ctx.get("exposed")
    with db.session() as s:
        assert not s.query(Task).filter_by(kind="apply", status="queued").count()


@pytest.mark.parametrize("pinned", [True, False])
def test_manual_scheduled_check_preserves_handoff_window(scenario, monkeypatch, pinned):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from autoapply import browser, nodriver_backend
    from autoapply.agent import work, run

    ctx, clock = scenario
    db.set_setting("submit.policy", "hand_over")
    db.set_setting("agent.show_window", True)
    db.set_setting("browser.executable", "mock")
    with db.session() as s:
        app = s.get(Application, ctx["app_id"])
        ctx["snapshot"] = r.signature(app)
        jid = app.job_id
    if pinned:
        assert r.handoff(False, False)
        ctx["handoff"] = "timeout"
        assert r.finish()["status"] == "cooldown"
    else:
        assert r.remember("network")
    clock[0] += timedelta(hours=1)
    with db.session() as s:
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        task.status = "running"
        tid = task.id

    calls, transfers, modes = [], [], []
    monkeypatch.setattr(browser, "open_page", browser.real_open_page)
    monkeypatch.setattr(browser, "no_screen", lambda: False)
    monkeypatch.delenv("AUTOAPPLY_ORDINARY_HIDDEN", raising=False)
    monkeypatch.delenv("AUTOAPPLY_WINDOWS_IN_FRONT", raising=False)
    monkeypatch.setattr(browser, "load_state", lambda site: transfers.append("load"))
    monkeypatch.setattr(browser, "save_state", lambda *args: transfers.append("save"))

    def opened(state, **kwargs):
        calls.append((state, kwargs["away"], kwargs["profile"]))
        return nullcontext(SimpleNamespace(context=object()))

    def ordinary(site, **kwargs):
        calls.append((kwargs["headless"], kwargs["native_profile_only"]))
        return nullcontext(SimpleNamespace(context=object()))

    def apply(*args, **kwargs):
        modes.append(kwargs["mode"])
        return run.Result(stopped="timeout")

    monkeypatch.setattr(nodriver_backend, "open_page", opened)
    if not pinned:
        monkeypatch.setattr(browser, "open_page", ordinary)
    monkeypatch.setattr(run, "apply", apply)
    monkeypatch.setattr(work, "_after", lambda *args: {"status": "tested"})
    assert work.work(jid, task_id=tid)["status"] == "tested"
    assert modes == ["hand_over"]
    if not pinned:
        assert calls == [(False, False)]
        assert transfers == ["save"]
        return
    assert not transfers
    (state_used, away, profile), = calls
    assert state_used is None and away and profile


def test_do_it_now_clears_a_recoverys_delay_and_one_worker_claims_it(scenario):
    """"Do it now" is the applicant's word: the recovery's own waiting time gives way (it used to stay)."""
    ctx, clock = scenario
    r.remember("network")
    with db.session() as s:
        tid = s.query(Task).filter_by(kind="apply").one().id
    tasks.first(tid)
    with db.session() as s:
        assert s.get(Task, tid).due_at is None
        assert datetime.fromisoformat(s.get(r.Recovery, ctx["app_id"]).state["due"]) <= clock[0]

    def acquire(_):
        token = r.current.set({})
        try:
            with db.session() as s:
                s.execute(text("BEGIN IMMEDIATE"))
                return r.claim(s, s.get(Application, ctx["app_id"]), s.get(Task, tid), "send")
        finally:
            r.current.reset(token)

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(acquire, range(2))) == 1


def test_unknown_write_and_receipt():
    for extra in (dict(receipt_seen=True), dict(handoff_decision="receipt_signal"),
                  dict(writes=[rejection(), dict(role="unknown", candidate=False, status=200)])):
        event = {"click_seen": True, "writes": [rejection()], **extra}
        assert not r.evidence(event)[1]


def test_verification_with_missing_listener_blocks_replay(scenario):
    from autoapply.agent import run, work
    ctx, _ = scenario
    with db.session() as s:
        app = s.get(Application, ctx["app_id"])
        app.drafts[-1].review_status = "superseded"
        ctx.update(snapshot=r.signature(app), mode="auto")
        job_id = app.job_id
    approval.reserve((ctx["app_id"], ctx["snapshot"]["draft"], "superseded"), {})
    ctx.update(missing=True, handoff="timeout", pinned=True)
    folder = work.folder_of(ctx["app_id"])
    folder.mkdir(parents=True, exist_ok=True)
    result = work._after(ctx["app_id"], job_id, "", "", "auto", run.Result(stopped="timeout"),
                         folder, None, False, "playwright")
    assert result["status"] == "unknown"
    with db.session() as s:
        assert not s.query(Task).filter_by(kind="apply").count()


def test_ordinary_auto_retries_after_no_response(scenario):
    from autoapply.agent import run, work
    ctx, _ = scenario
    with db.session() as s:
        app = s.get(Application, ctx["app_id"])
        app.drafts[-1].review_status = "superseded"
        ctx.update(snapshot=r.signature(app), mode="auto", prior=True)
        jid = app.job_id
    approval.reserve((ctx["app_id"], ctx["snapshot"]["draft"], "superseded"), {})
    folder = work.folder_of(ctx["app_id"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "journal.jsonl").write_text('{"kind":"sending"}\n')
    result = work._after(ctx["app_id"], jid, "", "", "auto", run.Result(stopped="timeout"),
                         folder, None, False, "playwright")
    assert result["status"] == "pressed_no_answer"
    assert state() is None
    with db.session() as s:
        assert s.query(Task).filter_by(kind="apply", status="queued").one().due_at


def test_rejected_history_survives_fresh_context(scenario):
    from autoapply.agent import work
    ctx, clock = scenario
    folder = work.folder_of(ctx["app_id"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "journal.jsonl"
    path.write_text('{"kind":"sending"}\n')
    approval.reserve((ctx["app_id"], ctx["snapshot"]["draft"], "approved"), {})
    ctx.update(diagnostic=dict(click_seen=True, writes=[rejection()]))
    assert r.finish()["status"] == "rejected"
    clock[0] += timedelta(hours=2)
    assert not take(ctx)
    assert state()["why"] == "resume"      # (tried again by itself after the cool-down)
    db.reset_engine()
    fresh = dict(app_id=ctx["app_id"])
    token = r.current.set(fresh)
    try:
        assert take(fresh)
        assert not r.history(folder, fresh["settled"])
        with path.open("a") as f:
            f.write('{"kind":"sending"}\n')
        assert r.history(folder, fresh["settled"])
    finally:
        r.current.reset(token)


def test_receipt_settles_and_notifies_once(scenario, monkeypatch):
    from autoapply.agent import run, work
    ctx, _ = scenario
    sent = []
    monkeypatch.setattr(work, "_sent", lambda *args: sent.append(args))
    monkeypatch.setattr(work, "_sign_in_not_needed", lambda site: None)
    with db.session() as s:
        jid = s.get(Application, ctx["app_id"]).job_id
    r.remember("network")
    result = run.Result(outcome="submitted", record={"confirmation": dict(
        words="Thank you for applying", url="https://example.invalid/apply", ties_to_posting="same posting")})
    for _ in range(2):
        work.settle(ctx["app_id"], jid, "", "", "send", result, work.folder_of(ctx["app_id"]))
    assert len(sent) == 1
    assert state() is None


def test_wrong_posting_cannot_settle(scenario):
    from autoapply.agent import run, work
    ctx, _ = scenario
    with db.session() as s:
        jid = s.get(Application, ctx["app_id"]).job_id
    r.remember("running")
    result = run.Result(outcome="submitted", record={"confirmation": dict(
        words="Received", url="https://example.invalid/jobs/other", ties_to_posting="different position")})
    work.settle(ctx["app_id"], jid, "", "", "send", result, work.folder_of(ctx["app_id"]))
    assert state()["why"] == "unknown"


def test_a_receipt_naming_the_number_as_the_site_writes_it_settles(scenario):
    """A real receipt on the site's own home page named the requisition as the site writes it, without the program's
    prefix; it was filed as an unknown outcome."""
    from autoapply.agent import run, work
    ctx, _ = scenario
    with db.session() as s:
        job = s.get(Application, ctx["app_id"]).job
        job.source_id, jid = "acme:R-0000123456", job.id
    r.remember("running")
    result = run.Result(outcome="submitted", record={"confirmation": dict(
        words="Application Received", url="https://example.invalid/home/completed",
        ties_to_posting="The list shows Job Req R-0000123456 with status Application Received")})
    assert work.settle(ctx["app_id"], jid, "", "", "send", result, work.folder_of(ctx["app_id"]))["status"] == "submitted"


def test_native_exposure_after_click(scenario, monkeypatch):
    from autoapply.agent import verification, native_handoff, work
    from autoapply import remote
    from types import SimpleNamespace
    ctx, _ = scenario
    ctx.update(intent=True, diagnostic=dict(click_seen=True, writes=[rejection()]))
    monkeypatch.setattr(remote, "announce", lambda w: None)
    monkeypatch.setattr(verification, "probe", lambda _: (False, True, False))

    def show(owner, *args):
        owner.exposed = True
        return "check_result"

    monkeypatch.setattr(native_handoff.Owner, "tick", show)

    class Writer:
        folder = work.folder_of(ctx["app_id"])

        def write(self, *args, **kw):
            pass

    page = SimpleNamespace(context=SimpleNamespace(_native_handoff=True), is_closed=lambda: False,
                           wait_for_timeout=lambda ms: None)
    assert verification.handoff(page, Writer().write, pressed=True) == "check_result"
    assert r.finish()["status"] == "unknown"
    assert state()["why"] == "unknown"


def test_card_and_detail_share_recovery(scenario):
    from autoapply.api.main import list_todos, get_application, recovery_action
    from fastapi import HTTPException
    ctx, _ = scenario
    r.remember("cooldown", 3600)
    card = next(t for t in list_todos() if t.get("recovery"))
    data = get_application(ctx["app_id"])["recovery"]
    assert data == card["recovery"]
    payload = dict(command="pause", generation=data["generation"])
    assert recovery_action(ctx["app_id"], payload)["ok"]
    with pytest.raises(HTTPException) as conflict:
        recovery_action(ctx["app_id"], payload)
    assert conflict.value.status_code == 409
    assert state()["why"] == "paused"


def test_success_clears_cards(scenario):
    ctx, _ = scenario
    r.remember("network")
    lifecycle.move(ctx["app_id"], "submitted", source="site")
    assert state() is None


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows desktop ownership")
def test_windows_desktop_isolation(monkeypatch):
    import os
    import runpy
    from pathlib import Path

    desktop = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "windows_test_desktop.py"))
    name = os.environ["AUTOAPPLY_TEST_DESKTOP"]
    assert desktop["check_desktop"](name) == name
    with pytest.raises(RuntimeError):
        desktop["check_desktop"](name + "-other")
    monkeypatch.setattr(desktop["win32service"], "OpenInputDesktop",
                        lambda *args: desktop["win32service"].GetThreadDesktop(desktop["win32api"].GetCurrentThreadId()))
    with pytest.raises(RuntimeError):
        desktop["check_desktop"](name)


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows foreground events")
def test_brief_activation_between_checks():
    import ctypes
    import os
    import time
    from ctypes import wintypes
    import win32con
    import win32gui
    from autoapply.agent.native_handoff import _ForegroundWatch

    # Use an invisible window to exercise event delivery without moving keyboard focus.
    window = win32gui.CreateWindow("STATIC", "", 0, 0, 0, 1, 1, 0, 0, 0, None)
    try:
        import win32process
        import win32service
        thread, pid = win32process.GetWindowThreadProcessId(window)
        desktop = win32service.GetThreadDesktop(thread)
        assert pid == os.getpid()
        assert win32service.GetUserObjectInformation(desktop, win32con.UOI_NAME) == os.environ["AUTOAPPLY_TEST_DESKTOP"]
        watch = _ForegroundWatch(os.getpid())
        try:
            assert not watch.active()
            ctypes.windll.user32.NotifyWinEvent(win32con.EVENT_SYSTEM_FOREGROUND, wintypes.HWND(window), 0, 0)
            until = time.monotonic() + 2
            while not watch.active() and time.monotonic() < until:
                time.sleep(0.01)
            assert watch.active()
            assert not win32gui.IsWindowVisible(window)
        finally:
            watch.close()
    finally:
        win32gui.DestroyWindow(window)


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows desktop ownership")
def test_chrome_stays_on_test_desktop_during_handoff():
    import os
    import win32api
    import win32con
    import win32gui
    import win32process
    import win32service

    from autoapply.browser import find_chrome, show_window
    from autoapply.nodriver_backend import open_page

    pytest.importorskip("nodriver")
    executable = find_chrome()
    if not executable:
        pytest.skip("Chrome or Edge is required")
    expected = os.environ["AUTOAPPLY_TEST_DESKTOP"]

    def desktop_name(desktop):
        return win32service.GetUserObjectInformation(desktop, win32con.UOI_NAME)

    def check_windows(pid):
        desktops = set()

        def visit(hwnd, _):
            tid, owner = win32process.GetWindowThreadProcessId(hwnd)
            if owner == pid and win32gui.IsWindowVisible(hwnd):
                desktops.add(desktop_name(win32service.GetThreadDesktop(tid)))
            return True

        win32gui.EnumWindows(visit, None)
        assert desktops == {expected}
        assert expected != desktop_name(win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS))

    assert expected == desktop_name(win32service.GetThreadDesktop(win32api.GetCurrentThreadId()))
    with open_page(None, headless=False, executable=executable, args=["--no-proxy-server"], away=True) as page:
        pid = page.context.browser._process.pid
        check_windows(pid)
        assert show_window(page)
        check_windows(pid)


def test_cancelling_a_scheduled_recovery_cancels_it(scenario):
    """The applicant cancels the retry the recovery scheduled: it is cancelled (it used to be turned into a pause)."""
    ctx, _ = scenario
    r.remember("network")
    with db.session() as s:
        tid = s.query(Task).filter_by(kind="apply", status="queued").one().id
    tasks.cancel(tid)
    with db.session() as s:
        assert s.get(Task, tid).status == "cancelled"
        assert s.get(r.Recovery, ctx["app_id"]) is None
    assert state() is None


def test_a_recovery_run_that_fails_on_its_way_is_tried_again(scenario, monkeypatch):
    """A scheduled recovery whose run failed for a passing reason (the browser would not start) is scheduled again,
    not left paused for the applicant."""
    from autoapply.agent import work

    ctx, clock = scenario
    r.remember("network")
    clock[0] += timedelta(minutes=15)
    with db.session() as s:
        app = s.get(Application, ctx["app_id"])
        jid, tid = app.job_id, s.query(Task).filter_by(kind="apply", status="queued").one().id

    def fails(job_id, **kwargs):
        with db.session() as s:
            s.execute(text("BEGIN IMMEDIATE"))
            task = s.get(Task, tid)
            assert r.claim(s, s.get(Application, ctx["app_id"]), task, "send")
            task.status = "running"
        raise RuntimeError("the browser would not start")

    monkeypatch.setattr(work, "_work", fails)
    with pytest.raises(RuntimeError):
        work.work(jid, task_id=tid)
    assert state()["why"] == "network"
    with db.session() as s:
        again = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert again.id != tid and again.payload["_recovery"] == state()["generation"] and again.due_at is not None


def test_a_receipt_naming_a_longer_number_does_not_settle(scenario):
    """Another posting on the same site whose number begins with this one's is not this posting."""
    from autoapply.agent import run, work
    ctx, _ = scenario
    with db.session() as s:
        job = s.get(Application, ctx["app_id"]).job
        job.source_id, jid = "acme:R-0000123456", job.id
    r.remember("running")
    result = run.Result(outcome="submitted", record={"confirmation": dict(
        words="Application Received", url="https://example.invalid/home/completed",
        ties_to_posting="The list shows Job Req R-00001234567 with status Application Received")})
    work.settle(ctx["app_id"], jid, "", "", "send", result, work.folder_of(ctx["app_id"]))
    assert state()["why"] == "unknown"

def isolated_verification_page(test):
    # UI tests keep a Playwright loop on the main thread. Preserve the recovery context in the worker.
    from contextvars import copy_context
    from functools import wraps

    @wraps(test)
    def run(*args, **kwargs):
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(copy_context().run, test, *args, **kwargs).result()
    return run


@isolated_verification_page
def test_restriction_in_verification_frame_is_not_a_human_task(scenario):
    from playwright.sync_api import sync_playwright
    from autoapply.agent import verification

    with sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content('<iframe title="captcha" sandbox="allow-scripts" srcdoc="Verify you are human"></iframe>')
        assert verification.probe(page)[0] is True
        page.frames[1].evaluate("document.body.textContent='Access is temporarily restricted'")
        assert verification.probe(page) == verification.RESTRICTED
        page.set_content("<h1>Access is temporarily restricted</h1>")
        assert verification.probe(page) == verification.RESTRICTED
        page.set_content('<p>Enter the verification code to confirm you are human</p><input autocomplete="one-time-code">')
        assert verification.probe(page) == (False, True, False)
        browser.close()

    ctx, _ = scenario
    ctx.update(handoff="restricted", exposed=True, prior=True)
    assert r.finish()["status"] == "cooldown"
    assert state()["due"] is not None

@isolated_verification_page
def test_completed_widget_returns_original_login_to_agent(scenario, monkeypatch):
    from playwright.sync_api import sync_playwright
    from autoapply import remote
    from autoapply.agent import verification, work
    ctx, _ = scenario
    events = []

    class Writer:
        folder = work.folder_of(ctx["app_id"])

        def write(self, kind, **event):
            events.append(event["state"])

    with sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("""<form><input type=email><div class="h-captcha"><iframe title="hCaptcha"></iframe>
            <textarea hidden name="h-captcha-response"></textarea></div><button>Continue</button></form>""")
        assert verification.probe(page)[0]
        page.context._native_handoff = page.context._native_shown = True
        monkeypatch.setattr(remote, "announce", lambda w: page.evaluate("document.querySelector('textarea').value='synthetic'"))
        assert verification.handoff(page, Writer().write, pressed=False, seconds=6) == "recheck"
        assert events == ["waiting", "native_control", "recheck"]
        assert r.finish() is None
        assert not verification.probe(page)[0] and not page._verification_private
        page.evaluate("document.querySelector('textarea').value=''")
        assert verification.probe(page)[0]
        browser.close()


def test_maintenance_after_verification_resumes_without_contact_or_failed_card(scenario, tmp_path):
    from types import SimpleNamespace
    from autoapply.agent import run
    from autoapply.agent.hands import Hands
    from autoapply.models import Todo

    ctx, clock = scenario
    with db.session() as s:
        app = s.get(Application, ctx["app_id"])
        task = Task(kind="apply", ref=f"job:{app.job_id}", status="running",
                    payload={"job_id": app.job_id, "input_id": 23, "consent_ids": {"web": 55}})
        s.add(task)
        s.flush()
        ctx.update(pinned=True, check=True, task=task.id)
    page = SimpleNamespace(evaluate=lambda *_: "Sorry, we are currently undergoing maintenance. Please wait...")
    desk = run.Desk(tmp_path, Hands(page), site="icims:example", mode="send")
    assert "resume automatically" in desk.change_browser("Try another browser")
    assert desk.other_browser == ctx["next_browser"] == "nodriver" and not desk.send_blocked
    assert r.finish()["status"] == "network"
    assert state()["due"] == (clock[0] + timedelta(minutes=15)).isoformat()
    assert state()["message"] == r.T("server.recovery.maintenance")
    with db.session() as s:
        assert not s.query(Todo).filter_by(ref=f"recovery:{ctx['app_id']}", status="open").count()
        retry = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert retry.payload["input_id"] == 23 and retry.payload["consent_ids"] == {"web": 55}
    db.reset_engine()
    clock[0] += timedelta(minutes=15)
    app_id = ctx["app_id"]
    ctx.clear()
    ctx["app_id"] = app_id
    assert take(ctx)
    assert not r.navigation(ctx, SimpleNamespace(status=200), SimpleNamespace(evaluate=lambda *_: "Apply now"))
    assert r.finish() is None
    assert r.remember("idle")
    assert state() is None


def test_scheduled_outage_respects_retry_after_and_explicit_pause(scenario):
    from autoapply.models import Todo
    from types import SimpleNamespace

    ctx, clock = scenario
    ctx.update(check=True, pinned=True)
    assert r.navigation(ctx, SimpleNamespace(status=503, headers={"Retry-After": "7200"}),
                        SimpleNamespace(evaluate=lambda *_: "Service unavailable"))
    assert r.finish()["status"] == "network"
    assert not ctx.get("alert")
    with db.session() as s:
        assert s.get(r.Application, ctx["app_id"]).status == "recon"
        assert not s.query(Todo).filter_by(ref=f"recovery:{ctx['app_id']}", status="open").count()
        tid = s.query(Task).filter_by(kind="apply", status="queued").one().id
    tasks.first(tid)
    assert state()["due"] == (clock[0] + timedelta(hours=2)).isoformat()
    assert not take(ctx)
    assert r.action(ctx["app_id"], state()["generation"], "pause")
    clock[0] += timedelta(hours=3)
    assert state()["why"] == "paused"
    assert state()["due"] is None


def test_previous_handoff_allows_an_ordinary_browser_change(scenario, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from autoapply import browser
    from autoapply.agent import run
    from autoapply.agent.hands import Hands

    ctx, _ = scenario
    ctx.update(pinned=True, check=True)
    monkeypatch.setattr(browser, "in_use", lambda: ("nodriver", None))
    desk = run.Desk(tmp_path, Hands(SimpleNamespace(evaluate=lambda *_: "")), site="generic:example.test", mode="auto")
    assert "ends here" in desk.change_browser("The form does not render correctly")
    assert desk.other_browser == "playwright" and not ctx["pinned"]
    assert not ctx.get("handoff")


@isolated_verification_page
def test_maintenance_page_excludes_working_forms_and_job_descriptions(app_env):
    from autoapply import browser
    from autoapply.agent import verification

    with browser.open_page(None, backend="playwright") as page:
        page.set_content("<h1>Sorry, we are currently undergoing maintenance. Please wait...</h1>")
        assert verification.maintenance_page(page)
        page.set_content("<h1>Maintenance engineer</h1><p>Support systems during scheduled maintenance.</p>")
        assert not verification.maintenance_page(page)
        page.set_content("<p>The site is under maintenance</p><input type=email>")
        assert not verification.maintenance_page(page)


def test_legacy_blocked_can_resume_without_changing_delivery_mode(scenario):
    ctx, _ = scenario
    assert r.remember("blocked")
    assert state()["can_continue"]
    assert r.action(ctx["app_id"], state()["generation"], "continue")
    assert take(ctx)

@pytest.mark.parametrize("both_down", [False, True])
def test_pinned_startup_failure_needs_no_user_action(scenario, monkeypatch, both_down):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from autoapply import browser, browser_policy
    from autoapply.agent import work, run
    from autoapply.models import Todo
    ctx, clock = scenario
    ctx["pinned"] = True
    assert r.remember("network")
    clock[0] += timedelta(minutes=15)
    with db.session() as s:
        jid = s.get(Application, ctx["app_id"]).job_id
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        task.status = "running"
        tid = task.id
    calls = []

    @contextmanager
    def opened(site, **options):
        calls.append((browser_policy.select(site).backend, options["native_profile_only"]))
        if len(calls) == 1 or both_down:
            raise RuntimeError("mock startup failure")
        yield SimpleNamespace(context=object())

    monkeypatch.setattr(browser, "open_page", opened)
    monkeypatch.setattr(run, "apply", lambda *args, **kwargs: run.Result(stopped="timeout"))
    monkeypatch.setattr(work, "_after", lambda *args: {"status": "tested"})
    result = work.work(jid, task_id=tid)
    assert calls == [("nodriver", True), ("playwright", True)]
    assert result["status"] == ("network" if both_down else "tested")
    if both_down:
        assert state()["due"]
        with db.session() as s:
            assert not s.query(Todo).filter_by(ref=f"recovery:{ctx['app_id']}", status="open").count()


def test_retry_keeps_review_scope_without_inheriting_headless_window(scenario):
    ctx, _ = scenario
    with db.session() as s:
        app = s.get(Application, ctx["app_id"])
        task = Task(kind="apply", ref=f"job:{app.job_id}", status="running",
                    payload={"background_only": True, "instructions": "review"})
        s.add(task)
        s.flush()
        ctx["task"] = task.id
    assert r.remember("network")
    with db.session() as s:
        retry = s.query(Task).filter_by(kind="apply", status="queued").one()
        assert retry.payload["instructions"] == "review"
        assert "background_only" not in retry.payload


def test_nodriver_restricted_frame(app_env):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from autoapply import browser, nodriver_backend
    from autoapply.agent import verification

    chrome = browser.find_chrome()
    if not chrome:
        pytest.skip("Chrome unavailable")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = (f'<iframe title="captcha" src="http://localhost:{self.server.server_port}/challenge"></iframe>'
                    if self.path == "/" else "Access is temporarily restricted")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with nodriver_backend.open_page(None, headless=True, executable=chrome, args=["--site-per-process"]) as page:
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.wait_for_timeout(500)
                assert verification.probe(page) == verification.RESTRICTED
                page.evaluate("() => document.querySelector('iframe').remove()")
                assert verification.probe(page) != verification.RESTRICTED
        finally:
            server.shutdown()


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_transient_http_retry_starts_soon_and_backs_off(scenario, status):
    from types import SimpleNamespace

    ctx, clock = scenario
    for seconds in (60, 120, 240):
        assert r.navigation(ctx, SimpleNamespace(status=status, headers={}), SimpleNamespace(evaluate=lambda *_: ""))
        assert r.finish()["status"] == "network"
        clock[0] += timedelta(seconds=seconds)
        assert state()["due"] == clock[0].isoformat()
        assert take(ctx)


def test_a_receipt_on_another_host_is_tied_by_what_it_says(scenario):
    """The employer's careers page hands over to the applicant-tracking site, and the receipt is there. Its words
    name the posting: that is the tie. A receipt elsewhere that names another position still is not this one's."""
    ctx, _ = scenario
    with db.session() as s:
        job = s.get(Application, ctx["app_id"]).job
        job.title, jid = "Backend Developer Intern", job.id
    receipt = dict(words="Thank you for applying", url="https://acme.wd1.myworkdayjobs.example/userHome",
                   ties_to_posting="The page lists Backend Developer Intern as submitted today")
    assert r.matches(receipt, receipt["url"], jid)
    assert not r.matches({**receipt, "ties_to_posting": "The page lists Data Analyst as submitted"}, receipt["url"], jid)
    assert not r.matches({**receipt, "url": "file:///C:/receipt.html"}, "file:///C:/receipt.html", jid)


def test_a_reminder_of_before_is_never_taken_for_a_retry(scenario):
    """A "remind me later" written by an earlier build asked for a reminder, not for the application to be sent: its
    timed task takes nothing up, and the application waits for the applicant as it did."""
    ctx, clock = scenario
    with db.session() as s:
        a = s.get(Application, ctx["app_id"])
        row = r.Recovery(application_id=a.id, generation=3, phase="reminder",
                         state={"previous": "blocked", "due": clock[0].isoformat(), "snapshot": r.signature(a)})
        s.add_all([row, Task(kind="apply", ref=f"job:{a.job_id}", payload={"job_id": a.job_id, "_recovery": 3}, due_at=clock[0])])
    clock[0] += timedelta(hours=1)
    assert not take(ctx)
    assert (state()["phase"], state()["why"]) == ("needs_you", "blocked")


def test_what_the_agent_read_after_a_verification_is_its_report(scenario):
    """A verification stood in the way, and then the agent read the page: the posting is closed, nothing went out. That
    is the outcome - it used to be overruled as "outcome unknown" because a verification had been met."""
    from autoapply.agent import run, work
    ctx, _ = scenario
    with db.session() as s:
        app = s.get(Application, ctx["app_id"])
        app.drafts[-1].review_status = "superseded"
        ctx.update(snapshot=r.signature(app), mode="auto")
        jid = app.job_id
    ctx.update(missing=True, handoff="timeout", pinned=True)
    folder = work.folder_of(ctx["app_id"])
    folder.mkdir(parents=True, exist_ok=True)
    gone = run.Result(outcome="gone", record={"summary": "The posting says it is no longer accepting applications.",
                                              "not_sent": "The form was replaced by 'This position is closed'."})
    result = work._after(ctx["app_id"], jid, "", "", "auto", gone, folder, None, False, "playwright")
    # (with no report, the same run is the recovery's: a cooldown, or an unknown outcome)
    assert result.get("status") not in ("unknown", "cooldown") and state() is None
    with db.session() as s:
        assert s.get(Application, ctx["app_id"]).status != "submit_unknown"


def test_a_receipt_that_names_another_postings_number_is_not_tied_by_the_title(scenario):
    """Two postings of one employer share a title. The receipt names the other one's number: it is that one's."""
    ctx, _ = scenario
    with db.session() as s:
        job = s.get(Application, ctx["app_id"]).job
        job.title, job.source_id, jid = "Software Engineer Intern", "acme:R-0000123456", job.id
    receipt = dict(words="Thank you for applying", url="https://acme.wd1.myworkdayjobs.example/userHome",
                   ties_to_posting="Applied: Software Engineer Intern (R-0000123456)")
    assert r.matches(receipt, receipt["url"], jid)
    assert r.matches({**receipt, "ties_to_posting": "Applied: Software Engineer Intern"}, receipt["url"], jid)
    assert not r.matches({**receipt, "ties_to_posting": "Applied: Software Engineer Intern (R-0000999999)"}, receipt["url"], jid)
    # a number in the title, or one of another length beside it, is not another posting's number
    with db.session() as s:
        job = s.get(Job, jid)
        job.title, job.source_id = "Software Development Engineer Intern - 2027", "1234567"
    for tie in ("Software Development Engineer Intern - 2027", "Software Development Engineer Intern - 2027, applied 2026 12 24",
                "Software Development Engineer Intern - 2027 (1234567)"):
        assert r.matches({**receipt, "ties_to_posting": tie}, receipt["url"], jid)
    assert not r.matches({**receipt, "ties_to_posting": "Software Development Engineer Intern - 2027 (7654321)"}, receipt["url"], jid)
