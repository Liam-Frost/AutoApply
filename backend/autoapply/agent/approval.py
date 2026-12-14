"""Version-bound permission for a web application and its final press."""
import hashlib
import json
from urllib.parse import urlsplit
from pathlib import Path

from sqlalchemy import text

from .. import config, db
from ..models import Application, SENT, UNKNOWN


# Both the question and final check must use the same group title and option text.
RADIO_GROUP = """input => {
    const root = input?.closest('fieldset,[role=radiogroup]');
    if (!root) return null;
    const title = root.querySelector('legend')?.innerText || root.getAttribute('aria-label') ||
        document.getElementById(root.getAttribute('aria-labelledby'))?.innerText;
    const items = [...root.querySelectorAll('input[type=radio],[role=radio]')]
        .filter(e => e.name === input.name && e.closest('fieldset,[role=radiogroup]') === root);
    const choices = items.map(e => e.labels?.[0]?.innerText || e.getAttribute('aria-label') || e.innerText);
    return title && choices.length > 1 && choices.every(Boolean) ? {title, items, choices, root} : null;
}"""


def radio_question(page, ref):
    return page.evaluate("""ref => {
        const group = (""" + RADIO_GROUP + """)(document.querySelector('[data-aa="' + ref + '"]'));
        return group && [group.title, group.choices];
    }""", str(ref))


def content_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def record_digest(job_id, url, channel, answers, materials):
    value = [job_id, url, channel, answers, materials]
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def reviewed(draft):
    job = draft.application.job
    return record_digest(job.id, job.apply_url, job.channel, draft.answers, draft.materials)


def authorization(draft):
    files = {}
    for item in draft.materials or []:
        name, path = item.get("name"), item.get("path")
        if name:
            location = config.DATA / path if path else None
            files[name] = content_digest(location) if location and location.is_file() else None
    return {"record": reviewed(draft), "files": files, "pressed": False}


def rearm(draft):
    """An explicit negative confirmation can release only the exact, unchanged approval."""
    permit = (draft.schema or {}).get("submission_authorization")
    if (not permit or not permit.get("pressed") or draft.schema.get("prior_submission")
            or authorization(draft) != dict(permit, pressed=False)):
        return False
    draft.schema = dict(draft.schema, submission_authorization=dict(permit, pressed=False))
    return True


def check_page(page, draft):
    """What the page holds next to the approved record, as notes (``[]``: nothing to say). The record guides the run;
    a site that shows a list reformatted, a field it added, an answer in its own words is the agent's to judge, and
    the differences are kept with the run for the applicant to read."""
    def destination(url):
        parsed = urlsplit(url)
        return parsed.netloc.lower(), parsed.path.rstrip("/")

    notes = []
    expected = draft.schema.get("url") or draft.application.job.apply_url
    if destination(page.url) != destination(expected):
        notes.append(f"The form was sent from {page.url}; the record was made at {expected}.")
    controls = page.evaluate("""() => {
        const groupOf = """ + RADIO_GROUP + """;
        const rows = [], seen = new Set();
        for (const e of document.querySelectorAll('input,select,textarea,[role=radio]')) {
            const radio = e.matches('input[type=radio],[role=radio]');
            if (seen.has(e) || (!radio && ['password','hidden','file','submit','button'].includes(e.type))) continue;
            const group = radio && groupOf(e);
            if (group) {
                const {items, choices, root, title} = group;
                items.forEach(i => seen.add(i));
                if (!root.getClientRects().length && !items.some(i => i.getClientRects().length)) continue;
                const selected = items.findIndex(i => i.checked || i.getAttribute('aria-checked') === 'true');
                const required = root.getAttribute('aria-required') === 'true' ||
                    items.some(i => i.required || i.getAttribute('aria-required') === 'true');
                rows.push([title, choices[selected] ?? '', required]);
            } else if (e.getClientRects().length) {
                rows.push([e.labels?.[0]?.innerText || e.getAttribute('aria-label') || e.name,
                    radio || e.type === 'checkbox' ? (e.checked ? 'yes' : 'no') : e.selectedOptions?.[0]?.text || e.value,
                    e.required]);
            }
        }
        return rows;
    }""")

    def normalize(value):
        return " ".join(str(value).casefold().split()).rstrip(" *:")

    answers = {normalize(row.get("label")): row for row in draft.answers}
    for label, value, required in controls or []:
        key = normalize(label)
        if required and key and key not in answers:
            notes.append(f'The form asks "{str(label)[:120]}" (required), which is not in the approved record: it holds "{str(value)[:200]}".')
        elif key and key in answers:
            approved = answers[key].get("value")
            shown = "; ".join(map(str, approved)) if isinstance(approved, list) else str(approved)
            if normalize(shown) != normalize(value):
                notes.append(f'The record says "{shown[:200]}" for "{str(label)[:120]}"; the form has "{str(value)[:200]}".')
    return notes


def reserve(token, uploaded, *, page=None, preflight=None, session=None):
    """Mark the approved record as being sent (``preflight``: the check before ``sending``) or check it once more at
    the press itself (``page``). Returns notes on what the form holds next to the record; stops only when the
    application or its approval is no longer the one that was read, or a file under an approved name has other bytes."""
    if token is None:
        return []
    if session is None:
        with db.session() as own:
            own.execute(text("BEGIN IMMEDIATE"))
            return reserve(token, uploaded, page=page, preflight=preflight, session=own)

    app_id, draft_id, status = token
    app = session.get(Application, app_id)
    from .. import verification_recovery
    latest = app.drafts[-1] if app.drafts else None
    current = (latest.id, latest.review_status) if latest else (None, None)
    if app.status in SENT or app.status in ("withdrawn", UNKNOWN) or current != (draft_id, status):
        raise ValueError("Submission stopped because the application or its approval changed.")
    if status != "approved":
        verification_recovery.guard(session, app, page is not None)
        return []
    permit = (latest.schema or {}).get("submission_authorization") or authorization(latest)
    if permit["pressed"] != (page is not None):
        raise ValueError("A send of this record was already started. Verify the outcome.")
    for name, path in uploaded.items():
        if name in permit["files"] and permit["files"][name] not in (None, content_digest(path)):
            raise ValueError(f"The file {name!r} is not the approved version. Upload the approved file under its name.")
    probe = page if page is not None else preflight
    notes = check_page(probe, latest) if probe is not None else []
    if page is None:
        latest.schema = {**latest.schema, "submission_authorization": {**permit, "pressed": True}}
    verification_recovery.guard(session, app, page is not None)
    return notes
