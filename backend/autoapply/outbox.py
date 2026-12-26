"""E-mail the program writes for the applicant: an application sent by e-mail, a reply to an employer's question.

A mail is written (by the application's agent, or by the reply writer here), kept as an ``Outgoing``, and sent from
the applicant's own mailbox - at once, or after they have looked at it, as they have set (``mail.send``: "review" |
"auto"). Nothing leaves that is not on record here first, with who it goes to, what it says and what is attached; what
was sent is kept with the mailbox's own id for it, which is the evidence that it went out.

What a mail may say about the applicant is what the program was given about them. A reply that needs something it was
not given says so in the text, between ``MISSING`` marks, and is not sent while such a mark is in it.
"""
from __future__ import annotations

from . import say
from .say import say as T

import logging
import re
from pathlib import Path
from typing import Any

from . import consents, db, delivery_review as review, lifecycle, material_inputs, notify
from .models import UNKNOWN, Application, DeliveryAttempt, MaterialInput, Outgoing, RequestReceipt, Todo, now

log = logging.getLogger("autoapply.outbox")

KIND = "mail_out"                       # the card that shows a mail waiting to be looked at and sent
MISSING = ("[[", "]]")                  # around what the applicant has to fill in before a mail can go
OPEN = ("draft", "failed")              # states in which a mail can still be changed and sent


class NotNow(ValueError):
    """The mail cannot be sent as things are: the message says why, for the applicant."""


def policy() -> str:
    return "auto" if consents.enabled("mail") else "review"


def missing(text: str) -> list[str]:
    return [m.strip() for m in re.findall(re.escape(MISSING[0]) + r"(.*?)" + re.escape(MISSING[1]), text or "", flags=re.S)]


def _addresses(v: Any) -> str:
    """One line of addresses, as given: checked only for having one in it (the mailbox refuses what is malformed)."""
    line = ", ".join(str(x).strip() for x in v) if isinstance(v, (list, tuple)) else str(v or "").strip()
    return re.sub(r"\s+", " ", line)[:500]


def as_dict(o: Outgoing) -> dict[str, Any]:
    return {"id": o.id, "application_id": o.application_id, "kind": o.kind, "to": o.to, "cc": o.cc, "subject": o.subject, "body": o.body,
            "attachments": [{"name": a.get("name", ""), "there": Path(str(a.get("path") or "")).is_file()} for a in (o.attachments or [])],
            # (the program's own sentence, kept as text: said again in the language of the page)
            "status": "failed" if o.status == "unknown" else o.status,
            "error": (say.recognise(o.error) or o.error) if o.error else o.error, "missing": missing(o.body), "reply_to": bool(o.in_reply_to),
            "created_at": o.created_at.isoformat() if o.created_at else None, "sent_at": o.sent_at.isoformat() if o.sent_at else None,
            "sent_from": o.sent_from, "can_edit": o.status in OPEN}


def _describe(s: Any, o: Outgoing) -> dict[str, Any]:
    out = {**as_dict(o), **review.describe(s, o)}
    if o.status == "sent" or "outcome_unknown" in out["reasons"]:
        recorded = review.latest(s, o)
        out["attachments"] = [{"name": item["name"], "there": Path(item.get("storage_key") or "").is_file()}
                              for item in recorded.items_json]
    return out


def get(outgoing_id: int) -> dict[str, Any] | None:
    from . import knowledge, mail

    with db.session() as s:
        o = s.get(Outgoing, outgoing_id)
        if o is None:
            return None
        out = _describe(s, o)
        if out["reasons"] == ["profile_changed"]:
            profile = knowledge.read()
            out["profile_review"] = {"text": profile, "digest": review.digest(profile)}
        app = s.get(Application, o.application_id) if o.application_id else None
        out["about"] = f"{app.job.company} · {app.job.title}" if app is not None and app.job is not None else ""
    out["can_send"], out["policy"] = mail.can_send(), policy()
    return out


def of_application(application_id: int) -> list[dict[str, Any]]:
    with db.session() as s:
        return [_describe(s, o) for o in s.query(Outgoing).filter_by(application_id=application_id).order_by(Outgoing.id.desc())]


