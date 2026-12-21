"""An approval sent in the kept window has the same budget as one sent in a fresh window."""
from test_agent_work import READY, SENT, agent  # noqa: F401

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
