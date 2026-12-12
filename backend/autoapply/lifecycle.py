"""What follows from an application having been sent.

An application reaches "sent" by many roads: the program submits it, the user submits it in the program's window or on
the employer's site, the site says an application already exists, a confirmation arrives by mail. Whichever road it was,
the same things are true afterwards: nothing is left for the applicant to do about it, its drafts are no longer waiting,
and no task should work on its form again. ``settle`` makes that so; the database session calls it whenever an
application's status changes to a sent one, so no road can forget it.
"""
from __future__ import annotations

from .say import say as T

import logging
import re
from datetime import datetime
from typing import Any

from . import db
from .models import RANK, SENT, UNKNOWN, Application, Draft, Task, Todo, now

log = logging.getLogger("autoapply.lifecycle")

LABEL = {"submitted": T("server.lifecycle.submitted"), "confirmed": T("server.lifecycle.receiptConfirmed"), "assessment": T("server.lifecycle.assessment"), "interview": T("server.lifecycle.interviewing"), "offer": T("server.lifecycle.offerReceived"), "rejected": T("server.lifecycle.rejected")}
# cards that ask the applicant to do something for this application; a card about a driver, a setting or a mail is not one
CARDS = ("failed", "submit", "answer", "takeover", "login", "blocked", "captcha")
WORK = ("apply", "tailor", "recon", "scout", "execute", "revise", "reanswer")     # tasks that work an application (the last five: the kinds of earlier versions, in the history)


def move(app: Any, to: str, *, source: str, evidence: dict[str, Any] | None = None, at: datetime | None = None, back: bool = False, note: str = "",
         not_sent: bool = False) -> bool:
    """Put an application at ``to``. The one way an application's status is written.

    ``app``: the application (in the caller's session) or its id. ``source``: who says so - "run" (the program filled
    or submitted), "mail", "site" (the employer's site shows it), "user", "draft" (preparing it), "resume", "recover".
    Returns whether the application is at ``to`` afterwards. It is not when it has gone out and ``to`` would take it
    back (models: the rule is kept at the attribute): the caller's news is old, and what it says about the present -
    "failed", "being read" - is not said.

    ``evidence`` is added to what is there, never put in its place - also when the status was kept: what a run saw on
    the page is worth keeping even if a mail got there first. ``at``: when it was sent, used when it becomes a sent
    application and no date is known yet. ``back``: the two cases that may take a sent application back - the applicant
    correcting the record, and a mail calling off the stage it stands at. ``not_sent``: the applicant's word that a
    submission whose outcome was not known did not go through - the one thing, besides their correcting the record,
    that takes such an application anywhere but on to a sent stage."""
    if not isinstance(app, Application):
        with db.session() as s:
            a = s.get(Application, int(app))
            return a is not None and move(a, to, source=source, evidence=evidence, at=at, back=back, note=note, not_sent=not_sent)
    was = app.status
    if to != was:
        app.__dict__["_moving"] = {"source": source, "back": back, "not_sent": not_sent}
        try:
            app.status = to
        finally:
            app.__dict__.pop("_moving", None)
        if app.status != was:
            app.__dict__["_moved_by"] = source       # kept with the change (db: the history of an application's status)
            app.__dict__["_moved_note"] = note[:300]
    if evidence:
        add_evidence(app, evidence)
    if app.status == to and to in SENT and was not in SENT and at is not None and app.submitted_at is None:
        app.submitted_at = at
    return app.status == to


def add_evidence(app: Application, more: dict[str, Any]) -> None:
    """Add to what shows an application was sent. What a page showed (text, url, screenshot) is the latest page's; the
    mails about it are all kept (``mail_ids``; ``mail_id`` stays the latest, for what reads one); nothing else that is
    there is dropped."""
    ev = dict(app.evidence or {})
    mid = more.get("mail_id")
    if mid:
        ids = list(ev.get("mail_ids") or ([ev["mail_id"]] if ev.get("mail_id") else []))
        if mid not in ids:
            ids.append(mid)
        ev["mail_ids"] = ids
    ev.update({k: v for k, v in more.items() if v not in (None, "")})
    app.evidence = ev


def is_sent(app: Application | None) -> bool:
    return app is not None and app.status in SENT