def _mail_facts(s: Any, app: Application) -> list[dict]:
    from . import fact_review, material_plans

    requirements = {"channel": "mail", "direction": material_plans._direction(s, app.job)}
    return fact_review.usable(s, app.id, requirements, readonly=True)


def _reply_answers(s: Any, app: Application) -> str:
    """What the applicant answered on this application's form is their material: the reply is written with it, as it
    was before 2.2.1, so that an employer who asks again for what the form already asked is answered and the
    applicant is not asked a second time. (It was given only where a per-item grant, an approved draft and a line
    identical to a saved bullet all met - in practice never.) What they marked as not to be shown is left out."""
    draft = app.drafts[-1] if app.drafts else None
    return "\n".join(f"- {a.get('label')}: {a.get('value')}" for a in ((draft.answers or []) if draft else [])
                     if a.get("value") not in ("", None, []) and not a.get("sensitive") and not a.get("dropped"))[:6000]


def _reply_version(s: Any, todo: Todo, app: Application) -> str:
    from . import knowledge

    p = todo.payload or {}
    previous = s.get(Outgoing, p["outgoing_id"]) if p.get("outgoing_id") else None
    revision = review.latest(s, previous) if previous else None
    return review.digest([todo.status, p.get("application_id"), p.get("message_id"), p.get("outgoing_id"),
                          previous.status if previous else "", revision.id if revision else None, knowledge.read(),
                          app.drafts[-1].answers if app.drafts else [], app.job.jd_text, consents.revision("mail"),
                          [item["ref"] for item in _mail_facts(s, app)]])


def compose(application_id: int | None, *, kind: str, to: Any, subject: str, body: str, cc: Any = "", attachments: list[dict[str, str]] | None = None,
            in_reply_to: str = "", todo_id: int | None = None, title: str = "", reply_version: str = "") -> int:
    """Put a mail on record, ready to be looked at and sent. An earlier one of the same kind for the same application
    that was not sent is replaced by it. Returns its id."""
    to = _addresses(to)
    if "@" not in to:
        raise ValueError("the mail needs an address to go to")
    if not str(subject).strip() or not str(body).strip():
        raise ValueError("the mail needs a subject and a text")
    files = []
    for a in attachments or []:
        if not Path(str(a.get("path") or "")).is_file():
            raise ValueError(f"the file {a.get('name')!r} is not there")
        name = str(a["name"])
        if Path(name).name != name or not name or any(entry["name"] == name for entry in files):
            raise review.Conflict("ambiguous_attachment")
        files.append({"name": name, "path": str(a["path"])})
    with db.session() as s:
        review.writer(s)
        material_inputs.check_task(s)
        if reply_version:
            todo, app = s.get(Todo, todo_id), s.get(Application, application_id)
            if not todo or not app or reply_version != _reply_version(s, todo, app):
                raise review.Conflict("version_changed")
            if s.query(Outgoing).filter(Outgoing.application_id == application_id, Outgoing.in_reply_to == in_reply_to,
                                        Outgoing.kind == "reply", Outgoing.status.in_(("sending", "sent"))).first():
                raise review.Conflict("mail_closed")
        if application_id:
            for old in s.query(Outgoing).filter(Outgoing.application_id == application_id, Outgoing.kind == kind, Outgoing.in_reply_to == in_reply_to, Outgoing.status.in_(OPEN)):
                review.ensure_idle(s, old)
                old.status = "discarded"
                for card in s.query(Todo).filter_by(kind=KIND, ref=f"mail:{old.id}", status="open"):
                    card.status, card.done_at = "done", now()
        o = Outgoing(application_id=application_id, kind=kind, to=to, cc=_addresses(cc), subject=" ".join(str(subject).split())[:300], body=str(body).strip(),
                     attachments=files, in_reply_to=in_reply_to, status="draft", todo_id=todo_id)
        s.add(o)
        s.flush()
        oid = o.id
        review.ensure_idle(s, o)
        manifest = review.record(s, o)
        if kind == "application" and application_id:
            from . import supplements
            if sheet := supplements.pending(s, application_id):
                if sheet.phase != "queued":
                    raise review.Conflict("material_pending")
                items = [{**i, "evidence": "mail"} if i.get("choice") else i for i in sheet.items]
                supplements.update(sheet, items, "prepared", "mail")
                supplements.verify(s, s.get(Application, application_id), manifest)
        if todo_id:      # the card that asked for the reply now has one to show
            t = s.get(Todo, todo_id)
            if t is not None:
                t.payload = {**(t.payload or {}), "outgoing_id": oid}
    if not todo_id:
        notify.add_todo(KIND, title or subject, body=T("server.outbox.toSubject", p0=to, p1=subject), ref=f"mail:{oid}", payload={"outgoing_id": oid, "application_id": application_id})
    return oid


