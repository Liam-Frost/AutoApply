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


def test_verification_is_read_only(app_env, tmp_path):
    desk = run.Desk(tmp_path, Hands(None), site="local", mode="verify")
    tools = {t.name: t.fn for t in desk.guard(desk.hands.tools() + desk.tools())}
    for name in ("click", "script", "sending", "ask"):
        with pytest.raises(ValueError, match="read-only"):
            tools[name]()


def test_radio_question_uses_group_label(app_env, tmp_path):
    hands = Hands(SimpleNamespace(evaluate=lambda js, ref: ["May we contact references?", ["Yes", "No"]]))
    hands.controls = lambda: hands._seen.update({"2": '[2] radio "Yes" not checked'})
    desk = run.Desk(tmp_path, hands, site="local", mode="prepare")
    desk.ask_field(ref="2", tried="profile and résumé: nothing about references")
    assert desk.asked[0]["question"] == "May we contact references?"
    assert desk.asked[0]["options"] == ["Yes", "No"]


def test_employer_statement_is_preserved(app_env, tmp_path):
    hands = Hands(None)
    hands.controls = lambda: hands._seen.update({"7": '[7] checkbox "I authorize processing my application" not checked'})
    desk = run.Desk(tmp_path, hands, site="local", mode="send")
    desk.ask_field(ref="7", question="Can I submit now?", options=["submit"], tried="profile: no consent on record")
    assert desk.asked[0]["question"] == "I authorize processing my application"
    assert desk.asked[0]["options"] == ["Yes", "No"]
    assert run.Desk(tmp_path, hands, site="local", mode="send").asked == desk.asked


@pytest.mark.parametrize("question", [
    "Do you authorize us to keep your resume on file for future openings?",
    "Have you been approved for a security clearance? The application requires an answer.",
])
def test_a_consent_the_form_asks_for_reaches_the_applicant(app_env, tmp_path, question):
    """Only "may I send now?" is the program's to answer. A question that mentions authorizing or approving is the
    form's own: it is put to the applicant in the agent's words, also where the field's label could not be read."""
    hands = Hands(None)
    hands.controls = lambda: hands._seen.update({"9": '[9] button "Select One"'})
    desk = run.Desk(tmp_path, hands, site="local", mode="prepare")
    desk.ask_field(ref="9", question=question, options=["Yes", "No"], tried="profile and earlier answers: nothing on this")
    assert [q["question"] for q in desk.asked] == [question]
    other = run.Desk(tmp_path / "other", Hands(None), site="local", mode="prepare")
    other.ask(question)
    assert [q["question"] for q in other.asked] == [question]


def test_a_question_carries_the_agents_own_words_and_what_it_looked_through(app_env, tmp_path):
    """The applicant saw only the site's raw label ("Skills*"). The question is the agent's own sentence, with the
    form's label and where it already looked; and it is not asked before the agent has looked."""
    hands = Hands(None)
    hands.controls = lambda: hands._seen.update({"4": '[4] textarea "Skills*"'})
    desk = run.Desk(tmp_path, hands, site="local", mode="auto")
    assert "tried" in desk.ask_field(ref="4", question="Which skills should I list?") and not desk.asked
    desk.ask_field(ref="4", question="The form wants your skills as one comma-separated line; which of the résumé's skills should go first?",
                   tried="résumé skills section (Python, SQL, Go); profile has no ranking")
    asked = desk.asked[0]
    assert asked["question"].startswith("The form wants your skills") and asked["field"] == "Skills*"
    assert 'The form asks: "Skills*"' in asked["why"] and "résumé skills section" in asked["why"]
    # the same field asked again in other words is the same question
    assert "already on the record" in desk.ask_field(ref="4", question="Skills, please?", tried="résumé")


def test_a_list_that_opens_on_a_press_is_asked_about_in_the_agents_words(app_env, tmp_path):
    """A recruiting site's yes/no list is a button that opens a popup. The question was refused for the kind of control,
    the two required questions never reached the applicant's page, and the agent asked for them in its report instead."""
    hands = Hands(None)
    hands.controls = lambda: hands._seen.update({"198": '[198] button "Select One" required closed'})
    desk = run.Desk(tmp_path, hands, site="local", mode="auto")
    said = desk.ask_field(ref="198", question="Have you or a close relative ever worked for Example Audit LLP?", options=["Yes", "No"],
                          tried="profile, résumé and earlier answers: nothing about it")
    assert "on the record" in said
    asked = desk.asked[0]
    assert asked["question"] == "Have you or a close relative ever worked for Example Audit LLP?" and asked["options"] == ["Yes", "No"]
    assert "Select One" not in asked["why"] and not asked.get("field")      # (the button's own text is not what the form asks)
    # without the agent's words there is nothing to ask
    assert "own words" in desk.ask_field(ref="198", tried="profile") and len(desk.asked) == 1


