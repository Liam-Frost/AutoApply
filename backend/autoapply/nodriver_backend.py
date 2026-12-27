"""Synchronous application interface backed exclusively by nodriver/CDP.

Each session owns a worker event loop. Browser objects never cross that loop.
"""

from __future__ import annotations

import asyncio
import logging
import base64
import concurrent.futures
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import TimeoutError

DOM = Path(__file__).with_name("nodriver_dom.js").read_text(encoding="utf-8")


@contextmanager
def profile_lock(profile):
    """OS locks release on crashes and protect profiles across server processes."""
    if profile is None:
        yield
        return
    import os

    profile.parent.mkdir(parents=True, exist_ok=True)
    with profile.with_suffix(".lock").open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("This account's browser is already in use; retry when it closes") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def text_spec(value, exact=False):
    if isinstance(value, re.Pattern):
        return {"regex": value.pattern, "flags": "i" if value.flags & re.I else ""}
    return {"text": str(value), "exact": exact}


def _background_loop():
    """Scope Windows launch flags to the browser's own event loop."""
    import subprocess

    class BackgroundLoop(asyncio.ProactorEventLoop):
        async def subprocess_exec(self, *args, **kwargs):
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE
            return await super().subprocess_exec(*args, startupinfo=startup, **kwargs)

    return BackgroundLoop()


class Worker:
    def __init__(self, background=False):
        self.loop = _background_loop() if background else asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="nodriver", daemon=True)
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
        pending = asyncio.all_tasks(self.loop)
        for task in pending:
            task.cancel()
        self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self.loop.close()

    def call(self, coroutine, timeout=120):
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise TimeoutError("nodriver operation timed out") from exc

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=10)


# A window nobody has to look at is opened out of the way: behind every other window, without taking the keyboard from
# what the person is doing. A window that is covered (or minimized) is "hidden" to its own page: it draws nothing, its
# animation frames stop and its timers are slowed - a form that waits for either never finishes. With these a covered
# window goes on like one in front (measured: visible, frames, a picture in 0.1 s).
#
# Not minimized, in this browser: a minimized page had to be told it was the focused one to go on drawing, and then
# never answered when asked for a picture of itself - which is how the agent looks at a page.
AWAKE_ARGS = ["--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding", "--disable-background-timer-throttling"]


BEHIND_WAIT = 10      # seconds to find the browser's window after it starts


def _behind(pid):
    """Put the windows of the browser process ``pid`` back on the screen behind every other window, as large as the
    screen's work area, without making them the active window (Windows only: elsewhere nothing is done). Returns how many."""
    import ctypes
    from ctypes import wintypes

    user = ctypes.windll.user32
    user.GetWindow.restype = wintypes.HWND
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and not user.GetWindow(handle, 4):  # GW_OWNER
            name = ctypes.create_unicode_buffer(128)
            user.GetClassNameW(handle, name, len(name))
            if name.value == "Chrome_WidgetWin_1" and user.IsWindowVisible(handle):
                found.append(handle)
        return True

    user.EnumWindows(each, 0)
    area = wintypes.RECT()
    if not user.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0):  # SPI_GETWORKAREA
        return 0
    for handle in found:
        user.ShowWindow(wintypes.HWND(handle), 4)                                # SW_SHOWNOACTIVATE: back from minimized, not activated
        if not user.SetWindowPos(wintypes.HWND(handle), wintypes.HWND(1), area.left, area.top,
                                 area.right - area.left, area.bottom - area.top, 0x0010):  # HWND_BOTTOM, SWP_NOACTIVATE
            return 0
    return len(found)


class Context:
    def __init__(self, worker, browser, state):
        self.worker, self.browser = worker, browser
        self.origins = {o["origin"]: o for o in (state or {}).get("origins", [])}
        self.scripts = []
        self.known = {}

    @property
    def pages(self):
        self.worker.call(self.browser.update_targets())
        pages = []
        for tab in self.browser.tabs:
            key = str(tab.target.target_id)
            if key not in self.known:
                self.known[key] = Page(self, tab)
            pages.append(self.known[key])
        return pages

    def cookies(self):
        cookies = self.worker.call(self.browser.cookies.get_all())
        return [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path,
                 "expires": float(c.expires), "httpOnly": c.http_only, "secure": c.secure,
                 "sameSite": c.same_site.value if c.same_site else "Lax"} for c in cookies]

    def add_cookies(self, cookies):
        from nodriver import cdp

        params = []
        for cookie in cookies:
            values = {k: cookie[k] for k in ("name", "value", "domain", "path", "url", "secure") if k in cookie}
            values["http_only"] = cookie.get("httpOnly", False)
            if cookie.get("expires", -1) > 0:
                values["expires"] = cdp.network.TimeSinceEpoch(cookie["expires"])
            if cookie.get("sameSite"):
                values["same_site"] = cdp.network.CookieSameSite(cookie["sameSite"])
            params.append(cdp.network.CookieParam(**values))
        if params:
            self.worker.call(self.browser.cookies.set_all(params))

    def storage_state(self):
        for page in self.pages:
            try:
                origin, items = page.evaluate("() => [location.origin, Object.entries(localStorage)]")
                if origin.startswith("http"):
                    self.origins[origin] = {"origin": origin, "localStorage": [{"name": k, "value": v} for k, v in items]}
            except Exception:
                continue
        return {"cookies": self.cookies(), "origins": list(self.origins.values())}

    def add_init_script(self, script):
        from nodriver import cdp

        self.scripts.append(script)
        for page in self.pages:
            page.send(cdp.page.add_script_to_evaluate_on_new_document(script))

    def expect_page(self, timeout=15000):
        context = self
        before = {p.tab.target.target_id for p in self.pages}

        class ExpectPage:
            def __enter__(self):
                return self

            def __exit__(self, kind, value, tb):
                if kind:
                    return
                until = time.monotonic() + timeout / 1000
                while time.monotonic() < until:
                    pages = [p for p in context.pages if p.tab.target.target_id not in before]
                    if pages:
                        self.value = pages[-1]
                        return
                    time.sleep(.1)
                raise TimeoutError("Timed out waiting for a new tab")

        return ExpectPage()


