"""Local browser regressions for a saved password at an application login handoff."""
from __future__ import annotations

import pytest

from autoapply import auth, browser, sites
from autoapply.agent.hands import Hands
from autoapply.agent.run import Desk
from autoapply.agent.signin import account_for_page

SOURCE = "eightfold:example"
POSTING_HOST = "example.eightfold.ai"
LOGIN_HOST = "example.wd5.myworkdayjobs.com"
URL = f"https://{LOGIN_HOST}/en-US/External/login"
EMAIL = "candidate@example.test"
PASSWORD = "mock-password-for-tests"

FORM = """<form method="post" onsubmit="window.attempts.push([email.value, pw.value]); return false">
    <label for="email">Email</label><input id="email" type="email" value="{email}">
    <label for="pw">Password</label><input id="pw" name="password" type="password" autocomplete="{autocomplete}">
    <button type="submit" {action}>Sign In</button>
    </form><script>window.attempts = [];</script>"""

DIALOG = """<header><button onclick="window.outerClicks++">Sign In</button></header>
    <div role="dialog"><input id="email" aria-label="Email Address" value="{email}">
    <input id="pw" type="password" autocomplete="{autocomplete}">
    <button {action} onclick="window.attempts.push([email.value, pw.value])">Sign In</button></div>
    <script>window.attempts = []; window.outerClicks = 0;</script>"""


@pytest.mark.parametrize("tool", ["handoff", "report"])
def test_cross_host_handoff_tries_the_legacy_stored_password_once(app_env, tmp_path, tool):
    auth.upsert_account(SOURCE, host=LOGIN_HOST, email=EMAIL, password=PASSWORD, status="ok")
    with browser.open_page(None, backend="playwright") as page:
        html = DIALOG if tool == "handoff" else FORM
        page.route(URL, lambda route: route.fulfill(
            content_type="text/html", body=html.format(email="", autocomplete="current-password", action="")))
        page.goto(URL)
        desk = Desk(tmp_path / "attempt", Hands(page), site=SOURCE, mode="prepare", home=POSTING_HOST, login="other@example.test")
        assert LOGIN_HOST in desk.account()
        if tool == "handoff":
            answer = desk.sign_in_by_hand("The posting site password will not work here.")
        else:
            answer = desk.report("needs_you", "The applicant must sign in.")
        assert "tried the saved" in answer and PASSWORD not in answer
        assert page.evaluate("window.attempts") == [[EMAIL, PASSWORD]]
        assert page.evaluate("window.outerClicks || 0") == 0
        assert not desk.waiting and not desk.reported
        assert page.locator("#pw").input_value() == ""
        desk.sign_in_by_hand("The posting site password will not work here.")
        assert desk.waiting and "posting site" not in desk.waiting
        assert page.evaluate("window.attempts.length") == 1
        assert PASSWORD not in (desk.folder / "journal.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize(("email", "autocomplete", "action"), [
    ("different@example.test", "current-password", ""),
    ("", "new-password", ""),
    ("", "current-password", 'formaction="https://other.example.test/login"'),
])
def test_ambiguous_or_untrusted_form_stays_with_applicant(app_env, tmp_path, email, autocomplete, action):
    auth.upsert_account(SOURCE, host=LOGIN_HOST, email=EMAIL, password=PASSWORD, status="ok")
    with browser.open_page(None, backend="playwright") as page:
        page.route(URL, lambda route: route.fulfill(
            content_type="text/html", body=FORM.format(email=email, autocomplete=autocomplete, action=action)))
        page.goto(URL)
        desk = Desk(tmp_path / "attempt", Hands(page), site=SOURCE, mode="send", home=POSTING_HOST)
        desk.sign_in_by_hand("Please sign in.")
        assert desk.waiting
        assert page.evaluate("window.attempts.length") == 0
        assert page.locator("#pw").input_value() == ""


