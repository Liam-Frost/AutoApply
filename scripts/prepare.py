"""The part of an installation that is not copying files: put a new version's files in place, get the Python
dependencies and the program's browser, and take everything back if that does not work.

Every installer (Windows, macOS, Linux) lays a new version out in `<root>/.staged` and then runs this file, with
the uv it brought:

    uv run --no-project prepare.py --root <root> --staged <root>/.staged --uv <uv.exe> --status <file> --cancel <file>

It uses the standard library only (nothing is installed yet when it starts) and it never touches `data` or `knowledge`.

What it tells the installer, through small files it can read without knowing JSON:
  --status   "<step> <percent> <part>"   step 1 files, 2 dependencies, 3 browser; percent -1 while the tool reports
             none; part counts the downloads within a step (the browser comes in several)
  --done     "ok", "cancelled", or "error <code>"; the codes are in CODES below
The installer asks it to stop by creating the --cancel file; an interrupt or a terminate signal means the same.

An upgrade is taken back as a whole: the old files return, and the old dependencies are restored from uv's cache.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

KEEP = {"data", "knowledge", ".venv", "tools", ".staged", ".previous"}     # never moved, never removed
CODES = {
    "runtime": "the bundled Python runtime or environment could not be verified",
    "access": "check user directory access and available disk space",
    "import": "the installed application or tray module could not load",
    "interrupted": "previous installation files need recovery before another installation",
    "files": "the new files could not be put in place; the previous version is untouched",
    "deps": "the dependencies could not be installed; nothing was installed before, so nothing was restored",
    "deps_restored": "the dependencies could not be installed; the previous version was put back and works",
    "deps_broken": "the dependencies could not be installed, and the previous version's could not be restored: run setup again",
    "browser": "the program's browser could not be downloaded; everything else is installed - run setup again to finish",
    "browser_libs": "the program's browser is there but cannot start: this system lacks libraries it needs (Linux); "
                    "install them with the system's package manager - see the log - and run setup again",
}
PERCENT = re.compile(r"(\d{1,3})(?:\.\d+)?%")
COLOUR = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
LOGS_KEPT = 12
MISSING_LIBRARY = re.compile(r"error while loading shared libraries|Host system is missing dependencies|missing dependencies to run browsers", re.I)
# Downloading the browser is not the same as being able to start it: on Linux it needs libraries of the system's.
STARTS = "from playwright.sync_api import sync_playwright\nwith sync_playwright() as p:\n    p.chromium.launch().close()\nprint('the browser starts')\n"
VERIFY = """from pathlib import Path
import sys
expected, exe, version = sys.argv[1:]
assert Path(sys._base_executable).samefile(expected)
assert Path(sys.base_prefix).samefile(Path(expected).parent)
assert Path(sys.executable).samefile(exe)
assert tuple(sys.version_info[:3]) == tuple(map(int, version.split('.')))
assert sys.maxsize > 2**32
"""
IMPORT = """import autoapply.agent.work, autoapply.launcher, autoapply.api.main
from pathlib import Path
assert Path(autoapply.launcher.__file__).resolve().is_relative_to(Path.cwd().resolve())
"""


def cause(text: str) -> str:
    """Keep failure categories and numeric codes only. Tool output can contain paths or network credentials."""
    if re.search(r"(?:os error|winerror)\s+448\b", text, re.I):
        return "access-448"
    for key, pattern in (("space", "no space|disk (?:is )?full|os error 112"),
                         ("access", "access (?:is )?denied|permission denied|os error 5\\b"),
                         ("certificate", "certificate|cert_verify|unknownissuer"),
                         ("network", "connection|timed out|dns|resolve host")):
        if re.search(pattern, text, re.I):
            return key
    return "tool"


class Cancelled(Exception):
    pass


class Failed(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Job:
    def __init__(self, root: Path, staged: Path, uv: str, status: Path | None = None, done: Path | None = None, cancel: Path | None = None, log: Path | None = None):
        self.root, self.staged, self.uv = root, staged, uv
        self.status, self.done, self.cancel, self.log = status, done, cancel, log
        self.previous = root / ".previous"
        self.moved: list[tuple[Path, Path | None]] = []        # (where it is now, where the old one went)
        self._last = ""
        self.stopped = False        # set by a signal: the same request as the cancel file
        self.said: list[str] = []   # the last lines the tool wrote, for telling one failure from another
        self.runtime: Path | None = None
        self.version = ""

    # --- talking to the installer ---

    def note(self, text: str) -> None:
        if self.log is None:
            return
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with self.log.open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%H:%M:%S}  {text}\n")
        except OSError as e:                    # a log that cannot be written must not stop the installation
            print(f"(log) {text}  [{e}]", flush=True)

    def _put(self, path: Path | None, text: str) -> None:
        if path is None:
            return
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="ascii")
        for _ in range(20):                         # the installer may be reading it this instant
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.05)

    def tell(self, step: int, percent: int = -1, part: int = 0) -> None:
        text = f"{step} {percent} {part}"
        if text != self._last:
            self._last = text
            self._put(self.status, text)

    def check(self) -> None:
        if self.stopped or (self.cancel is not None and self.cancel.exists()):
            raise Cancelled

    def listen(self) -> None:
        """Ctrl+C in the terminal an installer runs in, or a polite kill: stop in order and go back, not die half-way."""
        def stop(*_: object) -> None:
            self.stopped = True

        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                try:
                    signal.signal(getattr(signal, name), stop)
                except (ValueError, OSError):       # not the main thread, or not allowed here
                    pass

    # --- running a tool ---

    def run(self, args: list[str], step: int, cwd: Path) -> int:
        """Run a tool to its end, keeping its output in the log and its percentage in the status. Stops it, and
        everything it started, when the installer asks."""
        self.note(f"stage={step} tool={Path(args[0]).name}" if self.runtime else "> " + " ".join(args))
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1", "UV_NO_PROGRESS": "1"}
        if self.runtime:
            self.said.clear()
            for key in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "AUTOAPPLY_ROOT"):
                env.pop(key, None)
            env.update(UV_PYTHON=str(self.runtime), UV_PYTHON_DOWNLOADS="never", UV_NO_MANAGED_PYTHON="1",
                       UV_PROJECT_ENVIRONMENT=str(cwd / ".venv"), PLAYWRIGHT_SKIP_BROWSER_GC="1")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        # a group of its own: a Ctrl+C in the terminal reaches this program, which then stops the tool and all it started
        own = {"creationflags": flags} if sys.platform == "win32" else {"start_new_session": True}
        p = subprocess.Popen(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **own)

        def read() -> None:
            buf, seen, part = b"", -1, 0
            while True:
                chunk = p.stdout.read1(4096) if p.stdout else b""
                if not chunk:
                    break
                buf += chunk
                *lines, buf = re.split(rb"[\r\n]+", buf)
                for raw in lines:
                    line = COLOUR.sub("", raw.decode("utf-8", "replace")).strip()
                    if not line:
                        continue
                    if line.startswith("Downloading "):
                        part, seen = part + 1, -1
                    m = PERCENT.search(line)
                    if m and int(m.group(1)) <= 100:
                        pct = int(m.group(1))
                        self.tell(step, pct, part)
                        if pct // 10 == seen // 10:      # a progress bar redrawn: one line per ten percent is enough
                            continue
                        seen = pct
                        line = line.rsplit("|", 1)[-1].strip()      # the figures, without the drawn bar
                    self.said = (self.said + [line])[-60:]
                    if not self.runtime:
                        self.note(line)
            if buf.strip():
                line = buf.decode("utf-8", "replace").strip()
                self.said = (self.said + [line])[-60:]
                if not self.runtime:
                    self.note(line)

        t = threading.Thread(target=read, daemon=True)
        t.start()
        try:
            while p.poll() is None:
                self.check()
                time.sleep(0.2)
        except Cancelled:
            self.stop(p)
            raise
        t.join(timeout=5)
        self.note(f"exit {p.returncode}")
        return p.returncode

    def stop(self, p: subprocess.Popen) -> None:
        self.note(f"stopping {p.pid}")
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            try:
                os.killpg(p.pid, signal.SIGTERM)        # the tool and what it started (downloads, builds)
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.note("it did not stop in time")

    # --- the steps ---

    def swap(self) -> None:
        """Put every staged file and folder where it belongs, keeping what was there in .previous until the end."""
        if self.runtime and self.previous.exists():
            raise Failed("interrupted")
        if self.previous.exists():
            shutil.rmtree(self.previous)
        self.previous.mkdir(parents=True)
        for item in sorted(self.staged.iterdir()):
            if item.name in KEEP and not (self.runtime and item.name == ".venv"):
                continue
            place, old = self.root / item.name, None
            if place.exists():
                old = self.previous / item.name
                os.replace(place, old)
            self.moved.append((place, old))             # recorded before the move: a failure in it is undone too
            os.replace(item, place)
        self.note(f"{len(self.moved)} item(s) put in place")

    def restore(self) -> bool:
        """Undo swap(): the new files go back to the staging folder, the old ones return. True when there was an old version."""
        had = any(old is not None for _, old in self.moved)
        for place, old in reversed(self.moved):
            try:
                if place.exists():
                    os.replace(place, self.staged / place.name)
                if old is not None and old.exists():
                    os.replace(old, place)
            except OSError as e:
                self.note(f"could not put back {place.name}: {e}")
                had = False
        self.moved = []
        try:
            self.previous.rmdir()                # empty again when everything went back
        except OSError:
            pass
        return had

    def sync(self, offline: bool = False) -> int:
        # --inexact: optional components added later (the ChatGPT sign-in component) are kept
        return self.run([self.uv, "sync", "--frozen", "--inexact"] + (["--offline"] if offline else []), 2, self.root)

    def _checked(self, command: list[str], step: int, cwd: Path, error: str):
        self.check()
        rc = self.run(command, step, cwd)
        if rc:
            reason = cause("\n".join(self.said))
            self.note(f"stage={step} component={error} reason={reason} exit={rc}")
            raise Failed("access" if reason in ("access-448", "access", "space") else error)

    def _verify(self, directory: Path):
        venv = directory / ".venv"
        exe = venv / "Scripts/python.exe"
        cfg = venv / "pyvenv.cfg"
        if not (exe.is_file() and exe.with_name("pythonw.exe").is_file() and cfg.is_file()):
            raise Failed("runtime")
        home = next((line.partition("=")[2].strip() for line in cfg.read_text(encoding="utf-8").splitlines()
                     if line.partition("=")[0].strip() == "home"), "")
        if not home or not (Path(home) / "python.exe").is_file() or not (Path(home) / "python.exe").samefile(self.runtime):
            raise Failed("runtime")
        self._checked([str(exe), "-I", "-c", VERIFY, str(self.runtime), str(exe), self.version], 2, directory, "runtime")
        self._checked([str(exe), "-I", "-c", IMPORT], 2, directory, "import")
        return str(exe)

    def _windows(self) -> str:
        """Build in staging. Keep the original environment intact until the new browser actually starts."""
        self.note(f"Checking bundled Python {self.version}")
        self.tell(1)
        self.check()
        if self.previous.exists():
            raise Failed("interrupted")
        if not self.runtime.is_file() or not self.runtime.samefile(sys.executable):
            raise Failed("runtime")
        self._checked([str(self.runtime), "-I", "-c", VERIFY, str(self.runtime), str(self.runtime), self.version],
                      1, self.staged, "runtime")
        site = self.root / ".venv/Lib/site-packages"
        sync = [self.uv, "sync", "--frozen", "--inexact", "--python", str(self.runtime), "--no-dev"]
        for module, extra in (("openai_codex", "chatgpt"), ("nodriver", "nodriver")):
            if (site / module).exists() or any(site.glob(f"{module}-*.dist-info")):
                sync += ["--extra", extra]
        self.tell(2)
        self._checked(sync, 2, self.staged, "deps")
        python = self._verify(self.staged)
        self.tell(3)
        self._checked([python, "-I", "-m", "playwright", "install", "chromium"], 3, self.staged, "browser")
        self._checked([python, "-I", "-c", STARTS], 3, self.staged, "browser_libs")
        marker = self.staged / ".runtime-python"
        marker.write_text(str(self.runtime.relative_to(self.root)), encoding="ascii")
        self.check()
        self.swap()
        # Windows console launchers and editable installs contain absolute paths. Retarget from the local cache.
        self._checked([*sync, "--offline", "--reinstall-package", "autoapply"], 3, self.root, "deps")
        self._verify(self.root)
        self.check()
        self.moved = []
        shutil.rmtree(self.previous, ignore_errors=True)
        shutil.rmtree(self.staged, ignore_errors=True)
        return "ok"

    def go(self) -> str:
        try:
            if self.runtime:
                try:
                    return self._windows()
                except Exception as err:
                    if self.moved:
                        self.restore()
                    if isinstance(err, (Cancelled, Failed)):
                        raise
                    self.note(f"stage=install type={type(err).__name__} code={getattr(err, 'winerror', 0)}")
                    raise Failed("access" if isinstance(err, OSError) else "files") from err
            self.tell(1)
            self.check()
            try:
                self.swap()
            except OSError as e:
                self.note(f"ERROR while moving files: {e}")
                self.restore()
                raise Failed("files") from e
            self.tell(2)
            try:        # a stop anywhere from here on returns to the old version: its files, and the dependencies it had
                code = self.sync()
                if code != 0:
                    raise Failed(self.back())
                self.tell(3)
                for tool in (["playwright", "install", "chromium"], ["python", "-c", STARTS]):
                    self.said = []
                    if self.run([self.uv, "run", "--frozen", "--no-sync", *tool], 3, self.root) != 0:
                        missing = sys.platform.startswith("linux") and any(MISSING_LIBRARY.search(line) for line in self.said)
                        if missing:
                            self.note(f"On Debian or Ubuntu the libraries are installed with:  sudo apt-get install -y libatomic1 && sudo {self.root / '.venv' / 'bin' / 'playwright'} install-deps chromium")
                        raise Failed("browser_libs" if missing else "browser")
            except Cancelled:
                if self.back() == "deps_broken":            # stopped, but not back where it was: that is what to say
                    raise Failed("deps_broken") from None
                raise
            shutil.rmtree(self.previous, ignore_errors=True)
            shutil.rmtree(self.staged, ignore_errors=True)
            return "ok"
        except Cancelled:
            self.note("cancelled")
            return "cancelled"
        except Failed as e:
            self.note(f"ERROR: {e.code}" if self.runtime else f"ERROR: {CODES[e.code]}")
            return f"error {e.code}"

    def back(self) -> str:
        """The dependencies did not install: return to the previous version. Says which of the three ends it came to."""
        if not self.restore():
            return "deps"
        cancel, stopped = self.cancel, self.stopped         # this must run to its end, however the stop was asked for
        self.cancel, self.stopped = None, False
        try:
            ok = self.sync(offline=True) == 0
        finally:
            self.cancel, self.stopped = cancel, stopped
        return "deps_restored" if ok else "deps_broken"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--staged", required=True)
    ap.add_argument("--uv", default="uv")
    ap.add_argument("--status")
    ap.add_argument("--done")
    ap.add_argument("--cancel")
    ap.add_argument("--log")
    ap.add_argument("--runtime")
    ap.add_argument("--python-version", default="")
    a = ap.parse_args(argv)
    path = lambda v: Path(v) if v else None  # noqa: E731
    job = Job(Path(a.root), Path(a.staged), a.uv, path(a.status), path(a.done), path(a.cancel), path(a.log))
    job.runtime, job.version = path(a.runtime), a.python_version
    job.listen()
    try:
        result = job.go()
    except Exception as e:  # noqa: BLE001 - whatever it is, the installer must be told, and the log must say what
        job.note(f"ERROR (unexpected): {type(e).__name__}: {e}")
        result = "error " + (job.back() if job.moved else "files")
    if job.log is not None:                     # the logs stay with the data; the oldest make room
        old = sorted(job.log.parent.glob("setup-*.log"), key=lambda p: p.stat().st_mtime)[:-LOGS_KEPT]
        for p in old:
            p.unlink(missing_ok=True)
    job._put(job.done, result)
    return 0 if result == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