def edit(outgoing_id: int, changes: dict[str, Any], *, seen: dict | None = None) -> dict[str, Any]:
    with db.session() as s:
        review.writer(s)
        o = s.get(Outgoing, outgoing_id)
        if o is None:
            raise KeyError(outgoing_id)
        if review.request(s, f"mail:{outgoing_id}:edit", seen, changes):
            return as_dict(o)
        m = review.current(s, o)
        review.check(m, seen)
        if o.status not in OPEN:
            raise NotNow(T("server.outbox.thisEMailHas"))
        review.ensure_idle(s, o)
        material_inputs.check_task(s)
        if "profile_reviewed" in changes or "profile_digest" in changes:
            if seen is None or not changes.get("profile_digest"):
                raise review.Conflict("version_required", 428)
            if changes.get("profile_reviewed") is not True or set(changes) != {"profile_reviewed", "profile_digest"}:
                raise review.Conflict("invalid_request", 400)
            revised = review.confirm_mail_profile(s, o, m, changes["profile_digest"])
            _authorized(s, o, revised, "user")
            return _describe(s, o)
        held = bool(missing(o.body) or missing(o.subject))
        if "to" in changes:
            o.to = _addresses(changes["to"])
        if "cc" in changes:
            o.cc = _addresses(changes["cc"])
        if "subject" in changes:
            o.subject = " ".join(str(changes["subject"]).split())[:300]
        if "body" in changes:
            o.body = str(changes["body"]).strip()
        if "remove_attachment" in changes:
            o.attachments = [a for a in (o.attachments or []) if a.get("name") != changes["remove_attachment"]]
        review.record(s, o)
        out = {**as_dict(o), **review.describe(s, o)}
        # A mail that waited only for what the applicant had to fill in, filled in now: with their mail setting on
        # "auto" it goes by itself, as it would have when it was written (their edit is their word on it).
        goes = held and not (missing(o.body) or missing(o.subject)) and out["can_act"] and o.kind == "reply"
    if goes and policy() == "auto":
        from . import mail

        if mail.can_send():
            try:
                return {**send(outgoing_id, by="auto"), "sent_automatically": True}
            except Exception as e:  # noqa: BLE001 - the mail is kept; the applicant can send it themselves
                log.info("mail %s was not sent by itself after the edit (%s)", outgoing_id, type(e).__name__)
    return out


def discard(outgoing_id: int, *, seen: dict | None = None) -> None:
    with db.session() as s:
        review.writer(s)
        if review.request(s, f"mail:{outgoing_id}:discard", seen):
            return
        o = s.get(Outgoing, outgoing_id)
        if o is None:
            raise KeyError(outgoing_id)
        m = review.current(s, o)
        review.check(m, seen)
        if o.status not in OPEN:
            raise review.Conflict("mail_closed")
        review.ensure_idle(s, o)
        review.review(s, m, "rejected")
        o.status = "discarded"
    notify.close_todos(KIND, f"mail:{outgoing_id}")


def attachment(outgoing_id: int, name: str, *, seen: dict) -> bytes:
    with db.session() as s:
        o = s.get(Outgoing, outgoing_id)
        if o is None:
            raise KeyError(outgoing_id)
        m = review.current(s, o)
        review.check(m, seen)
        item = next((a for a in m.items_json if a["name"] == name), None)
        if not item:
            raise KeyError(name)
        # An unanswered send is also historical. Only allow the immutable bytes of that exact attempt.
        historical = o.status == "sent" or s.query(DeliveryAttempt).filter_by(
            outgoing_id=o.id, manifest_id=m.id, state="unknown").first() is not None
        return review.data(s, item, historical=historical)