class Page:
    def __init__(self, context, tab):
        self.context, self.tab = context, tab
        self.keyboard = Keyboard(self)
        self.mouse = Mouse(self)
        self.timeout = 15000
        self.navigation_timeout = 75000

    def send(self, command):
        return self.context.worker.call(self.tab.send(command))

    def set_window(self, state):
        """Put the browser's window out of the way ("away": behind every other window, the person's own window stays
        the active one) or in front of the person ("shown": as large as the screen)."""
        import os

        from nodriver import cdp

        window, _ = self.send(cdp.browser.get_window_for_target())
        states = cdp.browser.WindowState
        put = lambda s: self.send(cdp.browser.set_window_bounds(window, cdp.browser.Bounds(window_state=s)))      # noqa: E731
        # Minimizing first does two things: the window that has just opened in front gives the keyboard back to what
        # the person was doing, and a window coming back from minimized is the one way to bring it to the front later.
        put(states.MINIMIZED)
        if state == "away" and os.name == "nt":
            process = getattr(self.context.browser, "_process", None)
            deadline = time.monotonic() + BEHIND_WAIT
            while process is not None and time.monotonic() < deadline:
                if _behind(process.pid):
                    return
                time.sleep(0.05)
            # Its window was not found in time (a slow start, a machine that is busy): it is brought back the
            # ordinary way, where it may come up in front once - and the work goes on, as before. (It was an error:
            # the browser "could not be opened" and the application stopped, for a window in the wrong place.)
            logging.getLogger("autoapply.nodriver").info("the window was not found to put behind; restored in place")
        put(states.NORMAL)
        if state == "away":
            return
        put(states.MAXIMIZED)
        self.send(cdp.page.bring_to_front())

    def observe_documents(self, callback):
        """Report only top-level navigations, including those caused by clicks."""
        from nodriver import cdp

        main = self.send(cdp.page.get_frame_tree()).frame.id_

        def response(event):
            if event.type_ == cdp.network.ResourceType.DOCUMENT and event.frame_id == main:
                callback(event.response)

        event = cdp.network.ResponseReceived
        self.send(cdp.network.enable())
        self.tab.add_handler(event, response)
        return lambda: self.tab.remove_handler(event, response)

    def observe_submission(self, observation):
        from nodriver import cdp
        tab = self.tab

        async def request(event, _tab=None):
            key = event.request_id
            if event.redirect_response:
                observation.headers(key, event.redirect_response.status, getattr(event.redirect_response, "headers", {}))
                observation.complete(key)
            observation.begin(key, event.request.method, event.request.url)

        async def response(event, _tab=None):
            key = event.request_id
            observation.headers(key, event.response.status, getattr(event.response, "headers", {}))
            if key in observation.pending:
                observation.pending[key]["json"] = "json" in event.response.mime_type

        async def finished(event, _tab=None):
            key = event.request_id
            info = observation.pending.get(key)
            if not info:
                return
            body = ""
            if event.encoded_data_length <= 65536 and (info.get("json") or info.get("status", 0) >= 400):
                try:
                    data, encoded = await tab.send(cdp.network.get_response_body(key))
                    if not encoded:
                        body = data
                except Exception:
                    pass
            observation.complete(key, body)

        async def failed(event, _tab=None):
            observation.complete(event.request_id, failure="cancelled" if event.canceled else event.error_text)

        handlers = [(cdp.network.RequestWillBeSent, request), (cdp.network.ResponseReceived, response),
                    (cdp.network.LoadingFinished, finished), (cdp.network.LoadingFailed, failed)]
        self.send(cdp.network.enable())
        for event, handler in handlers:
            tab.add_handler(event, handler)

        def stop():
            for event, handler in handlers:
                tab.remove_handler(event, handler)
        return stop

    def listen_upload_dialog(self, callback):
        from nodriver import cdp

        async def opened(event, _tab=None):
            kind = event.type_.value
            if callback(kind, event.message) is False:
                return
            await self.tab.send(cdp.page.handle_java_script_dialog(accept=kind == "alert"))

        event = cdp.page.JavascriptDialogOpening
        self.tab.add_handler(event, opened)
        self.send(cdp.page.enable())
        return lambda: self.tab.remove_handler(event, opened)

    def set_files_of(self, expression, files):
        """Give files to the file field a script names (``expression``: JavaScript that evaluates to the element) -
        wherever it is: in the page, in a shadow root, in a frame of the same site. A locator only looks in the page
        itself, so a file field inside a frame (an embedded application form) was "never attached"."""
        from nodriver import cdp

        result, error = self.send(cdp.runtime.evaluate(f"({expression})"))
        if error or not result.object_id or result.subtype != "node":
            raise RuntimeError("File input could not be resolved")
        paths = files if isinstance(files, list) else [files]
        try:
            self.send(cdp.dom.set_file_input_files([str(Path(p).resolve()) for p in paths], object_id=result.object_id))
        finally:
            self.send(cdp.runtime.release_object(result.object_id))

    def evaluate(self, expression, arg=None):
        from nodriver import cdp

        source = f"({expression})"
        # The application passes arrow functions, with occasional raw expressions.
        code = f"(() => {{ const value = {source}; return typeof value === 'function' ? value({json.dumps(arg)}) : value; }})()"
        result, error = self.send(cdp.runtime.evaluate(code, await_promise=True, return_by_value=True, user_gesture=True))
        if error:
            raise RuntimeError(error.exception.description if error.exception else error.text)
        return result.value

    def verification_restricted(self, pattern):
        """Check only visible verification frames for the site's access restriction notice."""
        from nodriver import cdp

        async def inspect():
            for frame in await self.tab.get_frames():
                if frame.target.type_ != "iframe":
                    continue
                try:
                    node, _ = await self.tab.send(cdp.dom.get_frame_owner(cdp.page.FrameId(frame.target.target_id)))
                    owner = await self.tab.send(cdp.dom.resolve_node(backend_node_id=node))
                    shown, _ = await self.tab.send(cdp.runtime.call_function_on(
                        "function(){return this.hasAttribute('data-aa-verification') && this.getClientRects().length > 0}",
                        object_id=owner.object_id, return_by_value=True))
                    if not shown.value:
                        continue
                    restricted, _ = await frame.send(cdp.runtime.evaluate(
                        f"{pattern}.test(document.body?.innerText||'')", return_by_value=True))
                    if restricted.value:
                        return True
                except Exception:
                    continue  # The iframe may have navigated or closed.
                finally:
                    await frame.aclose()
            return False

        try:
            return self.context.worker.call(inspect(), timeout=3)
        except Exception:
            # Keep the top-level challenge visible if the frame tree changed during inspection.
            return False

    def on_request(self, callback):
        """Call ``callback(url, method, body)`` for every request of this page that carries a body - a form being
        sent. Heard from the browser, not from inside the page: nothing is put into the page for it, and it hears a
        form the browser's own password manager filled in as well as one that was typed. Once per page."""
        import base64

        from nodriver import cdp

        if getattr(self, "_hears_requests", False):
            return
        self._hears_requests = True
        tab = self.tab

        async def sent(event, _tab=None):
            req = event.request
            if str(req.method or "").upper() not in ("POST", "PUT"):
                return
            body = req.post_data
            try:
                if body is None and req.post_data_entries:
                    body = b"".join(base64.b64decode(e.bytes_ or "") for e in req.post_data_entries).decode("utf-8", "replace")
                if body is None and req.has_post_data:
                    body = await tab.send(cdp.network.get_request_post_data(event.request_id))
            except Exception:  # noqa: BLE001 - a body that cannot be had is a request that was not heard
                body = None
            if body:
                try:
                    callback(str(req.url), str(req.method), str(body))
                except Exception:  # noqa: BLE001
                    pass

        tab.add_handler(cdp.network.RequestWillBeSent, sent)
        self.send(cdp.network.enable())

    @property
    def url(self):
        # Asked of the page; while it is between two addresses (a sign-in's redirects) it cannot answer, and the
        # browser's own record of the tab is used. A page that cannot be asked is not a window that was closed.
        try:
            return self.evaluate("location.href")
        except Exception:  # noqa: BLE001
            return str(getattr(self.tab.target, "url", "") or "")

    def goto(self, url, wait_until="load", timeout=None):
        from nodriver import cdp
        from types import SimpleNamespace

        if wait_until not in ("load", "domcontentloaded", "commit"):
            raise ValueError(f"Unsupported navigation wait {wait_until}")
        seconds = (timeout if timeout is not None else self.navigation_timeout) / 1000

        async def navigate():
            events, responses = [], []
            changed = asyncio.Event()

            def lifecycle(event):
                events.append(event)
                changed.set()

            def response(event):
                responses.append(event)

            self.tab.add_handler(cdp.page.LifecycleEvent, lifecycle)
            self.tab.add_handler(cdp.network.ResponseReceived, response)
            try:
                await self.tab.send(cdp.page.enable())
                await self.tab.send(cdp.page.set_lifecycle_events_enabled(True))
                await self.tab.send(cdp.network.enable())
                result = await self.tab.send(cdp.page.navigate(url))
                frame, loader, error = result[:3]
                if error:
                    raise RuntimeError(error)
                expected = "DOMContentLoaded" if wait_until == "domcontentloaded" else "load"
                if loader and wait_until != "commit":
                    while not any(e.loader_id == loader and e.name == expected for e in events):
                        changed.clear()
                        await changed.wait()
                document = [r for r in responses if r.loader_id == loader and r.type_ == cdp.network.ResourceType.DOCUMENT]
                if document:
                    received = document[-1].response
                    return SimpleNamespace(status=int(received.status), headers={
                        "retry-after": next((v for k, v in (getattr(received, "headers", {}) or {}).items()
                                             if k.lower() == "retry-after"), "")})
                return None
            finally:
                for event, callback in ((cdp.page.LifecycleEvent, lifecycle), (cdp.network.ResponseReceived, response)):
                    handlers = self.tab.handlers.get(event, [])
                    if callback in handlers:
                        handlers.remove(callback)

        return self.context.worker.call(navigate(), timeout=seconds)

    def wait_for_function(self, expression, arg=None, timeout=None):
        until = time.monotonic() + (timeout if timeout is not None else self.timeout) / 1000
        while True:
            try:
                if self.evaluate(expression, arg):
                    return
            except RuntimeError as exc:
                if "context" not in str(exc).lower():
                    raise
            if time.monotonic() >= until:
                raise TimeoutError("Timed out waiting for page condition")
            time.sleep(.1)

    def wait_for_load_state(self, state="load", timeout=None):
        if state not in ("load", "domcontentloaded"):
            raise ValueError(f"nodriver does not support load state {state}")
        condition = "document.readyState === 'complete'" if state == "load" else "document.readyState !== 'loading'"
        self.wait_for_function(condition, timeout=timeout or self.navigation_timeout)

    def wait_for_timeout(self, timeout):
        time.sleep(timeout / 1000)

    def wait_for_selector(self, selector, state="visible", timeout=None):
        return self.locator(selector).wait_for(state=state, timeout=timeout)

    def locator(self, selector, **kwargs):
        return Locator(self, [{"kind": "css", "selector": selector}]).filter(**kwargs)

    def get_by_role(self, role, name=None, exact=False, include_hidden=False):
        return Locator(self, [{"kind": "role", "role": role, "name": text_spec(name, exact) if name is not None else None, "include_hidden": include_hidden}])

    def get_by_label(self, text, exact=False):
        return Locator(self, [{"kind": "label", "text": text_spec(text, exact)}])

    def get_by_text(self, text, exact=False):
        return Locator(self, [{"kind": "text", "text": text_spec(text, exact)}])

    def inner_text(self, selector, **kwargs):
        return self.locator(selector).inner_text(**kwargs)

    # The page's own short forms of what a locator does (page.click("#go")): the same thing, by selector.
    def click(self, selector, **kwargs):
        return self.locator(selector).click(**kwargs)

    def fill(self, selector, value, **kwargs):
        return self.locator(selector).fill(value, **kwargs)

    def check(self, selector, **kwargs):
        return self.locator(selector).check(**kwargs)

    def uncheck(self, selector, **kwargs):
        return self.locator(selector).uncheck(**kwargs)

    def set_checked(self, selector, checked, **kwargs):
        return self.locator(selector).set_checked(checked, **kwargs)

    def press(self, selector, key, **kwargs):
        return self.locator(selector).press(key, **kwargs)

    def type(self, selector, text, **kwargs):
        return self.locator(selector).press_sequentially(text, **kwargs)

    def select_option(self, selector, value=None, **kwargs):
        return self.locator(selector).select_option(value, **kwargs)

    def set_input_files(self, selector, files, **kwargs):
        return self.locator(selector).set_input_files(files, **kwargs)

    def focus(self, selector, **kwargs):
        return self.locator(selector).focus(**kwargs)

    def input_value(self, selector, **kwargs):
        return self.locator(selector).input_value(**kwargs)

    def get_attribute(self, selector, name, **kwargs):
        return self.locator(selector).get_attribute(name, **kwargs)

    def text_content(self, selector, **kwargs):
        return self.locator(selector).text_content(**kwargs)

    def is_visible(self, selector, **kwargs):
        return self.locator(selector).is_visible(**kwargs)

    def is_checked(self, selector, **kwargs):
        return self.locator(selector).is_checked()

    def is_enabled(self, selector, **kwargs):
        return self.locator(selector).is_enabled()

    def reload(self, **kwargs):
        return self.goto(self.url, **kwargs)

    def title(self):
        return self.evaluate("document.title")

    def content(self):
        return self.evaluate("document.documentElement.outerHTML")

    def is_closed(self):
        """Is this tab gone? Asked of the browser: a tab it no longer lists was closed, and a browser that cannot be
        asked any more is gone with all its tabs."""
        try:
            self.context.worker.call(self.context.browser.update_targets(), timeout=10)
            mine = str(self.tab.target.target_id)
            return not any(str(t.target.target_id) == mine for t in self.context.browser.tabs)
        except Exception:  # noqa: BLE001
            return True

    def close(self):
        self.context.worker.call(self.tab.close())

    def expect_file_chooser(self, timeout=15000):
        from nodriver import cdp

        page = self
        events = []

        def opened(event):
            events.append(event)

        class FileChooser:
            def set_files(self, files):
                paths = files if isinstance(files, list) else [files]
                page.send(cdp.dom.set_file_input_files([str(Path(p).resolve()) for p in paths], backend_node_id=events[0].backend_node_id))

        class ExpectFile:
            def __enter__(self):
                async def register():
                    page.tab.add_handler(cdp.page.FileChooserOpened, opened)
                page.context.worker.call(register())
                page.send(cdp.page.enable(enable_file_chooser_opened_event=True))
                page.send(cdp.page.set_intercept_file_chooser_dialog(True))
                return self

            def __exit__(self, kind, value, tb):
                try:
                    if kind:
                        return
                    until = time.monotonic() + timeout / 1000
                    while not events and time.monotonic() < until:
                        time.sleep(.1)
                    if not events:
                        raise TimeoutError("Timed out waiting for file chooser")
                    self.value = FileChooser()
                finally:
                    page.send(cdp.page.set_intercept_file_chooser_dialog(False))
                    async def unregister():
                        handlers = page.tab.handlers.get(cdp.page.FileChooserOpened, [])
                        if opened in handlers:
                            handlers.remove(opened)
                    page.context.worker.call(unregister())

        return ExpectFile()

    def screenshot(self, path=None, full_page=False, **kwargs):
        from nodriver import cdp

        clip = None
        if full_page:
            metrics = self.send(cdp.page.get_layout_metrics())
            size = metrics[-1]
            clip = cdp.page.Viewport(size.x, size.y, size.width, size.height, 1)
        data = self.send(cdp.page.capture_screenshot(format_="png", capture_beyond_viewport=full_page, clip=clip))
        raw = base64.b64decode(data)
        if path:
            Path(path).write_bytes(raw)
        return raw


