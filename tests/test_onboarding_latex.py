"""Unmarked LaTeX projects, without invoking a host compiler."""
import stat
import zipfile

import pytest

from autoapply import latex_project as tex


def project(tmp_path, *, content=None):
    root = br"""\documentclass{article}
\usepackage{personal}
\begin{document}
\section{Background}
Locked text
\section{Projects}
\input{parts/projects}
\end{document}
"""
    files = {"cv.tex": root, "resume.tex": root, "parts/projects.tex": content or b"% note\nOriginal project\n",
             "personal.sty": br"\newcommand{\custom}[1]{\textbf{#1}}",
             "references.bib": b"% refs", "layout.cls": b"% class", "assets/shape.png": b"test only",
             "assets/family.otf": b"test only", "main.aux": b"transient"}
    path = tmp_path / "source.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    return path


def test_multifile_unmarked_shared_sections_are_edited_only_with_a_choice(tmp_path):
    path = project(tmp_path)
    info = tex.inspect(path)
    assert info["entries"] == ["cv.tex", "resume.tex"]
    assert all(len(item["sha256"]) == 64 for item in info["files"])
    assert "personal.sty" in info["dependencies"]["cv.tex"]
    region = next(r for r in info["regions"] if r["file"] == "parts/projects.tex")
    assert region["entries"] == info["entries"]
    files = tex.read_project(path)
    assert "main.aux" not in files
    selected = [{"title": str(i), "bullets": [r"100% $5 & x_y ~ # \input{private}"]} for i in (3, 1, 6)]
    edited, changes = tex.edit(files, "cv.tex", {"body": region["id"]}, selected, {})
    changed = [n for n in files if files[n] != edited[n]]
    assert changed == [region["file"]] and changes[0]["entries"] == ["cv.tex", "resume.tex"]
    value = edited[region["file"]]
    assert value.startswith(b"\n% note") and br"\input{" not in value and br"\%" in value and br"\&" in value
    assert value.count(br"\item ") == 3 and value.index(b"{3}") < value.index(b"{1}") < value.index(b"{6}")
    assert tex.read_project(path) == files
    with pytest.raises(ValueError, match="locked_region"):
        tex.edit(files, "cv.tex", {"body": region["id"], "locked": [region["id"]]}, selected, {})
    with pytest.raises(ValueError, match="mapping"):
        tex.edit(files, "cv.tex", {"body": "absent"}, selected, {})


def test_ambiguous_macros_need_a_narrow_manual_range(tmp_path):
    files = tex.read_project(project(tmp_path, content=br"""\newcommand{\itemname}{Lock}
Free line
\itemname
"""))
    region = next(r for r in tex._index(files)["regions"] if r["file"] == "parts/projects.tex")
    with pytest.raises(ValueError, match="mapping"):
        tex.edit(files, "cv.tex", {"body": region["id"]}, [], {}, ["New wording"])
    edited, _ = tex.edit(files, "cv.tex", {"body": region["id"], "lines": [2, 2]}, [], {}, ["New wording"])
    assert edited[region["file"]].startswith(br"\newcommand") and edited[region["file"]].endswith(b"\\itemname\n")
    with pytest.raises(ValueError, match="mapping"):
        tex.edit(files, "cv.tex", {"body": region["id"], "lines": [0, 20]}, [], {}, ["New"])


@pytest.mark.parametrize("bad", ["../other.tex", "/tmp/a.tex", "C:/a.tex", "dir\\evil.tex", "CON.tex", ".env",
                                 "file.tex:extra", "scripts/Makefile", "main.cmd", "MAIN.TEX", "link.tex"])
def test_archive_boundaries_no_extraction(tmp_path, bad):
    source = tmp_path / "test.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("main.tex", b"source")
        info = zipfile.ZipInfo(bad)
        if bad == "link.tex":
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, b"abc")
    assert tex.inspect(source)["errors"] and list(tmp_path.iterdir()) == [source]


def test_archive_limits_and_unsupported_input(tmp_path):
    path = tmp_path / "test.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for i in range(257):
            archive.writestr(f"{i}.tex", "x")
    assert tex.inspect(path)["errors"] == ["too_large"]
    path.write_bytes(b"Invalid")
    assert tex.inspect(path)["errors"] == ["invalid_archive"]