def closed_to_work(app: Application | None) -> str:
    """Why nothing is to read, draft or fill for this application any more ('' when there is): it has gone out, or
    Submit was pressed and whether it went out is not known yet. Said in the applicant's words."""
    if app is None:
        return ""
    if app.recruitment_end == "closed":
        return T("server.lifecycle.youDecidedNotTo")
    if app.status in SENT:
        return T("server.lifecycle.thisApplicationIsAlready", p0=LABEL.get(app.status, app.status))
    if app.status == UNKNOWN:
        return T("server.lifecycle.submitWasPressedOn")
    if app.status == "withdrawn":
        return T("server.lifecycle.youDecidedNotTo")
    return ""


def withdraw(application_id: int) -> dict[str, int]:
    """The applicant decided not to apply (recorded by hand, "not applying" on the draft, on the posting, on a batch of
    postings): what was on its way stops. The work on its form that waits in the queue is called off, the cards that
    ask for something are closed, and a draft that was approved or waits for approval is closed - a task that was
    queued before the decision used to fill the form in and submit it all the same."""
    closed = {"todos": 0, "tasks": 0, "drafts": 0}
    with db.session() as s:
        a = s.get(Application, application_id)
        if a is None or a.status != "withdrawn":
            return closed
        from . import reminders

        reminders.stop_recruitment(s, a.id)
        closed.update(_close_waiting(s, a))
        for d in a.drafts:
            if d.review_status in ("pending", "approved"):
                d.review_status = "closed"
                closed["drafts"] += 1
    if any(closed.values()):
        log.info("application %s was withdrawn: closed %s", application_id, closed)
    return closed


class RecruitmentRunActive(ValueError):
    """Recruitment closure must wait for the application run to stop."""


def end_recruitment(s: Any, a: Application) -> None:
    """Stop actions and queued work after an explicit recruitment closure."""
    from . import reminders

    refs, _, _ = _refs(a)
    if any(t.ref.split(":manual")[0] in refs for t in s.query(Task).filter(Task.kind.in_(WORK), Task.status == "running")):
        raise RecruitmentRunActive
    reminders.stop_recruitment(s, a.id)
    _close_waiting(s, a)
    for draft in a.drafts:
        if draft.review_status in ("pending", "approved"):
            draft.review_status = "closed"


def not_applying(job: Any, *, source: str = "user") -> bool:
    """Mark a posting as one the applicant is not applying for. If something is under way for it - a draft, an approved
    draft with its filling queued - that is withdrawn with it (``withdraw``, through the status change). Returns False,
    and changes nothing, when the application has gone out or its outcome is not known: that is not undone by a tick
    in a list."""
    a = job.application
    if a is not None and (a.status in SENT or a.status == UNKNOWN):
        return False
    job.status = "skipped"
    if a is not None and a.status != "withdrawn":
        move(a, "withdrawn", source=source)
        a.last_event = T("server.lifecycle.youMarkedThisPosting")
    put_away_files(job)
    return True


def put_away_files(job: Any, *, back: bool = False) -> int:
    """The files written for a posting that is not applied for are archived with it (a cover letter, a tailored résumé,
    what the agent put together): nothing was sent, and they are not in the way of what is being prepared. They are
    kept, not deleted. ``back``: the posting is taken up again - what was put away for this reason is brought back (a
    file the applicant archived themselves stays where they put it). Returns how many files moved."""
    from sqlalchemy.orm import object_session

    from . import materials
    from .models import Document

    s = object_session(job)
    if s is None:
        with db.session() as s2:
            return put_away_files(s2.get(type(job), job.id), back=back)
    moved = 0
    for d in s.query(Document).filter(Document.job_id == job.id, Document.kind.in_(materials.GENERATED)):
        meta = dict(d.meta or {})
        if back and meta.get("archived") and meta.get("archived_by") == "not_applying":
            meta.pop("archived_by", None)
            d.meta = {**meta, "archived": False}
            moved += 1
        elif not back and not meta.get("archived"):
            d.meta = {**meta, "archived": True, "archived_by": "not_applying"}
            moved += 1
    return moved


def _refs(a: Application) -> tuple[set[str], list[int], set[str]]:
    """What the cards and tasks of an application are filed under: (refs, its drafts, the posting's addresses)."""
    job = a.job
    draft_ids = [d.id for d in a.drafts]
    refs = {f"application:{a.id}", *(f"draft:{i}" for i in draft_ids)} | ({f"job:{job.id}"} if job is not None else set())
    return refs, draft_ids, ({job.apply_url} if job is not None and job.apply_url else set())


