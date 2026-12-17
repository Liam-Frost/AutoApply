"""Windows release smoke test. All services, TLS and data are local to this run."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import functools
import hashlib
import http.server
import io
import ipaddress
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FIRST, SECOND = "9.8.1", "9.8.2"


@contextmanager
def feed(folder):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(hours=2))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .sign(key, hashes.SHA256()))
    ca, pem = folder.parent / "test.crt", folder.parent / "test.key"
    ca.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(ca, pem)
    pem.unlink()
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=folder)) as server:
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield str(ca), f"https://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


def packages(folder):
    import fetch_python
    import make_release

    out = ROOT / "dist-release"
    out.mkdir(exist_ok=True)
    cache = out / ".cache"
    fetch_python.prepare(folder.parent / "existing", cache)
    files = subprocess.check_output(["git", "ls-files", "backend", "scripts", "frontend/src/locales",
                                     "pyproject.toml", "uv.lock", "README.md", "LICENSE"], cwd=ROOT, text=True).splitlines()
    files = [f for f in files if f not in ("scripts/fetch_python.py", "scripts/test_windows_upgrade.py")
             and not make_release.LEAVE_OUT.search(f) and not make_release.PERSONAL.search(f)]
    files.extend(f.relative_to(ROOT).as_posix() for f in (ROOT / "frontend/dist").rglob("*") if f.is_file())
    assert "frontend/dist/index.html" in files
    with tempfile.TemporaryDirectory(dir=out) as build:
        build = Path(build)
        shutil.copytree(cache, build / ".cache")
        make_release.write_package(build, files)
        version = make_release.version()
        with zipfile.ZipFile(build / f"AutoApply-{version}.zip") as source:
            for target in (FIRST, SECOND):
                dst = folder / target
                dst.mkdir()
                asset = dst / f"AutoApply-{target}.zip"
                with zipfile.ZipFile(asset, "w", zipfile.ZIP_DEFLATED) as z:
                    for info in source.infolist():
                        data = source.read(info)
                        if info.filename.endswith(("/pyproject.toml", "/uv.lock")):
                            data = data.replace(f'name = "autoapply"\nversion = "{version}"'.encode(),
                                                f'name = "autoapply"\nversion = "{target}"'.encode())
                        z.writestr(info.filename.replace(f"AutoApply-{version}/", f"AutoApply-{target}/"), data, info.compress_type)
                (dst / "SHA256SUMS.txt").write_text(f"{hashlib.sha256(asset.read_bytes()).hexdigest()}  {asset.name}\n")


def wait_for(fn, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = fn()
            if value:
                return value
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.5)
    raise TimeoutError(str(fn))


def menu_restarts(port):
    """Use the upgraded tray's real restart action on the migrated database."""
    from autoapply import config, db, launcher

    assert config.ROOT.name == FIRST
    controller = launcher.Launcher(port)
    assert not controller.attached
    try:
        controller.start_fresh()
        controller._wait_healthy(controller.server)
        for _ in range(2):
            worker = controller.server.worker
            controller.menu_action("restart")
            wait_for(lambda: not controller._restart_lock.locked())
            controller._wait_healthy(controller.server)
            assert worker != controller.server.worker
            assert controller.server.get("/api/system/update")["current"] == FIRST
            assert db.get_setting("upgrade.sentinel") == "after"
        print("two consecutive tray restarts preserved migrated data", flush=True)
    finally:
        controller.quit()
        db.reset_engine()


