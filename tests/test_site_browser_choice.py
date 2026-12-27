"""An outage controls when work resumes. The agent chooses the browser."""
from types import SimpleNamespace

import pytest

from autoapply import browser, db, llm, verification_recovery as recovery
from autoapply.agent import brief, run, verification
from autoapply.agent.hands import Hands


@pytest.fixture
def session(app_env, monkeypatch, tmp_path):
    db.set_setting("browser.nodriver_enabled", True)
    monkeypatch.setattr(browser, "in_use", lambda: ("playwright", False))
    ctx = dict(mode="auto", backend="playwright", pinned=True)
    token = recovery.current.set(ctx)
    page = SimpleNamespace(url="https://apply.example.invalid/form/123", state=None, body="")
    page.evaluate = lambda script, *args: list(page.state) if args and page.state else page.body
    desk = run.Desk(tmp_path, Hands(page), site="generic:apply.example.invalid", mode="auto")
    desk.changed_browser = True
    tools = desk.guard([llm.Tool("read", "", {}, lambda: page.body), *desk.tools()])
    try:
        yield ctx, page, desk, {tool.name: tool.fn for tool in tools}
    finally:
        recovery.current.reset(token)


def test_restriction_is_readable_and_browser_choice_waits_for_recovery(session):
    ctx, page, desk, tools = session
    page.state, page.body = verification.RESTRICTED, "Access is temporarily restricted"
    assert tools["read"]() == page.body
    assert ctx["blocked_url"] == page.url and ctx["handoff"] == "restricted"
    assert "No applicant action" in tools["wait_for_applicant"](why="No form", window=True)
    assert not desk.waiting
    assert "resume automatically" in tools["change_browser"](why="Use the browser with the saved session")
    assert ctx["next_browser"] == desk.other_browser == "nodriver"
    assert not desk.send_blocked
    tools["report"](outcome="cannot", summary="Site temporarily restricted")
    assert desk.reported["outcome"] == "cannot"


def test_first_choice_on_interrupted_page_observes_its_target(session):
    ctx, page, desk, tools = session
    page.state = verification.RESTRICTED
    assert "resume automatically" in tools["change_browser"](why="The form did not load")
    assert ctx["blocked_url"] == page.url and ctx["next_browser"] == desk.other_browser


def test_http_delay_still_applies_to_new_browser(session):
    ctx, page, desk, tools = session
    ctx.update(network=True, retry_after=7200, blocked_url=page.url)
    page.state = (False, True, False)
    assert "resume automatically" in tools["change_browser"](why="A different browser has the session")
    assert ctx["next_browser"] == desk.other_browser == "nodriver"
    assert ctx["retry_after"] == 7200 and ctx["blocked_url"] == page.url


def test_recovered_form_can_use_the_chosen_browser_immediately(session):
    ctx, page, desk, tools = session
    page.state = verification.RESTRICTED
    tools["read"]()
    assert ctx["handoff"] == "restricted"
    page.state = (False, True, False)
    assert "at once" in tools["change_browser"](why="Use my saved login")
    assert desk.other_browser == "nodriver"
    assert "blocked_url" not in ctx and "handoff" not in ctx and "next_browser" not in ctx


def test_empty_navigation_is_not_recovery_but_a_working_form_is(session):
    ctx, page, _, _ = session
    response = SimpleNamespace(status=200)
    page.state = verification.RESTRICTED
    assert recovery.navigation(ctx, response, page)
    page.state = (False, False, False)
    assert not recovery.navigation(ctx, response, page)
    assert ctx["blocked_url"] == page.url and ctx["handoff"] == "restricted"
    page.state = (False, True, False)
    assert not recovery.navigation(ctx, response, page)
    assert "blocked_url" not in ctx and "handoff" not in ctx


def test_recovery_does_not_clear_a_human_handoff_or_submission_intent(session):
    ctx, page, _, _ = session
    ctx.update(handoff="timeout", exposed=True, intent=True, network=True, maintenance=True, blocked_url=page.url)
    verification.clear_wait_if_ready(ctx, page, (True, False, False))
    assert ctx["handoff"] == "timeout" and ctx["intent"] and ctx["exposed"]
    assert not ctx.get("network") and not ctx.get("maintenance") and not ctx.get("blocked_url")


