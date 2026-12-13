"""The copies of the program in data/releases (updates.after_start -> updates._sweep): at most three are kept, whatever
they are named; one in use is never removed; nothing but a real folder directly in data/releases is touched. Only the
test's own data folder: every release here is a made-up folder under pytest's temporary directory."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

DATED = [f"2026-11-{day:02d}-local-run-{day:07x}" for day in range(1, 11)]      # oldest first


@pytest.fixture()
def releases(app_env, monkeypatch):
    from autoapply import config, updates

    assert app_env in config.DATA.parents      # (the test's own folder, never an installation's)
    monkeypatch.setattr(updates, "kind", lambda: "managed")
    monkeypatch.setattr(updates, "_tell", lambda what, ver: None)
    (config.DATA / "releases").mkdir(parents=True, exist_ok=True)
    return config.DATA / "releases"


def _copy(rel: Path, name: str, age: int, *, usable: bool = True) -> Path:
    """A release folder as the updater or the staging script leaves it; ``age``: how many days old its folder is."""
    d = rel / name
    (d / "scripts").mkdir(parents=True)
    (d / "scripts" / "module.py").write_text("x = 1\n", encoding="utf-8")
    if usable:
        (d / "frontend" / "dist").mkdir(parents=True)
        (d / "frontend" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    at = 1_700_000_000 - age * 86400
    os.utime(d, (at, at))
    return d


def _ten(rel: Path) -> None:
    for i, name in enumerate(DATED):
        _copy(rel, name, age=len(DATED) - i)


def _names(rel: Path) -> set[str]:
    return {p.name for p in rel.iterdir()}


def test_ten_dated_copies_become_the_three_newest(releases):
    from autoapply import updates

    _ten(releases)
    updates.after_start()
    assert _names(releases) == set(DATED[-3:])
    updates.after_start()                               # (nothing more goes at the next start)
    assert _names(releases) == set(DATED[-3:])


def test_versions_and_dated_names_follow_one_rule(releases):
    from autoapply import updates

    for age, name in enumerate(("2026-12-12-local-run-6398ff1", "0.0.3", "2026-12-01-mail-review", "0.0.2", "0.0.1", "2026-11-01-calendar")):
        _copy(releases, name, age=age)
    updates.after_start()
    assert _names(releases) == {"2026-12-12-local-run-6398ff1", "0.0.3", "2026-12-01-mail-review"}


@pytest.mark.parametrize("source", ["running", "version", "previous", "staged", "switching_to",
                                    "active-release", "next-release", "restart-request"])
def test_a_copy_in_use_is_kept_even_when_it_is_the_oldest(releases, monkeypatch, source):
    from autoapply import config, db, updates

    _ten(releases)
    oldest = DATED[0]
    if source == "running":
        monkeypatch.setattr(config, "ROOT", releases / oldest)
    elif source == "version":                           # (a released copy is named by the version it holds)
        monkeypatch.setattr(updates, "version", lambda: oldest)
    elif source in ("previous", "staged", "switching_to"):
        db.set_setting(updates.STATE, {source: oldest, "switching_back": True})
    else:
        (config.DATA / "run").mkdir(parents=True, exist_ok=True)
        (config.DATA / "run" / source).write_text(oldest + "\n", encoding="utf-8")
    updates.after_start()
    assert _names(releases) == {oldest, *DATED[-2:]}
    assert (releases / oldest / "scripts" / "module.py").is_file()


def test_four_copies_in_use_are_all_kept(releases, monkeypatch):
    from autoapply import config, db, updates

    _ten(releases)
    monkeypatch.setattr(config, "ROOT", releases / DATED[0])
    db.set_setting(updates.STATE, {"previous": DATED[1], "staged": DATED[2]})
    (config.DATA / "run").mkdir(parents=True, exist_ok=True)
    (config.DATA / "run" / "active-release").write_text(DATED[3], encoding="utf-8")
    updates.after_start()
    assert _names(releases) == set(DATED[:4])           # (all four, and none of the newer ones on top of them)


def test_the_way_back_still_works_after_clearing(releases):
    from autoapply import db, updates

    _ten(releases)
    db.set_setting(updates.STATE, {"previous": DATED[0]})
    updates.after_start()
    assert updates.status()["previous"] == DATED[0]
    assert updates.rollback()["switching_to"] == DATED[0]


@pytest.mark.parametrize("kind, cleared", [("container", False), ("managed", True), ("unmanaged", True), ("source", True)])
def test_every_installation_but_a_container_clears(releases, monkeypatch, kind, cleared):
    from autoapply import updates

    monkeypatch.setattr(updates, "kind", lambda: kind)
    _ten(releases)
    updates.after_start()
    assert _names(releases) == (set(DATED[-3:]) if cleared else set(DATED))


def test_what_is_not_a_folder_of_its_own_is_left_alone(releases, tmp_path):
    from autoapply import updates

    _ten(releases)
    (releases / "notes.txt").write_text("kept", encoding="utf-8")
    os.utime(releases / "notes.txt", (1_000_000_000, 1_000_000_000))
    outside = tmp_path / "outside"
    _copy(tmp_path, "outside", age=400)
    made = {"notes.txt"}
    try:
        os.symlink(outside, releases / "2026-01-01-symlink", target_is_directory=True)
        made.add("2026-01-01-symlink")
    except OSError:                                     # (Windows without the right to make symbolic links)
        pass
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(releases / "2026-01-02-junction"))
        made.add("2026-01-02-junction")
    updates.after_start()
    assert _names(releases) == {*DATED[-3:], *made}
    assert (outside / "frontend" / "dist" / "index.html").is_file() and (outside / "scripts" / "module.py").is_file()
    assert (releases / "notes.txt").read_text(encoding="utf-8") == "kept"


def test_a_copy_that_cannot_be_removed_does_not_stop_the_start(releases, monkeypatch):
    from autoapply import updates

    _ten(releases)
    stuck = DATED[4]
    real = shutil.rmtree

    def rmtree(path, *a, **k):
        if Path(path).name == stuck:
            raise PermissionError(13, "in use by another process", str(path))
        return real(path, *a, **k)

    monkeypatch.setattr(updates.shutil, "rmtree", rmtree)
    updates.after_start()                               # (returns; the others are gone all the same)
    assert _names(releases) == {stuck, *DATED[-3:]}
    # what is left of it is not a version to switch or go back to ...
    assert not (releases / stuck / "frontend" / "dist" / "index.html").exists()
    assert updates.release(stuck) is not None
    with pytest.raises(ValueError, match="nothing prepared"):
        updates.switch(stuck, back=True)
    # ... and the next start removes it
    monkeypatch.setattr(updates.shutil, "rmtree", real)
    updates.after_start()
    assert _names(releases) == set(DATED[-3:])


def test_a_folder_the_tray_could_not_start_does_not_count(releases, monkeypatch):
    from autoapply import config, updates

    _copy(releases, "2026-12-01-a", age=3)
    _copy(releases, "2026-12-02-half-removed", age=2, usable=False)
    _copy(releases, "2026-12-03-running", age=1, usable=False)
    monkeypatch.setattr(config, "ROOT", releases / "2026-12-03-running")
    updates.after_start()
    assert _names(releases) == {"2026-12-01-a", "2026-12-03-running"}      # (in use: kept whatever its state)


def test_a_copy_still_being_built_is_left_alone(releases, monkeypatch):
    from autoapply import config, db, updates

    _ten(releases)
    building = _copy(releases, "2026-12-13-local-run-being-built", age=0)
    os.utime(building, None)                            # (written to just now: the staging script is still at it)
    monkeypatch.setattr(config, "ROOT", releases / DATED[0])
    db.set_setting(updates.STATE, {"previous": DATED[1], "staged": DATED[2]})      # (three in use: no place left)
    updates.after_start()
    assert _names(releases) == {*DATED[:3], building.name}
    at = updates.time.time() - updates.FRESH - 60       # (an hour on, and still named nowhere: one more old copy)
    os.utime(building, (at, at))
    updates.after_start()
    assert _names(releases) == set(DATED[:3])


def test_a_folder_being_put_there_is_left_alone_before_its_interface_is(releases, monkeypatch):
    from autoapply import config, db, updates

    _ten(releases)
    monkeypatch.setattr(config, "ROOT", releases / DATED[0])
    db.set_setting(updates.STATE, {"previous": DATED[1], "staged": DATED[2]})
    unpacking = _copy(releases, "9.9.9", age=0, usable=False)      # (an update being unpacked, a build being copied)
    os.utime(unpacking, None)
    (releases / "0.0.1").mkdir()                        # (an empty folder: nothing is being put there)
    updates.after_start()
    assert _names(releases) == {*DATED[:3], "9.9.9"}
    assert (unpacking / "scripts" / "module.py").is_file()
    at = updates.time.time() - updates.FRESH - 60       # (an hour on it is what is left of a copy, and goes)
    os.utime(unpacking, (at, at))
    updates.after_start()
    assert _names(releases) == set(DATED[:3])


def _stage_script():
    spec = importlib.util.spec_from_file_location("stage_local_release", Path(__file__).resolve().parents[1] / "scripts" / "stage_local_release.py")
    stage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stage)
    return stage


def test_a_build_that_fails_leaves_no_folder_behind(tmp_path, monkeypatch):
    """The staging script itself, with npm and uv replaced: the interface is "built", the dependencies fail."""
    stage = _stage_script()
    data = tmp_path / "data"
    monkeypatch.setenv("AUTOAPPLY_DATA", str(data))
    monkeypatch.setattr(sys, "argv", ["stage_local_release.py", "2026-12-13-local-run-fails"])
    monkeypatch.setattr(stage.shutil, "which", lambda name: name)
    ran = []

    def run(args, **k):
        ran.append(args[:2])
        if args[:2] == ["npm", "run"]:
            out = Path(args[args.index("--outDir") + 1])
            out.mkdir(parents=True)
            (out / "index.html").write_text("<html></html>", encoding="utf-8")
        if args[:2] == ["uv", "sync"]:
            assert (Path(k["cwd"]) / "frontend" / "dist" / "index.html").is_file()      # (it was there, and usable)
            raise stage.subprocess.CalledProcessError(2, args)

    monkeypatch.setattr(stage.subprocess, "run", run)
    with pytest.raises(stage.subprocess.CalledProcessError):
        stage.main()
    assert ["uv", "sync"] in ran
    assert not (data / "releases" / "2026-12-13-local-run-fails").exists()
    assert not (data / "run" / "next-release").exists()


def test_a_marker_that_cannot_be_read_clears_nothing(releases):
    from autoapply import config, updates

    _ten(releases)
    (config.DATA / "run").mkdir(parents=True, exist_ok=True)
    (config.DATA / "run" / "active-release").write_bytes(b"\xff\xfe\xff")
    updates.after_start()
    assert _names(releases) == set(DATED)


def test_the_staging_script_counts_hard_links(tmp_path):
    stage = _stage_script()
    cache = tmp_path / "cache"
    cache.mkdir()
    packages = tmp_path / "env" / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
    (packages / "pkg").mkdir(parents=True)
    (packages / "pkg-1.0.dist-info").mkdir()
    (packages / "pkg-1.0.dist-info" / "RECORD").write_text("", encoding="utf-8")      # (written by uv: not counted)
    for name in ("a.py", "b.py"):
        (cache / name).write_text("x = 1\n", encoding="utf-8")
        os.link(cache / name, packages / "pkg" / name)
    (packages / "pkg" / "copied.py").write_text("x = 1\n", encoding="utf-8")
    assert stage.hardlinked(tmp_path / "env") == (2, 3)
    assert stage.hardlinked(tmp_path / "nothing-here") == (0, 0)
