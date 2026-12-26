"""One outcome for the live form, its journal and the work that resumes it."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from autoapply import db, verification_recovery as recovery
from autoapply.agent import run, work
from autoapply.agent.hands import Hands
from autoapply.models import Application, DeliveryAttempt, Task, VerificationRecovery
from test_onboarding_delivery import delivery_flow  # noqa: F401


def _press(flow, page):
    _, reserve, check = run._guards.get()
    reserve(SimpleNamespace(hands=SimpleNamespace(uploaded={}, page=page)))
    check()
    desk = run.Desk(work.folder_of(flow.aid), Hands(page), site="local", mode="send")
    desk.write("run", mode="send")
    desk.write("sending", button="Submit")
    return desk


def test_a_later_report_settles_a_handoff_in_memory_and_on_restart(delivery_flow):
    flow = delivery_flow

    def closed(page, *args, **kw):
        desk = _press(flow, page)
        assert recovery.handoff(True, False)
        recovery.current.get().update(handoff="check_result", exposed=True)
        desk.write("verification_handoff", state="check_result", pressed=True)
        desk.report("gone", "Closed", not_sent="The position is closed. No application was received.")
        return run.Result("gone", desk.reported)

    assert flow.perform(closed)["status"] == "gone"
    folder = work.folder_of(flow.aid)
    assert not work._was_sending(folder, None, recovering=True)
    assert not recovery.history(folder)
    with db.session() as s:
        app = s.get(Application, flow.aid)
        assert not app.job.online and app.status == "withdrawn"
        assert s.query(DeliveryAttempt).one().state == "not_sent"
        assert not s.query(Task).filter_by(status="queued").count()


@pytest.mark.parametrize("cause", ["verification", "maintenance"])
def test_non_delivery_keeps_the_employers_retry_time(delivery_flow, cause):
    flow = delivery_flow

    def rejected(page, *args, **kw):
        desk = _press(flow, page)
        if cause == "verification":
            desk.write("submission_diagnostic", state="observed", click_seen=True, writes=[
                dict(role="possible_submission", state="finished", reason="verification", status=401,
                     error_code="CAPTCHA_FAILED", retry_after=4500)])
        else:
            recovery.current.get().update(network=True, maintenance=True, retry_after=4500)
        desk.report("cannot", "Service temporarily unavailable", not_sent="Rejected. Please retry later.")
        return run.Result("cannot", desk.reported)

    assert flow.perform(rejected)["status"] == ("rejected" if cause == "verification" else "network")
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().state == "not_sent"
        retry = s.query(Task).filter_by(kind="apply", status="queued").one()
        state = s.get(VerificationRecovery, flow.aid)
        assert retry.payload["_recovery"] == state.generation and state.phase == "retry"
        assert retry.due_at.replace(tzinfo=None) == (flow.clock[0] + timedelta(seconds=4500)).replace(tzinfo=None)


@pytest.mark.parametrize("recovering", [False, True])
@pytest.mark.parametrize("number,tie,ok", [
    ("1234567", "Position, application confirmation number 7766123", True),
    ("1234567", "Position, Job ID: 7766123", False),
    ("board:R-0000123456", "Position (R-00001234567)", False),
    ("board:R-0000123456", "Position (R-0000123456)", True),
    ("board:R-0000123456", "Position, Job Req R-0000999999", False),
])
def test_same_evidence_on_a_first_press_and_on_recovery(delivery_flow, recovering, number, tie, ok):
    flow = delivery_flow
    with db.session() as s:
        app = s.get(Application, flow.aid)
        app.job.source_id = number
        if recovering:
            row = VerificationRecovery(application_id=app.id, generation=0, phase="idle", state={})
            s.add(row)
            recovery.transition(s, app, row, "resume", snapshot=recovery.signature(app))

    def done(page, *args, **kw):
        _press(flow, page)
        url = "https://ats.example/receipt"
        return run.Result("submitted", {"url": url, "confirmation": {
            "words": "Received", "url": url, "ties_to_posting": tie}})

    result = flow.perform(done)
    with db.session() as s:
        assert (s.get(Application, flow.aid).status == "submitted") is ok
        assert s.query(DeliveryAttempt).one().state == ("sent" if ok else "unknown")
        assert (result["status"] == "submitted") is ok


def test_agent_can_explain_a_hosted_receipt_and_correct_a_conflict_in_place(delivery_flow):
    flow = delivery_flow
    with db.session() as s:
        job = s.get(Application, flow.aid).job
        job.source_id, jid = "board:R-12345", job.id
    page = SimpleNamespace(url="https://ats.example/receipt")
    desk = run.Desk(work.folder_of(flow.aid), Hands(page), job_id=jid, site="local", mode="send")
    receipt = {"words": "Thank you", "url": page.url, "ties_to_posting": "The submitted form became this receipt",
               "same_form": True}
    with pytest.raises(ValueError, match="Check the receipt"):
        desk.report("submitted", "Done", confirmation={**receipt, "posting_id": "R-98765"})
    assert not desk.reported
    desk.report("submitted", "Done", confirmation=receipt)
    assert desk.reported["outcome"] == "submitted"


@pytest.mark.parametrize("number,reference", [
    ("1234567", "Application confirmation number (7766123)"),
    ("board:R-12345", "Application confirmation number R-98765"),
    ("1234567", "Application confirmation # (1234567)"),
])
def test_transaction_references_neither_match_nor_contradict_the_posting(delivery_flow, number, reference):
    with db.session() as s:
        job = s.get(Application, delivery_flow.aid).job
        job.source_id, jid = number, job.id
        job.apply_url = "https://ats.example/careers#/jobs/123"
    receipt = dict(url="https://ats.example/careers#/jobs/456", words="Received", ties_to_posting=reference)
    assert not recovery.matches(receipt, receipt["url"], jid)
    receipt.update(ties_to_posting="Position, " + reference)
    assert recovery.matches(receipt, "https://ats.example/dashboard", jid)


def test_prioritizing_an_unanswered_press_cannot_erase_a_site_wait(delivery_flow):
    from autoapply import tasks

    flow = delivery_flow

    def unanswered(page, *args, **kw):
        _press(flow, page)
        recovery.current.get().update(retry_after=4500)
        return run.Result("needs_you", {})

    assert flow.perform(unanswered)["status"] == "pressed_no_answer"
    with db.session() as s:
        task_id = s.query(Task).filter_by(kind="apply", status="queued").one().id
    tasks.first(task_id)
    with db.session() as s:
        task = s.get(Task, task_id)
        assert task.payload["manifest_id"] == flow.mid
        assert task.due_at.replace(tzinfo=None) == (flow.clock[0] + timedelta(seconds=4500)).replace(tzinfo=None)
        assert s.get(Application, flow.aid).status == "approved"


@pytest.mark.parametrize("reference,expected", [
    ("Your application confirmation number is 1234567", False),
    ("Position, job reference 7654321", False),
    ("Job reference 1234567", True),
    ("Position, application reference number is 7654321", True),
])
def test_a_reference_belongs_to_the_thing_it_names(delivery_flow, reference, expected):
    with db.session() as s:
        job = s.get(Application, delivery_flow.aid).job
        job.source_id, jid = "1234567", job.id
    receipt = dict(url="https://ats.example/receipt", words="Received", ties_to_posting=reference)
    assert recovery.matches(receipt, receipt["url"], jid) is expected


def test_one_off_runs_remember_the_site_wait_without_scheduling_another_press(delivery_flow):
    flow = delivery_flow
    with db.session() as s:
        task = s.query(Task).filter_by(kind="apply", status="queued").one()
        task.payload = {**task.payload, "single_run": True}

    def unanswered(page, *args, **kw):
        _press(flow, page)
        recovery.current.get().update(retry_after=4500)
        return run.Result("needs_you", {})

    assert flow.perform(unanswered)["status"] == "pressed_no_answer"
    with db.session() as s:
        assert not s.query(Task).filter_by(kind="apply", status="queued").count()
        state = recovery.view(s, s.get(Application, flow.aid))
        assert state["why"] == "paused" and not state["can_continue"]
    flow.clock[0] += timedelta(seconds=4500)
    assert recovery.action(flow.aid, state["generation"], "continue")


@pytest.mark.parametrize("number,receipt,ok", [
    # a requisition the program never stored says nothing against the receipt
    ("4012345", dict(ties_to_posting="Position, Requisition ID: R-2291"), True),
    ("4012345", dict(ties_to_posting="The form became this receipt. Requisition ID: R-2291", same_form=True), True),
    ("4012345", dict(ties_to_posting="Position", posting_id="R-2291"), True),
    ("4012345", dict(ties_to_posting="Position (Job ID: 2027-118)"), True),
    ("4012345", dict(ties_to_posting="Position, received 2026 12 24 (20261224)"), True),
    ("149791", dict(ties_to_posting="Position, Requisition: 20455"), True),
    # a number written as this posting's own, and not its own, is another posting's
    ("4012345", dict(ties_to_posting="Position, Job ID: 4099999"), False),
    ("4012345", dict(ties_to_posting="The form became this receipt", same_form=True, posting_id="4099999"), False),
    ("board:R-0000123456", dict(ties_to_posting="Position, Requisition R-0000999999"), False),
    # an unknown number is no tie of its own
    ("4012345", dict(ties_to_posting="Requisition ID: R-2291"), False),
])
def test_a_number_the_program_never_stored_does_not_contradict_the_receipt(delivery_flow, number, receipt, ok):
    with db.session() as s:
        job = s.get(Application, delivery_flow.aid).job
        job.source_id, jid = number, job.id
    receipt = dict(url="https://ats.example/receipt", words="Received", **receipt)
    assert recovery.matches(receipt, receipt["url"], jid) is ok


@pytest.mark.parametrize("met", ["verification", "wait"])
def test_a_report_that_asks_for_the_applicant_is_not_replaced_by_a_timed_retry(delivery_flow, met):
    flow = delivery_flow

    def asks(page, *args, **kw):
        desk = _press(flow, page)
        if met == "verification":
            recovery.current.get().update(handoff="timeout", pinned=True)
        else:
            recovery.current.get().update(retry_after=4500)
        desk.report("needs_you", "The site asks the applicant to sign in again before it takes the application.",
                    not_sent="The form went back to the sign-in page; nothing is listed under applications.")
        return run.Result("needs_you", desk.reported)

    result = flow.perform(asks)
    assert result.get("status") not in ("cooldown", "network", "rejected")
    with db.session() as s:
        assert s.query(DeliveryAttempt).one().state == "not_sent"
        assert not s.query(Task).filter_by(kind="apply", status="queued").count()
        row = s.get(VerificationRecovery, flow.aid)
        assert row is None or row.phase == "idle"
