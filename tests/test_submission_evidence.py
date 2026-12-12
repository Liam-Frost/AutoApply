import json
from types import SimpleNamespace

import pytest

from autoapply.agent import submission, verification


class Page:
    url = "https://example.test/job"
    text = "Unable to apply"

    def evaluate(self, script, *args):
        if script == submission._STATE:
            return True, False, self.text
        if script == verification._PROBE:
            return [True, False, True]
        if script == submission._ARM:
            pytest.fail("must not arm while verification is visible")
        return self.text

    def wait_for_timeout(self, ms):
        pass


def test_routes_and_codes_are_bounded():
    entries = []
    trace = submission.Observation(Page(), lambda kind, **data: entries.append(data))
    trace.begin(1, "POST", "https://example.test/api/v1/SecretSlug/jobApplications/12345/submit?token=private")
    trace.headers(1, 401)
    trace.complete(1, '{"error":{"code":"invalid_token","message":"secret@example.test"}}')
    trace.begin(2, "POST", "https://other.test/cdn-cgi/challenge-platform/abcd")
    trace.headers(2, 403)
    trace.complete(2, '{"code":"PrivateName"}')
    trace.finish()
    first, second = entries[0]["writes"]
    assert first["sequence"] == 1 and first["route"] == "/api/v1/:id/job-applications/:id/submit"
    assert first["error_code"] == "INVALID_TOKEN" and first["role"] == "possible_submission"
    assert second["sequence"] == 2 and second["role"] == "verification" and not second["same_host"]
    assert "error_code" not in second
    assert not any(word in json.dumps(entries).lower() for word in ("secret", "private", "12345", "abcd", "example.test"))


@pytest.mark.parametrize("status", [401, 403, 422])
def test_visible_challenge_wins_over_rejection(monkeypatch, status):
    calls = []
    def handoff(page, write, **kwargs):
        calls.append(kwargs)
        return "unresolved"
    monkeypatch.setattr(verification, "handoff", handoff)
    page = Page()
    if status in (401, 403):
        page.text = ""
    trace = submission.Observation(page, lambda *a, **kw: None)
    trace.begin(1, "POST", Page.url)
    trace.headers(1, status)
    trace.complete(1)
    trace.wait(timeout=1)
    assert len(calls) == 1 and calls[0]["pressed"]
    assert trace.decision == "visible_challenge" and trace.failure_ms is not None
    if status == 422:
        assert trace.page_failure_ms is not None


def test_missing_precheck_cannot_arm(monkeypatch):
    monkeypatch.setattr(verification, "probe", lambda page: None)
    trace = submission.Observation(Page(), lambda *a, **kw: None)
    with pytest.raises(ValueError):
        trace.arm(1, 1, True)
    assert trace.decision == "probe_unavailable"


def test_before_click_never_replays(monkeypatch):
    calls = []
    def handoff(page, write, **kwargs):
        calls.append(kwargs)
        return "recheck"
    monkeypatch.setattr(verification, "handoff", handoff)
    page = Page()
    page.text = "Already applied? Sign in"
    trace = submission.Observation(page, lambda *a, **kw: None)
    with pytest.raises(ValueError, match="Verification interrupted"):
        trace.arm(1, 1, True)
    assert len(calls) == 1 and not calls[0]["pressed"]


def test_receipt_takes_priority(monkeypatch):
    page = Page()
    page.text = "Application received"
    monkeypatch.setattr(verification, "handoff", lambda *a, **kw: pytest.fail("already received"))
    trace = submission.Observation(page, lambda *a, **kw: None)
    trace.wait(timeout=2)
    assert trace.decision == "receipt_signal"


def test_failure_does_not_close_active_handoff(monkeypatch):
    from autoapply import remote
    page = Page()
    page.context = SimpleNamespace()
    page.is_closed = lambda: False
    monkeypatch.setattr(remote, "announce", lambda win: None)
    assert verification.handoff(page, lambda *a, **kw: None, pressed=True, seconds=.05) == "timeout"
    assert page._verification_private


def test_receipt_and_failure_with_remaining_frame(app_env):
    from concurrent.futures import ThreadPoolExecutor
    from playwright.sync_api import sync_playwright

    def run():
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_content('<iframe title="human verification"></iframe><p>Unable to apply</p>')
            assert verification.probe(page) == (True, False, True)
            page.locator("p").evaluate("e => e.innerText = 'Application received'")
            assert verification.probe(page) == (False, False, True)
            assert page.locator("iframe[data-aa-verification]").count() == 1
            browser.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(run).result()
