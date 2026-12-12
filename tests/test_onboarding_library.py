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
    assert c.patch(path, json={"request_id": "no-version", "active": False}).status_code == 428
    assert c.patch(path, json={"expected_revision": a["revision"], "active": False}).status_code == 428
    assert c.post("/api/documents/bulk", json={"ids": [a["id"]], "action": "stop"}).status_code == 428
    request = {"action": "stop", "request_id": "mixed", "items": [
        {"id": a["id"], "expected_revision": a["revision"]}, {"id": b["id"], "expected_revision": "stale"}, {"id": other["id"]}]}
    answer = c.post("/api/documents/bulk", json=request)
    assert answer.status_code == 200
    assert answer.json()["done"] == 1 and set(answer.json()["errors"]) == {str(b["id"]), str(other["id"])}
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