def test_credential_routing_requires_the_employers_exact_recorded_login_host(app_env):
    destination = sites.key_of(URL)
    auth.upsert_account(destination, host=LOGIN_HOST, email=EMAIL, password=PASSWORD, status="ok")
    assert account_for_page(SOURCE, POSTING_HOST, URL) is None
    sites.set_fact(SOURCE, "sign_in_hosts", [LOGIN_HOST])
    assert account_for_page(SOURCE, POSTING_HOST, URL) == (destination, EMAIL, f"https://{LOGIN_HOST}")
    assert account_for_page(SOURCE, POSTING_HOST, URL.replace("example.wd5", "sibling.wd5")) is None
    assert account_for_page(SOURCE, POSTING_HOST, URL.replace("https://", "http://")) is None
    auth.upsert_account(SOURCE, host=LOGIN_HOST, status="register")
    assert account_for_page(SOURCE, POSTING_HOST, URL) is None


@pytest.mark.parametrize(("site", "home", "url", "key"), [
    ("generic:careers.example.test", "careers.example.test", URL, "workday:example.wd5"),
    ("icims:example", "example.icims.com", "https://login.icims.ca/u/login/password?state=mock", "icims:example"),
])
def test_password_tools_use_the_same_tenant_after_redirect(app_env, tmp_path, site, home, url, key):
    import re
    from autoapply import secrets

    auth.upsert_account(key, host=key.split(":")[1], email=EMAIL, password=PASSWORD, status="pending")
    if key != site:
        assert account_for_page(site, home, url)[0] == key
        sites.set_fact(site, "sign_in_hosts", [LOGIN_HOST])
        auth.upsert_account(site, host=home, email="other@example.test", password="old-shadow", status="pending")
    assert account_for_page(site, home, url)[0] == key
    with browser.open_page(None, backend="playwright") as page:
        page.route(url, lambda route: route.fulfill(
            content_type="text/html", body=FORM.format(email="", autocomplete="current-password", action="")))
        page.goto(url)
        desk = Desk(tmp_path / "attempt", Hands(page), site=site, mode="prepare", home=home)
        assert EMAIL in desk.account()
        ref = re.search(r"\[(\d+)\] password", desk.hands.controls()).group(1)
        assert "already saved" in desk.type_password(ref, new=True)
        assert secrets.get_password(key) == PASSWORD
        desk.type_password(ref)
        assert page.locator("#pw").input_value() == PASSWORD
        assert PASSWORD in desk.hidden
        # a password this run made itself is made again when the site refuses it (the account was never created)
        desk.made_passwords.add(key)
        assert "typed" in desk.type_password(ref, new=True, length=12, symbols="")
        again = secrets.get_password(key)
        assert again != PASSWORD and len(again) == 12 and again.isalnum()
        # ... for the same account: the address chosen for it is not replaced by the applicant's ordinary one
        assert auth.account(key)["login_email"] == EMAIL and desk.login != EMAIL


def test_shared_identity_is_scoped_to_original_tenant_and_login(app_env):
    site, home = "icims:example", "example.icims.com"
    url = "https://login.icims.ca/u/login/identifier"
    auth.upsert_account(site, host="example", email=EMAIL, password=PASSWORD, status="ok")
    assert account_for_page(site, home, url)[0] == site
    assert account_for_page(site, "other.icims.com", url) is None
    for wrong in ("http://login.icims.ca", "https://login.icims.ca.evil.test", "https://other.icims.com",
                  "https://example@login.icims.ca", "https://login.icims.ca:8443"):
        assert account_for_page(site, home, wrong + "/u/login/password") is None
    assert account_for_page(site, home, "https://login.icims.ca/u/signup") is None
    sites.set_fact(site, "sign_in_via", "google")
    assert account_for_page(site, home, url) is None


def test_new_branded_site_cannot_select_an_unrelated_tenant(app_env):
    key = sites.key_of(URL)
    auth.upsert_account(key, host=LOGIN_HOST, email=EMAIL, password=PASSWORD, status="ok")
    assert account_for_page("generic:other.test", "other.test", URL) is None
    assert account_for_page("generic:examplecareers.test", "examplecareers.test", URL)[0] == key

