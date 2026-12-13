"""Offline TeX Live. Only regular project files go in over stdin. Only the finished PDF comes back."""
from __future__ import annotations

import io
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
from functools import lru_cache
from pathlib import Path, PurePosixPath

# Island of TeX's full TeX Live distribution without documentation or sources.
# Pin each Linux platform separately. Never resolve an image tag or install packages at runtime.
_DIGESTS = {
    "amd64": "6f0790e2bce5a6ac74fdf2f00de752e2279f7ec464e00fbe8e0cc300e11ef699",
    "arm64": "4283abc43f1ea94b88427f571be91285a1d13c723f85591029102e2424aabec9",
}
_ARCH = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
IMAGE = "docker.io/texlive/texlive@sha256:" + _DIGESTS[_ARCH] if _ARCH in _DIGESTS else ""
_ENGINES = ("pdflatex", "xelatex", "lualatex")
_BIB = ("bibtex", "biber")
_MIB = 1024 * 1024
_OUTPUT = 16 * _MIB
_ERRORS = {
    10: "latex_engine_missing", 11: "latex_missing_package", 12: "latex_missing_font",
    13: "latex_missing_glyph", 14: "latex_bibliography_failed", 15: "latex_output_limit",
    16: "latex_compile_failed", 17: "latex_invalid_project", 124: "latex_timeout",
    125: "latex_isolation_missing", 126: "latex_isolation_missing", 127: "latex_isolation_missing",
    137: "latex_timeout", 153: "latex_output_limit",
}

_PROBE = """
for name in pdflatex xelatex lualatex bibtex biber; do
    if command -v "$name" >/dev/null; then printf '%s\\n' "$name"; fi
done
"""

# The command is fixed by the application. No latexmk, project-supplied build recipes or host paths.
# The internal timeout remains effective even if the desktop process dies or loses the Docker connection.
_RUN = r"""
exec 3>&1 1>/dev/null 2>&1
umask 077
mkdir -p /tmp/project /tmp/home /tmp/var
cd /tmp/project
tar -xf - --no-same-owner --no-same-permissions || exit 17
entry=$1
engine=$2
command -v "$engine" >/dev/null || exit 10
export HOME=/tmp/home TEXMFVAR=/tmp/var TEXMFCONFIG=/tmp/home/config
export TEXMFCACHE="/tmp/var:$(kpsewhich -var-value=TEXMFSYSVAR)"
export openin_any=p openout_any=p shell_escape=f SOURCE_DATE_EPOCH=946684800 FORCE_SOURCE_DATE=1
export TEXINPUTS=".:$(dirname "$entry"):" BIBINPUTS=".:$(dirname "$entry"):" BSTINPUTS=".:$(dirname "$entry"):"
export LC_ALL=C.UTF-8 TZ=UTC
run_tex() {
    "$engine" -no-shell-escape -interaction=nonstopmode -halt-on-error -file-line-error \
        -jobname=aa_output "$entry" </dev/null >/tmp/trace 2>&1 3>&- || {
        if grep -Eqi 'font.*(cannot be found|not found|not loadable|unavailable)|fontspec error' /tmp/trace; then exit 12; fi
        if grep -Eqi 'not found|cannot find|can.t find file' /tmp/trace; then exit 11; fi
        if grep -Eqi 'file size limit|no space left' /tmp/trace; then exit 15; fi
        exit 16
    }
}
run_tex
if test -s aa_output.bcf; then
    TMPDIR=/var/tmp PAR_GLOBAL_TMPDIR=/var/tmp biber --noconf aa_output </dev/null >/tmp/bibtrace 2>&1 3>&- || exit 14
    run_tex
elif grep -q '\\bibdata' aa_output.aux; then
    bibtex aa_output </dev/null >/tmp/bibtrace 2>&1 3>&- || exit 14
    run_tex
fi
run_tex
if grep -Eqi 'Missing character:|Unicode character .*not set up' aa_output.log; then exit 13; fi
if grep -Eqi 'undefined citations|Citation .* undefined|Please .*(re)?run Biber' aa_output.log; then exit 14; fi
test -s aa_output.pdf && test -f aa_output.pdf && ! test -L aa_output.pdf || exit 16
test "$(wc -c <aa_output.pdf)" -le 16777216 || exit 15
head -c 16777216 aa_output.pdf >&3
"""


def _archive(files: dict[str, bytes], entry: str) -> bytes:
    if not files or len(files) > 256 or entry not in files or not entry.lower().endswith(".tex"):
        raise ValueError("latex_invalid_project")
    total, seen = 0, set()
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, content in files.items():
            path = PurePosixPath(name)
            if (not isinstance(content, bytes) or not name or len(name) > 1024 or path.is_absolute()
                    or name != path.as_posix() or re.search(r"[\\:\x00-\x1f\x7f]", name)
                    or any(p.startswith(".") for p in path.parts) or name.casefold() in seen
                    or path.name.lower() in ("texmf.cnf", "latexmkrc", "biber.conf", "fonts.conf")
                    or path.name.lower().startswith("aa_output.") or path.suffix.lower() in (".exe", ".sh", ".bat", ".cmd", ".lua")):
                raise ValueError("latex_invalid_project")
            total += len(content)
            if len(content) > 12 * _MIB or total > 32 * _MIB:
                raise ValueError("latex_invalid_project")
            seen.add(name.casefold())
            info = tarfile.TarInfo(name)
            info.mode, info.size = 0o400, len(content)
            archive.addfile(info, io.BytesIO(content))
    return stream.getvalue()