def _close_waiting(s: Any, a: Application, *, but: tuple[str, ...] = ()) -> dict[str, int]:
    """Close the cards that ask the applicant to do something for this application, and the work on its form that has
    not begun. (``but``: kinds of card that stay.)"""
    closed = {"todos": 0, "tasks": 0}
    refs, draft_ids, urls = _refs(a)
    for t in s.query(Todo).filter_by(status="open"):
        p = t.payload or {}
        # cards filed under the site (a sign-in for this posting) carry the posting's address or its draft
        mine = t.ref in refs or p.get("application_id") == a.id or p.get("draft_id") in draft_ids or (p.get("job_url") in urls if urls else False)
        if mine and t.kind in CARDS and t.kind not in but:
            t.status, t.done_at = "done", now()
            closed["todos"] += 1
    for t in s.query(Task).filter(Task.kind.in_(WORK), Task.status.in_(("queued", "waiting_human", "held"))):      # (held: put aside by the applicant - tasks.hold)
        if t.ref.split(":manual")[0] in refs:
            t.status = "cancelled"
            closed["tasks"] += 1
    return closed


def furthest(a: str, b: str) -> str:
    """The stage that is further along of two (a stage that is not a sent one is before all that are)."""
    return a if RANK.get(a, 0) >= RANK.get(b, 0) else b


def settle(application_id: int) -> dict[str, int]:
    """Close what waited on an application that has been sent: its cards, its unapproved drafts, its queued work."""
    closed = {"todos": 0, "drafts": 0, "tasks": 0}
    with db.session() as s:
        a = s.get(Application, application_id)
        if a is None or a.status not in SENT:
            return closed
        from . import verification_recovery
        verification_recovery.clear(s, a)
        job = a.job
        # (When it was sent is set by whoever knows - the run that submitted, the mail that confirmed. An application that
        # was sent at an unknown time keeps no date: giving it "now" once dated 59 old applications to one afternoon.)
        if job is not None and job.status not in ("applied", "closed"):
            job.status = "applied"
        if a.status == "rejected":
            from . import reminders

            reminders.stop_recruitment(s, a.id)
        closed.update(_close_waiting(s, a))
        for d in a.drafts:
            if d.review_status == "pending":      # nothing is left to approve
                d.review_status = "closed"
                closed["drafts"] += 1
    if any(closed.values()):
        log.info("application %s is sent: closed %s", application_id, closed)
    return closed


APPLIED_BEFORE = T("server.lifecycle.theEmployersSiteShows")
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def applied_on(text: str) -> datetime | None:
    """The date in what the site said ("You applied on Nov 3, 2026"), if it gives one that can be a date of applying."""
    text = text or ""
    dates: list[tuple[int, tuple[int, int, int]]] = []       # (where it stands in the text, year-month-day)
    for m in re.finditer(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b", text):
        dates.append((m.start(), (int(m[1]), int(m[2]), int(m[3]))))
    for m in re.finditer(r"\b([A-Za-z]{3})[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?,? (20\d\d)\b", text):
        dates.append((m.start(), (int(m[3]), _MONTHS.get(m[1].lower(), 0), int(m[2]))))
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)? ([A-Za-z]{3})[a-z]*\.?,? (20\d\d)\b", text):
        dates.append((m.start(), (int(m[3]), _MONTHS.get(m[2].lower(), 0), int(m[1]))))
    for at, found in sorted(dates):
        # only a date the text ties to applying: "applied on ...", "submitted: ...". A deadline or a posting date next to
        # "you have already applied" is not when the application was sent.
        lead = text[max(0, at - 40):at]
        tied = re.search(r"(applied|submitted|received|申请于|提交于)[^.;\n]*$", lead, re.I)
        if not tied or re.search(r"deadline|closes?|closing|posted|due|expires?|until|截止", lead[tied.start():], re.I):
            continue
        try:
            day = datetime(*found)
        except ValueError:
            continue
        if day <= now().replace(tzinfo=None):
            return day
    return None


