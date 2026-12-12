"""Exercise the Docker boundary without contacting a service or importing user material."""
from __future__ import annotations

import io
import subprocess
import tarfile

import pytest

from autoapply import latex_engine as tex

PROJECT = {"main.tex": rb"\documentclass{article}\input{parts/body}", "parts/body.tex": b"Application"}
PDF = b"%PDF-1.7\n%%EOF\n"


@pytest.fixture
def docker(monkeypatch):
    monkeypatch.setattr(tex, "_local_host", lambda: "unix:///local")
    monkeypatch.setattr(tex.shutil, "which", lambda executable: "/bin/docker")
    monkeypatch.setattr(tex, "IMAGE", "docker.io/texlive/texlive@sha256:" + tex._DIGESTS["amd64"])
    monkeypatch.setenv("DOCKER_HOST", "tcp://unrelated.invalid")
    monkeypatch.setenv("PRIVATE_TOKEN", "must_not_enter")
    calls = []

    def process(cmd, **kw):
        calls.append((cmd, kw))
        if "inspect" in cmd:
            return subprocess.CompletedProcess(cmd, 0, f"linux/{tex._ARCH}\n".encode())
        if tex._PROBE in cmd:
            return subprocess.CompletedProcess(cmd, 0, b"pdflatex\nxelatex\nlualatex\nbibtex\nbiber\n")
        return subprocess.CompletedProcess(cmd, 0, PDF)

    monkeypatch.setattr(tex.subprocess, "run", process)
    return calls


def test_isolation_is_mandatory_even_for_capability_probe(docker):
    status = tex.capabilities()
    assert status["available"] and status["engines"] == list(tex._ENGINES)
    assert status["bibliography"] == ["bibtex", "biber"]
    assert tex.compile_pdf(PROJECT, "main.tex") == PDF
    for cmd, options in docker:
        assert cmd[cmd.index("--host") + 1] == "unix:///local"
        assert not {"DOCKER_HOST", "PRIVATE_TOKEN"} & options["env"].keys()
        if "run" in cmd:
            assert {"--network=none", "--read-only", "--pull=never", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                    "--user=65534:65534", "--memory=1024m", "--cpus=1", "--pids-limit=32", "--rm", tex.IMAGE} <= set(cmd)
            assert not any(a.startswith(("--mount", "--volume", "-v", "--privileged")) for a in cmd)
            assert options["timeout"] <= 95
    cmd, options = docker[-1]
    assert cmd[-2:] == ["./main.tex", "pdflatex"] and "-no-shell-escape" in cmd[-4]
    with tarfile.open(fileobj=io.BytesIO(options["input"])) as archive:
        assert all(member.isfile() and member.mode == 0o400 for member in archive)
        assert {key: archive.extractfile(key).read() for key in archive.getnames()} == PROJECT


@pytest.mark.parametrize("name", ["/a.tex", "../a.tex", "x/../a.tex", "a\\b.tex", "C:/a.tex", "MAIN.tex", ".latexmkrc", "x/texmf.cnf", "run.sh"])
def test_reject_ambiguous_paths_and_recipes_before_docker(docker, name):
    with pytest.raises(ValueError, match="latex_invalid_project"):
        tex.compile_pdf({**PROJECT, name: b"data"}, "main.tex")
    assert not docker


def test_engine_selection_and_limits(docker):
    for body, engine in [(b"% !TeX program = lualatex", "lualatex"), (r"\usepackage{fontspec}".encode(), "xelatex")]:
        assert tex.compile_pdf({"main.tex": body}, "main.tex") == PDF
        assert docker[-1][0][-1] == engine
    with pytest.raises(ValueError, match="latex_engine_missing"):
        tex.compile_pdf(PROJECT, "main.tex", "unknown")
    with pytest.raises(ValueError, match="latex_invalid_project"):
        tex.compile_pdf({**PROJECT, "oversize.png": b"z" * (12 * tex._MIB + 1)}, "main.tex")


def test_only_biblatex_gets_a_separate_runtime_cache_and_project_stays_noexec(docker):
    tex.compile_pdf(PROJECT, "main.tex")
    assert not any(arg.startswith("--tmpfs=/var/tmp:") for arg in docker[-1][0])
    tex.compile_pdf({"main.tex": rb"\usepackage{biblatex}\addbibresource{examples.bib}"}, "main.tex")
    command = docker[-1][0]
    assert any(arg.startswith("--tmpfs=/tmp:rw,noexec,") for arg in command)
    assert any(arg.startswith("--tmpfs=/var/tmp:rw,exec,nosuid,nodev,") for arg in command)
    assert "PAR_GLOBAL_TMPDIR=/var/tmp biber --noconf" in command[-4]


