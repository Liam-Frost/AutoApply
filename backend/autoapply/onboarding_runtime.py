"""Tie a managed update to the interpreter verified by the Windows installer."""
from __future__ import annotations

import os
from pathlib import Path

from . import config

CHECK = """import sys
from pathlib import Path
base, exe = map(Path, sys.argv[1:3])
assert Path(sys._base_executable).samefile(base)
assert Path(sys.base_prefix).samefile(base.parent)
assert Path(sys.executable).samefile(exe)
import autoapply.api.main, autoapply.launcher
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    p.chromium.launch().close()
"""


def runtime(release: Path) -> Path | None:
    if os.name != "nt":
        return None
    if release == config.ROOT and not (release / ".runtime-python").exists() and release.parent != config.DATA / "releases":
        return None  # The portable launcher prepares a local environment without the managed runtime.
    from . import update_runtime

    if (release / update_runtime.BUNDLE).is_file():
        return update_runtime.provision(release)
    return installed(release, config.ROOT, config.DATA.parent)


def installed(release: Path, *roots: Path) -> Path | None:
    requirement = release / "scripts/windows-runtime"
    folder = requirement.read_text(encoding="utf-8").strip() if requirement.is_file() else ""
    for root in roots:
        marker = root / ".runtime-python"
        if not marker.is_file():
            continue
        executable = (root / marker.read_text(encoding="ascii").strip()).resolve()
        if (executable.name != "python.exe" or executable.parent.parent != (root / "tools").resolve()
                or not executable.is_file() or (folder and executable.parent.name != folder)):
            raise FileNotFoundError("windows-installer-required")
        return executable
    if folder:
        # A generic ZIP cannot retrofit a managed interpreter into an older install.
        raise FileNotFoundError("windows-installer-required")
    return None


def environment(executable: Path, release: Path) -> dict[str, str]:
    return {"UV_PYTHON": str(executable), "UV_PYTHON_DOWNLOADS": "never", "UV_NO_MANAGED_PYTHON": "1",
            "UV_PROJECT_ENVIRONMENT": str(release / ".venv"), "PLAYWRIGHT_SKIP_BROWSER_GC": "1"}


def environment_dir(release: Path) -> Path:
    return release / (".managed" if (release / ".managed/.ready").is_file() else ".venv")


def check_home(release: Path, executable: Path) -> None:
    cfg = environment_dir(release) / "pyvenv.cfg"
    home = next((line.partition("=")[2].strip() for line in cfg.read_text(encoding="utf-8").splitlines()
                 if line.partition("=")[0].strip() == "home"), "")
    if not home or not (Path(home) / "python.exe").samefile(executable):
        raise ValueError("runtime-mismatch")

def check_process() -> None:
    """An older launcher can run a staged release without going through our switch checks."""
    import sys

    if os.name != "nt" or config.ROOT.parent != config.DATA / "releases":
        return
    base = runtime(config.ROOT)
    if base is not None:
        check_home(config.ROOT, base)
        if not Path(sys._base_executable).samefile(base):
            raise ValueError("windows-installer-required")