def _authorized(s: Any, o: Outgoing, m: Any, by: str) -> None:
    from .agent import work

    if by == "auto":
        # Sent by itself while the applicant's mail setting is "auto" - an edited mail too (their edit is their
        # word on it). A revision of the setting that leaves the choice where it was takes nothing back.
        if policy() != "auto" or (o.kind == "application" and not m.input_id):
            raise review.Conflict("consent_changed")
    if o.kind == "application":
        app = s.get(Application, o.application_id) if o.application_id else None
        if not app:
            raise review.Conflict("application_closed")
        # "I send these myself" is about what goes out by itself: the applicant's own press on Send is that sending.
        # (It was refused too, and the card that asked them to send the mail could not send it.)
        if by == "auto" and work.policy(app.job.company) == "hand_over":
            raise review.Conflict("manual_only")
        if app.drafts:
            d = app.drafts[-1]
            if d.unresolved or review.conflicts(s, review.latest(s, d)):
                raise review.Conflict("facts_changed" if not d.unresolved else "unanswered")
    review.validate(s, o, m, final=True)


def send(outgoing_id: int, *, by: str = "user", seen: dict | None = None) -> dict[str, Any]:
    """Send the mail from the applicant's mailbox and record that it went: on the mail, and - for an application sent
    by e-mail - on the application, which is sent from this moment. ``by``: "user" (they pressed send) or "auto"."""
    from . import mail

    scope = f"mail:{outgoing_id}:send"
    with db.session() as s:
        review.writer(s)
        o = s.get(Outgoing, outgoing_id)
        if o is None:
            raise KeyError(outgoing_id)
        if review.request(s, scope, seen, by):
            return as_dict(o)
        m = review.current(s, o)
        review.check(m, seen)
        if o.status == "sent":
            return as_dict(o)
        if o.status == "unknown":
            review.ensure_idle(s, o)
        if o.status not in OPEN:
            raise NotNow(T("server.outbox.thisEMailWas"))
        if "@" not in o.to or not o.subject or not o.body:
            raise NotNow(T("server.outbox.theEMailStill"))
        if missing(o.body) or missing(o.subject):
            raise NotNow(T("server.outbox.theTextStillHas"))
        review.ensure_idle(s, o)
        gone = [item["name"] for item in m.items_json if not item.get("version_id") and not Path(item["source"]).is_file()]
        if gone:
            raise NotNow(T("server.outbox.theAttachmentIsGone", p0='、'.join(gone)))
        _authorized(s, o, m, by)
        review.review(s, m, "approved", actor=by)
        attachments = [{"name": a["name"], "path": a["storage_key"], "data": review.data(s, a)} for a in m.items_json]
        attempt_id = review.reserve(s, m, "mail")
        o.status = "sending"      # (set before the mailbox is asked: a mail is not sent twice by two presses)
        what = {"to": o.to, "cc": o.cc, "subject": o.subject, "body": o.body, "attachments": attachments, "in_reply_to": o.in_reply_to}
        kind, app_id, todo_id = o.kind, o.application_id, o.todo_id
        if seen:
            receipt = s.query(RequestReceipt).filter_by(scope=scope, request_id=seen["request_id"]).one()
            receipt.status, receipt.result_ref = "sending", str(attempt_id)

    transport_started = False

    def before_send() -> None:
        nonlocal transport_started
        with db.session() as current:
            row = current.get(Outgoing, outgoing_id)
            if row.status != "sending":
                raise review.Conflict("mail_closed")
            _authorized(current, row, m, by)
        transport_started = True

    try:
        got = mail.send_message(**what, before_send=before_send)
        if not str(got.get("id") or "").strip():
            raise review.Conflict("outcome_unknown")
    except Exception as e:  # noqa: BLE001 - a transport failure can mean only the confirmation was lost
        # A failed lookup after a dropped send can itself be a credentials error. Only an explicit
        # preparation failure before the transport boundary proves that nothing was delivered.
        unknown = (transport_started or not isinstance(e, (mail.MailNotConfigured, mail.MailPreparationFailed, review.Conflict))
                   or getattr(e, "reason", "") == "outcome_unknown")
        error = e.__cause__ if isinstance(e, mail.MailPreparationFailed) else e
        with db.session() as s:
            review.writer(s)
            review.finish(s, attempt_id, "unknown" if unknown else "not_sent")
            if seen:
                receipt = s.query(RequestReceipt).filter_by(scope=scope, request_id=seen["request_id"]).one()
                receipt.status = "outcome_unknown" if unknown else "not_sent"
            if unknown and kind == "application" and app_id:
                lifecycle.move(s.get(Application, app_id), UNKNOWN, source="run")
            o = s.get(Outgoing, outgoing_id)
            # (what the applicant is told is the program's own sentence; the error as it was is in the log)
            o.status, o.error = "failed", (str(e)[:300] if isinstance(e, mail.MailNotConfigured)
                                           else T("server.outbox.theConnectionToThe") if mail._dropped(error)
                                           else T("server.outbox.theMailboxDidNot"))
            message = o.error
        if not unknown and isinstance(e, (mail.MailNotConfigured, mail.MailPreparationFailed)):
            raise NotNow(message) from e
        if unknown and (seen or by == "auto"):
            raise review.Conflict("outcome_unknown") from e
        log.warning("mail %s could not be confirmed (%s)", outgoing_id, type(e).__name__)
        raise
    with db.session() as s:
        review.writer(s)
        review.finish(s, attempt_id, "sent", f"outgoing:{outgoing_id}")
        if seen:
            s.query(RequestReceipt).filter_by(scope=scope, request_id=seen["request_id"]).one().status = "done"
        o = s.get(Outgoing, outgoing_id)
        o.status, o.error, o.sent_at, o.message_id, o.thread_id, o.sent_from, o.sent_by = "sent", "", now(), got.get("id", ""), got.get("thread_id", ""), got.get("from", ""), by
        sent = as_dict(o)
        names = [a["name"] for a in (o.attachments or [])]
        words = f"E-mail sent from {got.get('from') or 'the applicant mailbox'} to {what['to']} - subject: {what['subject']}" + (f" - attached: {', '.join(names)}" if names else "")
        if kind == "application" and app_id:
            title = ""
            app = s.get(Application, app_id)
            if app is not None:
                title = f"{app.job.company} · {app.job.title}" if app.job is not None else ""
                lifecycle.move(app, "submitted", source="run", at=now(), evidence={"text": words, "ties_to_posting": what["subject"], "read_by": "mailbox",
                                                                                   "mail": {"outgoing_id": outgoing_id, "message_id": got.get("id", ""), "thread_id": got.get("thread_id", "")}})
                app.last_event, app.auto_approved = "", int(by == "auto")
    notify.close_todos(KIND, f"mail:{outgoing_id}")
    if kind == "application" and app_id:
        from .agent import work

        work._sent(app_id, title, {"words": words}, by == "auto")
    elif todo_id:      # a reply: what the employer asked for has been answered
        with db.session() as s:
            t = s.get(Todo, todo_id)
            if t is not None and t.status == "open":
                t.status, t.done_at = "done", now()
    return sent


