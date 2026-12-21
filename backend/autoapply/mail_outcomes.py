"""Evidence and scope of recruiting decisions. Only round decisions need a round."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import timezone

from . import lifecycle, mail_cases
from .mail_identity import hiring_terms
from .models import Application, ApplicationEvent, MailEvent, RecruitmentRound
from .say import say as T

VERSION = 1


# Keep the original words for display. Compare only after normalising typography and whitespace.
def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().replace("’", "'").split())


def qualified_titles(names: list[str], text: str) -> list[str]:
    """Retain a qualifier written next to a title even when extraction returned only the base name."""
    source = normalized(text)
    titles = set()
    for name in names:
        if not isinstance(name, str) or not name.strip():
            continue
        pattern = re.escape(normalized(name)) + r"\s*(?:\([^()]{1,80}\)|\[[^\[\]]{1,80}\])"
        titles.update(match[0] for match in re.finditer(pattern, source))
    return sorted(titles)


def is_result(mail: MailEvent) -> bool:
    return mail.category == "rejection" or (mail.recruitment_signal or {}).get("kind") == "outcome"


def can_reassign_to_round(mail: MailEvent) -> bool:
    if not is_result(mail):
        return True
    signal = mail.recruitment_signal or {}
    if signal.get("disposition") not in {"applied", "associated"}:
        return False
    # Older round results only stored the outcome and its quote. Recover scope without changing history.
    if not signal.get("scope"):
        signal = prepare(mail)
    return signal.get("scope") == "round" and not signal.get("outcome_issue")


def result_label(mail: MailEvent):
    if not is_result(mail):
        return None
    signal = mail.recruitment_signal or {}
    if signal.get("disposition") == "review":
        return T("server.recruitment.resultReview")
    if signal.get("disposition") == "ignored":
        return T("server.recruitment.resultIgnored")
    if signal.get("disposition") == "stale":
        return T("server.recruitment.resultHistorical")
    if signal.get("scope") == "round":
        return T("server.recruitment.roundResult")
    return None


def prepare(mail: MailEvent, original: str | None = None) -> dict:
    """Old summaries are translations. Only a verified quotation or a fresh original can supply evidence."""
    signal = dict(mail.recruitment_signal or {})
    if original is None and signal.get("outcome_version") == VERSION:
        return signal
    quote = signal.get("evidence") or ""
    if original is None and not quote:
        fields = {"kind": "outcome", "scope": "unknown", "result": "unclear", "basis": "missing", "outcome_version": VERSION,
                  "outcome_issue": "insufficient_evidence", "evidence": ""}
    else:
        from .mail_recruitment import extract_result

        fields = extract_result({"category": mail.category, "recruitment": signal, "facts": mail.facts},
                                mail.subject if original is not None else "", original if original is not None else quote)
        if original is None:
            fields["basis"] = "stored_quote"
            if len(quote) >= 300:  # The legacy extractor cut quotations at 300 characters.
                fields["outcome_issue"] = "incomplete_quote"
    return {"round_type": "", "disposition": "unplaced", **signal, **fields}


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _attributed(app: Application, mail: MailEvent, signal: dict) -> bool:
    """Reject contradictory roles before trusting either an application key or a round's identity."""
    placement = mail.placement or {}
    candidates = placement.get("candidates", [])
    titles = [t for t in [signal.get("job_title"), *(mail.facts or {}).get("job_titles", [])] if t]
    job = normalized(app.job.title)
    subject = normalized(mail.subject or "")
    # A legacy quote may still have its original subject, even without a body on file.
    titles.extend(signal.get("qualified_titles") or qualified_titles(titles, subject))
    for title in titles:
        if not mail_cases.compatible_titles(title, job):
            return False
        if hiring_terms(title) and hiring_terms(job) and hiring_terms(title) != hiring_terms(job):
            return False
        # The association search tokenises punctuation. Keep technical language variants distinct.
        if set(re.findall(r"\b\w+(?:\+\+|#)", normalized(title))) != set(re.findall(r"\b\w+(?:\+\+|#)", job)):
            return False
    if mail.linked_by != "user" and placement.get("application_id") != mail.application_id:
        return False
    for key in ("identifier", "title"):
        matches = {c["application_id"] for c in candidates if key in c["reasons"]}
        if matches:
            if matches != {mail.application_id}:
                return False
            # The case index also suggests a title when only its unqualified base occurs.
            return key == "identifier" or bool(titles) or bool(job and job in subject) or mail.linked_by == "user"
    if mail.linked_by == "user":
        return True
    if signal.get("scope") == "round":
        # The round matcher can still verify the original invitation's thread or provider identifier.
        return True
    if {c["application_id"] for c in candidates} == {mail.application_id}:
        # The mail names no posting, and there is one application it can be about: the employer's only one, or the
        # one whose conversation it is in. That is the application it is about - as it was before a decision needed
        # evidence of which posting. (Every "we will not proceed with your application" that left the title out
        # stayed "submitted", with no word to the applicant; a title that contradicts the posting is refused above.)
        return True
    title = normalized(signal.get("job_title") or "")
    return bool(placement.get("how") == "case_model" and title and title in normalized(placement.get("evidence") or "")
                and re.sub(r"\W+", " ", title) == re.sub(r"\W+", " ", job))


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str = ""


