"""Operator recovery of one inspected, explicitly retried approval. Never queues a task."""
import argparse
import hashlib
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from sqlalchemy import text

from autoapply import config, db
from autoapply.agent import approval, work
from autoapply.models import ApplicationEvent, Draft, MailEvent, Task


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def history(events, url):
    """Never let a later rejection settle a different press."""
    require(not any(e.get("sent") or e.get("outcome") == "submitted" for e in events), "Prior send evidence")
    attempts = []
    current = None
    for event in events:
        kind = event["kind"]
        if kind == "run":
            current = None
        elif kind == "sending":
            require(event.get("url") == url, "Prior target differs")
            current = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
            attempts.append([current, "unknown"])
        elif current and kind in ("browser", "report") and "unable to apply" in (
                event.get("why" if kind == "browser" else "not_sent", "")).lower():
            attempts[-1][1] = "reported_failure"
            current = None
        if kind in ("report", "browser"):
            current = None
    require(attempts and attempts[-1][1] == "reported_failure", "No explicit final failure")
    return [key for key, result in attempts if result == "unknown"]


def inspect(session, did, backup, accepted=()):
    draft = session.get(Draft, did)
    app = draft.application
    require(app.drafts[-1].id == did and app.status == "failed" and not app.submitted_at and not app.evidence,
            "Not an unconfirmed failed application")
    require(draft.review_status == "approved" and draft.approved_at and draft.answers and not draft.unresolved
            and not draft.comments and not any(draft.schema.get(k) for k in
            ("submission_authorization", "rebuild_required", "prior_submission")), "Not a clean legacy approval")
    require(session.query(ApplicationEvent).filter_by(application_id=app.id, source="user", new="approved")
            .filter(ApplicationEvent.at >= draft.approved_at).count() == 1, "No unique approval event")
    require(not session.query(Task).filter(Task.ref == f"job:{app.job_id}", Task.kind == "apply",
            Task.status.in_(("queued", "running", "held", "waiting_human"))).first(), "Active application task")
    require(not session.query(MailEvent).filter_by(application_id=app.id).first(), "Inspect linked mail first")
    require(backup.resolve() != config.DB_PATH.resolve(), "Use a historical backup")
    with closing(sqlite3.connect(backup.resolve().as_uri() + "?mode=ro", uri=True)) as old:
        saved = old.execute("select d.version,d.answers,d.materials,d.schema,d.approved_at,d.review_status,j.apply_url,"
                            "a.id,j.id from drafts d join applications a on a.id=d.application_id "
                            "join jobs j on j.id=a.job_id where d.id=?", (did,)).fetchone()
    require(saved and [saved[0], *map(json.loads, saved[1:4]), datetime.fromisoformat(saved[4]), *saved[5:]] ==
            [draft.version, draft.answers, draft.materials, draft.schema, draft.approved_at, "approved",
             app.job.apply_url, app.id, app.job_id], "Historical record differs")
    folder = work.folder_of(app.id)
    events = [json.loads(line) for line in (folder / "journal.jsonl").read_text("utf8").splitlines()]
    unknown = history(events, draft.schema["url"])
    require(unknown == list(accepted), "Unresolved historical presses. Check prior outcomes first.")
    materials = []
    for item in draft.materials:
        name = item["name"]
        snapshot, = [p for p in (folder / "uploads").glob("*/*") if p.name == name]
        digest = approval.content_digest(snapshot)
        require(snapshot.resolve().is_relative_to(folder.resolve()) and snapshot.parent.name == digest,
                "Invalid upload snapshot")
        if item.get("path"):
            require(approval.content_digest(config.DATA / item["path"]) == digest, "Source file changed")
        seen = [e for e in events if e["kind"] == "attachment_observed" and e["file"] == name]
        require(all(e["local_sha256"] == digest and urlsplit(e["url"])[:3] == urlsplit(draft.schema["url"])[:3]
                    for e in seen), "Attachment observations differ")
        require(any(
                    datetime.fromisoformat(e["at"]).astimezone(timezone.utc).replace(tzinfo=None) <= draft.approved_at
                    for e in seen), "No matching observation before approval")
        materials.append({**item, "path": str(snapshot)})
    require(materials and len({m["name"] for m in materials}) == len(materials), "Ambiguous materials")
    return draft, materials


def restore(draft, materials, accepted):
    draft.materials = materials
    require(all(Path(m["path"]).is_file() for m in materials), "Missing file")
    # (the approval is the draft's own; what this recovery did is noted beside it)
    draft.schema = {**draft.schema, "legacy_recovered": True, "accepted_unknown": accepted}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("draft", type=int)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--confirmed-retry", action="store_true")
    parser.add_argument("--accepted-unknown", action="append", default=[], help="Exact press digest explicitly accepted by applicant")
    args = parser.parse_args()
    with db.session() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        draft, materials = inspect(session, args.draft, args.backup, args.accepted_unknown)
        print("Verified", len(draft.answers), "answers and", len(materials), "attachments")
        if not args.confirmed_retry:
            return
        directory = config.DATA / "backups" / datetime.now().strftime("submission-%Y%m%d-%H%M%S")
        directory.mkdir(parents=True)
        with closing(sqlite3.connect(config.DB_PATH)) as src, closing(sqlite3.connect(directory / "app.db")) as dest:
            src.backup(dest)
            require(dest.execute("pragma quick_check").fetchone() == ("ok",), "Backup verification failed")
        restore(draft, materials, args.accepted_unknown)
        print("Backup", directory.name, "No work queued")


if __name__ == "__main__":
    main()