def test_browser_choice_does_not_infer_restriction_from_a_hypothesis(session):
    ctx, _, desk, tools = session
    assert "ends here" in tools["change_browser"](why="Maybe automated browsers are not supported. The form is blank.")
    assert desk.other_browser == "nodriver" and not ctx["pinned"]
    assert not ctx.get("handoff") and not ctx.get("network")


def test_disabled_browser_does_not_cancel_the_wait(session):
    ctx, page, desk, tools = session
    db.set_setting("browser.nodriver_enabled", False)
    page.body = "The site is under maintenance"
    assert "switched off" in tools["change_browser"](why="Try another browser later")
    assert not desk.other_browser and not ctx.get("next_browser")
    assert ctx["maintenance"] and ctx["network"] and ctx["blocked_url"] == page.url


def test_challenge_becoming_a_restriction_before_handoff_needs_no_window(session):
    ctx, page, desk, _ = session
    page.state = verification.RESTRICTED
    assert verification.handoff(page, desk.write, pressed=False) == "restricted"
    assert ctx["blocked_url"] == page.url and ctx["handoff"] == "restricted"
    assert not getattr(page, "_verification_private", False)


def test_handoff_that_ends_on_a_wait_keeps_private_content_private(session):
    ctx, page, desk, tools = session
    page._verification_private = True
    ctx.update(handoff="timeout")
    with pytest.raises(ValueError, match="Verification incomplete"):
        tools["change_browser"](why="No action")
    ctx.update(handoff="restricted", blocked_url=page.url)
    assert "resume automatically" in tools["change_browser"](why="After recovery")
    assert ctx["next_browser"] == desk.other_browser == "nodriver"
    with pytest.raises(ValueError, match="Verification incomplete"):
        tools["read"]()


def test_final_redirect_followed_by_report_keeps_the_restricted_target(session, monkeypatch, tmp_path):
    ctx, page, _, _ = session
    posting = brief.Posting(url="https://jobs.example.invalid/posting/123")
    page.goto = lambda url, **kw: SimpleNamespace(status=200)

    def agent(goal, tools, **kwargs):
        page.state = verification.RESTRICTED
        next(t for t in tools if t.name == "report").fn(outcome="cannot", summary="The application page is unavailable")
        return SimpleNamespace(stopped="end_turn", steps=[], final_text="", budget={})

    monkeypatch.setattr(llm, "agent", agent)
    result = run.apply(page, posting, brief.Applicant(), tmp_path, mode="auto")
    assert result.outcome == "cannot"
    assert ctx["handoff"] == "restricted" and ctx["blocked_url"] == page.url != posting.url


@pytest.mark.parametrize("outcome", ["ready", "needs_you", "gone"])
def test_form_recovers_before_the_report_without_another_tool_call(session, monkeypatch, tmp_path, outcome):
    ctx, page, _, _ = session
    posting = brief.Posting(url="https://jobs.example.invalid/posting/123")
    page.goto = lambda url, **kw: SimpleNamespace(status=200)

    def agent(goal, tools, **kwargs):
        page.state = verification.RESTRICTED
        verification.observe_wait(page, verification.probe(page))
        page.state = (False, True, False)
        next(t for t in tools if t.name == "report").fn(outcome=outcome, summary="Checked the current form")
        return SimpleNamespace(stopped="end_turn", steps=[], final_text="", budget={})

    monkeypatch.setattr(llm, "agent", agent)
    assert run.apply(page, posting, brief.Applicant(), tmp_path, mode="prepare").outcome == outcome
    assert "blocked_url" not in ctx and "handoff" not in ctx


@pytest.mark.parametrize("failed", [False, True])
def test_provider_switch_or_error_does_not_erase_tools_already_run(session, monkeypatch, tmp_path, failed):
    _, page, _, _ = session
    posting = brief.Posting(url="https://jobs.example.invalid/posting/123")
    page.goto = lambda url, **kw: SimpleNamespace(status=200)

    def agent(goal, tools, **kwargs):
        budget = kwargs["budget"]
        budget.spend()
        if failed:
            raise llm.LLMError("unavailable")
        return SimpleNamespace(stopped="end_turn", steps=[], final_text="", budget=budget.summary())

    monkeypatch.setattr(llm, "agent", agent)
    result = run.apply(page, posting, brief.Applicant(), tmp_path, mode="auto")
    assert result.steps == result.usage["steps"] == 1
