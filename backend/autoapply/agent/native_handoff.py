"""Local window owner and tray communicate through one short-lived verification card."""
import time

from sqlalchemy import text

from .. import browser, db, notify
from ..models import Todo, now


def _rows(s, key=None):
    rows = s.query(Todo).filter_by(kind="captcha", status="open")
    return rows.filter(Todo.ref.startswith("native:")) if key is None else rows.filter_by(ref="native:" + key)


def _live(row):
    if row and row.payload["expires"] > time.time():
        return True
    if row:
        row.status, row.done_at = "done", now()
    return False


def windows():
    with db.session() as s:
        return [dict(id=r.payload["window"], title=r.title, purpose="verification", mode="native",
                     application_id=r.payload["application_id"], phase=r.payload["phase"])
                for r in _rows(s) if _live(r)]


def command(key, action):
    if action not in ("show", "finish"):
        return False
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        row = _rows(s, key).first()
        if not _live(row) or row.payload["phase"] in ("show", "finish"):
            return False
        if action == "finish" and row.payload["phase"] not in ("shown", "unavailable"):
            return False
        row.payload = dict(row.payload, phase=action)
        return True


def _browser_pid(context):
    """Resolve the owner of this window once, including other tabs of the same browser."""
    browser = getattr(context, "browser", None)
    if browser is None:
        return None
    process = getattr(browser, "_process", None)
    if process is not None:
        return process.pid
    session = browser.new_browser_cdp_session()
    try:
        info = session.send("SystemInfo.getProcessInfo")
        return next(p["id"] for p in info["processInfo"] if p["type"] == "browser")
    finally:
        session.detach()


class _ForegroundWatch:
    """Remember even a brief activation between handoff ticks. Watch only this browser process."""

    def __init__(self, pid):
        import ctypes
        from ctypes import wintypes
        from win32con import EVENT_SYSTEM_FOREGROUND
        from win32gui import GetForegroundWindow
        from win32process import GetWindowThreadProcessId

        self.seen = False
        callback = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                      wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
        self.callback = callback(self._activated)
        self.user = ctypes.windll.user32
        self.user.SetWinEventHook.restype = wintypes.HANDLE
        hook = self.user.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND,
                                         None, self.callback, pid, 0, 0)
        if not hook:
            raise ctypes.WinError()
        self.hook = wintypes.HANDLE(hook)
        try:
            window = GetForegroundWindow()
            if window and GetWindowThreadProcessId(window)[1] == pid:
                self.seen = True
        except Exception:
            self.close()
            raise

    def _activated(self, *args):
        self.seen = True

    def active(self):
        from win32gui import PumpWaitingMessages

        PumpWaitingMessages()
        return self.seen

    def close(self):
        self.user.UnhookWinEvent(self.hook)


class Owner:
    def __init__(self, window, application_id, deadline):
        self.key = window.id
        self.deadline = deadline
        self.exposed = False
        self.watch = None
        self.next_tick = 0
        notify.add_todo("captcha", window.title, ref="native:" + self.key, push=False,
                        payload=dict(window=self.key, application_id=application_id, phase="waiting",
                                     expires=min(deadline, time.time() + 30)))

    def observe(self, page, write, pressed):
        """The applicant can also open Chrome directly from the taskbar."""
        if self.exposed:
            return
        shown = getattr(page.context, "_native_shown", False)
        if not shown:
            if self.watch is None:
                pid = _browser_pid(page.context)
                if not pid:
                    return
                self.watch = _ForegroundWatch(pid)
            if not self.watch.active():
                return
        self.exposed = True
        write("verification_handoff", state="native_control", pressed=pressed)
        self.next_tick = 0

    def tick(self, page, write, pressed):
        if time.time() < self.next_tick:
            return None
        with db.session() as s:
            row = _rows(s, self.key).first()
            if not _live(row):
                return "closed"
            phase = row.payload["phase"]
            renew = row.payload["expires"] < time.time() + 20
        self.next_tick = time.time() + 0.7
        if phase == "finish":
            return "check_result"
        showing = phase == "show"
        direct = self.exposed and phase == "waiting"
        if showing:
            if not self.exposed:
                write("verification_handoff", state="native_control", pressed=pressed)
            self.exposed = True
            phase = "shown" if browser.show_window(page) else "unavailable"
        elif direct:
            phase = "shown"
        elif not renew:
            return None
        with db.session() as s:
            s.execute(text("BEGIN IMMEDIATE"))
            row = _rows(s, self.key).first()
            if not _live(row):
                return "closed"
            if (showing and row.payload["phase"] == "show") or (direct and row.payload["phase"] == "waiting"):
                row.payload = dict(row.payload, phase=phase)
            row.payload = dict(row.payload, expires=min(self.deadline, time.time() + 30))
        return None

    def close(self):
        if self.watch:
            self.watch.close()
        notify.close_todos("captcha", "native:" + self.key)
