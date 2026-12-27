"""Revisit an interrupted application page without running the agent or interacting with the form."""

import re
from urllib.parse import unquote, urlsplit

from .. import verification_recovery as recovery
from ..errors import tolerated


def target(url: str) -> str:
    """Keep the actual application route. Never save a sign-in link or its parameters for replay."""
    try:
        address = urlsplit(url or "")
        if (address.scheme not in ("http", "https") or not address.hostname or address.username is not None
                or "\\" in address.netloc or address.port == 0):
            return ""
    except ValueError:
        return ""
    # Some sites put session identifiers or single-use credentials in the path itself.
    path = unquote(address.path)
    if re.search(r"[@;?#=\\]|/(?:tokens?|sessions?|password|reset-password|magic-link|verify|activate|"
                 r"oauth2?|sso|logout)(?:/|$)|/eyJ[\w-]+\.[\w-]+\.", path, re.I):
        return ""
    return address._replace(query="", fragment="").geturl()


_RENDERED = r"""() => {
    const text = document.body?.innerText.trim();
    if (text && !/^loading[.\s…]*$/i.test(text)) return true;
    return [...document.querySelectorAll('input,textarea,select,button,iframe,[role=button]')]
        .some(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
}"""


def observe_documents(page):
    """A click can navigate without calling goto. Never use a subresource to delay the application."""
    ctx = recovery.current.get()
    if ctx is None or ctx.get("mode") == "verify":
        return None

    def received(response):
        status = int(response.status)
        delay = recovery.retry_seconds(response.headers)
        if delay or recovery.temporary(status):
            ctx.update(network=True, transient_http=recovery.temporary(status), blocked_url=response.url,
                       retry_after=max(ctx.get("retry_after", 0), delay))
        elif 200 <= status < 400:
            ctx.pop("transient_http", None)

    pending = {}

    def opened(tab):
        # Playwright can deliver a popup's initial response before its main
        # frame exists. Associate only the URL of the new tab with that event.
        if response := pending.pop(tab.url.split("#")[0], None):
            received(response)

    def top_level(response):
        if response.request.resource_type != "document":
            return
        from playwright.sync_api import Error

        try:
            frame = response.frame
        except Error:
            if response.request.is_navigation_request():
                pending[response.url] = response
        else:
            if frame.parent_frame is None:
                received(response)

    def stop():
        page.context.remove_listener("response", top_level)
        page.context.remove_listener("page", opened)

    try:
        if hasattr(page, "observe_documents"):
            return page.observe_documents(received)
        if hasattr(page, "main_frame"):
            # A form opened by a link may be in a new tab. Its first response
            # precedes the page event, so listen on this application's context.
            page.context.on("response", top_level)
            page.context.on("page", opened)
            return stop
    except Exception as exc:
        tolerated(exc)
    return None


def check(page, url: str) -> bool:
    """Return control to the agent except when the site still needs time. No clicks or model calls."""
    address = target(url)
    if not address:
        return True
    ctx = recovery.current.get()
    response = None
    stop = observe_documents(page)
    try:
        response = page.goto(address, wait_until="domcontentloaded", timeout=30000)
        if (getattr(response, "status", 0) or 0) < 400:
            # A slow app shell can take longer to mount than its challenge frame.
            page.wait_for_function(_RENDERED, timeout=6000)
            page.wait_for_timeout(1000)
    except Exception as exc:
        # A redirect can interrupt navigation even though the form is already usable.
        tolerated(exc)
    finally:
        if stop:
            stop()
    # A page can redirect itself after the initial successful GET. A newer
    # HTTP error and its requested delay take precedence over the original 200.
    if ctx.get("transient_http"):
        return False
    if recovery.navigation(ctx, response, page) or ctx.get("retry_after"):
        return False
    # Permanent errors such as a stale link and real human challenges need an agent decision.
    if (getattr(response, "status", 0) or 0) >= 400:
        return True
    try:
        if page.url not in ("", "about:blank", "chrome-error://chromewebdata/") and page.evaluate(_RENDERED):
            return True
    except Exception as exc:
        tolerated(exc)
    ctx["network"] = True
    return False