def _local_host() -> str:
    if os.name == "nt":
        return "npipe:////./pipe/docker_engine"
    for socket in (Path("/var/run/docker.sock"), Path.home() / ".docker/run/docker.sock", Path("/run/user") / str(os.getuid()) / "docker.sock"):
        if socket.is_socket():
            return "unix://" + str(socket)
    raise ValueError("latex_isolation_missing")


def _execute(script: str, *, args: tuple[str, ...] = (), payload: bytes = b"", seconds: int = 80, biber: bool = False) -> bytes:
    docker = shutil.which("docker")
    if not docker or not IMAGE:
        raise ValueError("latex_isolation_missing")
    host = _local_host()
    # Do not inherit remote contexts, registry credentials, proxy settings or application secrets.
    env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR", "LANG", "TMP", "TEMP") if key in os.environ}
    options = dict(env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True)
    try:
        with tempfile.TemporaryDirectory(prefix="aa-tex-") as config:
            cli = [docker, "--config", config, "--host", host]
            check = subprocess.run([*cli, "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", IMAGE],
                                   stdin=subprocess.DEVNULL, timeout=8, **options)
            if check.returncode:
                if b"no such image" in check.stderr.lower() or b"not found" in check.stderr.lower():
                    raise ValueError("latex_image_missing")
                raise ValueError("latex_isolation_missing")
            if check.stdout.strip() != f"linux/{_ARCH}".encode():
                raise ValueError("latex_image_missing")
            # Biber unpacks its own Perl runtime before starting. Only bibliographies need the private executable
            # cache. Project input, generated scripts and ordinary tool output stay under the noexec mount.
            runtime = ["--tmpfs=/var/tmp:rw,exec,nosuid,nodev,size=128m,mode=0700,uid=65534,gid=65534"] if biber else []
            cmd = [
                *cli, "run", "--pull=never", "--rm", "-i", "--network=none", "--read-only", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", "--user=65534:65534", "--log-driver=none", "--ipc=none",
                "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777", "--workdir=/tmp", *runtime,
                "--pids-limit=32", "--memory=1024m", "--memory-swap=1024m", "--cpus=1",
                "--ulimit=core=0:0", "--ulimit=nofile=256:256", "--ulimit=fsize=33554432:33554432",
                "--entrypoint=/usr/bin/timeout", IMAGE, "--signal=KILL", str(seconds), "/bin/sh", "-ceu", script, "--", *args,
            ]
            result = subprocess.run(cmd, input=payload, timeout=seconds + 15, **options)
    except subprocess.TimeoutExpired:
        raise ValueError("latex_timeout") from None
    except OSError:
        raise ValueError("latex_isolation_missing") from None
    if result.returncode:
        raise ValueError(_ERRORS.get(result.returncode, "latex_compile_failed"))
    if len(result.stdout) > _OUTPUT:
        raise ValueError("latex_output_limit")
    return result.stdout


# Available revisions of the standard Adobe character collections in the pinned image.
_CMAPS = {"GB1": 5, "CNS1": 7, "Japan1": 7, "Korea1": 2}


@lru_cache(maxsize=len(_CMAPS))
def _unicode_map(collection: str) -> bytes:
    # A fresh, empty sandbox prevents the project from shadowing a system CMap.
    name = f"Adobe-{collection}-UCS2"
    data = _execute('cat "$(kpsewhich -format=cmap "$1")"', args=(name,), seconds=12)
    if len(data) > _MIB or f"/CMapName /{name} def".encode() not in data or b"endcmap" not in data:
        raise ValueError("missing_text")
    return data


def unicode_map(collection: str, supplement: int) -> bytes:
    if collection not in _CMAPS or not 0 <= supplement <= _CMAPS[collection]:
        raise ValueError("missing_text")
    return _unicode_map(collection)


def capabilities() -> dict:
    """Probe only the pinned offline environment. Never pull an image or start a service."""
    result = {"available": False, "reason": "", "image": IMAGE, "engines": [], "bibliography": []}
    try:
        tools = _execute(_PROBE, seconds=12).decode("ascii", "ignore").splitlines()
    except ValueError as exc:
        result["reason"] = str(exc)
    else:
        result["engines"] = [name for name in _ENGINES if name in tools]
        result["bibliography"] = [name for name in _BIB if name in tools]
        result["available"] = bool(result["engines"])
        if not result["available"]:
            result["reason"] = "latex_engine_missing"
    return result


def compile_pdf(files: dict[str, bytes], entry: str, engine: str = "") -> bytes:
    archive = _archive(files, entry)
    if not engine:
        source = files[entry]
        hint = re.search(rb"(?im)^%\s*!TeX\s+program\s*=\s*(pdflatex|xelatex|lualatex)\b", source)
        unicode_engine = any(re.search(rb"fontspec|xeCJK|ctex|[\xe3-\xe9][\x80-\xbf]{2}", body)
                             for key, body in files.items() if key.lower().endswith((".tex", ".cls", ".sty")))
        engine = hint[1].decode().lower() if hint else "xelatex" if unicode_engine else "pdflatex"
    if engine.lower() not in _ENGINES:
        raise ValueError("latex_engine_missing")
    uses_biber = any(b"biblatex" in body or b"\\addbibresource" in body for name, body in files.items()
                     if name.lower().endswith((".tex", ".cls", ".sty")))
    output = _execute(_RUN, args=("./" + entry, engine.lower()), payload=archive, biber=uses_biber)
    if not output.startswith(b"%PDF-") or not output.rstrip().endswith(b"%%EOF"):
        raise ValueError("latex_compile_failed")
    return output
