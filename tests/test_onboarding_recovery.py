"""Recovery can never grant permission or erase evidence of a delivery."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

import pytest


def _source():
    from autoapply import config, db, material_versions
    from autoapply.models import Document

    original = config.FILES / "test.txt"
    original.write_bytes(b"stable")
    with db.session() as s:
        doc = Document(kind="source", path=str(original), name=original.name)
        s.add(doc)
        version = material_versions.ensure(s, doc)
        return doc.id, version.id, Path(version.storage_key)


def test_verified_restore_covers_permission_and_version_bytes(app_env):
    from autoapply import backup, db, material_versions

    _, vid, path = _source()
    exported = backup.export()
    path.write_bytes(b"changed")
    db.reset_engine()
    restored = backup.restore(exported["path"])
    assert any((Path(root) / "material-versions").is_dir() for root in restored["previous_kept_at"])
    db.init_db()
    with db.session() as s:
        assert material_versions.valid(s, vid) and material_versions.permitted(s, vid)
    assert path.read_bytes() == b"stable"


def test_restore_to_new_directory_reads_old_and_snapshot_only_attachments(app_env, monkeypatch):
    from autoapply import backup, config, db, delivery_review, material_versions
    from autoapply.models import ApplicationManifest, Document, Outgoing

    did, vid, source = _source()
    extra = config.MATERIALS / "attachment.txt"
    extra.write_bytes(b"separate snapshot")
    with db.session() as s:
        original = s.get(Document, did)
        original.meta = {"docx": str(extra)}
        outgoing = Outgoing(kind="reply", attachments=[{"name": "test.txt", "path": original.path},
                                                       {"name": extra.name, "path": str(extra)}])
        s.add(outgoing)
        s.flush()
        first = delivery_review.record(s, outgoing)
        outgoing.subject = "Revision"
        next_version = delivery_review.record(s, outgoing)
        before = [(m.id, m.digest) for m in (first, next_version)]
        assert first.items_json[0]["version_id"] == vid and not first.items_json[1]["version_id"]
        bare = Path(first.items_json[1]["storage_key"])
    archive = backup.export()
    db.reset_engine()
    for old in (source, extra, bare):
        old.write_bytes(b"different bytes in previous directory")
    target = app_env / "relocated"
    target.mkdir()
    for key, path in {"DATA": target, "FILES": target / "files", "MATERIALS": target / "materials",
                      "DB_PATH": target / "app.db", "KNOWLEDGE": app_env / "relocated-notes",
                      "PLAYBOOKS": app_env / "relocated-notes/playbooks"}.items():
        monkeypatch.setattr(config, key, path)
    backup.restore(archive["path"])
    db.init_db()
    with db.session() as s:
        assert material_versions.valid(s, vid)
        assert Path(s.get(Document, did).meta["docx"]).read_bytes() == b"separate snapshot"
        for mid, digest in before:
            manifest = s.get(ApplicationManifest, mid)
            assert manifest.digest == digest
            assert all(Path(i["storage_key"]).is_relative_to(target) for i in manifest.items_json)
            assert [delivery_review.data(s, i, historical=True) for i in manifest.items_json] == [b"stable", b"separate snapshot"]
            assert delivery_review.data(s, manifest.items_json[1]) == b"separate snapshot"


def test_independent_snapshot_is_verified_before_restore(app_env):
    from autoapply import backup, config, db, delivery_review
    from autoapply.models import Outgoing

    extra = config.MATERIALS / "extra.txt"
    extra.write_bytes(b"content")
    with db.session() as s:
        outgoing = Outgoing(kind="reply", attachments=[{"name": extra.name, "path": str(extra)}])
        s.add(outgoing)
        s.flush()
        manifest = delivery_review.record(s, outgoing)
        item = manifest.items_json[0]
        assert not item["version_id"]
    Path(item["storage_key"]).write_bytes(b"wrong")
    with pytest.raises(ValueError, match="backup_file_changed"):
        backup.export()


def test_corrupt_backup_does_not_touch_current_library(app_env):
    from autoapply import backup, db

    _, _, path = _source()
    exported = backup.export()
    corrupt = app_env / "corrupt.zip"
    with zipfile.ZipFile(exported["path"]) as z, zipfile.ZipFile(corrupt, "w") as bad:
        for name in z.namelist():
            bad.writestr(name, b"changed" if name.startswith("data/material-versions/") else z.read(name))
    db.reset_engine()
    with pytest.raises(ValueError, match="backup_checksum"):
        backup.restore(corrupt)
    assert path.read_bytes() == b"stable"


@pytest.mark.parametrize("operation", ["revoke", "sent", "unknown"])
def test_older_export_never_overwrites_delivery_or_revocation(app_env, operation):
    from autoapply import backup, db, material_versions
    from autoapply.models import DeliveryAttempt, Document

    did, vid, _ = _source()
    exported = backup.export()
    with db.session() as s:
        if operation == "revoke":
            material_versions.update(s, s.get(Document, did), {"state": "revoked"})
        else:
            s.add(DeliveryAttempt(operation_key="mail:1", manifest_id=12, channel="mail", attempt=1, state=operation))
    db.reset_engine()
    with pytest.raises(ValueError, match="restore_would_lose|verify_before_takeover"):
        backup.restore(exported["path"])
    db.init_db()
    with db.session() as s:
        if operation == "revoke":
            assert not material_versions.permitted(s, vid)
        else:
            assert [a.state for a in s.query(DeliveryAttempt)] == [operation]


def test_only_compatible_release_may_restart_and_unregistered_legacy_dml_is_rejected(app_env):
    from autoapply import config, db, material_migration

    old = app_env / "old"
    (old / "backend" / "autoapply").mkdir(parents=True)
    assert material_migration.can_activate(config.ROOT)
    assert not material_migration.can_activate(old)
    db.set_setting("kept", "after")
    db.reset_engine()
    code = """
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
for sql in ("UPDATE settings SET value='1' WHERE key='kept'", "DELETE FROM settings", "INSERT INTO settings VALUES('old', '1')"):
    try:
        conn.execute(sql)
    except sqlite3.OperationalError as exc:
        assert 'autoapply_writer_v1' in str(exc)
    else:
        raise AssertionError('old writer accepted')
"""
    subprocess.run([sys.executable, "-c", code, str(config.DB_PATH)], check=True, cwd=old,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert db.get_setting("kept") == "after"
    with closing(sqlite3.connect(config.DB_PATH)) as old_db:
        assert old_db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
