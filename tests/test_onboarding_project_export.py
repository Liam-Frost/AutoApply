"""Full project export, independent of machine-specific Docker availability."""
import hashlib
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from autoapply import config, db, latex_engine, latex_project as tex, materials
from autoapply.models import Job
from test_onboarding_latex import project
from test_onboarding_journeys import browser_page  # noqa: F401


def test_export_preserves_original_tree_and_requires_output_evidence(app_env, tmp_path, monkeypatch):
    from autoapply.api.main import app

    path = project(tmp_path)
    region = next(r for r in tex.inspect(path)["regions"] if r["file"] == "parts/projects.tex")
    calls = []

    def compile_mock(files, entry, engine):
        calls.append(entry)
        return b"%PDF-" + entry.encode()

    monkeypatch.setattr(latex_engine, "compile_pdf", compile_mock)
    monkeypatch.setattr(latex_engine, "capabilities", lambda: {"image": "local-mock"})
    monkeypatch.setattr(tex, "_verify", lambda data, expected: (1, []))
    with db.session() as s:
        j = Job(source="manual", source_id="job", title="Synthetic")
        s.add(j)
        s.flush()
        jid = j.id
    folder = config.MATERIALS / "test-output"
    result = tex.render(path, folder, entry="resume.tex", fields={"body": region["id"]},
                        projects=[{"title": "Planning", "bullets": ["Built tools"]}], identity={})
    assert calls == ["cv.tex", "cv.tex", "resume.tex", "resume.tex"]
    assert result["source_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result["affected"]["cv.tex"]["sha256"] != result["affected"]["resume.tex"]["sha256"]
    archive = Path(result["project"])
    tree = tex.read_project(archive)
    assert b"Built tools" in tree["parts/projects.tex"] and b"Original project" in tex.read_project(path)["parts/projects.tex"]
    assert set(tree) == set(tex.read_project(path))
    doc_id = materials.publish("tailored_resume", jid, result["pdf"], result, current=True)
    c = TestClient(app)
    row = next(d for d in c.get("/api/documents").json() if d["id"] == doc_id)
    assert row["project"]["generated"] and row["project"]["changes"][0]["entries"] == ["cv.tex", "resume.tex"]
    url = f"/api/documents/{doc_id}/versions/{row['version_id']}/file?artifact=project"
    assert c.get(url).content == archive.read_bytes()
    archive.write_bytes(b"same name different archive")
    assert c.get(url).status_code == 409


def test_no_compiler_means_no_generated_files(tmp_path, monkeypatch):
    source = project(tmp_path)
    region = next(r for r in tex.inspect(source)["regions"] if r["file"] == "parts/projects.tex")
    monkeypatch.setattr(latex_engine, "compile_pdf", lambda *_: (_ for _ in ()).throw(ValueError("latex_isolation_missing")))
    target = tmp_path / "output"
    with pytest.raises(ValueError, match="latex_isolation_missing"):
        tex.render(source, target, entry="cv.tex", fields={"body": region["id"]}, projects=[], identity={}, body=["Hello"])
    assert not target.exists() and source.is_file()


def verify_real_export(folder: Path):
    """Run explicitly on a host with the offline image. Unit tests above never claim to prove typesetting."""
    from autoapply.material_composition import choose

    path = project(folder, content=br"\custom{Before}")
    region = next(r for r in tex.inspect(path)["regions"] if r["file"] == "parts/projects.tex")
    projects = [{"title": f"Activity {i}", "key": str(i), "bullets": [f"Built queue {i} for storage"]} for i in range(8)]
    plan = choose(projects, "queue storage", locked=["7"], capacity=3)
    assert len(plan["selected"]) == 3 and plan["selected"][0]["key"] == "7"
    result = tex.render(path, folder / "output", entry="resume.tex", fields={"body": region["id"]},
                        projects=plan["selected"], identity={}, engine="pdflatex")
    assert not result["problems"], result["problems"]
    clean = folder / "empty"
    clean.mkdir()
    copied = clean / "download.zip"
    copied.write_bytes(Path(result["project"]).read_bytes())
    tree = tex.read_project(copied)
    assert tree["parts/projects.tex"].count(br"\custom{Activity ") == 3
    assert tree["personal.sty"] == tex.read_project(path)["personal.sty"]
    for root in ("resume.tex", "cv.tex"):
        raw = tex.baseline(copied, root, "pdflatex")
        assert tex._verify(raw, ["Locked text", *(p["title"] for p in plan["selected"])]) == (1, [])
    single = folder / "letter.tex"
    single.write_bytes(br"\documentclass{article}\begin{document}Original\end{document}")
    field = tex.inspect(single)["regions"][0]["id"]
    letter = tex.render(single, folder / "letter", entry="letter.tex", fields={"body": field}, projects=[], identity={},
                        body=["Dear team", "Exploration & planning at 50%"], engine="xelatex")
    assert not letter["problems"], letter["problems"]
    print("Verified offline CV, resume, letter, shared section and fresh ZIP recompilation.", result["image"])

def test_browser_choose_main_and_confirm_shared_section(browser_page, tmp_path, monkeypatch):
    page = browser_page
    path = project(tmp_path)
    uploaded = page.request.post("/api/documents", multipart={
        "kind": "source", "file": path, "profile_init": "off", "request_id": "browser-project"})
    assert uploaded.ok, uploaded.text()
    row = uploaded.json()
    page.goto("/files")
    page.locator(".mat-open").filter(has_text="source.zip").click()
    panel = page.locator(".tex-project")
    panel.get_by_role("combobox").first.click()
    page.get_by_role("option", name="resume.tex", exact=True).click()
    panel.get_by_role("combobox").last.click()
    page.get_by_role("option").filter(has_text="parts/projects.tex").click()
    assert "cv.tex" in panel.locator(".callout").inner_text()
    monkeypatch.setattr(latex_engine, "compile_pdf", lambda *_: (_ for _ in ()).throw(ValueError("latex_isolation_missing")))
    panel.get_by_role("button", name="Compile original").click()
    assert "Docker" in panel.get_by_role("alert").inner_text()
    with page.expect_response(f"**/api/documents/{row['id']}/inspect") as response:
        panel.get_by_role("button", name="Save edit range").click()
    assert response.value.ok, response.value.text()
    fresh = page.request.get("/api/documents").json()[0]
    assert fresh["entry"] == "resume.tex" and fresh["fields"]["body"]
    assert fresh["revision"] != row["revision"]
