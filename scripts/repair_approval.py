"""Recover explicitly inspected legacy drafts without invoking the answer or submission queues."""
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from autoapply import config, db, lifecycle
from autoapply.agent import approval, work
from autoapply.models import UNKNOWN, SENT, Application, Draft, Task, Todo, now


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def repair(session, did, digest, duplicate=None):
    draft = session.get(Draft, did)
    app = draft.application
    check(app.drafts[-1].id == did and app.status == "needs_input" and draft.review_status == "pending"
          and not draft.approved_at and not draft.schema.get("submission_authorization"), "Draft changed")
    check(not session.query(Task).filter(Task.kind == "apply", Task.ref == f"job:{app.job_id}",
          Task.status.in_(("queued", "running", "held", "waiting_human"))).first(), "Active application task")
    question, = draft.unresolved
    label = question["label"]
    check(not question.get("pdf") and work.legacy_permission(label)
          and hashlib.sha256(label.encode()).hexdigest() == digest, "Unexpected question")
    folder = work.folder_of(app.id)
    file = folder / "questions.json"
    saved, = json.loads(file.read_text("utf8"))
    check(saved["question"] == label and not saved.get("pdf") and not saved.get("origin"), "Question file changed")
    source = draft
    if duplicate:
        other = session.get(Application, duplicate)
        check(other.status in SENT and other.job.company == app.job.company, "Unverified duplicate")
        from urllib.parse import urlsplit
        external = urlsplit(other.job.apply_url).path.rstrip("/").split("/")[-1]
        check(external.isdigit() and urlsplit(app.job.apply_url).path.rstrip("/").endswith("/" + external),
              "Different posting")
        if not draft.materials and len(draft.answers) == 1:
            source = app.drafts[-2]
            check(source.unresolved and source.unresolved[0]["label"] == label, "No matching previous draft")
    unresolved, = source.unresolved
    answers = [a for a in source.answers if a["id"] != unresolved["id"]]
    check(answers and len(answers) + 1 == len(source.answers) and source.materials, "Incomplete record")
    materials = []
    for item in source.materials:
        matches = [p for p in (folder / "uploads").glob("*/*") if p.name == item["name"]]
        path, = matches
        check(path.resolve().is_relative_to(folder.resolve()) and approval.content_digest(path) == path.parent.name,
              "Upload snapshot changed")
        materials.append({**item, "path": str(path)})
    draft.answers, draft.materials, draft.unresolved = answers, materials, []
    draft.schema = {**source.schema, "review_required": True, "recovered_from": source.id}
    if duplicate:
        draft.schema = {**draft.schema, "prior_submission": duplicate}
    reason = ("发现同一岗位已有投递记录，先核实是否已送达。未再次发送。" if duplicate else
              "已恢复表单答案和附件。请在草稿中一起审核。")
    draft.notes = [reason]
    check(lifecycle.move(app, UNKNOWN if duplicate else "draft_ready", source="recover", note=reason), "Transition blocked")
    app.last_event = reason
    for todo in session.query(Todo).filter_by(ref=f"draft:{did}", kind="answer", status="open"):
        todo.status, todo.done_at = "done", now()
    if duplicate:
        session.add(Todo(kind="submit", ref=f"application:{app.id}", title=app.job.company, body=reason,
                         payload={"application_id": app.id, "draft_id": did}))
    print(did, app.status, len(answers), len(materials), "open", len(draft.unresolved))
    return file


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("targets", nargs="+", help="draft-id:question-sha256[:prior-sent-application-id]")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with db.session() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        files = []
        for target in args.targets:
            did, digest, *duplicate = target.split(":")
            files.append(repair(session, int(did), digest, int(duplicate[0]) if duplicate else None))
        session.flush()
        if not args.apply:
            session.rollback()
            return
        backup = config.DATA / "backups" / datetime.now().strftime("approval-%Y%m%d-%H%M%S")
        backup.mkdir(parents=True)
        with sqlite3.connect(config.DB_PATH) as src, sqlite3.connect(backup / "app.db") as dest:
            src.backup(dest)
        for file in files:
            (backup / (file.parent.name + ".json")).write_bytes(file.read_bytes())
        print("Backup", backup.name)
        # Remove only the inspected prompts. A failed transaction restores their prior bytes.
        try:
            for file in files:
                pending = file.with_suffix(".repair")
                pending.write_text("[]", encoding="utf8")
                pending.replace(file)
            session.commit()
        except Exception:
            for file in files:
                file.write_bytes((backup / (file.parent.name + ".json")).read_bytes())
            raise


if __name__ == "__main__":
    main()
