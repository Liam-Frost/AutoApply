"""Version-bound permission for a web application and its final press."""
import hashlib
import json
from urllib.parse import urlsplit
from pathlib import Path

from sqlalchemy import text

from .. import config, db
from ..models import Application, SENT, UNKNOWN


def review_required(job_id, base=False):
    from .. import tailor

    return not base and db.get_setting("tailor.review") and tailor.existing(job_id) is not None


def content_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reviewed(draft):
    job = draft.application.job
    value = [job.id, job.apply_url, job.channel, draft.answers, draft.materials]
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def authorization(draft):
    files = {}
    for item in draft.materials or []:
        name, path = item.get("name"), item.get("path")
        if name:
            location = config.DATA / path if path else None
            files[name] = content_digest(location) if location and location.is_file() else None
    return {"record": reviewed(draft), "files": files, "pressed": False}


def check_page(page, draft):
    def destination(url):
        parsed = urlsplit(url)
        return parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/"), parsed.query

    expected = draft.schema.get("url") or draft.application.job.apply_url
    if destination(page.url) != destination(expected):
        raise ValueError("The review page changed. Check the target posting.")
    controls = page.evaluate("""() => Array.from(document.querySelectorAll('input,select,textarea'))
        .filter(e => e.getClientRects().length && !['password','hidden','file','submit','button'].includes(e.type))
        .map(e => [e.labels?.[0]?.innerText || e.getAttribute('aria-label') || e.name,
                   ['radio','checkbox'].includes(e.type) ? (e.checked ? 'yes' : 'no') : e.selectedOptions?.[0]?.text || e.value,
                   e.required])""")

    def normalize(value):
        return " ".join(str(value).casefold().split()).rstrip(" *:")

    answers = {normalize(row.get("label")): normalize(row.get("value")) for row in draft.answers}
    for label, value, required in controls:
        key = normalize(label)
        if required and key not in answers:
            raise ValueError("A required field on the current form is missing from the approved draft.")
        if key and key in answers and answers[key] != normalize(value):
            raise ValueError("An answer on the website differs from the approved draft.")


def reserve(token, uploaded, *, page=None):
    if token is None:
        return
    app_id, draft_id, status = token
    with db.session() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        app = session.get(Application, app_id)
        from .. import verification_recovery
        latest = app.drafts[-1] if app.drafts else None
        current = (latest.id, latest.review_status) if latest else (None, None)
        if (app.status in SENT or app.status in ("withdrawn", UNKNOWN) or current != (draft_id, status)
                or (latest and latest.schema.get("rebuild_required"))):
            raise ValueError("Submission stopped because the application or its approval changed.")
        if status != "approved":
            if latest and (latest.schema or {}).get("review_required"):
                raise ValueError("This record requires review before sending.")
            verification_recovery.guard(session, app, page is not None)
            return
        permit = (latest.schema or {}).get("submission_authorization")
        if not permit:
            raise ValueError("Legacy approval lacks a submission record. Verify the prior outcome and original files before recovery.")
        if permit["pressed"] != (page is not None) or permit["record"] != reviewed(latest):
            raise ValueError("The approved record changed or a send was already started. Verify the outcome.")
        actual = {name: content_digest(path) for name, path in uploaded.items()}
        if actual != permit["files"]:
            raise ValueError("The attachments on this run do not match the approved material. Review the files.")
        if page is not None:
            check_page(page, latest)
        else:
            latest.schema = {**latest.schema, "submission_authorization": {**permit, "pressed": True}}
        verification_recovery.guard(session, app, page is not None)
