"""Run a real queue transition with an approved draft and isolated, synthetic pages."""
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from autoapply import browser, browser_policy, db, tasks, verification_recovery as recovery
from autoapply.agent import run, site_wait, work
from autoapply.models import Application, Task, Todo, VerificationRecovery
from test_onboarding_delivery import delivery_flow  # noqa: F401


FORM = "https://example.invalid/jobs/123/apply"


def _blocked(page, *args, **kwargs):
    recovery.current.get().update(handoff="restricted", blocked_url=FORM + "?state=private#form", next_browser="nodriver")
    return run.Result("other_browser", {"browser": "nodriver"}, steps=12, seconds=71)


def _unexpected(*args, **kwargs):
    pytest.fail("A scheduled site check ran the model")


def _state(flow, *, requested=False):
    with db.session() as s:
        app = s.get(Application, flow.aid)
        view = recovery.view(s, app)
        row = s.get(VerificationRecovery, flow.aid)
        assert "private" not in str(row.state)
        if view["phase"] == "retry":
            assert app.status == "recon"
            assert not s.query(Todo).filter_by(status="open", ref=f"recovery:{flow.aid}").count()
            task = s.query(Task).filter_by(status="queued", kind="apply").one()
            assert task.payload["_recovery"] == view["generation"]
            assert task.payload["manifest_id"] == flow.mid and task.payload["approved_draft"] == flow.did
            assert bool(task.payload.get("_by_hand")) == requested
        return view


def _due(flow):
    flow.clock[0] = datetime.fromisoformat(_state(flow)["due"])


def test_check_actual_form_without_spending_then_resume_once(delivery_flow, monkeypatch):
    flow = delivery_flow
    folder = work.folder_of(flow.aid)
    budget = work._spent_so_far(folder)
    assert flow.perform(_blocked)["status"] == "cooldown"
    assert _state(flow)["next_backend"] == "nodriver"
    visits = []

    def opened(site, **kw):
        visits.append(browser_policy.select(site, kw["url"]).backend)
        if len(visits) <= 3:
            assert kw["headless"] and not kw.get("background_only")
        return nullcontext(SimpleNamespace(url=FORM))

    def probe(page, url):
        assert url == FORM
        if len(visits) <= 2:
            recovery.current.get().update(handoff="restricted", retry_after=7000)
            return False
        return True

    monkeypatch.setattr(browser, "open_page", opened)
    monkeypatch.setattr(site_wait, "check", probe)
    for hours in (1, 2):
        db.reset_engine()
        assert _state(flow)["due"] == (flow.clock[0] + timedelta(hours=hours)).isoformat()
        _due(flow)
        assert flow.perform(_unexpected)["status"] == "cooldown"
        assert work._spent_so_far(folder) == budget
    assert _state(flow)["due"] == (flow.clock[0] + timedelta(hours=4)).isoformat()
    _due(flow)

    def recovered(page, *args, **kwargs):
        assert kwargs["mode"] == "send" and kwargs["changed_browser"]
        assert run._guards.get()[0] == flow.mid
        return run.Result("gone", {"summary": "The posting has closed."}, steps=2, seconds=3)

    assert flow.perform(recovered)["status"] == "gone"
    assert visits == ["nodriver"] * 4
    assert work._spent_so_far(folder)["steps"] == budget["steps"] + 2
    with db.session() as s:
        assert not s.query(Task).filter_by(kind="apply", status="queued").count()


def test_server_wait_priority_pause_and_disabled_browser(delivery_flow, monkeypatch):
    flow = delivery_flow

    def refused(*args, **kwargs):
        recovery.current.get()["retry_after"] = 8100
        return _blocked(*args, **kwargs)

    assert flow.perform(refused)["status"] == "cooldown"
    due = flow.clock[0] + timedelta(seconds=8100)
    view = _state(flow)
    assert view["due"] == due.isoformat()
    with db.session() as s:
        tid = s.query(Task).filter_by(kind="apply", status="queued").one().id
    tasks.first(tid)
    assert _state(flow, requested=True)["due"] == due.isoformat()
    assert recovery.action(flow.aid, view["generation"], "pause")
    flow.clock[0] = due
    db.set_setting("browser.nodriver_enabled", False)
    paused = _state(flow)
    assert paused["can_continue"] and paused["next_backend"] is None
    assert recovery.action(flow.aid, paused["generation"], "continue")

    def paused_during_probe(page, url):
        assert not recovery.current.get().get("next_browser")
        work.stop(flow.aid)
        recovery.current.get().update(network=True, retry_after=1800)
        return False

    monkeypatch.setattr(site_wait, "check", paused_during_probe)
    assert flow.perform(_unexpected)["status"] == "paused"
    assert _state(flow)["why"] == "paused"
    assert not _state(flow)["can_continue"]
    with db.session() as s:
        assert not s.query(Task).filter_by(status="queued", kind="apply").count()
    flow.clock[0] += timedelta(seconds=1800)
    assert recovery.action(flow.aid, _state(flow)["generation"], "continue")
    monkeypatch.setattr(site_wait, "check", lambda *args: True)
    assert flow.perform(lambda *args, **kw: run.Result("gone", {"summary": "Closed"}))["status"] == "gone"


