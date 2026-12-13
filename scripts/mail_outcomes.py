"""Review old decisions locally. Default is read-only, with no network and no message text in output.

uv run python scripts/mail_outcomes.py
uv run python scripts/mail_outcomes.py --original 123
uv run python scripts/mail_outcomes.py --apply 123:<token-from-preview> --original 123

--original reads only specified, unresolved messages through the configured Gmail account. No model calls.
--apply preflights all selections, then rechecks each in its own transaction. If interrupted, preview the
remaining messages again. Committed decisions stay in place. No historical notifications.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys

from sqlalchemy import create_engine, or_, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from autoapply import config, db, mail, mail_outcomes, say
from autoapply.models import MailEvent


def original(entry):
    try:
        message = mail.original(entry.message_id, preview=True)
    except Exception as exc:  # Do not print mail, account details or API responses.
        print(f"Original unavailable for {entry.id} ({type(exc).__name__})", file=sys.stderr)
        return None
    if not message or message["subject"][:300] != entry.subject or message["from"][:200] != entry.sender:
        print(f"Original not verified for {entry.id}", file=sys.stderr)
        return None
    return message["body"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=int, action="append", default=[])
    parser.add_argument("--apply", action="append", default=[], metavar="MAIL_ID:TOKEN")
    args = parser.parse_args()
    approvals = {}
    for item in args.apply:
        key, sep, digest = item.partition(":")
        if not sep or not key.isdecimal() or len(digest) != 24 or int(key) in approvals:
            parser.error("Supply one approval per message from the preview")
        approvals[int(key)] = item
    uri = config.DB_PATH.resolve().as_uri() + "?mode=ro"
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True), json_deserializer=say.loads)
    checked = {}
    requested = set(args.original)
    with Session(engine) as s:
        query = s.query(MailEvent).filter(or_(MailEvent.category == "rejection",
                                             MailEvent.recruitment_signal["kind"].as_string() == "outcome"))
        if approvals:
            query = query.filter(MailEvent.id.in_(approvals))
        totals = Counter()
        for entry in query.order_by(MailEvent.id):
            body = None
            result = mail_outcomes.preview(s, entry)
            if entry.id in requested:
                requested.remove(entry.id)
                if result["action"] in {"review", "reject", "inspect_existing", "round"}:
                    body = original(entry)
                    if body is None:
                        # Never fall back to a stored quote when the caller asked to check the original.
                        result = {"mail": entry.id, "application": entry.application_id, "status": result["status"],
                                  "action": "review", "reason": "original_unavailable"}
                    else:
                        result = mail_outcomes.preview(s, entry, body)
                else:
                    print(f"Original skipped for {entry.id} ({result['action']})", file=sys.stderr)
            totals[result["action"]] += 1
            if result["action"] not in ("preserve", "unplaced") or approvals:
                print(json.dumps(result))
            if entry.id in approvals and result.get("approval") == approvals[entry.id]:
                checked[entry.id] = (entry.message_id, body)
        for key in sorted(requested):
            print(f"Original skipped for {key} (outside selection)", file=sys.stderr)
        print(json.dumps({"counts": totals}))
    engine.dispose()
    if checked.keys() != approvals.keys():
        raise SystemExit("Preview changed or selection invalid. Nothing written.")
    for key, (message_id, body) in checked.items():
        with db.session() as s:
            s.execute(text("BEGIN IMMEDIATE"))
            entry = s.get(MailEvent, key)
            if not entry or entry.message_id != message_id:
                raise SystemExit(f"Message {key} changed. Stopped.")
            mail_outcomes.apply_preview(s, entry, approvals[key], body)
        print(json.dumps({"applied": key}))


if __name__ == "__main__":
    main()