class Locator:
    def __init__(self, page, steps):
        self.page, self.steps = page, steps

    def _next(self, step):
        return Locator(self.page, [*self.steps, step])

    def _evaluate(self, expression, arg=None, *, multiple=False):
        source = f"({DOM}).query({json.dumps(self.steps)})"
        target = "nodes" if multiple else "nodes[0]"
        guard = "" if multiple else "if (nodes.length !== 1) throw new Error('Expected one element, found ' + nodes.length);"
        return self.page.evaluate(f"() => {{ const nodes = {source}; {guard} return ({expression})({target}, {json.dumps(arg)}); }}")

    def evaluate(self, expression, arg=None):
        self.wait_for(state="attached")
        return self._evaluate(expression, arg)

    def evaluate_all(self, expression, arg=None):
        return self._evaluate(expression, arg, multiple=True)

    def locator(self, selector, **kwargs):
        return self._next({"kind": "css", "selector": selector}).filter(**kwargs)

    def get_by_role(self, role, **kwargs):
        child = self.page.get_by_role(role, **kwargs)
        return Locator(self.page, self.steps + child.steps)

    def get_by_label(self, text, **kwargs):
        return Locator(self.page, self.steps + self.page.get_by_label(text, **kwargs).steps)

    def get_by_text(self, text, **kwargs):
        return Locator(self.page, self.steps + self.page.get_by_text(text, **kwargs).steps)

    def filter(self, has_text=None, has=None):
        if has_text is None and has is None:
            return self
        return self._next({"kind": "filter", "text": text_spec(has_text) if has_text is not None else None, "has": has.steps if has else None})

    def or_(self, other):
        return self._next({"kind": "or", "steps": other.steps})

    def nth(self, index):
        return self._next({"kind": "nth", "index": index})

    @property
    def first(self):
        return self.nth(0)

    @property
    def last(self):
        return self.nth(-1)

    def count(self):
        return self.evaluate_all("nodes => nodes.length")

    def all(self):
        return [self.nth(i) for i in range(self.count())]

    def all_inner_texts(self):
        return self.evaluate_all("nodes => nodes.map(e => e.innerText)")

    def is_visible(self, **kwargs):
        return self.evaluate_all(f"nodes => nodes.length > 0 && ({DOM}).visible(nodes[0])")

    def is_enabled(self):
        return self.evaluate("e => !e.disabled && e.getAttribute('aria-disabled') !== 'true'")

    def is_checked(self):
        return self.evaluate("e => !!e.checked || e.getAttribute('aria-checked') === 'true'")

    def is_hidden(self, **kwargs):
        return not self.is_visible()

    def is_disabled(self, **kwargs):
        return not self.is_enabled()

    def text_content(self, **kwargs):
        return self.evaluate("e => e.textContent")

    def check(self, **kwargs):
        return self.set_checked(True, **kwargs)

    def uncheck(self, **kwargs):
        return self.set_checked(False, **kwargs)

    def clear(self, **kwargs):
        return self.fill("", **kwargs)

    def type(self, text, **kwargs):
        return self.press_sequentially(text, **kwargs)

    def hover(self, **kwargs):
        from nodriver import cdp

        x, y = self._pointer_point(timeout=kwargs.get("timeout"))
        self.page.send(cdp.input_.dispatch_mouse_event("mouseMoved", x, y))

    def dispatch_event(self, kind, **kwargs):
        return self.evaluate("(e, kind) => { e.dispatchEvent(new Event(kind, {bubbles: true})); }", kind)

    def wait_for(self, state="visible", timeout=None):
        if state not in ("visible", "hidden", "attached", "detached"):
            raise ValueError(f"Unsupported element state {state}")
        until = time.monotonic() + (timeout if timeout is not None else self.page.timeout) / 1000
        while True:
            present = self.count() > 0
            ready = present if state == "attached" else not present if state == "detached" else self.is_visible() if state == "visible" else not self.is_visible()
            if ready:
                return self
            if time.monotonic() >= until:
                raise TimeoutError(f"Timed out waiting for element to be {state}")
            time.sleep(.1)

    def inner_text(self, **kwargs):
        return self.evaluate("e => e.innerText")

    def input_value(self, **kwargs):
        return self.evaluate("e => e.value")

    def get_attribute(self, name, **kwargs):
        return self.evaluate("(e, name) => e.getAttribute(name)", name)

    def focus(self, **kwargs):
        self.evaluate("e => e.focus()")

    def blur(self, **kwargs):
        self.evaluate("e => e.blur()")

    def scroll_into_view_if_needed(self, **kwargs):
        self.evaluate("e => e.scrollIntoView({block:'center', inline:'center', behavior:'instant'})")

    def _pointer_point(self, *, timeout, force=False, require_enabled=False):
        deadline = time.monotonic() + (self.page.timeout if timeout is None else timeout) / 1000
        self.wait_for(timeout=timeout)
        if require_enabled and not force and not self.is_enabled():
            raise RuntimeError("Element is disabled")
        self.scroll_into_view_if_needed()
        previous = None
        while True:
            # Read the point and its hit target together. A page can still shift after scrolling.
            point = self.evaluate_all(f"""nodes => {{
                if (nodes.length !== 1 || !({DOM}).visible(nodes[0])) return null;
                const e = nodes[0], r = e.getBoundingClientRect();
                const x = r.x + r.width / 2, y = r.y + r.height / 2;
                if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) {{
                    e.scrollIntoView({{block:'center', inline:'center', behavior:'instant'}});
                    return null;
                }}
                const hit = document.elementFromPoint(x, y);
                return {json.dumps(force)} || e === hit || e.contains(hit) ? [x, y] : null;
            }}""")
            if point is not None and (point == previous or timeout == 0):
                return point
            if time.monotonic() >= deadline:
                if point is None:
                    raise RuntimeError("Element is covered by another element")
                raise TimeoutError("Timed out waiting for a stable pointer target")
            previous = point
            # Sample across frames even in background tabs, where requestAnimationFrame can stop.
            time.sleep(.025)

    def click(self, timeout=None, force=False, **kwargs):
        self.page.mouse.click(*self._pointer_point(timeout=timeout, force=force, require_enabled=True))

    def fill(self, value, timeout=None):
        """Replace what the box holds, as the automated browser does it: its text is selected and the new text put in
        its place, and the page hears an input event - not keys. (Keys are heard by more than the box. This used to
        press Ctrl+A and Backspace first: in the search box of a list of chosen entries, Backspace on an empty box
        takes the last entry out.)"""
        from nodriver import cdp

        self.wait_for(timeout=timeout)
        value = str(value)
        how = self.evaluate("""(e, value) => {
          // boxes that are not text to select and type over: the value is set, and the page is told
          if (e.tagName === 'INPUT' && ['color', 'date', 'time', 'datetime-local', 'month', 'range', 'week'].includes(e.type)) {
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, value);
            e.dispatchEvent(new Event('input', {bubbles: true}));
            e.dispatchEvent(new Event('change', {bubbles: true}));
            return 'done';
          }
          e.focus();
          if (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA') e.select();
          else if (e.isContentEditable) { const r = document.createRange(); r.selectNodeContents(e); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
          if (value === '') { document.execCommand('delete'); return 'done'; }
          return 'insert';
        }""", value)
        if how == "insert":
            self.page.send(cdp.input_.insert_text(value))

    def press(self, key, **kwargs):
        self.focus()
        self.page.keyboard.press(key)

    def press_sequentially(self, text, delay=0, timeout=None, **_kwargs):
        # (``timeout`` is how long to wait for the box, as in the automated browser - not something the keys take: it
        # was handed on to them, and every box typed into with a timeout failed with a TypeError)
        self.wait_for(timeout=timeout)
        self.focus()
        self.page.keyboard.type(text, delay=delay)

    def set_checked(self, checked, **kwargs):
        if self.is_checked() != checked:
            self.click(**kwargs)
        if self.is_checked() != checked:
            raise RuntimeError("Checkbox did not reach requested state")

    def select_option(self, value=None, *, label=None, index=None, timeout=None, **kwargs):
        self.wait_for(state="attached", timeout=timeout)
        values = value if isinstance(value, list) else [value]
        labels = label if isinstance(label, list) else [label]
        indexes = [] if index is None else (index if isinstance(index, list) else [index])      # the drivers choose by position
        return self.evaluate("""(e, args) => {
          const [values, labels, indexes] = args;
          const chosen = [...e.options].filter((o, i) => values.includes(o.value) || labels.includes(o.label) || indexes.includes(i));
          if (!chosen.length) throw new Error('Select option not found');
          for (const o of e.options) o.selected = chosen.includes(o);
          e.dispatchEvent(new Event('input', {bubbles:true}));
          e.dispatchEvent(new Event('change', {bubbles:true}));
          return chosen.map(o => o.value);
        }""", [values, labels, indexes])

    def set_input_files(self, files, **kwargs):
        from nodriver import cdp

        self.wait_for(state="attached", timeout=kwargs.get("timeout"))
        expression = f"({DOM}).query({json.dumps(self.steps)})[0]"
        result, error = self.page.send(cdp.runtime.evaluate(expression))
        if error or not result.object_id:
            raise RuntimeError("File input could not be resolved")
        paths = files if isinstance(files, list) else [files]
        try:
            self.page.send(cdp.dom.set_file_input_files([str(Path(p).resolve()) for p in paths], object_id=result.object_id))
        finally:
            self.page.send(cdp.runtime.release_object(result.object_id))


