"""Recognize a local password sign-in before an application is handed over."""
from __future__ import annotations

from urllib.parse import urlsplit

from .. import auth, secrets, sites

MANUAL = ("register", "locked", "needs_human", "not_needed")
EXTERNAL_LOGIN = ("idp:", "pdportal:")

FORM = r"""({origin, login, password}) => {
    if (location.origin !== origin) return false;
    const visible = e => e.getClientRects().length && getComputedStyle(e).visibility === 'visible'
        && !e.matches(':disabled, [aria-disabled="true"]') && !e.closest('[hidden], [inert], [aria-hidden="true"]');
    const inputs = [...document.querySelectorAll('input')].filter(visible);
    const passwords = inputs.filter(e => e.type === 'password');
    if (passwords.length !== 1) return false;
    const pw = passwords[0];
    if (pw.readOnly || pw.autocomplete === 'new-password') return false;
    const scope = pw.form ? document : pw.closest('dialog, [role="dialog"]') || document;
    const identifier = e => [e.name, e.id, e.autocomplete, e.getAttribute('data-automation-id'),
        e.getAttribute('aria-label'), ...Array.from(e.labels || [], label => label.innerText)].join(' ');
    const users = inputs.filter(e => scope.contains(e) && e.form === pw.form && (!e.readOnly || e.value.trim()) &&
        (e.type === 'email' || (e.type === 'text' && /email|e-mail|user.?name|courriel|邮箱/i.test(identifier(e)))));
    if (users.length !== 1) return false;
    const user = users[0];
    if (user.value.trim() && user.value.trim().toLowerCase() !== login.toLowerCase()) return false;
    const buttons = [...scope.querySelectorAll('button, input[type="submit"], [role="button"]')]
        .filter(e => visible(e) && (e.form || null) === pw.form &&
            [e.getAttribute('aria-label'), e.innerText, e.value].some(text =>
                /^(sign[ -]?in|log[ -]?in|se connecter|connexion|登录)$/i.test((text || '').trim())));
    // In a form-less dialog the header can still offer its own Sign In button.
    let group = pw.parentElement;
    while (!pw.form && group && scope.contains(group) &&
        (!group.contains(user) || !buttons.some(e => group.contains(e)))) group = group.parentElement;
    const localButtons = pw.form ? buttons : buttons.filter(e => group && scope.contains(group) && group.contains(e));
    if (localButtons.length !== 1) return false;
    const button = localButtons[0];
    const action = button.getAttribute('formaction') || pw.form?.action;
    if (action && new URL(action, location.href).origin !== origin) return false;
    if (password === undefined) return true;
    const set = (e, value) => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, value);
        e.dispatchEvent(new Event('input', {bubbles: true}));
    };
    if (!user.value.trim()) set(user, login);
    if (!pw.isConnected || !button.isConnected) return false;
    // SPA handlers can still process the form. Block native credential transport by GET or to a different origin.
    if (pw.form) {
        const controller = new AbortController();
        pw.__aaLoginSubmit = controller;
        pw.form.addEventListener('submit', e => {
            const method = e.submitter?.getAttribute('formmethod') || pw.form.method;
            const target = e.submitter?.getAttribute('formaction') || pw.form.action;
            if (method.toLowerCase() !== 'post' || new URL(target, location.href).origin !== origin) e.preventDefault();
        }, {signal: controller.signal});
    }
    pw.setAttribute('data-aa-secret', '');
    pw.setAttribute('data-aa-login-password', '');
    button.setAttribute('data-aa-login-button', '');
    set(pw, password);
    return pw.isConnected && button.isConnected;
}"""

CLEAR = """() => {
    for (const pw of document.querySelectorAll('input[data-aa-login-password]')) {
        pw.__aaLoginSubmit?.abort();
        delete pw.__aaLoginSubmit;
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(pw, '');
        pw.dispatchEvent(new Event('input', {bubbles: true}));
        pw.removeAttribute('data-aa-login-password');
    }
    for (const button of document.querySelectorAll('[data-aa-login-button]')) {
        button.removeAttribute('data-aa-login-button');
    }
}"""


