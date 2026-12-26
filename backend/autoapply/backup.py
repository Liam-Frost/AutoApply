"""Export everything the user has put into the program as one zip, restore it, and look for a newer release.

The export holds the database, uploaded and generated documents, and the knowledge folder (profile, scoring rules,
stories, notes about sites, edited prompts). It leaves out the screenshots of past runs (large, and reproducible) and,
unless asked, the saved sign-ins. Passwords and API keys live in the system keyring and are never in an export.

Restoring replaces the data folder, so it is done from the command line while the program is not running
(``autoapply restore <file.zip>``); what was there before is kept next to it as ``data.before-restore-<time>``.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from . import config


def exports_dir() -> Path:
    """Where exports are kept: in the data folder as it is now (asked each time - it was fixed when this module was
    first loaded, which is the data folder of whoever loaded it first)."""
    return config.DATA / "exports"


NAME = re.compile(r"^autoapply-backup-\d{8}-\d{6}(?:-\d{6})?\.zip$")


def version() -> str:
    try:
        return metadata.version("autoapply")
    except metadata.PackageNotFoundError:
        m = re.search(r'^version\s*=\s*"([^"]+)"', (config.ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else "0"


def export(*, sessions: bool = False) -> dict[str, Any]:
    kept = exports_dir()
    kept.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = kept / f"autoapply-backup-{stamp}.zip"
    count = archive(target, sessions=sessions)
    for old in sorted(kept.glob("autoapply-backup-*.zip"))[:-5]:  # keep the last five
        old.unlink(missing_ok=True)
    return {"name": target.name, "path": str(target), "size": target.stat().st_size, "files": count, "sessions": sessions}


def folders(sessions=False):
    result = {"data/files": config.FILES, "data/materials": config.MATERIALS, "knowledge": config.KNOWLEDGE,
              "data/agent": config.DATA / "agent", "data/material-versions": config.DATA / "material-versions"}
    if sessions:
        result["data/sessions"] = config.SESSIONS
    return result


def contents(sessions=False):
    for arc, folder in folders(sessions).items():
        for f in sorted(folder.rglob("*")):
            rel = f.relative_to(folder)
            if arc == "data/agent" and "shots" in rel.parts:
                continue
            if f.is_file():
                if not f.resolve().is_relative_to(folder.resolve()):
                    raise ValueError("external_backup_path")
                yield f, f"{arc}/{rel.as_posix()}"


def _copy(source, target):
    digest = hashlib.sha256()
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        target.write(chunk)
    return digest.hexdigest()


def archive(target: Path, *, sessions=False, migration=False) -> int:
    """Keep migration checkpoints outside the rolling export retention policy."""
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        snap, partial = Path(staging) / "app.db", Path(staging) / "archive.zip"
        uri = config.DB_PATH.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as src, closing(sqlite3.connect(snap)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("backup_integrity")
        hashes = {}
        with zipfile.ZipFile(partial, "x", zipfile.ZIP_DEFLATED) as z:
            for path, name in [(snap, "data/app.db"), *contents(sessions)]:
                with path.open("rb") as src, z.open(name, "w", force_zip64=True) as out:
                    hashes[name] = _copy(src, out)
            z.writestr("manifest.json", json.dumps({"app": "autoapply", "version": version(),
                       "created": datetime.now().astimezone().isoformat(timespec="seconds"), "sessions": sessions,
                       "files": len(hashes), "sha256": hashes, "migration": migration}, indent=1))
        # Check the copied database against the bytes that actually reached this archive.
        # A bad snapshot must never displace a good export in the rolling retention window.
        unpack(partial, Path(staging) / "verified")
        partial.rename(target)
    return len(hashes)


def exports() -> list[dict[str, Any]]:
    """The exports that are kept on this computer, newest first: when each was made, how large it is, whether the saved
    sign-ins are in it - read from the export itself (its manifest), not remembered beside it."""
    out = []
    for f in sorted(exports_dir().glob("autoapply-backup-*.zip"), reverse=True) if exports_dir().exists() else []:
        if not NAME.match(f.name):
            continue
        try:
            with zipfile.ZipFile(f) as z:
                m = json.loads(z.read("manifest.json"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            continue      # not an export that can be read: not one to offer
        out.append({"name": f.name, "created": _moment(str(m.get("created") or ""), f), "size": f.stat().st_size, "files": int(m.get("files") or 0),
                    "sessions": bool(m.get("sessions")), "version": str(m.get("version") or "")})
    return out


def _moment(written: str, f: Path) -> str:
    """When an export was made, as a moment (with its offset): the manifest has this computer's clock time without
    one, which a page would read as another time zone's. The file's own time when the manifest has none."""
    try:
        made = datetime.fromisoformat(written) if written else datetime.fromtimestamp(f.stat().st_mtime)
    except ValueError:
        made = datetime.fromtimestamp(f.stat().st_mtime)
    return made.astimezone().isoformat(timespec="seconds")


def last() -> dict[str, Any] | None:
    got = exports()
    return got[0] if got else None


def path_of(name: str) -> Path:
    if not NAME.match(name) or not (exports_dir() / name).is_file():
        raise FileNotFoundError(name)
    return exports_dir() / name


def unpack(zip_path: Path, staging: Path, *, relocating=False) -> dict[str, Any]:
    """Verify an isolated extraction, never writing unverified bytes to the live database."""
    from . import material_migration

    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        if "manifest.json" not in names or "data/app.db" not in names:
            raise ValueError("this is not an AutoApply export (no manifest.json / data/app.db inside)")
        manifest = json.loads(z.read("manifest.json"))
        if (not isinstance(manifest, dict) or manifest.get("app") != "autoapply"
                or type(manifest.get("sessions", False)) is not bool):
            raise ValueError("this is not an AutoApply export")
        valid = tuple(key + "/" for key in folders(bool(manifest.get("sessions"))))
        hashes = {}
        if len(set(n.casefold() for n in names)) != len(names):
            raise ValueError("duplicate_backup_path")
        for n in names:
            if n == "manifest.json":
                continue
            if (n != "data/app.db" and not n.startswith(valid) or "\\" in n or ":" in n
                    or any(not p or p.endswith((" ", ".")) for p in n.split("/"))):
                raise ValueError("the archive contains paths outside data/ and knowledge/")
            out = staging / n
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(n) as src, out.open("xb") as dst:
                hashes[n] = _copy(src, dst)
    if manifest.get("files") != len(hashes) or manifest.get("sha256", hashes) != hashes:
        raise ValueError("backup_checksum")
    material_migration.verify_archive(staging, relocating=relocating)
    return manifest


def restore(zip_path: str | Path) -> dict[str, Any]:
    """Replace the data and knowledge folders with a verified export while the program is stopped."""
    from . import material_migration

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    before = config.DATA.with_name(f"{config.DATA.name}.before-restore-{stamp}")
    notes = config.KNOWLEDGE.with_name(f"{config.KNOWLEDGE.name}.before-restore-{stamp}")
    with tempfile.TemporaryDirectory(dir=config.DATA.parent) as temp:
        stage = Path(temp)
        manifest = unpack(Path(zip_path), stage, relocating=True)
        told = material_migration.prepare_restore(stage / "data" / "app.db")
        material_migration.verify_archive(stage)
        before.mkdir()
        paths = [(stage / key, target, before / target.name)
                 for key, target in folders(manifest.get("sessions")).items() if key.startswith("data/")]
        for ext in ("-wal", "-shm", ""):
            name = config.DB_PATH.name + ext
            paths.append((stage / "data" / name, config.DB_PATH.with_name(name), before / name))
        # Knowledge may live on another volume. Stage its replacement there too.
        config.KNOWLEDGE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=config.KNOWLEDGE.parent) as scratch:
            new_notes = Path(scratch) / "knowledge"
            if (stage / "knowledge").is_dir():
                shutil.copytree(stage / "knowledge", new_notes)
            paths.append((new_notes, config.KNOWLEDGE, notes))
            moved = []
            try:
                for new, live, old in paths:
                    if live.exists():
                        live.rename(old)
                        moved.append((old, live))
                    if new.exists():
                        new.rename(live)
                        moved.append((live, new))
            except Exception:
                for current, prior in reversed(moved):
                    current.rename(prior)
                raise
    for folder in (config.FILES, config.MATERIALS, config.KNOWLEDGE, config.PLAYBOOKS):
        folder.mkdir(exist_ok=True, parents=True)
    return {**told, "restored": manifest["files"], "from_version": manifest.get("version"),
            "created": manifest.get("created"), "previous_kept_at": [str(p) for p in (before, notes) if p.exists()]}


def _key(v: str) -> tuple:
    parts = re.findall(r"\d+|[a-z]+", v.lower().lstrip("v"))
    nums = [int(p) for p in parts if p.isdigit()]
    pre = next((p for p in parts if not p.isdigit()), "")
    return (nums[:3] + [0, 0, 0])[:3], 0 if pre else 1, pre, nums[3:] if pre else []