class Keyboard:
    def __init__(self, page):
        self.page = page

    # where the keys of a US keyboard are, for the characters that are not letters or digits (the shifted ones too)
    KEYS = {**{c: 186 + i for i, c in enumerate(";=,-./`")}, **{c: 186 + i for i, c in enumerate(":+<_>?~")}, **{c: 219 + i for i, c in enumerate("[\\]'")},
            **{c: 219 + i for i, c in enumerate('{|}"')}, **{c: 48 + i for i, c in enumerate(")!@#$%^&*(")}, " ": 32}

    def type(self, text, delay=0):
        """Type, key by key: the page hears a key go down, the character arrive and the key come up for each one - a
        list that searches as one types listens for exactly that. (It used to put the whole text in at once: one
        input event and no keys.) A character no key makes - anything beyond a US keyboard - is put in as text."""
        from nodriver import cdp

        for ch in str(text):
            if ch in "\r\n":
                self.press("Enter")
            elif ch.isascii() and ch.isprintable():
                code = self.KEYS.get(ch) or ord(ch.upper())
                self.page.send(cdp.input_.dispatch_key_event("keyDown", key=ch, windows_virtual_key_code=code, text=ch))
                self.page.send(cdp.input_.dispatch_key_event("keyUp", key=ch, windows_virtual_key_code=code))
            else:
                self.page.send(cdp.input_.insert_text(ch))
            if delay:
                time.sleep(delay / 1000)

    def insert_text(self, text):
        """Put text in where the caret is, without keys (as pasting does)."""
        from nodriver import cdp

        self.page.send(cdp.input_.insert_text(str(text)))

    def press(self, key):
        from nodriver import cdp
        import sys

        parts = key.split("+")
        modifiers = 0
        for modifier in parts[:-1]:
            if modifier == "ControlOrMeta":
                modifier = "Meta" if sys.platform == "darwin" else "Control"
            modifiers |= {"Alt": 1, "Control": 2, "Meta": 4, "Shift": 8}[modifier]
        key = parts[-1]
        named = {"Enter": 13, "Tab": 9, "Backspace": 8, "Escape": 27, "ArrowDown": 40, "ArrowUp": 38, "ArrowLeft": 37, "ArrowRight": 39, "Delete": 46, "Home": 36,
                 "End": 35, "PageUp": 33, "PageDown": 34, "Space": 32, " ": 32}
        if key not in named and len(key) != 1:
            raise ValueError(f"Unsupported key {key}")
        code = named[key] if key in named else ord(key.upper())
        if key == "Space":
            key = " "
        # a key that makes a character types it (Enter, the space bar, a letter) - unless a modifier makes it a shortcut
        text = "\r" if key == "Enter" else key if len(key) == 1 and not modifiers & 7 else None
        self.page.send(cdp.input_.dispatch_key_event("keyDown", key=key, windows_virtual_key_code=code, modifiers=modifiers, text=text))
        self.page.send(cdp.input_.dispatch_key_event("keyUp", key=key, windows_virtual_key_code=code, modifiers=modifiers))