def test_registration_on_linked_tenant_uses_chosen_email(app_env, tmp_path):
    from types import SimpleNamespace
    auth.upsert_account(SOURCE, host=POSTING_HOST, email=EMAIL, status="register")
    sites.set_fact(SOURCE, "sign_in_hosts", [LOGIN_HOST])
    desk = Desk(tmp_path, Hands(SimpleNamespace(url=URL)), site=SOURCE, mode="prepare", home=POSTING_HOST)
    assert desk._credential_key(typing=True, new=True) == SOURCE
    assert desk._login() == EMAIL
    desk.hands.page.url = URL.replace("example.wd5", "another.wd5")
    with pytest.raises(PermissionError):
        desk._credential_key(typing=True, new=True)


def test_http_login_only_on_the_isolated_eval_origin(app_env, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from autoapply import secrets
    origin = "http://127.0.0.1:8765/form"
    desk = Desk(tmp_path, Hands(SimpleNamespace(url=origin)), site="generic:127.0.0.1", mode="prepare", home="127.0.0.1")
    desk._evaluation_origin = origin
    with pytest.raises(PermissionError):
        desk._credential_key(typing=True)
    monkeypatch.setattr(secrets, "SERVICE", "autoapply-eval")
    assert desk._credential_key(typing=True) == desk.site
    desk.hands.page.url = origin.replace("8765", "8766")
    with pytest.raises(PermissionError):
        desk._credential_key(typing=True)


def test_status_lookup_uses_employer_login_over_failed_registration(app_env, tmp_path):
    home, host = "careers.example.test", "signin.other.test"
    site, redirect = "generic:" + home, "generic:" + host
    url = f"https://{host}/login"
    auth.upsert_account(site, host=home, email=EMAIL, password=PASSWORD, status="ok")
    auth.upsert_account(redirect, host=host, status="needs_human", error="registration failed: no form")
    assert account_for_page(site, home, url) is None
    sites.set_fact(site, "sign_in_hosts", [host])
    assert account_for_page(site, home, url)[0] == site
    assert account_for_page(site, home, url.replace("https:", "http:")) is None
    with browser.open_page(None, backend="playwright") as page:
        page.route(url, lambda route: route.fulfill(
            content_type="text/html", body=FORM.format(email="", autocomplete="current-password", action="")))
        page.goto(url)
        desk = Desk(tmp_path, Hands(page), site=site, mode="status", home=home)
        assert "password stored" in desk.account()
        assert "tried the saved" in desk.sign_in_by_hand("No login")
        assert not desk.waiting and page.evaluate("window.attempts.length") == 1
    auth.upsert_account(redirect, host=host, status="needs_human", error="")
    assert account_for_page(site, home, url) is None
    auth.upsert_account(redirect, host=host, email=EMAIL, password=PASSWORD, status="ok")
    assert account_for_page(site, home, url)[0] == redirect


def test_manual_login_applies_to_the_account_tool_on_a_linked_host(app_env, tmp_path):
    from types import SimpleNamespace

    home, host = "work.example.org", "login.example.org"
    site, redirect = "generic:" + home, "generic:" + host
    sites.set_fact(site, "sign_in_hosts", [host])
    auth.upsert_account(site, host=home, status="needs_human")
    auth.upsert_account(redirect, host=host, email=EMAIL, password=PASSWORD, status="ok")
    page = SimpleNamespace(url=f"https://{host}/login")
    desk = Desk(tmp_path, Hands(page), site=site, mode="status", home=home)
    assert desk._credential_key(typing=True) == site
    assert account_for_page(site, home, page.url) is None


def test_new_registration_stays_on_the_chosen_account_after_password_creation(app_env, tmp_path):
    from types import SimpleNamespace

    home, host = "work.example.org", "login.example.org"
    site, redirect = "generic:" + home, "generic:" + host
    sites.set_fact(site, "sign_in_hosts", [host])
    auth.upsert_account(site, host=home, email=EMAIL, status="register")
    auth.upsert_account(redirect, host=host, email="old@example.org", password=PASSWORD, status="ok")
    page = SimpleNamespace(url=f"https://{host}/login")
    desk = Desk(tmp_path, Hands(page), site=site, mode="prepare", home=home)
    assert desk._credential_key(typing=True, new=True) == site
    auth.upsert_account(site, host=host, email=EMAIL, password=PASSWORD, status="pending", created_by="agent")
    assert desk._credential_key(typing=True) == site
    assert account_for_page(site, home, page.url)[:2] == (site, EMAIL)