def credential_key(site: str, posting_host: str, url: str) -> str | None:
    """Resolve the credential owner from the actual HTTPS destination, without moving any secrets."""
    try:
        u = urlsplit(url)
        host = u.hostname
        if u.scheme != "https" or not host or u.username is not None or u.port not in (None, 443):
            return None
    except ValueError:
        return None
    site = sites.account(site)
    if site.startswith(EXTERNAL_LOGIN) or sites.fact(site, "sign_in_via"):
        return None
    primary = auth.account(site) or {}
    recorded = str(primary.get("host") or "").lower()
    linked = {str(h).lower() for h in sites.fact(site, "sign_in_hosts") or []}
    known = host in linked | {recorded, posting_host.lower()}
    destination = auth.tenant_key_for_url(f"https://{host}{u.path}")
    if host in ("login.icims.ca", "login.icims.com"):
        # The central identity page serves many employers. Never use a shared account key.
        if (site.startswith("icims:") and site != "icims:login"
                and auth.tenant_key_for_url("https://" + posting_host) == site
                and u.path.rstrip("/") in ("/u/login", "/u/login/identifier", "/u/login/password")):
            return site
        return None
    if destination and destination != site:
        # Branded careers pages hand off to an employer-specific ATS. A different ATS
        # tenant must never receive a credential from the originating employer.
        if site.partition(":")[0] == destination.partition(":")[0]:
            return None
        registering = primary.get("status") == "register"
        if primary.get("status") in MANUAL and not registering:
            return None
        # On first contact, match the employer domain to the ATS tenant. Otherwise
        # require the actual login host already recorded for this posting site.
        tenant = destination.split(":", 1)[1].split(".")[0]
        employer = auth._site(posting_host).split(".")[0]
        first_match = (site == "generic:" + posting_host.lower() and not linked and not primary.get("has_password")
                       and tenant and employer in (tenant, tenant + "careers", tenant + "jobs"))
        if not known and not first_match:
            return None
        if sites.fact(destination, "sign_in_via"):
            return None
        target = auth.account(destination) or {}
        if target and str(target.get("host") or "").lower() not in (host, destination.split(":", 1)[1]):
            return None
        if registering:
            # Keep the chosen registration email and its new password on the originating account.
            return site if known and target.get("status") not in MANUAL else None
        if recorded == host and primary.get("has_password") and primary.get("status") == "pending":
            return site
        if target or not primary.get("has_password"):
            return destination
        return site if known else None
    if not destination and host in linked:
        # A different record at the redirect host cannot override the applicant's
        # sign-in choice or supply a password for a newly requested registration.
        key = sites.account(sites.key_of(url))
        if key.startswith(EXTERNAL_LOGIN) or sites.fact(key, "sign_in_via"):
            return None
        target = auth.account(key) or {}
        if primary.get("status") in MANUAL:
            if primary["status"] == "register" and target.get("status") in MANUAL and key != site:
                return None
            return site
        if recorded == host and primary.get("has_password") and primary.get("status") == "pending":
            return site
        if key != site and target and target.get("host") == host:
            # Older registration failures left an empty record on the redirect host.
            # It is not a second identity. Keep actual destination accounts and explicit choices.
            failed_registration = (target.get("status") == "needs_human"
                                   and not any(target.get(k) for k in ("login_email", "has_password", "created_by", "last_login_ok"))
                                   and str(target.get("last_error") or "").startswith("registration failed:"))
            if failed_registration and primary.get("status") == "ok" and primary.get("has_password"):
                return site
            return key
    if known or destination == site:
        return site
    if site.startswith("generic:") and posting_host and host.endswith("." + posting_host.lower()):
        return site
    return None


def account_for_page(site: str, posting_host: str, url: str) -> tuple[str, str, str] | None:
    """The password helper and automatic handoff use the same account as the agent's account tool."""
    key = credential_key(site, posting_host, url)
    if not key or (auth.account(sites.account(site)) or {}).get("status") in MANUAL:
        return None
    account = auth.account(key) or {}
    if account.get("status") not in MANUAL and account.get("has_password") and account.get("login_email"):
        return key, account["login_email"], f"https://{urlsplit(url).hostname}"
    return None


def try_saved(desk) -> bool:
    """One ordinary sign-in click, with no password exposed to the agent."""
    page = desk.hands.page
    attempted = filling = False
    try:
        match = account_for_page(desk.site, desk.home, page.url)
        if not match:
            return False
        key, login, origin = match
        fields = {"origin": origin, "login": login}
        if not page.evaluate(FORM, fields):
            return False
        password = secrets.get_password(key)
        if not password:
            return False
        desk.hidden.add(password)
        filling = True
        if not page.evaluate(FORM, {**fields, "password": password}):
            return False
        desk.password_attempted = attempted = True
        before = desk._face(page)
        page.locator("[data-aa-login-button]").click(timeout=3000)
        desk._moved(page, before)
    except Exception:
        # The page can change under the browser. A click with an uncertain outcome must not be repeated.
        pass
    finally:
        if filling:
            try:
                page.evaluate(CLEAR)
            except Exception:
                pass
    if attempted:
        desk.write("password", new=False, automatic=True)
    return attempted
