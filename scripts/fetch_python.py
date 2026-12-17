"""Build-time only: pin both the x64 runtime and its full upstream notices.

The maintainer reviews upstream security patches, hashes, PYTHON.json and notices before each release.
Both assets must move together. An incomplete license set blocks packaging.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import fetch_uv

VERSION = "3.12.16"
BUILD = "20261211"
TARGET = "x86_64-pc-windows-msvc"
BASE = f"https://github.com/astral-sh/python-build-standalone/releases/download/{BUILD}/"
FOLDER = f"python-{VERSION}-{BUILD}"
RUNTIME = "install_only_stripped.tar.gz"
FULL = "pgo-full.tar.zst"
ASSETS = {
    RUNTIME: (22405108, "7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd"),
    FULL: (44068420, "613f47f3b8b8631f705b31381b27ddfa53edd9c9b744b0fa50dc1bd9dd285016"),
}


def fetch(kind: str, cache: Path, get=fetch_uv.download) -> Path:
    size, expected = ASSETS[kind]
    name = f"cpython-{VERSION}%2B{BUILD}-{TARGET}-{kind}"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / name
    data = path.read_bytes() if path.exists() else get(BASE + name)
    if len(data) != size or hashlib.sha256(data).hexdigest() != expected:
        raise fetch_uv.Mismatch(f"Invalid Python build asset: {name}")
    if not path.exists():
        path.write_bytes(data)
    return path


def notices(root: Path) -> None:
    """Keep the entire upstream licenses directory, including declarations for static dependencies."""
    meta = json.loads((root / "PYTHON.json").read_text(encoding="utf-8"))
    if meta["python_version"] != VERSION or meta["target_triple"] != TARGET:
        raise ValueError("Python metadata does not match the target")
    declarations = {p.name for p in (root / "licenses").glob("LICENSE.*.txt") if p.stat().st_size}
    required = {"cpython", "libffi", "openssl-3", "sqlite", "zlib", "tcl", "tix", "liblzma", "bzip2", "expat", "mpdecimal"}
    if len(declarations) < 24 or any(f"LICENSE.{name}.txt" not in declarations for name in required):
        raise ValueError("Missing Python dependency notices")
    for records in meta["build_info"]["extensions"].values():
        for extension in records:
            for item in extension.get("license_paths") or ():
                if not (root / item).is_file():
                    raise ValueError("Missing extension declaration")
    for path in ("LICENSE.txt", "tcl/tk8.6/license.terms", "Lib/site-packages/pip-*.dist-info/licenses/LICENSE.txt"):
        if not any(p.stat().st_size for p in root.glob(path)):
            raise ValueError("Missing bundled Python license")


def prepare(stage: Path, cache: Path, get=fetch_uv.download) -> Path:
    """No embedded Python has executed yet. Only unpack archives authenticated by both pinned hashes."""
    runtime = fetch(RUNTIME, cache, get)
    metadata = fetch(FULL, cache, get)
    root = stage / "python"
    with tarfile.open(runtime, "r:gz") as bundle:
        bundle.extractall(stage, filter="data")
    # Windows ships bsdtar. Python 3.12's tarfile has no zstd support.
    tar = shutil.which("tar")
    if not tar:
        raise ValueError("The build needs tar with zstd support to retain Python notices")
    # bsdtar may narrow arguments through the active Windows code page. Keep all user paths in Python.
    with metadata.open("rb") as archive:
        options = ["--zstd"] if sys.platform.startswith("linux") else []
        subprocess.run([tar, *options, "-xf", "-", "python/PYTHON.json", "python/licenses"], stdin=archive, cwd=stage, check=True)
    notices(root)
    manifest = stage / "runtime.sha256"
    with manifest.open("w", encoding="utf-8", newline="\n") as out:
        for entry in sorted(root.rglob("*")):
            if entry.is_file():
                out.write(f"{hashlib.sha256(entry.read_bytes()).hexdigest()}  {entry.relative_to(root)}\n")
    return manifest
