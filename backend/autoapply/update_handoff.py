"""Let a pre-materials tray finish its last coordination writes before migration."""
from __future__ import annotations

import hmac
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import time


def _finish_legacy_switch(port: int, worker: str) -> None:
    """A joining process owns no work until the old tray releases its final worker.

    Only the local tray can use this temporary control listener. The first bridge
    is stopped by the tray. Only the second process receives activation.
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from . import access, config, db

    token = access.local_token()
    activated = False

    class Control(BaseHTTPRequestHandler):
        timeout = 3
        def log_message(self, *args):
            pass

        def do_GET(self):
            if not hmac.compare_digest(self.headers.get(access.LOCAL_HEADER, ""), token):
                return self.send_error(403)
            routes = {"/api/health": {"ok": True, "worker": worker},
                      # 2.1.2 probes overview, before the dedicated health route existed.
                      "/api/overview": {"starting": True},
                      "/api/queue": {"running": [], "release": {"worker": worker}},
                      "/api/remote": []}
            if self.path not in routes:
                return self.send_error(404)
            self.reply(routes[self.path])

        def do_POST(self):
            nonlocal activated
            if self.path != "/api/runtime/activate-scheduler" or not hmac.compare_digest(
                    self.headers.get(access.LOCAL_HEADER, ""), token):
                return self.send_error(403)
            activated = True
            self.reply({"ok": True})

        def reply(self, value):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())

    marker = config.DATA / "run/active-release"
    with HTTPServer(("127.0.0.1", port), Control) as control:
        control.timeout = 0.2
        deadline = None
        while True:
            control.handle_request()
            if not activated:
                continue
            deadline = deadline or time.monotonic() + 60
            if (marker.is_file() and marker.read_text(encoding="utf-8").strip() == config.ROOT.name
                    and not db.get_setting("runtime.retiring_workers")
                    and db.get_setting("runtime.active_workers") == [worker]):
                return
            if time.monotonic() > deadline:
                raise TimeoutError("legacy handoff")


def _wait_primary(controller) -> None:
    """A large backup can outlive one health deadline. Never kill a migrating writer."""
    while True:
        try:
            controller._wait_healthy(controller.server)
            return
        except (OSError, RuntimeError, ValueError):
            if not controller.server.owned:
                raise
            logging.getLogger(__name__).warning("The primary is still starting, waiting for its worker")
            time.sleep(1)


def _start_service(controller, previous: Path) -> None:
    """Retain the old target until the actual primary (not the bridge) answers."""
    from . import config, material_migration

    run = config.DATA / "run"
    active = run / "active-release"
    try:
        controller.server.start(config.ROOT)
        _wait_primary(controller)
        return
    except (OSError, RuntimeError, ValueError):
        if controller.server.owned:
            raise
        logging.getLogger(__name__).exception("The primary failed after the legacy tray handed over")
    # A committed migration can make the previous executable unsafe. Retry the
    # verified candidate in this case, without restoring a stale database.
    target = previous if material_migration.can_activate(previous) else config.ROOT
    controller.server.start(target)
    _wait_primary(controller)
    controller.release = target
    if target == config.DATA.parent:
        active.unlink(missing_ok=True)
    else:
        pending = active.with_suffix(".recovered")
        pending.write_text(target.name, encoding="utf-8")
        pending.replace(active)


def _legacy_icon_windows() -> list[tuple[int, int]]:
    """Find only our launching tray, allowing for the Windows venv redirector."""
    import re

    from . import config, launcher

    run = config.DATA / "run"
    if not any(run.glob("launcher-*.pid")):
        return []
    import win32com.client
    import win32gui
    import win32process

    pid = os.getppid()
    if not (run / f"launcher-{pid}.pid").is_file():
        parent = win32com.client.GetObject(f"winmgmts:Win32_Process.Handle='{pid}'")
        pid = int(parent.ParentProcessId)
    marker = run / f"launcher-{pid}.pid"
    if not marker.is_file() or marker.read_text(encoding="ascii").strip() != str(pid):
        return []
    windows = []

    def collect(hwnd, _):
        if (win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                and re.fullmatch(re.escape(launcher.NAME) + r"[0-9]+SystemTrayIcon", win32gui.GetClassName(hwnd))):
            windows.append((pid, hwnd))
        return True

    win32gui.EnumWindows(collect, None)
    return windows


def _adopt_tray(controller, windows) -> None:
    """Retire the old icon only after the healthy controller owns a working menu."""
    from pystray._util.win32 import WM_STOP
    import win32gui
    import win32process

    from . import runstate

    def ready(icon):
        icon.visible = True
        runstate.mark("launcher")
        # pystray creates a menu window and an icon window of the same class.
        # Only the latter handles WM_STOP. Do not call quit (it stops our service).
        for pid, hwnd in windows:
            if win32gui.IsWindow(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
                win32gui.PostMessage(hwnd, WM_STOP, 0, 0)

    controller.run(open_page=False, setup=ready)


def _supervise(port: int, previous: Path) -> None:
    """Use a writer-aware controller for both menu and automatic restarts."""
    from . import config, launcher

    os.environ["AUTOAPPLY_UPDATE_CONTROLLER"] = config.ROOT.name
    controller = launcher.Launcher(port)
    if controller.attached:
        raise RuntimeError("Update port already in use")
    controller.release = config.ROOT
    _start_service(controller, previous)
    try:
        windows = _legacy_icon_windows()
        if windows:
            _adopt_tray(controller, windows)
            if controller._stop.is_set():
                return
    except Exception:
        logging.getLogger(__name__).exception("Could not take over the tray, keeping the service running")
    request = config.DATA / "run/controller-restart"
    while controller.server.owned:
        if request.is_file():
            request.unlink()
            controller._restart_lock.acquire()
            controller._restart_when_idle()
        time.sleep(0.5)
    raise RuntimeError("Managed service exited")


def bootstrap(port: int | None) -> bool:
    if os.name != "nt" or not port or os.environ.get("AUTOAPPLY_LAUNCHER_PROTOCOL") == "2":
        return False
    from . import config, onboarding_runtime, runstate, update_runtime

    release = config.ROOT
    worker = os.environ.get("AUTOAPPLY_WORKER_ID")
    if not worker or release.parent != config.DATA / "releases" or not (release / update_runtime.BUNDLE).is_file():
        return False
    base = update_runtime.provision(release)
    python = Path(sys.executable)
    if not Path(sys._base_executable).samefile(base):
        python = update_runtime.legacy_environment(release, base)
    onboarding_runtime.check_home(release, base)
    modern = (config.DATA.parent / "backend/autoapply/material_migration.py").is_file()
    if modern and python.samefile(sys.executable):
        return False
    # Keep the job handle alive until the tray stops us, including during handoff.
    job = runstate.own_children()
    if modern:
        env = {**os.environ, "AUTOAPPLY_LAUNCHER_PROTOCOL": "2"}
        result = subprocess.run([str(python), "-c", "from autoapply.cli import main; main()", *sys.argv[1:]],
                                env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        raise SystemExit(result.returncode)
    previous = config.DATA.parent
    active = config.DATA / "run/active-release"
    if active.is_file():
        name = active.read_text(encoding="utf-8").strip()
        candidate = (release.parent / name).resolve()
        if candidate.parent == release.parent.resolve() and candidate.is_dir():
            previous = candidate
    if os.environ.get("AUTOAPPLY_JOIN_WORKERS") == "1":
        from . import material_migration

        with material_migration._read(config.DB_PATH) as source:
            material_migration.check_capacity(source)
        _finish_legacy_switch(port, worker)
        repeated = config.DATA / "run/restart-request"
        if repeated.is_file() and repeated.read_text(encoding="utf-8").strip() == release.name:
            repeated.unlink(missing_ok=True)
    (config.DATA / "run/update-drain").unlink(missing_ok=True)
    _supervise(port, previous)
    return bool(job)
