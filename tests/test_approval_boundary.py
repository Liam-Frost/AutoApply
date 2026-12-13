import json
from types import SimpleNamespace

import pytest

from autoapply import db, drafts, tailor
from autoapply.agent import run, work
from autoapply.agent.hands import Hands
from autoapply.models import Draft, UNKNOWN
from test_agent_work import READY, agent  # noqa: F401


@pytest.mark.parametrize("mode", ["auto", "prepare", "send", "hand_over", "verify"])
def test_approval_is_not_an_applicant_fact(app_env, tmp_path, mode):
    q = "是否已审核并批准将岗位版简历随申请提交？"
    desk = run.Desk(tmp_path, Hands(None), site="local", mode=mode)
    tools = {t.name: t.fn for t in desk.tools()}
    for question in [q, "Can I submit the application now?", "Do I have your blessing to proceed?"]:
        assert "approval" in tools["ask"](question=question, options=["yes", "no"])
    assert not desk.asked
    assert "approval" in tools["ask_applicant_fact"](fact="approve_resume")
    assert not desk.asked
    desk._pdf_question("Review the hidden field", ["absent", "replace"], "field")
    assert desk.asked[0]["pdf"]["scope"] == "field"


def test_legacy_consent_survives_without_provenance(app_env, tmp_path):
    original = [{"question": "I authorize processing my application", "options": ["Yes", "No"]}]
    (tmp_path / "questions.json").write_text(json.dumps(original))
    assert run.Desk(tmp_path, Hands(None), site="local", mode="send").asked == original


def test_radio_question_uses_group_label(app_env, tmp_path):
    hands = Hands(SimpleNamespace(evaluate=lambda js, ref: ["May we contact references?", ["Yes", "No"]]))
    hands.controls = lambda: hands._seen.update({"2": '[2] radio "Yes" not checked'})
    desk = run.Desk(tmp_path, hands, site="local", mode="prepare")
    desk.ask_field(ref="2")
    assert desk.asked[0]["question"] == "May we contact references?"
    assert desk.asked[0]["options"] == ["Yes", "No"]


def test_employer_statement_is_preserved(app_env, tmp_path):
    hands = Hands(None)
    hands.controls = lambda: hands._seen.update({"7": '[7] checkbox "I authorize processing my application" not checked'})
    desk = run.Desk(tmp_path, hands, site="local", mode="send")
    desk.ask_field(ref="7", question="Approve my resume?", options=["submit"])
    assert desk.asked[0]["question"] == "I authorize processing my application"
    assert desk.asked[0]["options"] == ["Yes", "No"]
    assert run.Desk(tmp_path, hands, site="local", mode="send").asked == desk.asked


def test_resume_review_survives_retry(agent, monkeypatch, tmp_path):
    db.set_setting("submit.policy", "auto")
    db.set_setting("tailor.review", True)
    monkeypatch.setattr(tailor, "existing", lambda job: {"name": "cv.pdf", "path": str(tmp_path / "cv.pdf")})
    agent.ends.append({**READY, "record": {**READY["record"], "mode": "prepare"}})
    did = work.work(agent.job)["draft_id"]
    assert agent.seen[-1]["mode"] == "prepare"
    with db.session() as session:
        draft = session.get(Draft, did)
        assert not drafts._goes_on(draft)
        assert work.mode_for("recon", draft) == "prepare"
    drafts.approve(did)
    agent.ends.append(READY)
    assert work.work(agent.job) == {"status": "approved", "draft_id": did}
    assert agent.seen[-1]["mode"] == "send"
    assert drafts.get(did)["review_status"] == "approved"
    assert work.mode_for(UNKNOWN, SimpleNamespace(schema={})) == "verify"


def test_new_employer_field_after_approval_requires_review(agent):
    db.set_setting("submit.policy", "auto")
    agent.ends.append(READY)
    original = work.work(agent.job)["draft_id"]
    drafts.approve(original)
    agent.ends.append({"outcome": "needs_you", "record": {"mode": "send", "asked": [{"question": "Degree?"}]}})
    changed = work.work(agent.job)["draft_id"]
    drafts.edit_answer(changed, "q1", "Engineering")
    with db.session() as session:
        draft = session.get(Draft, changed)
        assert work.mode_for(draft.application.status, draft) == "prepare"
        assert not drafts._goes_on(draft)


def test_changed_attachment_rebuilds_before_sending(agent):
    agent.ends.append(READY)
    original = work.work(agent.job)["draft_id"]
    drafts.approve(original)
    agent.ends.append({"outcome": "needs_you", "record": {"review_change": True}})
    assert work.work(agent.job)["status"] == "drifted"
    with db.session() as session:
        assert work.mode_for("drifted", session.get(Draft, original)) == "prepare"


def test_edit_invalidates_prior_intent(agent):
    agent.ends.append(READY)
    did = work.work(agent.job)["draft_id"]
    drafts.approve(did)
    drafts.edit_answer(did, "a1", "Changed")
    assert drafts.get(did)["review_status"] == "pending"
    with db.session() as session:
        assert "submission_authorization" not in session.get(Draft, did).schema


def test_verification_is_read_only(app_env, tmp_path):
    desk = run.Desk(tmp_path, Hands(None), site="local", mode="verify")
    tools = {t.name: t.fn for t in desk.guard(desk.hands.tools() + desk.tools())}
    for name in ("click", "script", "sending", "ask"):
        with pytest.raises(ValueError, match="read-only"):
            tools[name]()


def test_prior_submission_cannot_be_reopened_by_a_ready_report(agent):
    from autoapply import lifecycle
    agent.ends.append(READY)
    did = work.work(agent.job)["draft_id"]
    with db.session() as session:
        draft = session.get(Draft, did)
        draft.schema = {**draft.schema, "prior_submission": 123}
        lifecycle.move(draft.application, UNKNOWN, source="recover")
    agent.ends.append(READY)
    assert work.work(agent.job)["status"] == UNKNOWN
    with pytest.raises(ValueError):
        drafts.approve(did)