# --- a reply to what an employer's mail asks -------------------------------------------------------------------------
REPLY_SYSTEM = """You write a reply e-mail for a job applicant, to a mail an employer sent them about one of their
applications. You are given the employer's mail, what the program knows about the applicant, and the posting.

- Answer what the mail asks, each point, in the order it asks. Short, plain, courteous; the applicant's own voice
  (first person); the language of the employer's mail. No subject line in the text, no placeholders for a signature:
  sign with the applicant's name as their profile gives it.
- Every fact about the applicant comes from what you were given. Where the mail asks something you were not given -
  an eligibility, a date, a yes or no - do not guess and do not word around it: write, at that place,
  [[what the applicant has to say here, as a question to them in their own language]], and list the same question in
  `missing`. A sensible reading of what you were given is not guessing (a profile that says they study in a co-op
  programme answers "are you enrolled in a co-op programme").
- Do not promise, accept, decline or reschedule anything the applicant has not said."""

REPLY_SCHEMA = {"type": "object", "properties": {"subject": {"type": "string"}, "body": {"type": "string"}, "missing": {"type": "array", "items": {"type": "string"}}},
                "required": ["subject", "body", "missing"], "additionalProperties": False}


def draft_reply(todo_id: int, *, task_payload: dict | None = None) -> dict[str, Any]:
    """Write the reply to the mail a card is about, and put it on record for the applicant to look at (or send it,
    when they have set so and nothing is missing from it)."""
    from . import llm, mail
    from .agent import brief

    from . import material_migration

    # Replies the version before was sending when it stopped (the upgrade's record): whether they went is not known.
    interrupted = set((db.get_setting(material_migration.GUARD) or {}).get("interrupted_mail") or [])
    with db.session() as s:
        t = s.get(Todo, todo_id)
        if t is None or t.status != "open":
            return {"skipped": "the card is closed"}
        p = dict(t.payload or {})
        app = s.get(Application, int(p.get("application_id") or 0))
        if app is None or not p.get("message_id"):
            return {"skipped": "the card names no mail"}
        for prior in s.query(Outgoing).filter_by(application_id=app.id, kind="reply", in_reply_to=str(p["message_id"])):
            if prior.status == "sent":
                return {"skipped": "mail_closed"}
            if prior.status == "failed" and prior.id in interrupted:
                # The task that was sending it is taken up again after the upgrade; it does not write and send the
                # reply a second time. The mail stays on record, saying to look in the Sent folder: sending it again
                # (or discarding it) is the applicant's.
                return {"skipped": "outcome_unknown"}
            review.ensure_idle(s, prior)
        version = _reply_version(s, t, app)
        job = app.job
        about = f"Employer: {job.company}\nRole: {job.title}\n\n{(job.jd_text or '')[:6000]}" if job is not None else ""
        app_id = app.id
    original = mail.original(str(p["message_id"]))
    if original is None:
        return {"skipped": "the mail cannot be read from this mailbox"}
    applicant = brief.applicant_on_file("email", job_id=job.id, include_documents=False)
    with db.session() as s:
        material_inputs.check_task(s)
        app, todo = s.get(Application, app_id), s.get(Todo, todo_id)
        if not todo or not app or _reply_version(s, todo, app) != version:
            raise review.Conflict("version_changed")
        said = _reply_answers(s, app)
    prompt = "\n\n".join(x for x in (
        "# The employer's mail\nFrom: " + original["from"] + "\nSubject: " + original["subject"] + "\n\n" + original["body"][:12000],
        "# The applicant\n" + applicant.profile,
        ("# Their résumé\n" + applicant.resume[:8000]) if applicant.resume else "",
        ("# What they answered on this application's form\n" + said) if said else "",
        ("# The posting\n" + about) if about else "",
    ) if x)
    out = llm.json(prompt, REPLY_SCHEMA, system=REPLY_SYSTEM, max_tokens=4000)
    body = str(out.get("body") or "").strip()
    for q in out.get("missing") or []:      # (said in `missing` and not marked in the text: marked, so that it cannot be sent unanswered)
        if str(q).strip() and str(q).strip() not in " ".join(missing(body)):
            body += f"\n\n{MISSING[0]}{str(q).strip()}{MISSING[1]}"
    subject = original["subject"] if original["subject"].lower().startswith("re:") else "Re: " + original["subject"]
    oid = compose(app_id, kind="reply", to=original["reply_to"] or original["from"], subject=subject, body=body,
                  in_reply_to=str(p["message_id"]), todo_id=todo_id, reply_version=version)
    # (the mail setting as it is now decides: a revision of it that left "auto" where it was takes nothing back)
    if policy() == "auto" and not missing(body) and mail.can_send():
        send(oid, by="auto")
        return {"outgoing_id": oid, "sent": True}
    return {"outgoing_id": oid, "sent": False, "missing": len(missing(body))}