def test_real_import_via_library_preserves_original_and_baseline_is_not_a_sendable_document(app_env, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from autoapply.api.main import app
    from autoapply import latex_engine, db, material_versions
    from autoapply.models import Document

    path = project(tmp_path)
    c = TestClient(app)
    response = c.post("/api/documents", data={"kind": "source", "request_id": "tex-import", "profile_init": "off"},
                      files={"file": ("source.zip", path.read_bytes(), "application/zip")})
    assert response.status_code == 200, response.text
    row = response.json()
    url = f"/api/documents/{row['id']}"
    assert c.get(url + f"/versions/{row['version_id']}/file").content == path.read_bytes()
    body = {"entry": "resume.tex", "baseline": True, "expected_revision": row["revision"]}
    monkeypatch.setattr(latex_engine, "compile_pdf", lambda *args: (_ for _ in ()).throw(ValueError("latex_isolation_missing")))
    assert c.post(url + "/inspect", json=body).json()["detail"] == "latex_isolation_missing"
    monkeypatch.setattr(latex_engine, "compile_pdf", lambda *args: b"%PDF-isolated")
    assert c.post(url + "/inspect", json=body).content == b"%PDF-isolated"
    with db.session() as s:
        assert s.query(Document).count() == 1
        assert not material_versions.sendable(s, row["version_id"])


def test_independent_root_mappings_and_style_preserving_arguments(app_env, tmp_path):
    from fastapi.testclient import TestClient
    from autoapply.api.main import app

    path = project(tmp_path, content=br"\custom{Before}")
    client = TestClient(app)
    row = client.post("/api/documents", data={"kind": "source", "request_id": "two-roots", "profile_init": "off"},
                      files={"file": ("source.zip", path.read_bytes(), "application/zip")}).json()
    field = next(r for r in row["project"]["regions"] if r["file"] == "parts/projects.tex")["id"]
    doc_id = row["id"]
    for entry, engine in (("cv.tex", "xelatex"), ("resume.tex", "pdflatex")):
        row = client.post(f"/api/documents/{doc_id}/inspect", json={
            "expected_revision": row["revision"], "request_id": entry, "entry": entry, "engine": engine,
            "fields": {"body": field, "identity": entry == "resume.tex"}}).json()
    assert row["entries"]["cv.tex"] == {"fields": {"body": field, "identity": False}, "engine": "xelatex"}
    assert row["entries"]["resume.tex"]["fields"]["identity"]
    files = tex.read_project(path)
    edited, _ = tex.edit(files, "cv.tex", {"body": field},
                          [{"title": "R&D", "bullets": ["Built tools"]}], {})
    assert br"\custom{R\&D}" in edited["parts/projects.tex"] and edited["personal.sty"] == files["personal.sty"]
    assert b"Before" not in edited["parts/projects.tex"]


def test_template_cannot_remove_the_applicant_name_even_if_identity_insertion_is_off(tmp_path, monkeypatch):
    from autoapply import latex_engine
    from test_onboarding_journeys import _pdf

    path = project(tmp_path)
    region = next(r for r in tex.inspect(path)["regions"] if r["file"] == "parts/projects.tex")
    output = tmp_path / "baseline.pdf"
    _pdf(output)
    monkeypatch.setattr(latex_engine, "compile_pdf", lambda *args: output.read_bytes())
    monkeypatch.setattr(latex_engine, "capabilities", lambda: {"image": "fixture"})
    result = tex.render(path, tmp_path / "out", entry="cv.tex", fields={"body": region["id"]},
                        projects=[{"title": "SQL reports", "bullets": []}], identity={"name": "Synthetic Applicant"})
    assert result["problems"] == ["missing_text"]


@pytest.mark.parametrize("name", ["cOn", "NUL.tex", "aux .sty", "Prn.test.tex", "Com1.tex", "Lpt9.tex",
                                  "CONIN$.tex", "conout$.cls", "COM¹.tex", "LPT².sty", "com³.foo.tex"])
def test_windows_device_components_are_rejected_inside_projects(name):
    assert tex.is_device_name(name)
    with pytest.raises(ValueError, match="unsafe_path"):
        tex._validate(f"parts/{name}/body.tex")


def test_windows_device_names_only_match_the_whole_stem():
    for name in ("context.tex", "non.aux.tex", "com10.tex", "lpt1a.tex"):
        assert not tex.is_device_name(name)
        tex._validate(name)