ACTIVE = {"submitted", "confirmed", "assessment", "interview"}


def eligible(app: Application) -> bool:
    return app.status in ACTIVE and not app.recruitment_end and not app.archived_at


def can_confirm(app: Application, mail: MailEvent, signal: dict) -> bool:
    return (eligible(app) and not signal.get("multiple_applications")
            and signal.get("scope") not in {"round", "posting"}
            and (mail.category == "rejection" or signal.get("scope") == "application"))


def evaluate(s, app: Application, mail: MailEvent, signal: dict, *, manual=False) -> Decision:
    """Read-only. The transaction that applies a decision must re-evaluate it under the write lock."""
    if mail.application_id != app.id or signal.get("multiple_applications"):
        return Decision("review", "ambiguous_application")
    if manual:
        return Decision("applied") if can_confirm(app, mail, signal) else Decision("review", "application_conflict")
    if signal.get("outcome_issue"):
        return Decision("review", signal["outcome_issue"])
    facts = mail.facts or {}
    titles = {normalized(t) for t in facts.get("job_titles", [])}
    if signal.get("previous_status") or signal.get("source") == "user" or len(titles) > 1 or not _attributed(app, mail, signal):
        return Decision("review", "ambiguous_application")
    if signal.get("scope") == "round":
        return Decision("round")
    if signal.get("scope") != "application" or not signal.get("evidence"):
        return Decision("review", "unclear_scope")
    if signal.get("via_party") or facts.get("sender_role") in {"vendor", "unrelated"} or mail.event == "cancelled":
        return Decision("review", "decision_conflict")
    if app.status == "rejected":
        return Decision("associated", "already_rejected")
    if not eligible(app):
        return Decision("review", "application_conflict")
    if not mail.received_at:
        return Decision("review", "uncertain_chronology")
    at = _utc(mail.received_at)
    if app.submitted_at and _utc(app.submitted_at) > at:
        return Decision("review", "before_submission")
    if not app.submitted_at and _utc(app.created_at) > at:
        return Decision("review", "uncertain_chronology")
    # A read-back can put a month of decisions on file today. Compare source times, not ingestion times.
    other = s.query(MailEvent).filter(MailEvent.application_id == app.id, MailEvent.id != mail.id)
    for event in other:
        prior = event.recruitment_signal or {}
        if prior.get("disposition") in {"ignored", "stale", "associated"} or event.category == "other" and not prior:
            continue
        if event.category == "rejection" and prior.get("scope") != "round":
            continue
        if not event.received_at or _utc(event.received_at) == at:
            return Decision("review", "uncertain_chronology")
        if _utc(event.received_at) > at:
            return Decision("stale", "newer_fact") if prior.get("disposition") != "review" else Decision("review", "decision_conflict")
    for change in s.query(ApplicationEvent).filter_by(application_id=app.id):
        if change.source == "mail" or _utc(change.at) < at:
            continue
        # The applicant's own later change of the status is theirs to weigh; a later step of the program's own
        # (settling a submission, a site read) is not a reason to hold the decision. Later progress makes it history.
        if change.source == "user":
            return Decision("review", "manual_conflict")
        if change.new in {"assessment", "interview", "offer"}:
            return Decision("stale", "newer_fact")
    for row in s.query(RecruitmentRound).filter_by(application_id=app.id):
        if row.user_edited_at and _utc(row.user_edited_at) >= at:
            return Decision("review", "manual_conflict")
    return Decision("applied")