def test_no_host_fallback_or_automatic_download(monkeypatch, docker):
    def missing(cmd, **kw):
        assert "inspect" in cmd
        return subprocess.CompletedProcess(cmd, 1, b"", b"Error: No such image")

    monkeypatch.setattr(tex.subprocess, "run", missing)
    assert tex.capabilities()["reason"] == "latex_image_missing"
    with pytest.raises(ValueError, match="latex_image_missing"):
        tex.compile_pdf(PROJECT, "main.tex")
    monkeypatch.setattr(tex.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="latex_isolation_missing"):
        tex.compile_pdf(PROJECT, "main.tex")


@pytest.mark.parametrize("code,reason", [(11, "latex_missing_package"), (12, "latex_missing_font"), (13, "latex_missing_glyph"),
                                        (14, "latex_bibliography_failed"), (15, "latex_output_limit"), (124, "latex_timeout"),
                                        (125, "latex_isolation_missing"), (0, "latex_compile_failed")])
def test_only_redacted_diagnostics_leave_the_boundary(monkeypatch, docker, code, reason):
    inspect = tex.subprocess.run

    def process(cmd, **kw):
        if "inspect" in cmd:
            return inspect(cmd, **kw)
        return subprocess.CompletedProcess(cmd, code, b"private log", b"more private data")

    monkeypatch.setattr(tex.subprocess, "run", process)
    with pytest.raises(ValueError) as err:
        tex.compile_pdf(PROJECT, "main.tex")
    assert str(err.value) == reason


def _cid_pdf(*, registry="Adobe", collection="GB1", supplement=5, embedded=b""):
    """Use the same two CIDs as the FandolSong subset in the XeLaTeX acceptance sample."""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject, TextStringObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=500)
    system = DictionaryObject({NameObject("/Registry"): TextStringObject(registry),
                               NameObject("/Ordering"): TextStringObject(collection),
                               NameObject("/Supplement"): NumberObject(supplement)})
    child = DictionaryObject({NameObject("/Subtype"): NameObject("/CIDFontType0"),
                              NameObject("/CIDSystemInfo"): system})
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type0"),
                             NameObject("/BaseFont"): NameObject("/FandolSong-Regular-Identity-H"),
                             NameObject("/Encoding"): NameObject("/Identity-H"),
                             NameObject("/DescendantFonts"): ArrayObject([child])})
    if embedded:
        stream = DecodedStreamObject()
        stream.set_data(embedded)
        font[NameObject("/ToUnicode")] = writer._add_object(stream)
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F"): font})})
    text = DecodedStreamObject()
    text.set_data(b"BT /F 12 Tf 55 400 Td [<11cf0ed3>]TJ ET")
    page[NameObject("/Contents")] = writer._add_object(text)
    writer.add_metadata({"/Title": "未绘制"})
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


def test_only_standard_matching_cmap_can_supply_missing_unicode(monkeypatch):
    from autoapply import latex_project

    calls = []
    cmap = (b"begincmap\n/CMapName /Adobe-GB1-UCS2 def\n2 beginbfchar\n"
            b"<11cf> <4e2d>\n<0ed3> <6587>\nendbfchar\nendcmap\n")

    def system_map(script, *, args, seconds):
        calls.append(args)
        return cmap

    tex._unicode_map.cache_clear()
    monkeypatch.setattr(tex, "_execute", system_map)
    try:
        for kwargs in ({"registry": "Private"}, {"collection": "Identity"}, {"supplement": 9}):
            assert latex_project._verify(_cid_pdf(**kwargs), ["中文"]) == (1, ["missing_text"])
        assert latex_project._verify(_cid_pdf(embedded=cmap), ["中文"]) == (1, [])
        assert not calls
        assert latex_project._verify(_cid_pdf(), ["中文"]) == (1, [])
        assert latex_project._verify(_cid_pdf(), ["未绘制"]) == (1, ["missing_text"])
        assert latex_project._verify(_cid_pdf(embedded=cmap.replace(b"4e2d", b"4e00")), ["中文"]) == (1, ["missing_text"])
        assert calls == [("Adobe-GB1-UCS2",)]
        assert latex_project._verify(_cid_pdf(collection="Japan1"), ["中文"]) == (1, ["missing_text"])
    finally:
        tex._unicode_map.cache_clear()


def test_no_unverified_cids_when_the_isolated_map_is_unavailable(monkeypatch):
    from autoapply import latex_project

    def unavailable(*args, **kwargs):
        raise ValueError("latex_isolation_missing")

    monkeypatch.setattr(tex, "_unicode_map", unavailable)
    assert latex_project._verify(_cid_pdf(), ["中文"]) == (1, ["missing_text"])
