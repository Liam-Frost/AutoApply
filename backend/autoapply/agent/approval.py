"""Version-bound permission for a web application and its final press."""
import hashlib
import json
from urllib.parse import urlsplit
from pathlib import Path

from sqlalchemy import text

from .. import db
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


def pressed(draft) -> bool:
    """Is a send of this application out and not accounted for? There is one record of that: its web attempt
    (delivery_review), opened before the press and closed when it is known what became of it. A flag on the approval
    said the same thing and was set and cleared apart from the attempt, in six places; where the two disagreed the
    application was pressed again, or never again."""
    from sqlalchemy.orm import object_session

    from ..models import DeliveryAttempt

    s = object_session(draft)
    return s is not None and s.query(DeliveryAttempt.id).filter(
        DeliveryAttempt.application_id == draft.application_id, DeliveryAttempt.channel == "web",
        DeliveryAttempt.state.in_(("sending", "unknown"))).first() is not None


def unchanged(draft) -> bool:
    """Is the approval still of this very record? What an approval is of is written down once: the record's version
    with its files (delivery_review's manifest). The draft used to carry digests of its own beside it
    (``submission_authorization``), checked apart from the manifest's; a build before this one's stored ones are read
    only where a file from before is brought back (application_continuity)."""
    from sqlalchemy.orm import object_session

    from .. import delivery_review

    s = object_session(draft)
    version = delivery_review.latest(s, draft) if s is not None else None
    return (version is not None and draft.review_status == "approved" and not (draft.schema or {}).get("prior_submission")
            and delivery_review.same_body(draft, version))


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


def reserve(token, uploaded, *, page=None, preflight=None, session=None, attempt=None):
    """Check the approved record before it is sent (``preflight``: before ``sending``, with ``attempt`` the web
    attempt just opened for it) and once more at the press itself (``page``). Returns notes on what the form holds
    next to the record; stops only when the application or its approval is no longer the one that was read, a file
    under an approved name has other bytes, or another send of it is out."""
    if token is None:
        return []
    if session is None:
        with db.session() as own:
            own.execute(text("BEGIN IMMEDIATE"))
            return reserve(token, uploaded, page=page, preflight=preflight, session=own, attempt=attempt)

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
    out = pressed(latest)
    if (page is None and out and attempt is None) or (page is not None and not out):
        raise ValueError("A send of this record was already started. Verify the outcome.")
    if attempt is None:
        # (with ``attempt`` the files were just checked against the approved version where it was opened -
        # delivery_review.check_uploads; here, at the press, they are checked against that same version once more)
        from .. import delivery_review

        version = delivery_review.latest(session, latest)
        approved = {item["name"]: item.get("sha256") for item in (version.items_json if version else [])}
        for name, path in uploaded.items():
            if approved.get(name) and approved[name] != content_digest(path):
                raise ValueError(f"The file {name!r} is not the approved version. Upload the approved file under its name.")
    probe = page if page is not None else preflight
    notes = check_page(probe, latest) if probe is not None else []
    if page is None and attempt is None:
        # (a desk that runs without the program's delivery record - none does in the program itself - still leaves
        # the one record of its press)
        from ..models import ApplicationManifest, DeliveryAttempt

        key = f"application:{app.id}"
        manifest = session.query(ApplicationManifest.id).filter_by(draft_id=latest.id).order_by(ApplicationManifest.id.desc()).first()
        session.add(DeliveryAttempt(operation_key=key, application_id=app.id, manifest_id=manifest[0] if manifest else 0, channel="web",
                                    attempt=session.query(DeliveryAttempt).filter_by(operation_key=key).count() + 1, state="sending"))
        session.flush()
    verification_recovery.guard(session, app, page is not None)
    return notes