def scenario(url, case):
    from autoapply import access, config, db, launcher, updates
    import urllib.request

    start = time.monotonic()
    db.init_db()
    db.set_setting("upgrade.sentinel", "before")
    db.set_setting("update.mode", "auto")
    db.set_setting("update.window", {"from": "00:00", "to": "00:00"})
    for key in ("schedule.discover_minutes", "schedule.mail_minutes", "schedule.mail_new_minutes"):
        db.set_setting(key, 0)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def publish(v):
        db.set_setting("update.state", {"latest": v, "checked_at": datetime.now().isoformat(),
                                       "assets": {n: f"{url}/{v}/{n}" for n in (f"AutoApply-{v}.zip", "SHA256SUMS.txt")}})

    def post(endpoint, payload):
        req = urllib.request.Request(tray.server.url + "/api/system/update/" + endpoint, data=json.dumps(payload).encode(),
                                     headers={access.LOCAL_HEADER: access.local_token(), "Content-Type": "application/json"})
        with launcher.OPENER.open(req, timeout=10) as response:
            return json.load(response)

    def verify(v):
        def live():
            state = tray.server.get("/api/system/update")
            return state["current"] == v and state["build"] == v and not state["switching_to"]
        wait_for(live)
        assert tray.server.get("/api/queue")["release"]["active"] == v
        release = config.DATA / "releases" / v
        venv = release / (".managed" if (release / ".managed/.ready").is_file() else ".venv")
        cfg = (venv / "pyvenv.cfg").read_text(encoding="utf-8")
        home = Path(next(ln.split("=", 1)[1].strip() for ln in cfg.splitlines() if ln.startswith("home =")))
        assert home.parent == (config.DATA.parent / "tools" if case == "rc-installed" else config.DATA / "runtimes")
        print(case, "live", v, home.name, round(time.monotonic() - start, 2), flush=True)

    def restart():
        nonlocal tray
        tray.server.stop()
        wait_for(lambda: not tray.server.up(), 30)
        tray = launcher.Launcher(port)
        tray.start_fresh()

    publish(FIRST)
    tray = launcher.Launcher(port)
    run = config.DATA / "run"
    run.mkdir(exist_ok=True)
    try:
        tray.start_fresh()
        wait_for(tray.server.up)
        old = tray.server.get("/api/system/update")
        print(case, "starting", old["current"], old["build"], flush=True)
        if case == "local":
            assert old["current"] == "2.2.0" and old["build"] == "2026-12-15-local"
        assert updates.tick() == "preparing"
        wait_for(lambda: updates.state().get("status") in ("ready", "failed"))
        assert updates.state()["status"] == "ready", updates.state().get("error")
        assert updates.tick() == "switching"
        assert tray.asked_to_restart()
        wait_for(lambda: not tray._restart_lock.locked())
        assert (run / "active-release").read_text() == FIRST
        verify(FIRST)
        if case in ("2.2.0", "2.1.2"):
            from sqlalchemy.exc import OperationalError

            try:
                db.set_setting("upgrade.sentinel", "incompatible")
            except OperationalError as error:
                assert "autoapply_writer_v1" in str(error)
            else:
                raise AssertionError("An old writer changed the migrated database")
            print(case, "old writer rejected", flush=True)
        assert db.get_setting("upgrade.sentinel") == "before"
        assert list((config.DATA / "upgrade-backups").glob("*.sqlite"))
        restart()
        verify(FIRST)
        if case == "2.2.0":
            # Use the running new writer to seed the second offline feed.
            py = config.DATA / "releases" / FIRST / ".managed/Scripts/python.exe"
            script = "from autoapply import db; db.set_setting('update.mode','download'); db.set_setting('upgrade.sentinel','after'); db.set_setting('update.state'," + repr({
                "latest": SECOND, "checked_at": datetime.now().isoformat(),
                "assets": {n: f"{url}/{SECOND}/{n}" for n in (f"AutoApply-{SECOND}.zip", "SHA256SUMS.txt")}}) + ")"
            subprocess.run([str(py), "-I", "-c", script], check=True)
            post("prepare", {})
            wait_for(lambda: updates.state().get("status") in ("ready", "failed"))
            assert updates.state()["status"] == "ready", updates.state()
            # Inject a process failure after preflight. The running primary must survive.
            entry = config.DATA / "releases" / SECOND / "backend/autoapply/cli.py"
            healthy = entry.read_bytes()
            entry.write_text("raise RuntimeError('injected candidate failure')", encoding="ascii")
            post("switch", {})
            wait_for(lambda: updates.state().get("failed_switch") == SECOND)
            verify(FIRST)
            assert not (run / "next-release").exists()
            assert not (run / "update-drain").exists()
            print("failed candidate preserved healthy primary", flush=True)
            entry.write_bytes(healthy)
            post("switch", {})
            verify(SECOND)
            post("switch", {"back": True})
            verify(FIRST)
            restart()
            verify(FIRST)
            assert db.get_setting("upgrade.sentinel") == "after"
            print("compatible rollback preserved new data", flush=True)
            # Suspend the process between staging and activation. A cold tray must
            # finish the validated pending switch without another UI action.
            tray.server.stop()
            wait_for(lambda: not tray.server.up(), 30)
            release = config.DATA / "releases" / FIRST
            subprocess.run([str(py), "-I", __file__, "--menu", str(port)], cwd=release, check=True,
                           env={**os.environ, "AUTOAPPLY_ROOT": str(release), "AUTOAPPLY_UPDATE_CONTROLLER": FIRST})
            (run / "next-release").write_text(SECOND, encoding="utf-8")
            (run / "update-drain").touch()
            restart()
            verify(SECOND)
            assert not (run / "update-drain").exists()
            assert db.get_setting("upgrade.sentinel") == "after"
            print("interrupted switch recovered", flush=True)
    finally:
        tray.server.stop()
        db.reset_engine()


