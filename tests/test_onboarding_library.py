"""Library permissions and old clients through the public API."""
from fastapi.testclient import TestClient

from autoapply import db, material_versions
from autoapply.api.main import app
from autoapply.models import Document


def _upload(c, rid):
    return c.post("/api/documents", data={"kind": "source", "request_id": rid, "profile_init": "off"},
                  files={"file": ("notes.txt", rid.encode(), "text/plain")}).json()


def test_mixed_batch_and_stale_client_do_not_delete_new_revisions(app_env):
    c = TestClient(app)
    a, b, other = (_upload(c, f"item-{i}") for i in range(3))
    path = f"/api/documents/{a['id']}"
    # (a caller that names no request, or no version, is served; one that names a version is held to it)
    assert c.patch(f"/api/documents/{other['id']}", json={"active": False}).status_code == 200
    assert c.patch(f"/api/documents/{other['id']}", json={"expected_revision": "stale", "active": True}).status_code == 409
    assert c.post("/api/documents/bulk", json={"ids": [a["id"]], "action": "stop"}).status_code == 428
    request = {"action": "stop", "request_id": "mixed", "items": [
        {"id": a["id"], "expected_revision": a["revision"]}, {"id": b["id"], "expected_revision": "stale"}, {"id": other["id"]}]}
    answer = c.post("/api/documents/bulk", json=request)
    assert answer.status_code == 200
    # (the one that named a stale version is refused; the one that named none is done with the one that was current)
    assert answer.json()["done"] == 2 and set(answer.json()["errors"]) == {str(b["id"])}
    assert c.post("/api/documents/bulk", json=request).json() == answer.json()
    assert c.delete(path, params={"request_id": "stale", "expected_revision": a["revision"], "permanent": True}).status_code == 409
    with db.session() as s:
        assert not material_versions.permitted(s, a["version_id"])
        assert material_versions.permitted(s, b["version_id"])
        assert s.query(Document).count() == 3


def test_derived_reference_protects_original_and_both_files_are_independent(app_env):
    c = TestClient(app)
    source, copy = _upload(c, "first"), _upload(c, "second")
    with db.session() as s:
        s.get(Document, copy["id"]).meta = {"source_version_ids": [source["version_id"]]}
    delete = {"expected_revision": source["revision"], "request_id": "delete-original", "permanent": True}
    assert c.delete(f"/api/documents/{source['id']}", params=delete).status_code == 409
    for row, expected in [(source, b"first"), (copy, b"second")]:
        res = c.get(f"/api/documents/{row['id']}/versions/{row['version_id']}/file")
        assert res.content == expected


def test_upload_uses_catalog_and_rejects_nonportable_names(app_env):
    import os
    from pathlib import Path
    from autoapply import config

    c = TestClient(app)

    def upload(name, kind="source"):
        return c.post("/api/documents", data={"kind": kind, "profile_init": "off"},
                      files={"file": (name, b"Local material", "text/plain")})

    assert upload("notes.txt", "missing-kind").status_code == 400
    for name in ("nested/name.txt", "aux.txt", "COM1.notes.txt", "a:b.txt", "note.", "a" * 256):
        assert upload(name).status_code == 422
    name = "Résumé 2026.txt"
    stored = upload(name)
    assert stored.status_code == 200 and stored.json()["name"] == name
    with db.session() as s:
        path = Path(s.query(Document).one().path)
        assert path.name == name and path.parent.parent == config.FILES / "source"
        assert path.read_bytes() == b"Local material"
    # Windows counts UTF-16 units, so a valid CJK name can exceed 255 UTF-8 bytes.
    long_name = "例" * 84 + ".txt"
    assert upload(long_name).status_code == (200 if os.name == "nt" else 422)


def test_preview_cache_never_publishes_a_partial_conversion(app_env, monkeypatch):
    from io import BytesIO
    from docx import Document as Word
    from autoapply import config, convert
    from hashlib import sha256

    content = BytesIO()
    document = Word()
    document.add_paragraph("Synthetic document for a preview")
    document.save(content)
    c = TestClient(app)
    result = c.post("/api/documents", data={"kind": "resume_docx", "profile_init": "off"},
                    files={"file": ("Original.docx", content.getvalue())}).json()
    url = f"/api/documents/{result['id']}/preview"
    legacy = config.DATA / "tmp" / "preview" / f"{result['id']}_{sha256(content.getvalue()).hexdigest()}.pdf"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"truncated legacy cache")
    inputs = []

    def render(tmp, **kwargs):
        inputs.append(tmp)
        assert tmp.read_bytes() == content.getvalue()
        output = tmp.with_suffix(".pdf")
        if len(inputs) == 1:
            output.write_bytes(b"unfinished")
            raise RuntimeError("interrupted")
        output.write_bytes(b"%PDF-complete")
        return output

    monkeypatch.setattr(convert, "docx_to_pdf", render)
    assert "Synthetic document" in c.get(url).text
    assert c.get(url).content == c.get(url).content == b"%PDF-complete"
    assert len(inputs) == 2 and inputs[0].parent != inputs[1].parent
    assert all(not path.parent.exists() for path in inputs)
