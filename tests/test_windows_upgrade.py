"""Upgrade boundaries shared by the legacy tray and the new server."""
from contextlib import closing
import sqlite3

import pytest


def test_legacy_tray_cannot_take_worker_ownership_after_migration(app_env):
    from autoapply import config, db

    db.set_setting("runtime.active_workers", ["primary"])
    # 2.1.2 and 2.2.0 write this setting immediately after the bridge reports healthy.
    with closing(sqlite3.connect(config.DB_PATH)) as legacy:
        with pytest.raises(sqlite3.OperationalError, match="autoapply_writer_v1"):
            legacy.execute("UPDATE settings SET value=? WHERE key=?", ('["bridge"]', "runtime.active_workers"))
    assert db.get_setting("runtime.active_workers") == ["primary"]


def test_incompatible_rollback_never_requests_a_restart(app_env, monkeypatch):
    from autoapply import config, db, updates

    monkeypatch.setattr(updates, "kind", lambda: "managed")
    stale = config.DATA / "releases" / "2.2.0"
    (stale / "backend" / "autoapply").mkdir(parents=True)
    (stale / "frontend" / "dist").mkdir(parents=True)
    (stale / "frontend" / "dist" / "index.html").touch()
    db.set_setting("update.state", {"previous": stale.name})
    db.set_setting("upgrade.sentinel", "written-after-upgrade")
    assert updates.status()["previous"] == ""      # not offered ...
    with pytest.raises(ValueError, match="no-previous"):
        updates.rollback()
    with pytest.raises(ValueError, match="incompatible-release"):      # ... and refused when asked for by name
        updates.switch(stale.name, back=True)
    assert db.get_setting("upgrade.sentinel") == "written-after-upgrade"
    assert not (config.DATA / "run" / "next-release").exists()
    assert not (config.DATA / "run" / "restart-request").exists()


def test_corrupt_runtime_never_published(app_env):
    from autoapply import config, update_runtime

    candidate = config.DATA / "releases" / "candidate"
    archive = candidate / update_runtime.BUNDLE
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"truncated")
    with pytest.raises(ValueError, match="runtime-checksum"):
        update_runtime.provision(candidate)
    assert not (config.DATA / "runtimes").exists()


def test_missing_runtime_notice_stops_before_extraction(app_env, monkeypatch):
    import hashlib
    from autoapply import config, update_runtime

    release = config.DATA / "releases/candidate"
    archive = release / update_runtime.BUNDLE
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"synthetic archive")
    monkeypatch.setattr(update_runtime, "DIGEST", hashlib.sha256(archive.read_bytes()).hexdigest())
    with pytest.raises(FileNotFoundError, match="LICENSE.cpython.txt"):
        update_runtime.provision(release)
    assert not (config.DATA / "runtimes" / update_runtime.FOLDER).exists()


@pytest.mark.parametrize("installed", [True, False])
def test_matching_interpreter_is_reused_without_unpacking(app_env, monkeypatch, installed):
    import hashlib
    from autoapply import config, update_runtime as runtime

    candidate = config.DATA / "releases/candidate"
    archive = candidate / runtime.BUNDLE
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"synthetic archive")
    monkeypatch.setattr(runtime, "DIGEST", hashlib.sha256(archive.read_bytes()).hexdigest())
    base = config.DATA.parent / "tools" if installed else config.DATA / "runtimes"
    python = base / runtime.FOLDER / "python.exe"
    python.parent.mkdir(parents=True)
    python.touch()
    if installed:
        (config.DATA.parent / ".runtime-python").write_text(f"tools/{runtime.FOLDER}/python.exe", encoding="ascii")
    else:
        (python.parent / ".verified").write_text(runtime.DIGEST, encoding="ascii")
    monkeypatch.setattr(runtime.tempfile, "TemporaryDirectory", lambda **kwargs: pytest.fail("unexpected extraction"))
    assert runtime.provision(candidate) == python


def test_manual_rollback_is_not_immediately_undone(app_env, monkeypatch):
    from datetime import datetime
    from autoapply import db, updates

    monkeypatch.setattr(updates, "version", lambda: "2.3.0")
    monkeypatch.setattr(updates, "kind", lambda: "managed")
    monkeypatch.setattr(updates, "prepare_later", lambda *args: pytest.fail("automatic reinstall"))
    db.set_setting("update.mode", "auto")
    db.set_setting("update.state", {"switching_to": "2.3.0", "rollback_from": "2.4.0", "switching_back": True,
                                    "latest": "2.4.0", "checked_at": datetime.now().isoformat()})
    updates.after_start()
    assert updates.state()["held_version"] == "2.4.0"
    assert updates.tick() == ""