def main():
    if os.name != "nt":
        raise SystemExit("Windows is required")
    import fetch_python

    with tempfile.TemporaryDirectory(prefix="aa-upgrade-") as directory:
        base = Path(directory)
        folder = base / "feed"
        folder.mkdir()
        packages(folder)
        with feed(folder) as (ca, url), ThreadPoolExecutor(max_workers=2) as cleanup:
            cases = ["2.1.2", "2.2.0", "rc-empty", "rc-installed", "local"]
            selected = sys.argv[1:] or cases

            def exercise(case):
                if case not in cases:
                    raise ValueError("Unknown test case")
                workspace = tempfile.TemporaryDirectory(prefix=case + "-", dir=base)
                root = Path(workspace.name)
                tag = "v" + case if case[0].isdigit() else "v2.2.1-rc.1"
                archive = subprocess.check_output(["git", "archive", "--format=zip", tag, "backend", "pyproject.toml", "README.md", "LICENSE"], cwd=ROOT)
                with zipfile.ZipFile(io.BytesIO(archive)) as z:
                    z.extractall(root)
                if case == "local":
                    project = root / "pyproject.toml"
                    project.write_text(project.read_text(encoding="utf-8").replace('version = "2.2.1-rc.1"', 'version = "2.2.0"'), encoding="utf-8")
                subprocess.run(["uv", "pip", "install", "--offline", "--no-deps", "--target", str(root / "metadata"), "."],
                               cwd=root, check=True)
                python = Path(sys.executable)
                if case == "rc-installed":
                    stage = root / "tools"
                    stage.mkdir()
                    fetch_python.prepare(stage, ROOT / "dist-release/.cache")
                    runtime = stage / fetch_python.FOLDER
                    (stage / "python").rename(runtime)
                    (root / ".runtime-python").write_text(f"tools/{runtime.name}/python.exe", encoding="ascii")
                    python = root / ".venv/Scripts/python.exe"
                    subprocess.run(["uv", "sync", "--locked", "--all-extras", "--no-dev", "--python", str(runtime / "python.exe")],
                                   cwd=ROOT, env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(root / ".venv")}, check=True)
                env = {k: v for k, v in os.environ.items() if not k.startswith(("AUTOAPPLY_", "UV_PROJECT_", "UV_PYTHON", "VIRTUAL_ENV"))}
                env.update(AUTOAPPLY_ROOT=str(root), AUTOAPPLY_DATA=str(root / "data"), AUTOAPPLY_KNOWLEDGE=str(root / "knowledge"),
                           PYTHONPATH=str(root / "backend"), PYTHONUTF8="1", SSL_CERT_FILE=ca, NO_PROXY="127.0.0.1,localhost",
                           PLAYWRIGHT_SKIP_BROWSER_GC="1", UV_OFFLINE="1", UV_LINK_MODE="hardlink")
                for metadata in (root / "metadata").glob("*.dist-info"):
                    metadata.rename(root / "backend" / metadata.name)
                if case == "local":
                    local = root / "data/releases/2026-12-15-local"
                    shutil.copytree(root / "backend", local / "backend")
                    shutil.copy2(root / "pyproject.toml", local)
                    shutil.copytree(ROOT / "frontend/dist", local / "frontend/dist")
                    subprocess.run(["uv", "sync", "--locked", "--all-extras", "--no-dev", "--python", str(base / "existing/python/python.exe")],
                                   cwd=ROOT, env={**env, "UV_PROJECT_ENVIRONMENT": str(local / ".venv")}, check=True)
                    (root / "data/run").mkdir(exist_ok=True)
                    (root / "data/run/active-release").write_text(local.name, encoding="ascii")
                env["UV_PYTHON"] = str(base / "existing/python/python.exe")
                result = subprocess.run([str(python), "-u", __file__, "--scenario", url, case], cwd=root, env=env)
                if result.returncode:
                    log = root / "data/launcher.log"
                    if log.exists():
                        print(log.read_text(encoding="utf-8", errors="replace")[-2200:])
                    raise SystemExit(f"{case} failed")
                print(case, "passed", flush=True)
                return cleanup.submit(workspace.cleanup)

            # Give the oldest 60-second tray the whole machine. All other
            # environments have separate ports, interpreters, roots and databases.
            removed = [exercise("2.1.2")] if "2.1.2" in selected else []
            with ThreadPoolExecutor(max_workers=2) as runs:
                removed.extend(runs.map(exercise, [case for case in selected if case != "2.1.2"]))
            for removal in removed:
                removal.result()
            print("Upgrade matrix and cleanup passed:", ", ".join(selected), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--menu"]:
        menu_restarts(int(sys.argv[2]))
    elif sys.argv[1:2] == ["--scenario"]:
        scenario(*sys.argv[2:])
    else:
        main()
