"""Additive recruitment backfill using only existing attributable records."""

from collections import defaultdict
from datetime import datetime

from sqlalchemy import text

from . import db, deadlines, mail_recruitment, recruitment, reminders
from .models import Application, ApplicationEvent, MailEvent, PrepSession, RecruitmentAudit, RecruitmentRound, Todo


def _kind(category):
    return {"interview": "interview", "assessment": "online_assessment"}.get(category)


def _recorded_at(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def backfill():
    """Keep source rows and leave uncertain completion, results and numbering blank.

    A legacy follow-up card is evidence of an activity, but may already aggregate
    several messages. Only the primary message or a preparation item's explicit
    reference is linked. A bare status gives one unknown historical round only
    when the application has no documented round of that family.
    """
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        rounds = s.query(RecruitmentRound).all()
        exists = {(r.application_id, r.migration_key): r for r in rounds if r.migration_key is not None}
        applications = {a.id: a for a in s.query(Application)}
        mails = {m.message_id: m for m in s.query(MailEvent).filter(MailEvent.application_id.isnot(None))}
        kinds = defaultdict(set)
        for r in rounds:
            kinds[r.application_id].add(_family(r.type))
        by_todo = {}
        primary_mails = defaultdict(list)
        by_thread = defaultdict(list)
        for mail in mails.values():
            kind = _kind(mail.category)
            if not kind:
                continue
            if mail.event == "new":
                primary_mails[(mail.application_id, _family(kind))].append(mail)
            if mail.thread_id:
                by_thread[(mail.application_id, _family(kind), mail.thread_id)].append(mail)
        for t in s.query(Todo).filter_by(kind="followup"):
            p = t.payload or {}
            raw_aid, kind = str(p.get("application_id") or ""), _kind(p.get("category"))
            aid = int(raw_aid) if raw_aid.isdigit() else None
            if aid not in applications or not kind:
                continue
            if t.round_id is not None:
                by_todo[t.id] = t.round_id
                continue
            mid = p.get("message_id") or p.get("mail_id")
            mail = mails.get(mid)
            if mail and mail.application_id != aid:
                mail = None
            at = mail.received_at if mail else None
            checkin = p.get("checkin") or {}
            checked = bool(t.due_at and checkin.get("done") is True and checkin.get("for") == t.due_at.isoformat(timespec="minutes"))
            if checked:
                t.payload = {**p, "recruitment_event_status": "completed"}
            key = f"todo:{t.id}"
            r = exists.get((aid, key))
            if r is None:
                r = recruitment.create(s, applications[aid], source="migration", at=t.created_at, migration_key=key,
                                       type=kind, invited_at=at,
                                       execution_status="completed" if checked else "unknown",
                                       completed_at=_recorded_at(checkin.get("at")) if checked else None)
            t.round_id = by_todo[t.id] = r.id
            kinds[aid].add(_family(kind))
            if mail and mail.round_id is None:
                mail.round_id = r.id
        for (aid, family), candidates in primary_mails.items():
            if len(candidates) != 1 or family in kinds[aid] or aid not in applications:
                continue
            mail = candidates[0]
            if mail.round_id is not None:
                continue
            row = recruitment.create(s, applications[aid], source="migration", at=mail.received_at or mail.created_at,
                                     migration_key=f"mail:{mail.id}", type=_kind(mail.category), invited_at=mail.received_at)
            mail.round_id = row.id
            kinds[aid].add(family)
        for associated in by_thread.values():
            invitations = [m for m in associated if m.event == "new"]
            if len(invitations) != 1 or invitations[0].round_id is None:
                continue
            for mail in associated:
                if mail.round_id is None and mail.event in ("reminder", "changed", "cancelled"):
                    mail.round_id = invitations[0].round_id
        for p in s.query(PrepSession).filter(PrepSession.round_id.is_(None), PrepSession.application_id.isnot(None)):
            mail = mails.get(p.message_id)
            rid = by_todo.get(p.todo_id) or (mail.round_id if mail and mail.application_id == p.application_id else None)
            row = s.get(RecruitmentRound, rid) if rid is not None else None
            if row and row.application_id == p.application_id:
                p.round_id = row.id
        statuses = defaultdict(set)
        stages = ("assessment", "interview")
        for aid, old, new in s.query(ApplicationEvent.application_id, ApplicationEvent.old, ApplicationEvent.new).filter(
            ApplicationEvent.old.in_(stages) | ApplicationEvent.new.in_(stages)
        ):
            statuses[aid].update(status for status in (old, new) if status in stages)
        for a in applications.values():
            for status in sorted(statuses[a.id] | {a.status}):
                kind = _kind(status)
                if kind and _family(kind) not in kinds[a.id]:
                    recruitment.create(s, a, source="migration", at=a.created_at, migration_key=f"status:{status}", type=kind)
                    kinds[a.id].add(_family(kind))
        _repair_assessment_evidence(s, applications, mails.values())


def _family(kind):
    if kind in recruitment.ASSESSMENTS:
        return "assessment"
    if kind == "interview" or kind.endswith("_interview") or kind == "recruiter_screening":
        return "interview"
    return kind


def _repair_assessment_evidence(s, applications, mails):
    linked = defaultdict(list)
    for mail in mails:
        signal = mail.recruitment_signal or {}
        if mail.round_id and signal.get("disposition") in {"applied", "associated"}:
            linked[mail.round_id].append(mail)
    for row in s.query(RecruitmentRound).filter(RecruitmentRound.type.in_(recruitment.ASSESSMENTS)):
        application = applications[row.application_id]
        if recruitment.lifecycle_of(application) in recruitment.TERMINAL:
            continue
        evidence = sorted(linked[row.id], key=lambda m: (mail_recruitment._time(m.received_at), m.id))
        if not evidence:
            continue
        events = [item for item in s.query(Todo).filter_by(round_id=row.id, kind="followup") if item.due_at is not None
                  and (item.payload or {}).get("category") == "assessment" and not (item.payload or {}).get("tracking_only")]
        _repair_expiry(s, row, application, evidence, events)
        if len(events) == 1 and row.assessment_availability != "expired":
            _restore_deadline(s, row, application, evidence, events[0])


def _repair_expiry(s, row, application, evidence, events):
    if row.user_edited_at or row.assessment_availability == "expired" or row.execution_status == "completed" or row.outcome in recruitment.FINAL_OUTCOMES:
        return
    notices = [mail for mail in evidence if mail.recruitment_signal.get("disposition") == "applied"
               and mail.recruitment_signal.get("kind") != "reminder"]
    if not notices or notices[-1].recruitment_signal.get("kind") != "cancellation":
        return
    mail = notices[-1]
    correction = mail_recruitment.legacy_expiry(mail.recruitment_signal.get("evidence") or "")
    if not correction or mail.received_at is None:
        return
    changes = s.query(RecruitmentAudit).filter_by(round_id=row.id, source="mail", source_mail_id=mail.message_id).all()
    fields = {"assessment_availability": "expired", "application_inactive": bool(correction["application_pause"])}
    if row.execution_status == "cancelled":
        prior = next((change.before for change in changes if change.change == "updated"
                      and change.after.get("execution_status") == "cancelled" and "execution_status" in change.before), None)
        if prior is None:
            return
        fields.update(execution_status=prior["execution_status"], outcome=prior["outcome"])
    recruitment.update(s, row, source="migration", source_mail_id=mail.message_id, **fields)
    for change in changes:
        if change.change == "event_cancelled":
            for event in events:
                if event.id == change.after.get("id") and (event.payload or {}).get("date_by") != "user":
                    event.payload = {**(event.payload or {}), "cancelled": False, "recruitment_event_status": "scheduled",
                                     "recruitment_inactive": True, "assessment_expired": True}
    mail.recruitment_signal = {**mail.recruitment_signal, **correction}
    title = f"{application.job.company} · {application.job.title}"
    reminders.expire_assessment(s, row, title, mail.summary, mail.message_id, extension_available=bool(correction["extension_evidence"]))


def _restore_deadline(s, row, application, sources, item):
    payload = item.payload or {}
    if payload.get("deadline") or payload.get("date_by") == "user" or payload.get("cancelled"):
        return
    resolution = {}
    for mail in sources:
        kind = mail.recruitment_signal.get("kind")
        if kind not in mail_recruitment.SCHEDULING | {"reminder", "assessment_extended"}:
            continue
        asks = mail.asks or {}
        if not asks.get("due") or not mail.recruitment_signal.get("evidence"):
            continue
        if asks.get("due_from") == "period" and mail.received_at is not None:
            received = mail_recruitment._time(mail.received_at)
            asks = mail_recruitment.dated_asks(asks, "", asks.get("due_text") or "", received,
                                              invitation=mail_recruitment._time(row.invited_at) if row.invited_at else None)
        due, facts = reminders.due_of(asks)
        if due is not None and (mail.message_id == payload.get("message_id") or item.status == "open"):
            candidate = deadlines.evidence(asks, due, facts, mail.message_id)
            resolution = deadlines.resolve(resolution, candidate, replaces=kind in {"reschedule", "assessment_extended"})
    if not resolution:
        return
    proposed = datetime.fromisoformat(resolution["planning_at"])
    reminders._keep_schedule(item, {**payload, "deadline": resolution, "date_only": resolution["date_only"]}, proposed, "migration")
    if item.status == "open" and resolution["status"] != "confirmed":
        reminders._close_checkins(s, item.id, row.id, None)
        title = f"{application.job.company} · {application.job.title}"
        reminders.record_round_review(s, row, "deadline", title, "", resolution["candidates"][-1]["message_id"])
