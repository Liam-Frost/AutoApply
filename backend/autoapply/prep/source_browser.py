"""Keep a challenged source in its own browser until the applicant returns it."""
from __future__ import annotations

from concurrent.futures import Future, TimeoutError
import logging
import threading
import time
from urllib.parse import urlsplit

from .. import browser, remote
from . import search

HOLD_SECONDS = 300
_slots = threading.BoundedSemaphore(3)
_lock = threading.Lock()
_live: dict[int, Visit] = {}
log = logging.getLogger("autoapply.prep")


def _address(url):
    parts = urlsplit(url)
    return (parts.scheme, parts.netloc.lower()), (parts.path or "/", parts.query)


class Visit:
    def __init__(self, url):
        self.url = url
        self.initial = Future()
        self.stop = threading.Event()
        self.resume = threading.Event()
        self.todo_id = None
        self.window = None
        self.checking = False
        self.restricted = False

    def bind(self, todo_id):
        with _lock:
            if _live.get(todo_id) is self:
                return
            if self.stop.is_set() or todo_id in _live:
                self.todo_id = todo_id
                self.stop.set()
                return
            self.todo_id = todo_id
            _live[todo_id] = self

    def run(self):
        reason = "closed"
        try:
            if not search.public(self.url)[0]:
                self.initial.set_result(search.Page(final_url=self.url, read="error", why="private_address"))
                return
            with browser.open_page(None, headless=True, operation="read", backend="playwright") as page:
                search._forget_sign_ins(page)
                page.set_viewport_size(remote.VIEWPORT)
                origin, location = _address(self.url)
                status = 0
                unsafe = False

                def on_response(response):
                    nonlocal status
                    if response.request.is_navigation_request() and response.request.frame == page.main_frame:
                        status = response.status

                def guard(route):
                    request = route.request
                    if request.is_navigation_request() and _address(request.url)[0] != origin and (
                            request.frame.parent_frame is None or not search.public(request.url)[0]):
                        route.abort()
                    else:
                        route.continue_()

                def on_navigation(frame):
                    nonlocal unsafe
                    if frame == page.main_frame and _address(frame.url)[0] != origin:
                        unsafe = True

                page.context.route("**/*", guard)
                page.context.on("page", lambda opened: opened.close() if opened != page else None)
                page.on("response", on_response)
                page.on("framenavigated", on_navigation)
                page.goto(self.url, timeout=30000, wait_until="domcontentloaded")
                page.wait_for_timeout(search.SETTLE_MS)
                if self.stop.is_set():
                    return
                final = str(page.url)
                first = (search.Page(final_url=self.url, read="error", why="outside_source") if unsafe else
                         search.browser_result(self.url, final, page.content(), status))
                if first.why == "check_page" or (first.read == "ok" and self.todo_id is not None):
                    first.handoff = self
                self.initial.set_result(first)
                if first.handoff is None:
                    return
                deadline = time.monotonic() + HOLD_SECONDS
                while not self.stop.is_set() and time.monotonic() < deadline:
                    if unsafe or page.is_closed():
                        return
                    if self.todo_id is not None and self.window is None:
                        win = remote.attach(page, title=urlsplit(self.url).hostname or "", purpose="research")
                        win.research_todo = self.todo_id
                        self.window = win
                    if self.resume.is_set():
                        self.resume.clear()
                        if self.window is not None:
                            self.window.inputs.clear()
                        got = (search.browser_result(self.url, page.url, page.content(), status)
                               if _address(page.url) == (origin, location) and status in range(200, 300) else None)
                        if got is not None and got.read == "ok":
                            from . import research

                            remote.detach(self.window)
                            self.window = None
                            research.queue_browser_source(self.todo_id, got)
                            reason = ""
                            return
                        self.restricted, self.checking = True, False
                    page.wait_for_timeout(120)
                reason = "cancelled" if self.stop.is_set() else "timeout"
        except Exception:  # noqa: BLE001 - the source remains available for manual review
            log.debug("research source browser closed before completing its work", exc_info=True)
        finally:
            remote.detach(self.window)
            with _lock:
                self.stop.set()
                if self.todo_id is not None and _live.get(self.todo_id) is self:
                    _live.pop(self.todo_id)
            _slots.release()
            if not self.initial.done():
                self.initial.set_result(search.Page(final_url=self.url, read="error", why="no_browser"))
            if reason in ("closed", "timeout") and self.todo_id is not None:
                from . import research

                research.browser_source_ended(self.todo_id, reason)


def read(url):
    if search.browser_backend() != "playwright" or not _slots.acquire(blocking=False):
        return search._in_browser(url)
    visit = Visit(url)
    threading.Thread(target=visit.run, name="prep-source-browser", daemon=True).start()
    try:
        return visit.initial.result(timeout=40)
    except TimeoutError:
        visit.stop.set()
        return search.Page(final_url=url, read="error", why="timeout")


def open_for(todo_id, url):
    """An explicitly opened challenge first reported by an HTTP read."""
    if view(todo_id):
        return True
    if not search._playwright_installed() or not _slots.acquire(blocking=False):
        return False
    visit = Visit(url)
    visit.bind(todo_id)
    if visit.stop.is_set():
        _slots.release()
        return True
    threading.Thread(target=visit.run, name="prep-source-browser", daemon=True).start()
    return True


def view(todo_id):
    with _lock:
        visit = _live.get(todo_id)
        if visit is None:
            return {}
        window = visit.window
        return {"id": window.id if window else None, "checking": visit.checking, "restricted": visit.restricted}


def resume(todo_id):
    with _lock:
        visit = _live.get(todo_id)
        if visit is None or visit.window is None:
            return False
        if visit.checking:
            return True
        visit.checking = True
        visit.restricted = False
        visit.resume.set()
        return True


def close(todo_id):
    with _lock:
        visit = _live.get(todo_id)
        if visit is not None:
            visit.stop.set()
