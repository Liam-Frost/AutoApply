"""An approval sent in the kept window has the same budget as one sent in a fresh window."""
from types import SimpleNamespace

import pytest

from test_agent_work import READY, SENT, agent  # noqa: F401
from test_onboarding_delivery import delivery_flow  # noqa: F401

from autoapply import db


def test_approval_in_a_kept_window_grants_its_own_round_after_automatic_preparation(agent, monkeypatch):
    from autoapply import browser, drafts, tasks
    from autoapply.models import Job, Task

    db.set_setting("submit.policy", "approve")
    db.set_setting("agent.keep_window_minutes", 0.1)

    def approve(page, seconds):
        with db.session() as session:
            draft_id = session.get(Job, agent.job).application.drafts[-1].id
        token = tasks.by_hand.set(True)
        try:
            drafts.approve(draft_id)
        finally:
            tasks.by_hand.reset(token)

    monkeypatch.setattr(browser, "idle", approve)
    agent.ends.extend([{**READY, "steps": int(agent.work._budget()["steps"]) - 19}, SENT])
    task = tasks.enqueue("apply", ref=f"job:{agent.job}",
                         payload={"job_id": agent.job, "_by_hand": True, tasks.GOES_ON: True})
    assert tasks.drain() == 1
    assert [run["mode"] for run in agent.seen] == ["prepare", "send"]
    assert not tasks.asked_now() and tasks.request_task_id() is None
    with db.session() as session:
        application = session.get(Job, agent.job).application
        assert application.status == "submitted"
        folder = agent.work.folder_of(application.id)
        approval_id = session.query(Task).filter_by(kind="apply", status="cancelled").one().id
        assert session.get(Task, task).payload[tasks.GOES_ON]
    assert set(agent.work._spent_so_far(folder)["authorizations"]) == {f"by-hand:{approval_id}"}


@pytest.mark.parametrize("signal", ["unanswered", "rejected", "confirmed", "offline", "interrupted", "model_error"])
def test_reserved_web_attempt_spends_one_round_even_without_a_receipt(delivery_flow, signal):
    from autoapply import agentbudget, verification_recovery as recovery
    from autoapply.agent import run, work
    from autoapply.errors import SiteDown
    from autoapply.models import Task

    flow = delivery_flow

    def site(page, *args, **kwargs):
        _, reserve, check = run._guards.get()
        budget = agentbudget.Budget(100, 600)
        budget.used = 30
        budget.started -= 100
        reserve(SimpleNamespace(hands=SimpleNamespace(uploaded={}, page=page), budget=budget, human_seconds=60))
        check()
        if signal == "offline":
            raise SiteDown("connection lost")
        if signal == "interrupted":
            raise RuntimeError("browser closed")
        if signal == "model_error":
            return run.Result(stopped="LLMError", seconds=40)
        if signal == "rejected":
            writes = [dict(role="possible_submission", state="finished", reason="verification",
                           status=401, error_code="CAPTCHA_FAILED")]
            recovery.current.get()["diagnostic"] = dict(click_seen=True, writes=writes)
        if signal == "confirmed":
            receipt = {"words": "Received", "url": "https://example.invalid/done", "ties_to_posting": "Position"}
            return run.Result("submitted", {"confirmation": receipt}, steps=30, seconds=40)
        return run.Result("ready", steps=30, seconds=40)

    result = flow.perform(site)
    assert result["status"] == {"confirmed": "submitted", "rejected": "rejected"}.get(signal, "pressed_no_answer")
    spent = work._spent_so_far(work.folder_of(flow.aid))
    assert spent["steps"] == 30 and spent["runs"] == 1
    assert 40 <= spent["seconds"] < 100
    with db.session() as session:
        queued = session.query(Task).filter_by(kind="apply", status="queued").all()
        assert len(queued) == (0 if signal == "confirmed" else 1)


def test_an_unanswered_press_cannot_restart_a_spent_budget(delivery_flow):
    from autoapply.agent import run, work

    flow = delivery_flow

    def pressed(page, *args, **kwargs):
        _, reserve, _ = run._guards.get()
        reserve(SimpleNamespace(hands=SimpleNamespace(uploaded={}, page=page)))
        return run.Result("ready", steps=int(kwargs["budget"]["steps"]) - 19, seconds=40)

    assert flow.perform(pressed)["status"] == "pressed_no_answer"
    assert flow.perform(pressed)["status"] == "budget_used"
    assert work._spent_so_far(work.folder_of(flow.aid))["runs"] == 1