def test_an_existing_tailored_resume_does_not_hold_auto_back(agent, monkeypatch, tmp_path):
    """A rewritten résumé is looked at first only in the run that writes it (run.tailor_resume), as in 2.2.0 - not in
    every run after, which turned "send by itself" into "approve first" for good."""
    db.set_setting("submit.policy", "auto")
    db.set_setting("tailor.review", True)
    monkeypatch.setattr(tailor, "existing", lambda job: {"name": "cv.pdf", "path": str(tmp_path / "cv.pdf")})
    agent.ends.append(READY)
    did = work.work(agent.job)["draft_id"]
    assert agent.seen[-1]["mode"] == "auto"
    with db.session() as session:
        draft = session.get(Draft, did)
        assert "review_required" not in draft.schema
        assert work.mode_for("recon", draft) == "auto"
    drafts.approve(did)
    agent.ends.append(READY)
    assert work.work(agent.job) == {"status": "approved", "draft_id": did}
    assert agent.seen[-1]["mode"] == "send"
    assert drafts.get(did)["review_status"] == "approved"
    assert work.mode_for(UNKNOWN, SimpleNamespace(schema={})) == "verify"


def test_a_question_after_approval_answered_goes_on_by_itself_in_auto(agent):
    """An approved application's send run met a new question; the applicant answered it. In "auto" the agent goes on
    and sends - the earlier review does not make every later record wait for another approval."""
    from autoapply.models import Task

    db.set_setting("submit.policy", "auto")
    agent.ends.append(READY)
    original = work.work(agent.job)["draft_id"]
    drafts.approve(original)
    agent.ends.append({"outcome": "needs_you", "record": {"mode": "send", "asked": [{"question": "Degree?"}]}})
    changed = work.work(agent.job)["draft_id"]
    with db.session() as session:
        assert "review_required" not in session.get(Draft, changed).schema
    drafts.edit_answer(changed, "q1", "Engineering")
    with db.session() as session:
        draft = session.get(Draft, changed)
        assert work.mode_for(draft.application.status, draft) == "auto"
        queued = session.query(Task).filter_by(kind="apply", status="queued").one()
        assert queued.payload.get("continuation") and not queued.payload.get("review_only")


def test_review_required_only_when_the_applicant_approves_records(agent):
    db.set_setting("submit.policy", "approve")
    agent.ends.append(READY)
    did = work.work(agent.job)["draft_id"]
    with db.session() as session:
        assert session.get(Draft, did).schema["review_required"]
        assert work.mode_for("draft_ready", session.get(Draft, did)) == "prepare"
    db.set_setting("submit.policy", "auto")
    with db.session() as session:
        assert work.mode_for("draft_ready", session.get(Draft, did)) == "auto"


def test_an_approved_run_that_stops_without_a_question_keeps_its_approval(agent):
    agent.ends.append(READY)
    original = work.work(agent.job)["draft_id"]
    drafts.approve(original)
    agent.ends.append({"outcome": "needs_you", "record": {"summary": "The site was slow; stopped before the last step."}})
    assert work.work(agent.job)["status"] == "approved"
    with db.session() as session:
        assert work.mode_for("approved", session.get(Draft, original)) == "send"


def test_the_applicants_own_edit_keeps_the_approval(agent):
    agent.ends.append(READY)
    did = work.work(agent.job)["draft_id"]
    drafts.approve(did)
    drafts.edit_answer(did, "a1", "Changed")
    assert drafts.get(did)["review_status"] == "approved"
    with db.session() as session:
        d = session.get(Draft, did)
        from autoapply.agent import approval
        assert approval.unchanged(d)
        assert work.mode_for(d.application.status, d) == "send"
        assert {a["label"]: a["value"] for a in d.answers}["First name"] == "Changed"


def test_a_verify_run_that_finds_nothing_sent_settles_it_as_not_sent(agent):
    """A record of an earlier submission does not keep the application "outcome unknown" once the site shows it was
    not sent: it is settled as not sent and can go out (resubmitting a web application costs nothing)."""
    from autoapply import lifecycle
    agent.ends.append(READY)
    did = work.work(agent.job)["draft_id"]
    with db.session() as session:
        draft = session.get(Draft, did)
        draft.schema = {**draft.schema, "prior_submission": 123}
        lifecycle.move(draft.application, UNKNOWN, source="recover")
    agent.ends.append(READY)
    assert work.work(agent.job)["status"] == "not_sent"
    assert agent.seen[-1]["mode"] == "verify"
    drafts.approve(did)
    assert drafts.get(did)["review_status"] == "approved"


def test_actions_after_a_refused_sending_are_given_back_for_that_response_only(app_env, tmp_path):
    desk = run.Desk(tmp_path, Hands(SimpleNamespace(url="https://careers.acme.example/apply")), site="local", mode="prepare")
    clicks = []
    desk.hands.click = lambda ref: clicks.append(ref) or "clicked"
    desk.hands.read = lambda: "form"
    tools = {t.name: t for t in desk.guard(desk.hands.tools() + desk.tools())}
    turn = object()
    assert "does not send" in tools["sending"].call({"button": "Submit"}, turn)
    assert tools["read"].call({}, turn) == "form"
    for name, args in [("press", {"keys": "Tab"}), ("click", {"ref": "1"}), ("steps", {"actions": [{"do": "click", "ref": "1"}]}),
                       ("type", {"text": "edit", "enter": True}), ("script", {"code": "form.submit()"})]:
        with pytest.raises(ValueError, match="Not carried out.*does not send"):
            tools[name].call(args, turn)
    assert not clicks
    next_turn = object()
    assert tools["click"].call({"ref": "1"}, next_turn) == "clicked"
    assert tools["click"].call({"ref": "2"}, next_turn) == "clicked"
    assert clicks == ["1", "2"]