@pytest.mark.parametrize("seconds,reason", [(0, "cooldown"), (60, "deadline")])
def test_only_the_site_can_require_waiting_past_closing(delivery_flow, seconds, reason):
    flow = delivery_flow
    end = flow.clock[0] + timedelta(seconds=50)
    with db.session() as s:
        s.get(Application, flow.aid).job.deadline = end.isoformat()

    def limited(*args, **kwargs):
        recovery.current.get()["retry_after"] = seconds
        return _blocked(*args, **kwargs)

    assert flow.perform(limited)["status"] == reason
    view = _state(flow)
    assert view["why"] == reason
    if reason == "cooldown":
        assert flow.clock[0] < datetime.fromisoformat(view["due"]) < end
    else:
        assert not view["due"] and not view["can_continue"]

def test_resume_old_restriction_once_and_do_not_grant_or_charge_again(delivery_flow, monkeypatch):
    flow = delivery_flow
    folder = work.folder_of(flow.aid)
    with db.session() as s:
        app = s.get(Application, flow.aid)
        task = s.query(Task).filter_by(kind="apply").one()
        task.status = "done"
        row = VerificationRecovery(application_id=app.id, phase="needs_you", generation=10,
                                   state=dict(why="paused", owner=task.id, restricted=True, checked=True))
        s.add(row)
        entry = app.job.apply_url
    work._spent(folder, run.Result(steps=int(work._budget()["steps"]) - 10, seconds=20))
    assert recovery.action(flow.aid, 10, "continue")
    assert not recovery.action(flow.aid, 10, "continue")

    def unavailable(page, url):
        assert url == entry
        recovery.current.get().update(handoff="restricted")
        return False

    monkeypatch.setattr(site_wait, "check", unavailable)
    with db.session() as s:
        manual = s.query(Task).filter_by(kind="apply", status="queued").one()
        s.expunge(manual)
    with tasks.request_context(manual):
        assert flow.perform(_unexpected)["status"] == "cooldown"
    ledger = work._spent_so_far(folder)
    assert ledger["granted"] == 2 and ledger["runs"] == 1
    _due(flow)
    assert flow.perform(_unexpected)["status"] == "cooldown"
    assert work._spent_so_far(folder) == ledger

def test_after_a_press_wait_for_the_form_before_checking_the_receipt(delivery_flow, monkeypatch):
    from test_web_outcomes import _press

    flow = delivery_flow

    def press(page, *args, **kw):
        _press(flow, page)
        return _blocked(page)

    assert flow.perform(press)["status"] == "pressed_no_answer"
    view = _state(flow)
    assert view["why"] == "cooldown" and view["next_backend"] == "nodriver"
    _due(flow)

    def unavailable(page, url):
        assert url == FORM and recovery.current.get()["prior"]
        recovery.current.get().update(handoff="restricted")
        return False

    monkeypatch.setattr(site_wait, "check", unavailable)
    assert flow.perform(_unexpected)["status"] == "cooldown"
    ledger = work._spent_so_far(work.folder_of(flow.aid))
    assert ledger["runs"] == 1 and ledger["steps"] == 12


def test_browser_selected_before_the_outage_is_retained(delivery_flow):
    flow = delivery_flow
    with db.session() as s:
        t = s.query(Task).filter_by(kind="apply", status="queued").one()
        t.payload = dict(t.payload, _changed_browser=True, browser_backend="nodriver")

    def limited(page, *args, **kwargs):
        assert recovery.navigation(recovery.current.get(), SimpleNamespace(status=503), page)
        return run.Result()

    assert flow.perform(limited)["status"] == "network"
    assert _state(flow)["next_backend"] == "nodriver"

def test_recovered_form_with_an_already_spent_budget_has_only_one_action(delivery_flow, monkeypatch):
    flow = delivery_flow
    assert flow.perform(_blocked)["status"] == "cooldown"
    work._spent(work.folder_of(flow.aid), run.Result(steps=int(work._budget()["steps"]), seconds=20))
    _due(flow)
    monkeypatch.setattr(site_wait, "check", lambda *args: True)
    assert flow.perform(_unexpected)["status"] == "budget_used"
    with db.session() as s:
        assert recovery.view(s, s.get(Application, flow.aid)) is None
        refs = [f"recovery:{flow.aid}", f"application:{flow.aid}"]
        card = s.query(Todo).filter(Todo.status == "open", Todo.ref.in_(refs)).one()
        assert card.payload["budget"]


def test_first_navigation_honors_a_forbidden_page_with_a_wait(delivery_flow):
    flow = delivery_flow

    def limited(page, *args, **kwargs):
        response = SimpleNamespace(status=403, headers={"Retry-After": "7200"})
        assert recovery.navigation(recovery.current.get(), response, page)
        return run.Result()

    assert flow.perform(limited)["status"] == "network"
    assert _state(flow)["due"] == (flow.clock[0] + timedelta(hours=2)).isoformat()


def test_user_stop_between_probe_and_run_wins(delivery_flow, monkeypatch):
    flow = delivery_flow
    assert flow.perform(_blocked)["status"] == "cooldown"
    _due(flow)
    monkeypatch.setattr(site_wait, "check", lambda *args: True)
    opens = []

    def opened(*args, **kwargs):
        opens.append(True)
        if len(opens) == 2:
            work.stop(flow.aid)
        return nullcontext(SimpleNamespace(url=FORM))

    monkeypatch.setattr(browser, "open_page", opened)
    assert flow.perform(_unexpected)["status"] == "paused"
    assert len(opens) == 2 and _state(flow)["why"] == "paused"