def test_short_window_rechecks_mode_busy_and_pending(app_env, monkeypatch):
    from datetime import datetime
    from autoapply import config, db, updates

    monkeypatch.setattr(updates, "kind", lambda: "managed")
    busy = True
    monkeypatch.setattr(updates, "idle", lambda: not busy)
    candidate = config.DATA / "releases/9.9.9/frontend/dist"
    candidate.mkdir(parents=True)
    (candidate / "index.html").touch()
    db.set_setting("update.state", {"latest": "9.9.9", "staged": "9.9.9", "status": "ready"})
    db.set_setting("update.window", {"from": "23:59", "to": "00:00"})
    window = datetime(2026, 1, 1, 23, 59, 30)
    for mode in ("off", "notify", "download"):
        db.set_setting("update.mode", mode)
        busy = False
        assert not updates.switch_ready(window)
    db.set_setting("update.mode", "auto")
    busy = True
    assert not updates.switch_ready(window)
    busy = False
    assert not updates.switch_ready(window.replace(hour=0, minute=0))
    assert updates.switch_ready(window) == "switching"
    assert not updates.switch_ready(window)
    assert len(updates.state()["history"]) == 1


def test_task_claims_wait_during_switch(app_env):
    from autoapply import config, tasks

    marker = config.DATA / "run/update-drain"
    marker.parent.mkdir(exist_ok=True)
    tasks.enqueue("mail", ref="waiting")
    marker.touch()
    assert tasks._claim() is None
    marker.unlink()
    assert tasks._claim().kind == "mail"


def test_stable_channel_never_activates_cached_preview(app_env, monkeypatch):
    from autoapply import db, updates

    db.set_setting("update.mode", "auto")
    db.set_setting("update.channel", "stable")
    db.set_setting("update.state", {"latest": "9.1.0-rc.1", "staged": "9.1.0-rc.1", "prerelease": True})
    monkeypatch.setattr(updates, "check", updates.state)
    monkeypatch.setattr(updates, "kind", lambda: "managed")
    monkeypatch.setattr(updates, "in_window", lambda at: True)
    monkeypatch.setattr(updates, "idle", lambda: True)
    assert not updates.switch_ready()
    assert not updates.tick()


def test_candidate_disappeared_before_tray_read(app_env, monkeypatch):
    from autoapply import config, db, launcher

    monkeypatch.setattr(launcher.Server, "up", lambda self: False)
    tray = launcher.Launcher()
    marker = config.DATA / "run/next-release"
    marker.parent.mkdir(exist_ok=True)
    marker.write_text("9.8.1", encoding="utf-8")
    db.set_setting("update.state", {"switching_to": "9.8.1", "previous_before_switch": "old"})
    tray._restart_lock.acquire()
    tray._restart_when_idle()
    state = db.get_setting("update.state")
    assert state["failed_switch"] == "9.8.1" and state["previous"] == "old"
    assert not marker.exists() and not state["switching_to"]


@pytest.mark.parametrize("compatible", [True, False])
def test_legacy_primary_failure_starts_only_compatible_writer(app_env, monkeypatch, compatible):
    from types import SimpleNamespace
    from autoapply import config, material_migration, update_handoff

    release = config.DATA / "releases/new"
    monkeypatch.setattr(config, "ROOT", release)
    previous = config.DATA / "releases/previous"
    monkeypatch.setattr(material_migration, "can_activate", lambda target: target == previous and compatible)
    marker = config.DATA / "run/active-release"
    marker.parent.mkdir(exist_ok=True)
    marker.write_text("new", encoding="utf-8")
    starts = []

    def check(server):
        if len(starts) == 1:
            raise RuntimeError("failed startup")

    controller = SimpleNamespace(server=SimpleNamespace(owned=False, start=starts.append), _wait_healthy=check)
    update_handoff._start_service(controller, previous)
    assert starts == [release, previous if compatible else release]
    assert marker.read_text(encoding="utf-8") == starts[-1].name


def test_slow_live_primary_keeps_ownership_past_health_deadline(app_env, monkeypatch):
    from types import SimpleNamespace
    from autoapply import config, update_handoff

    starts, probes = [], []
    monkeypatch.setattr(update_handoff.time, "sleep", lambda seconds: None)

    def check(server):
        probes.append(server)
        if len(probes) == 1:
            raise RuntimeError("still migrating")

    server = SimpleNamespace(owned=True, start=starts.append)
    update_handoff._start_service(SimpleNamespace(server=server, _wait_healthy=check), config.DATA.parent)
    assert starts == [config.ROOT]
    assert probes == [server, server]


def test_windows_tray_handoff_retires_only_the_launching_icon(app_env):
    import os
    import subprocess
    import sys
    import threading

    if os.name != "nt":
        return
    import pystray
    from autoapply import launcher, runstate

    ready = threading.Event()
    old = pystray.Icon(launcher.NAME)
    thread = threading.Thread(target=old.run, kwargs={"setup": lambda _: ready.set()}, daemon=True)
    marker = runstate.mark("launcher")
    thread.start()
    try:
        assert ready.wait(10)
        # The real pystray windows stay hidden. Exercise the Windows venv redirector
        # and the native message loop without opening a menu on the user's desktop.
        subprocess.run([sys.executable, "-c", """
from types import SimpleNamespace
from autoapply import update_handoff
windows = update_handoff._legacy_icon_windows()
assert windows
def run(*, open_page, setup):
    assert not open_page
    icon = SimpleNamespace(visible=False)
    setup(icon)
    assert icon.visible
update_handoff._adopt_tray(SimpleNamespace(run=run), windows)
"""], check=True, timeout=30)
        thread.join(5)
        assert not thread.is_alive()
    finally:
        marker.unlink(missing_ok=True)
        if thread.is_alive():
            old.stop()