def revision(s, app: Application, mail: MailEvent) -> str:
    """An opaque review token. Recheck relevant records even if the application's status did not move."""
    from sqlalchemy import func

    events = s.query(func.max(ApplicationEvent.id)).filter_by(application_id=app.id).scalar()
    messages = s.query(MailEvent.id).filter_by(application_id=app.id).order_by(MailEvent.id).all()
    rounds = s.query(RecruitmentRound.id, RecruitmentRound.revision).filter_by(application_id=app.id).order_by(RecruitmentRound.id).all()
    signal = dict(mail.recruitment_signal or {})
    signal.pop("applied_revision", None)
    state = (app.id, app.status, _utc(app.updated_at), app.recruitment_end, app.job.title, app.job.location,
             mail.id, mail.application_id, mail.received_at and _utc(mail.received_at), mail.message_id,
             mail.category, mail.linked_by, mail.placement, mail.facts, signal, events, messages, rounds)
    return hashlib.sha256(repr(state).encode()).hexdigest()[:24]


def review_fields(s, app: Application, mail: MailEvent) -> dict:
    """The mail tab and the resolution form must explain the same current doubt, including for old mail."""
    result = prepare(mail)
    choice = evaluate(s, app, mail, result)
    reason = choice.reason or ("confirm_rejection" if choice.action == "applied" else result.get("reason"))
    if reason == "insufficient_evidence":
        reason = "unverified_quote"
    return dict(scope=result["scope"], outcome=result.get("outcome") if choice.action == "round" else "", evidence=result.get("evidence"),
                can_reject=can_confirm(app, mail, result), revision=revision(s, app, mail), reason=reason)


def reject(s, app: Application, mail: MailEvent, signal: dict, *, source: str) -> None:
    """Record the decision and the source together. A rejection never supplies proof or a date of submission."""
    old = app.status
    lifecycle.move(app, "rejected", source=source)
    app.last_event = f"rejection: {mail.summary or signal.get('evidence') or ''}"[:500]
    mail.round_id = None
    mail.category = "rejection"
    mail.recruitment_signal = {**signal, "scope": "application", "result": "rejected", "disposition": "applied", "reason": "",
                               "source": source, "previous_status": old}
    s.flush()
    mail.recruitment_signal = {**mail.recruitment_signal, "applied_revision": revision(s, app, mail)}


def correction(s, app: Application, mail: MailEvent) -> dict | None:
    signal = mail.recruitment_signal or {}
    if app.status != "rejected" or signal.get("previous_status") not in ACTIVE or signal.get("disposition") != "applied":
        return None
    if signal.get("applied_revision") == revision(s, app, mail):
        return {"id": mail.id, "revision": signal["applied_revision"], "previous_status": signal["previous_status"]}
    return None


def _closed_at(s, app: Application):
    from .models import ApplicationEvent

    row = s.query(ApplicationEvent).filter_by(application_id=app.id, new="rejected").order_by(ApplicationEvent.id.desc()).first()
    return row.at if row is not None else None