class Mouse:
    def __init__(self, page):
        self.page = page

    def move(self, x, y):
        from nodriver import cdp
        self.position = x, y
        self.page.send(cdp.input_.dispatch_mouse_event("mouseMoved", x, y))

    def down(self):
        from nodriver import cdp
        self.page.send(cdp.input_.dispatch_mouse_event("mousePressed", *self.position, button=cdp.input_.MouseButton.LEFT, click_count=1))

    def up(self):
        from nodriver import cdp
        self.page.send(cdp.input_.dispatch_mouse_event("mouseReleased", *self.position, button=cdp.input_.MouseButton.LEFT, click_count=1))

    def click(self, x, y, *, button="left", click_count=1):
        from nodriver import cdp
        for action in ("mousePressed", "mouseReleased"):
            self.page.send(cdp.input_.dispatch_mouse_event(action, x, y, button=cdp.input_.MouseButton(button), click_count=click_count))

    def wheel(self, x, y):
        from nodriver import cdp

        self.page.send(cdp.input_.dispatch_mouse_event("mouseWheel", 100, 100, delta_x=x, delta_y=y))


SLOW_START = 30.0      # seconds a Chrome that is still starting is waited for, beyond nodriver's own wait


async def started(browser) -> None:  # noqa: ANN001
    """Start the browser - and give a slow one the time it needs. nodriver asks Chrome's debugging port for under three
    seconds and then says "Failed to connect to browser", while the Chrome it launched goes on starting. On a busy
    computer (a test machine under load, a laptop whose antivirus reads the profile) that is not enough: the run failed
    before it began. Then the port is asked again for up to half a minute, and the start finishes as nodriver's does."""
    try:
        await browser.start()
    except Exception as e:
        process = getattr(browser, "_process", None)
        if "Failed to connect to browser" not in str(e) or process is None or process.returncode is not None:
            raise
        from nodriver.core._contradict import ContraDict

        logging.getLogger("autoapply.nodriver").info("the browser is slow to start; waiting for it")
        deadline = time.monotonic() + SLOW_START
        while True:
            try:
                browser.info = ContraDict(await browser._http.get("version"), silent=True)
                break
            except Exception:  # noqa: BLE001 - not answering yet
                if time.monotonic() > deadline or process.returncode is not None:
                    raise e from None
                await asyncio.sleep(0.5)
        browser.websocket_url = browser.info.webSocketDebuggerUrl
        await browser.attach()
        await browser.update_targets()


