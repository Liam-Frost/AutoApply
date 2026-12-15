"""Stage a built AutoApply release for the tray's next service restart."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path


def hardlinked(environment: Path, sample: int = 2000) -> tuple[int, int]:
    """How many of the first ``sample`` package files of an environment share their data with another file (the uv
    cache): (linked, looked at)."""
    linked = seen = 0
    for packages in environment.glob("Lib/site-packages"), environment.glob("lib/python*/site-packages"):
        for directory in packages:
            for path in directory.rglob("*"):
                if seen >= sample:
                    return linked, seen
                # (uv writes a package's .dist-info records itself: they are never links)
                if path.is_file() and not path.is_symlink() and not path.parent.name.endswith(".dist-info"):
                    seen += 1
                    linked += path.stat().st_nlink > 1
    return linked, seen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version_directory")
    parser.add_argument("--restart", action="store_true", help="ask the running tray to restart the service into this release now")
    args = parser.parse_args()
    name = args.version_directory
    if not name or name in (".", "..") or Path(name).name != name:
        parser.error("pass one release directory name")

    root = Path(__file__).resolve().parents[1]
    data = Path(os.environ.get("AUTOAPPLY_DATA", root / "data")).resolve()
    release = data / "releases" / name
    if release.exists():
        parser.error("release directory already exists")

    uv = shutil.which("uv")
    npm = shutil.which("npm")
    if not uv or not npm:
        parser.error("uv and npm are required")
    build = data / "tmp" / ("release-ui-" + name)
    subprocess.run([npm, "ci"], cwd=root / "frontend", check=True)
    subprocess.run([npm, "run", "build", "--", "--outDir", str(build)], cwd=root / "frontend", check=True)

    try:
        # The built interface goes in first: a folder without it is one the server clears away at a later start
        # (updates._sweep).
        shutil.copytree(build, release / "frontend/dist")
        for directory in ("backend", "changes", "scripts", "frontend/public", "frontend/src/i18n", "frontend/src/locales"):
            shutil.copytree(root / directory, release / directory, ignore=shutil.ignore_patterns("__pycache__"))
        for filename in ("pyproject.toml", "uv.lock", "README.md", "LICENSE", "CHANGELOG.md"):
            shutil.copy2(root / filename, release / filename)
        # Every staged release has its own environment. With uv's cache on the disk of the data folder the package
        # files are hard links into that cache and not one more copy each (a link cannot cross disks).
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(release / ".venv"), "UV_CACHE_DIR": str(data / "uv-cache"),
               "UV_LINK_MODE": "hardlink"}
        subprocess.run([uv, "sync", "--locked", "--no-dev", "--all-extras"], cwd=release, env=env, check=True)
        # The browser of the Playwright version this release pins, as an update installs it: a release staged after
        # a Playwright bump started without it, and every application of the next hour failed to open a page.
        py = release / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        subprocess.run([str(py), "-m", "playwright", "install", "chromium"], cwd=release,
                       env={k: v for k, v in env.items() if k not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME")}, check=True)
    except BaseException:
        # A folder left half made has its interface and no environment: the server would count it as a copy it can
        # start, in the place of the last build that does start, and the same name could not be staged again.
        shutil.rmtree(release, ignore_errors=True)
        raise
    linked, seen = hardlinked(release / ".venv")
    if seen and linked * 10 >= seen * 9:      # (not all: the environment's own few files are never links)
        print(f"Dependencies are hard links into {data / 'uv-cache'} ({linked} of {seen} files looked at)")
    else:
        print(f"WARNING: dependencies were copied, not hard-linked ({linked} of {seen} files looked at are links): "
              "this release takes the full size of its environment on disk")
    marker = data / "run" / "next-release"
    marker.parent.mkdir(parents=True, exist_ok=True)
    with marker.with_suffix(".pending").open("x", encoding="utf-8") as pending:
        pending.write(name)
    marker.with_suffix(".pending").replace(marker)
    print(f"Staged {release}")
    if args.restart:      # (the tray looks for this every few seconds: the same restart as its menu's)
        (marker.parent / "restart-request").write_text(name, encoding="utf-8")
        print("Asked the tray to restart the service")


if __name__ == "__main__":
    main()

