"""A side-by-side, pinned interpreter for the portable release on Windows."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from . import config

FOLDER = "python-3.12.16-20261211"
DIGEST = "7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd"
BUNDLE = "scripts/windows-bootstrap"

# Run the actual ASGI lifespan without opening the applicant's database or
# starting their scheduler. Only a joining worker with no assigned tasks runs.
PROBE = """
from fastapi.testclient import TestClient
from autoapply import access
with TestClient(autoapply.api.main.app) as client:
    response = client.get('/api/health', headers={access.LOCAL_HEADER: access.local_token()})
    response.raise_for_status()
    assert response.json()['ok']
"""


def provision(release: Path) -> Path:
    """Publish a complete tree atomically. Never replace a running interpreter."""
    archive = release / BUNDLE
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != DIGEST:
            raise ValueError("runtime-checksum")
        # The installed tray also checks .venv against its own registered interpreter.
        # Do not change the base of an existing per-release environment on a later start.
        installed = config.DATA.parent / "tools" / FOLDER / "python.exe"
        marker = config.DATA.parent / ".runtime-python"
        if (marker.is_file() and installed.is_file()
                and (config.DATA.parent / marker.read_text(encoding="ascii").strip()).resolve() == installed.resolve()
                and not (release / ".managed/.ready").exists()):
            cfg = release / ".venv/pyvenv.cfg"
            if not cfg.exists() or any(line.strip() == f"home = {installed.parent}" for line in cfg.read_text(encoding="utf-8").splitlines()):
                return installed
        home = config.DATA / "runtimes"
        home.mkdir(exist_ok=True)
        target = home / FOLDER
        if not target.exists():
            notices = release / "scripts/windows-notices"
            license_file = notices / "LICENSE.cpython.txt"
            if not license_file.is_file():
                raise FileNotFoundError(license_file)
            with tempfile.TemporaryDirectory(dir=home) as tmp:
                stage = Path(tmp) / "python"
                stream.seek(0)
                # The 2.1.2 tray gives its first bridge only 60 seconds. Use the
                # system extractor on the authenticated stream, never a PATH lookup.
                tar = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/tar.exe"
                if os.name == "nt" and tar.is_file():
                    subprocess.run([str(tar), "-xzf", "-"], cwd=tmp, stdin=stream, check=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW, timeout=50)
                else:
                    with tarfile.open(fileobj=stream, mode="r:gz") as bundle:
                        bundle.extractall(tmp, filter="data")
                shutil.copytree(notices, stage / "licenses", dirs_exist_ok=True)
                (stage / ".verified").write_text(DIGEST, encoding="ascii")
                try:
                    stage.rename(target)
                except FileExistsError:
                    pass
    exe = target / "python.exe"
    if (target.resolve() != home.resolve() / FOLDER or not exe.is_file()
            or (target / ".verified").read_text(encoding="ascii") != DIGEST):
        raise ValueError("runtime-mismatch")
    return exe


def legacy_environment(release: Path, base: Path) -> Path:
    """The running .venv belongs to the old tray. Keep its entry point intact."""
    from . import onboarding_runtime as runtime, updates

    directory = release / ".managed"
    python = directory / "Scripts/python.exe"
    stamp = directory / ".ready"
    if stamp.is_file() and python.is_file() and stamp.read_text(encoding="ascii") == DIGEST:
        runtime.check_home(release, base)
        return python
    uv = updates._uv()
    if not uv:
        raise FileNotFoundError("no-uv")
    env = {**os.environ, **runtime.environment(base, release), "UV_PROJECT_ENVIRONMENT": str(directory)}
    for key in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "AUTOAPPLY_ROOT"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(dir=directory.parent) as sandbox:
        env.update(AUTOAPPLY_DATA=str(Path(sandbox) / "data"), AUTOAPPLY_KNOWLEDGE=str(Path(sandbox) / "knowledge"),
                   AUTOAPPLY_JOIN_WORKERS="1")
        for command in ([uv, "sync", "--locked", "--no-dev", "--all-extras", "--python", str(base)],
                        [str(python), "-I", "-c", runtime.CHECK + PROBE, str(base), str(python)]):
            subprocess.run(command, cwd=release, env=env, check=True, timeout=150,
                           creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pending = directory / ".ready.tmp"
    pending.write_text(DIGEST, encoding="ascii")
    pending.replace(stamp)
    return python