def applied_before(application_id: int, seen: Any = None) -> None:
    """The employer's site shows this posting as applied for already, and the program met that before it had a form to
    fill (while reading it). The application is a sent one: recorded with what the site showed, and what waited on it is
    closed (settle, through the status change). When it was sent is only set if the site said so."""
    from . import messages, notify

    seen = {"text": "The site shows this job as already applied.", **(seen if isinstance(seen, dict) else {}), "already_applied": "yes"}
    with db.session() as s:
        a = s.get(Application, application_id)
        if a is None:
            return
        title = f"{a.job.company} · {a.job.title}" if a.job is not None else ""
        if a.status not in SENT:
            move(a, "submitted", source="site", evidence=seen)
            a.detail = f"the site shows it as applied (seen {now().date().isoformat()})"
            if a.submitted_at is None:
                a.submitted_at = applied_on(seen["text"])
        a.last_event = APPLIED_BEFORE
    notify.send("task_result", messages.submitted(title, evidence=seen["text"], note="already applied"), ref=f"application:{application_id}")


def outcome_unknown(application_id: int, title: str, said: str, *, draft_id: int | None = None, source: str = "run") -> None:
    """Submit was pressed - by the program, by the applicant in their window, or by something that should not have - and
    nothing says the application was received. Put it there, say so in one card, and look for the confirmation mail as
    after any submission. (An application that has meanwhile gone out stays where it is.)"""
    from . import messages, notify, tasks

    with db.session() as s:
        a = s.get(Application, application_id)
        if a is None or a.status in SENT:
            return
        if move(a, UNKNOWN, source=source):
            a.last_event = said[:500]
        # Nothing is to be read or filled for it until the outcome is known: the cards that offered to ("try again",
        # "sign in and go on", "answer this") and the work that waited in the queue are closed, as for one that went out.
        # The drafts stay - if it turns out not to have been sent, they are what is filled in again.
        _close_waiting(s, a)
    notify.add_todo("submit", T("server.lifecycle.outcomeOfTheSubmission", p0=title), body=T("server.lifecycle.ifItWentThrough", p0=said)[:500],
                    ref=f"application:{application_id}", payload={"draft_id": draft_id, "application_id": application_id},
                    push=not db.get_setting("notify.task_result"))
    from . import mail as _mail

    _mail.watch_for_confirmation(application_id)      # (the confirmation e-mail turns "submitted" into "confirmed")
    notify.send("task_result", messages.submit_unknown(title, said=said), ref=f"application:{application_id}")


def unknown_from_before() -> list[int]:
    """Runs of earlier versions that pressed Submit and saw no confirmation were filed as failed, with a card that offered
    to fill the form in again. They are what they are: submissions whose outcome is not known. Returns the applications."""
    from . import notify

    found: dict[int, tuple[int, int | None, str]] = {}
    with db.session() as s:
        for t in s.query(Todo).filter(Todo.status == "open", Todo.kind.in_(("failed", "submit"))):
            p = t.payload or {}
            if not (p.get("maybe_submitted") or "no confirmation after submit" in (t.body or "")):
                continue
            d = s.get(Draft, int(p["draft_id"])) if p.get("draft_id") else None
            a = s.get(Application, int(p["application_id"])) if p.get("application_id") else (d.application if d is not None else None)
            if a is None or a.status in SENT or a.status not in ("failed", "ready_to_submit"):
                continue
            job = a.job
            found[a.id] = (t.id, d.id if d is not None else None, f"{job.company} · {job.title}" if job is not None else "")
            t.status, t.done_at = "done", now()
            if move(a, UNKNOWN, source="recover"):
                a.last_event = T("server.lifecycle.submitWasPressedAnd")
                _close_waiting(s, a)
    for app_id, (_, draft_id, title) in found.items():
        notify.add_todo("submit", T("server.lifecycle.outcomeOfTheSubmission", p0=title), ref=f"application:{app_id}", payload={"draft_id": draft_id, "application_id": app_id},
                        body=T("server.lifecycle.submitWasPressedAnd2"), push=False)
    return sorted(found)


def settle_all() -> int:
    """At start: applications that were sent before this rule existed (or while the program was not running)."""
    with db.session() as s:
        ids = [a.id for a in s.query(Application).filter(Application.status.in_(SENT))]
    return sum(1 for i in ids if any(settle(i).values()))
