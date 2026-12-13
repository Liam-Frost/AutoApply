"""Installer, launch and upgrade tests. All assets and environments here are synthetic."""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

import pytest

from autoapply import onboarding_runtime

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def build(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("fetch_python")


@pytest.fixture
def prepare(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("prepare")


def test_verified_archives_never_reuse_changed_or_wrong_packages(build, monkeypatch, tmp_path):
    example = b"package"
    expected = hashlib.sha256(example).hexdigest()
    monkeypatch.setitem(build.ASSETS, build.RUNTIME, (len(example), expected))
    requests = []

    def get(url):
        requests.append(url)
        return example

    dest = build.fetch(build.RUNTIME, tmp_path, get)
    assert build.fetch(build.RUNTIME, tmp_path, get) == dest
    assert len(requests) == 1 and build.TARGET in requests[0] and build.BUILD in requests[0]
    dest.write_bytes(b"changed")
    with pytest.raises(build.fetch_uv.Mismatch):
        build.fetch(build.RUNTIME, tmp_path, get)
    with pytest.raises(build.fetch_uv.Mismatch):
        build.fetch(build.FULL, tmp_path, get)


def test_missing_declarations_stop_packaging(build, tmp_path):
    (tmp_path / "PYTHON.json").write_text(json.dumps({"target_triple": build.TARGET, "python_version": build.VERSION}))
    with pytest.raises(ValueError, match="notices"):
        build.notices(tmp_path)


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def setup(prepare, monkeypatch, tmp_path):
    root = tmp_path / "测试 folder"
    staged = root / ".staged"
    exe = root / "tools/python-verified/python.exe"
    _write(exe, "runtime")
    _write(root / "knowledge/notes.md", "keep")
    _write(root / "data/app.db", "keep")
    _write(root / "backend/version", "old")
    _write(root / ".venv/Lib/site-packages/openai_codex/__init__.py", "old")
    _write(staged / "backend/version", "new")
    _write(staged / ".venv/pyvenv.cfg", f"home = {exe.parent}")
    _write(staged / ".venv/Scripts/python.exe", "candidate")
    _write(staged / ".venv/Scripts/pythonw.exe", "tray")
    monkeypatch.setattr(sys, "executable", str(exe))
    job = prepare.Job(root, staged, "uv", log=tmp_path / "setup-1.log")
    job.runtime, job.version = exe, "3.12.16"
    job.ran = []

    def run(args, step, cwd):
        job.ran.append((args, cwd))
        if cwd == staged:
            assert (root / "backend/version").read_text() == "old"
        return 0

    monkeypatch.setattr(job, "run", run)
    return job


def test_staging_and_launch_use_the_same_interpreter(setup):
    job = setup
    assert job.go() == "ok"
    assert (job.root / "backend/version").read_text() == "new"
    assert (job.root / "knowledge/notes.md").read_text() == "keep"
    assert (job.root / "data/app.db").read_text() == "keep"
    sync = [args for args, _ in job.ran if args[0] == "uv"]
    assert len(sync) == 2 and "--offline" in sync[-1]
    assert all(args[args.index("--python") + 1] == str(job.runtime) and "chatgpt" in args for args in sync)
    assert any("chromium.launch" in str(args) for args, _ in job.ran)
    assert all("3.12" not in args for args, _ in job.ran)
    assert onboarding_runtime.installed(job.root, job.root) == job.runtime
    onboarding_runtime.check_home(job.root, job.runtime)
    env = onboarding_runtime.environment(job.runtime, job.root)
    assert env["UV_PYTHON"] == str(job.runtime) and env["UV_PYTHON_DOWNLOADS"] == "never"


@pytest.mark.parametrize("step,error", [("install", "browser"), ("chromium.launch", "browser_libs"),
                                        ("autoapply.launcher", "import"), ("--offline", "deps")])
def test_errors_before_or_after_switch_preserve_old_environment(setup, step, error):
    job = setup
    original = job.run

    def fail(args, index, cwd):
        return 1 if step in " ".join(args) else original(args, index, cwd)

    job.run = fail
    assert job.go() == f"error {error}"
    assert (job.root / "backend/version").read_text() == "old"
    assert (job.root / ".venv/Lib/site-packages/openai_codex/__init__.py").read_text() == "old"
    assert (job.root / "data/app.db").read_text() == "keep"


def test_wrong_home_cancellation_and_interruption_preserve_old_files(setup):
    job = setup
    _write(job.staged / ".venv/pyvenv.cfg", "home = invalid")
    assert job.go() == "error runtime"
    job.stopped = True
    assert job.go() == "cancelled"
    job.stopped = False
    _write(job.previous / "data", "recovery")
    assert job.go() == "error interrupted"
    assert (job.previous / "data").read_text() == "recovery"
    assert (job.root / "backend/version").read_text() == "old"


@pytest.mark.parametrize("message,reason", [("os error 448", "access-448"), ("Access is denied", "access"),
                                            ("disk full", "space"), ("CERTIFICATE_VERIFY_FAILED", "certificate"),
                                            ("Connection refused", "network")])
def test_diagnostics_keep_only_classification(prepare, message, reason):
    assert prepare.cause(message + " https://example.invalid/?token=test") == reason


def test_old_generic_zip_needs_the_matching_installer(tmp_path):
    release = tmp_path / "release"
    assert onboarding_runtime.installed(release, tmp_path) is None
    _write(release / "scripts/windows-runtime", "new")
    with pytest.raises(FileNotFoundError, match="installer-required"):
        onboarding_runtime.installed(release, tmp_path)
    _write(tmp_path / ".runtime-python", "tools/old/python.exe")
    _write(tmp_path / "tools/old/python.exe", "verified-old")
    with pytest.raises(FileNotFoundError, match="installer-required"):
        onboarding_runtime.installed(release, tmp_path)
    _write(release / "scripts/windows-runtime", "old")
    assert onboarding_runtime.installed(release, tmp_path) == tmp_path / "tools/old/python.exe"


@pytest.mark.parametrize("readme,manual", [("README.md", "agent-setup.md"), ("README.zh-CN.md", "agent-setup.zh-CN.md")])
def test_copyable_guidance_precedes_platform_choices(readme, manual):
    source = (ROOT / readme).read_text(encoding="utf-8")
    assert source.index("Claude Code") < source.index("AutoApply-Setup-")
    assert source.index("Codex") < source.index("AutoApply-Setup-")
    assert f"docs/{manual}" in source
    prompt = source.split("\x60\x60\x60text", 1)[1].split("\x60\x60\x60", 1)[0]
    handbook = (ROOT / "docs" / manual).read_text(encoding="utf-8")
    for phrase in ("SHA256SUMS.txt", "2.2.0", "/api/auth/state", "401", "autoapply doctor --deep"):
        assert phrase in prompt and phrase in handbook
    assert "Get-FileHash" in handbook and "Source code" in handbook

def test_older_launcher_cannot_initialize_managed_database_with_a_different_runtime(tmp_path, monkeypatch):
    import os
    if os.name != "nt":
        from autoapply import onboarding_runtime
        assert onboarding_runtime.check_process() is None
        return
    from autoapply import config, db

    data = tmp_path / "data"
    release = data / "releases" / "candidate"
    (release / "scripts").mkdir(parents=True)
    (release / "scripts" / "windows-runtime").write_text("python-version", encoding="utf8")
    monkeypatch.setattr(config, "DATA", data)
    monkeypatch.setattr(config, "ROOT", release)
    monkeypatch.setattr(config, "DB_PATH", data / "app.db")
    with pytest.raises(FileNotFoundError, match="windows-installer-required"):
        db.init_db()
    assert not config.DB_PATH.exists()