@contextmanager
def open_page(state, *, headless, executable, args, profile=None, away=False):
    import nodriver
    import tempfile

    background = os.name == "nt" and away and not headless
    worker = Worker(background)
    browser = None
    temporary = tempfile.TemporaryDirectory(prefix="autoapply-nodriver-") if profile is None else None
    profile = Path(temporary.name) if temporary else profile
    profile.mkdir(parents=True, exist_ok=True)
    try:
        async def create():
            flags = [*args, *(AWAKE_ARGS if away else [])]
            # The verification viewer uses a desktop layout. Chrome's small headless
            # default can switch the form to a different layout under the pointer.
            if headless and not any(arg.startswith("--window-size=") for arg in flags):
                flags.append("--window-size=1280,900")
            if background:
                flags.append("--start-minimized")
            return nodriver.Browser(nodriver.Config(headless=headless, browser_executable_path=executable, browser_args=flags,
                                                    user_data_dir=str(profile)))
        browser = worker.call(create())
        worker.call(started(browser))
        context = Context(worker, browser, state)
        context._native_handoff = os.name == "nt" and not headless
        context._native_shown = context._native_handoff and not away
        if away and not headless:
            # Restore without activation so drawing and screenshots work in the background.
            try:
                context.pages[0].set_window("away")
            except Exception as e:
                if background:
                    raise
                logging.getLogger("autoapply.nodriver").info("the window could not be put out of the way (%s)", type(e).__name__)
        # The profile keeps its own cookies from one start to the next, and they are the current ones: a saved copy
        # written over them would put an older session back (which a site reads as the session being replayed).
        # The saved state only brings what the profile does not have - a new profile, a provider's sign-in.
        have = {(c["name"], c["domain"].lstrip("."), c["path"]) for c in context.cookies()}
        context.add_cookies([c for c in (state or {}).get("cookies", []) if (c.get("name"), str(c.get("domain", "")).lstrip("."), c.get("path", "/")) not in have])
        page = context.pages[0]
        origins = {o["origin"]: {x["name"]: x["value"] for x in o.get("localStorage", [])} for o in (state or {}).get("origins", [])}
        import uuid
        marker = "autoapply.restore." + uuid.uuid4().hex
        context.add_init_script(f"(() => {{ const data = {json.dumps(origins)}; if (!data[location.origin] || sessionStorage.getItem('{marker}')) return; for (const [k,v] of Object.entries(data[location.origin])) localStorage.setItem(k,v); sessionStorage.setItem('{marker}','1'); }})()")
        yield page
    finally:
        try:
            if browser:
                # Closing the window is housekeeping: it must never turn what happened in it into a failure. A Chrome
                # that takes its time to go (it is writing its profile) is waited for, then ended; either way the
                # caller gets its own result, not "TimeoutError" from here.
                async def stop():
                    process = browser._process
                    # Asked to close, the browser writes its profile first - the cookies of the session it has just
                    # used. Ended outright it does not: a sign-in that the site moved on during the run was lost from
                    # the profile, and the next start put the older saved copy back.
                    try:
                        from nodriver import cdp

                        via = browser.connection or next(iter(browser.tabs), None)      # the browser's own channel, or any tab's
                        await asyncio.wait_for(via.send(cdp.browser.close()), timeout=5)
                        if process:
                            await asyncio.wait_for(process.wait(), timeout=10)
                    except Exception as e:  # noqa: BLE001 - it is ended the hard way below
                        logging.getLogger("autoapply.nodriver").info("the browser did not close when asked (%s: %s)", type(e).__name__, e)
                    browser.stop()
                    if process:
                        try:
                            await asyncio.wait_for(process.wait(), timeout=10)
                        except (asyncio.TimeoutError, TimeoutError):
                            try:
                                process.kill()
                            except ProcessLookupError:
                                pass
                try:
                    worker.call(stop(), timeout=20)
                except Exception as e:  # noqa: BLE001
                    logging.getLogger("autoapply.nodriver").warning("the browser window did not close in order (%s)", type(e).__name__)
        finally:
            worker.close()
            if temporary:
                temporary.cleanup()