def restore(s, app: Application, since) -> None:
    """What closing the application stopped comes back when the rejection is undone (lifecycle.settle ->
    reminders.stop_recruitment): its reminders and calendar entries, and the automatic research of its rounds. Only
    what was stopped at or after the rejection, and not what ended by itself (a cancelled or finished event)."""
    from datetime import timedelta

    from .models import PrepSession, Task, Todo
    from .reminders import KIND

    since = _utc(since) - timedelta(seconds=1)
    rounds = {rid for (rid,) in s.query(RecruitmentRound.id).filter_by(application_id=app.id)}
    for item in s.query(Todo).filter(Todo.status == "done", Todo.kind.in_((KIND, "checkin", "note"))):
        p = dict(item.payload or {})
        mine = item.round_id in rounds or (item.kind != "note" and str(p.get("application_id") or "") == str(app.id))
        if (not mine or not p.get("recruitment_inactive") or p.get("recruitment_suspended_by_round") or p.get("cancelled")
                or p.get("recruitment_event_status") in {"cancelled", "completed", "superseded"}
                or not item.done_at or _utc(item.done_at) < since):
            continue
        p.pop("recruitment_inactive", None)
        item.status, item.done_at, item.payload = "open", None, p
    sessions = {row.id: row for row in s.query(PrepSession).filter(PrepSession.application_id == app.id)}
    for task in s.query(Task).filter(Task.kind == "prep_research", Task.status == "cancelled"):
        row = sessions.get((task.payload or {}).get("session_id"))
        research = (row.research or {}) if row is not None else {}
        if (row is None or not (task.payload or {}).get("recruitment_auto") or research.get("task_id") != task.id
                or research.get("state") != "cancelled" or not task.finished_at or _utc(task.finished_at) < since):
            continue
        task.status, task.finished_at = "queued", None
        row.research = {**research, "state": "queued", "finished_at": None}


def undo(s, app: Application, mail: MailEvent, token: str) -> None:
    change = correction(s, app, mail)
    if not change or change["revision"] != token:
        raise ValueError("The decision is no longer current")
    since = _closed_at(s, app)
    lifecycle.move(app, change["previous_status"], source="user", back=True)
    app.last_event = T("server.recruitment.rejectionUndone")
    if since is not None:
        restore(s, app, since)
    mail.recruitment_signal = {**mail.recruitment_signal, "disposition": "ignored", "reason": "corrected",
                               "corrected_by": "user"}


def preview(s, mail: MailEvent, original: str | None = None) -> dict:
    """No writes or notifications. Never infer an earlier application's state from today's category."""
    from . import reminders

    signal = mail.recruitment_signal or {}
    disposition = signal.get("disposition")
    result = {"mail": mail.id, "application": mail.application_id, "action": "preserve"}
    if not mail.application_id:
        return dict(result, action="unplaced")
    app = s.get(Application, mail.application_id)
    result["status"] = app.status
    if not is_result(mail) or disposition in {"ignored", "stale", "associated"} or signal.get("source") == "user":
        return result
    if disposition == "applied":
        # Older readers could put an application decision on a round. Never undo a round silently.
        if mail.round_id and prepare(mail).get("scope") == "application" and app.status != "rejected":
            return dict(result, action="inspect_round")
        return result
    checked = prepare(mail, original)
    choice = evaluate(s, app, mail, checked)
    result.update(reason=choice.reason, basis=checked.get("basis"), scope=checked.get("scope"))
    if app.status == "rejected":
        return dict(result, action="inspect_existing", reason=choice.reason or "already_rejected")
    if choice.action != "applied":
        return dict(result, action=choice.action)
    actions = sorted(t.id for t in reminders.recruitment_actions(s, app.id))
    token = (revision(s, app, mail), checked, mail.placement, actions)
    digest = hashlib.sha256(repr(token).encode()).hexdigest()[:24]
    return dict(result, action="reject", proposed_status="rejected", recruitment_actions=len(actions),
                recruitment_action_ids=actions, approval=f"{mail.id}:{digest}")


def apply_preview(s, mail: MailEvent, approval: str, original: str | None = None) -> None:
    """Called under BEGIN IMMEDIATE, after the user chooses individual preview results."""
    result = preview(s, mail, original)
    if not approval or result.get("approval") != approval:
        raise ValueError("The proposed change is no longer current")
    reject(s, s.get(Application, mail.application_id), mail, prepare(mail, original), source="mail")
