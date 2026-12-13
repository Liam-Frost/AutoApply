"""Things with a date: an assessment to finish by Friday, an interview on Tuesday, a contact to write to next week -
and a card the applicant asked to be shown again later.

A mail that invites to an interview used to end in a notice ("you have an interview") and a status. What to do, and
by when, stayed in the mail. Now it becomes a card with its date: said the day before and on the day, moved when the
employer moves it, closed when the employer calls it off - and the applicant can complete it, move it, or put it off.

Only a date the mail itself states is used. A mail that names none gets a card without one.
"""
from __future__ import annotations

from .say import say as T

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from . import alarms, clock, db, deadlines, messages, notify, recruitment
from .models import EVENT_FOLLOWUPS, Application, Contact, MailEvent, Notification, PrepSession, RecruitmentRound, Task, Todo, now

log = logging.getLogger("autoapply.reminders")

# what a mail may ask the applicant to do, by what the mail is about
ASKS = ("interview", "assessment", "offer", "info_request")
KIND = "followup"


def parse_due(text: str) -> datetime | None:
    """A date, or a date and a time, as the model copied it from the mail in ISO form. Anything else: no date."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        d = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is not None:      # a moment with its offset: on the applicant's clock
        from . import clock

        d = clock.to_local(d)
    return d


def due_of(asks: dict[str, Any]) -> tuple[datetime | None, dict[str, Any]]:
    """When what a mail asks is, on the applicant's clock - and what is kept beside it: whether it is a whole day, the
    zone the mail said it in and the time as said there (shown, so that the conversion can be checked), or that no zone
    was told and the time was taken as the applicant's own."""
    from . import clock

    raw = str(asks.get("due") or "").strip()
    due = parse_due(raw)
    if due is None:
        return None, {}
    whole = "T" not in raw and " " not in raw
    facts: dict[str, Any] = {"date_only": whole, "due_zone": "", "due_said": "", "zone_assumed": False, "end_at": "",
                             "due_from": str(asks.get("due_from") or "")}
    if whole:
        return due, facts
    # when it ends, if the mail says: on the clock of its start, converted the same way - kept only when it is after the start
    end_raw = str(asks.get("due_end") or "").strip()
    end = parse_due(end_raw) if "T" in end_raw else None
    end_here = bool(re.search(r"(Z|[+-]\d\d:?\d\d)$", end_raw))      # (with its offset: already on the applicant's clock)
    if re.search(r"(Z|[+-]\d\d:?\d\d)$", raw):
        return due, {**facts, "end_at": _end(due, end)}
    zone = str(asks.get("due_zone") or "").strip()
    if zone and zone != clock.APPLICANT:
        there = clock.from_zone(due, zone)
        if there is not None:
            till = end if end is None or end_here else clock.from_zone(end, zone)
            return there, {**facts, "due_zone": zone, "due_said": due.isoformat(timespec="minutes"), "end_at": _end(there, till)}
    return due, {**facts, "zone_assumed": zone != clock.APPLICANT, "end_at": _end(due, end)}


def _end(start: datetime, end: datetime | None) -> str:
    """The end as kept on the card: after the start and within the day's next twelve hours, else none (a misread)."""
    if end is None or not (start < end <= start + timedelta(hours=12)):
        return ""
    return end.isoformat(timespec="minutes")


def redate(todo_id: int, w: dict[str, Any]) -> bool:
    """A card's date read again from its mails (mail.redate_cards): set, with the zone it was said in. True when the
    card's date changed."""
    due, facts = due_of(w)
    if due is None:
        return False
    with db.session() as s:
        t = s.get(Todo, todo_id)
        if t is None or t.status != "open" or (t.payload or {}).get("date_by") == "user" or t.round_id is not None:
            return False
        had = t.due_at
        p = {**(t.payload or {}), **facts}
        if w.get("due_text"):
            p["due_text"] = str(w["due_text"])[:200]
        t.payload = p
        if due == had:
            return False
        t.due_at, t.snoozed_until = due, None
        category = str(p.get("category") or "")
    if had is None:
        alarms.give_defaults(f"todo:{todo_id}", category, due, bool(facts["date_only"]))
    return True


def _ref(application_id: int, category: str) -> str:
    return f"followup:{application_id}:{category}"


@dataclass
class MailFollowup:
    todo_id: int
    category: str
    message_id: str
    due: datetime | None
    date_only: bool
    first_date: bool
    moved: bool
    created: bool


def _close_item(item: Todo, *, cancelled: bool = False) -> None:
    if cancelled:
        item.payload = {**(item.payload or {}), "cancelled": True, "recruitment_event_status": "cancelled"}
    else:
        item.payload = {**(item.payload or {}), "recruitment_event_status": "completed"}
    if item.status == "open":
        item.status, item.done_at = "done", now()
    item.snoozed_until = None


def _keep_schedule(t: Todo, payload: dict[str, Any], due: datetime | None, source: str, source_id: str = "") -> None:
    old = t.payload or {}
    old_start = t.due_at.isoformat() if t.due_at is not None else None
    new_start = due.isoformat() if due is not None else None
    if old_start and (old_start != new_start or old.get("end_at", "") != payload.get("end_at", "")):
        payload["schedule_history"] = [*(old.get("schedule_history") or []), {
            "start": old_start, "end": old.get("end_at"), "zone": old.get("due_zone"),
            "new_start": new_start, "new_end": payload.get("end_at"), "source": source,
            "source_id": source_id or None, "at": now().isoformat(),
        }]
    t.payload = payload
    if t.due_at != due:
        t.due_at, t.snoozed_until = due, None


def _mail_items(s: Any, ref: str, round_id: int | None, category: str, event: str, event_key: str, cancel_scope: str) -> list[Todo]:
    query = s.query(Todo).filter(Todo.kind == KIND)
    if round_id is None:
        return query.filter(Todo.ref == ref, Todo.status == "open").order_by(Todo.id).all()
    candidates = query.filter(Todo.round_id == round_id).order_by(Todo.id).all()
    if cancel_scope == "round" or event == "completed":
        return candidates
    tracking = event_key.startswith("scheduling:")
    candidates = [t for t in candidates if not (t.payload or {}).get("round_review") and (t.payload or {}).get("category") == category
                  and bool((t.payload or {}).get("tracking_only")) == tracking]
    if event_key:
        matched = [t for t in candidates if (t.payload or {}).get("event_key") == event_key]
        if matched:
            return matched
        if len(candidates) == 1 and event in ("changed", "cancelled", "confirmed", "schedule_confirmation") and not (candidates[0].payload or {}).get("event_key"):
            return candidates
        return []
    unkeyed = [t for t in candidates if not (t.payload or {}).get("event_key")]
    return candidates if len(candidates) <= 1 else unkeyed


def store_from_mail(
    s: Any, application_id: int, title: str, category: str, event: str, summary: str,
    asks: dict[str, Any] | None, message_id: str, *, round_id: int | None = None,
    event_key: str = "", cancel_scope: str = "event", confirm_date: bool = False, source_mail_id: str | None = None,
    replaces_deadline: bool = False,
) -> tuple[int | None, MailFollowup | None]:
    """Store mail and its follow-up in the caller's transaction. Deliver effects after it commits."""
    if category not in ASKS and event not in ("cancelled", "completed"):
        return None, None
    if round_id is not None:
        row = s.get(RecruitmentRound, round_id)
        if row is None or row.application_id != application_id:
            raise ValueError("the recruitment round does not belong to this application")
        application = s.get(Application, application_id)
        if application and recruitment.lifecycle_of(application, has_rounds=True) in recruitment.TERMINAL and event not in ("cancelled", "completed"):
            return None, None
    signal_at = s.query(MailEvent.received_at).filter(MailEvent.message_id == source_mail_id).scalar() if source_mail_id else None
    tracking_only = bool((asks or {}).get("tracking_only"))
    if tracking_only and round_id is not None:
        event_key = "scheduling:" + (event_key or "request")
    ref = _ref(application_id, category) if round_id is None else f"round:{round_id}:{category}:{event_key}"
    candidates = _mail_items(s, ref, round_id, category, event, event_key, cancel_scope)
    if not candidates and replaces_deadline and round_id is not None and category == "assessment":
        candidates = [item for item in s.query(Todo).filter_by(round_id=round_id, kind=KIND)
                      if (item.payload or {}).get("category") == category and not (item.payload or {}).get("tracking_only")]
    if event not in ("cancelled", "completed") and round_id is not None:
        candidates = [t for t in candidates if bool((t.payload or {}).get("tracking_only")) == tracking_only]
    if event in ("cancelled", "completed"):
        if cancel_scope == "round" or event == "completed" or round_id is None or len(candidates) == 1:
            for t in candidates:
                if event == "completed" and (t.payload or {}).get("cancelled"):
                    continue
                was_cancelled = bool((t.payload or {}).get("cancelled"))
                _close_item(t, cancelled=event == "cancelled")
                if round_id is not None and event == "cancelled" and not was_cancelled and t.due_at is not None and not (t.payload or {}).get("tracking_only"):
                    recruitment.audit(s, row, "event_cancelled", source="mail", at=signal_at, source_mail_id=source_mail_id,
                                      after={"id": t.id, "start": t.due_at.isoformat()})
        return None, None

    asks = asks or {}
    due, facts = due_of(asks)
    action = str(asks.get("action") or "").strip()[:300]
    body = "\n".join(x for x in (action, T("server.reminders.theTimeAsThe", p0=str(asks['due_text']).strip()[:200]) if asks.get("due_text") else "", summary) if x)
    payload: dict[str, Any] = {"application_id": application_id, "message_id": message_id, "category": category}
    links = list(asks.get("links") or [])
    if tracking_only:
        payload["tracking_only"] = True
    if links:
        payload["links"] = links
    if event_key:
        payload["event_key"] = event_key
    t = candidates[0] if len(candidates) == 1 else None
    if round_id is None and candidates:
        t = candidates[0]
    if round_id is not None and t is None and (len(candidates) > 1 or event == "reminder"):
        return None, None
    reopen = False
    if t is not None and t.status != "open":
        old = t.payload or {}
        reopen = (bool(old.get("cancelled") or old.get("recruitment_inactive")) and bool(due)
                  and old.get("recruitment_event_status") not in ("completed", "missed")
                  and event in ("changed", "confirmed", "schedule_confirmation", "new"))
        if not reopen:
            return t.id, None
    if t is not None and event == "reminder" and not due:
        return t.id, None
    old = dict(t.payload or {}) if t is not None else {}
    old_date = t.due_at if t is not None else None
    has_date = t is not None and t.due_at is not None
    assessment_deadline = category == "assessment" and source_mail_id and round_id is not None and not tracking_only
    period_repeat = not assessment_deadline and has_date and facts.get("due_from") == "period" and event != "changed"
    preserve_user_date = round_id is not None and old.get("date_by") == "user" and not confirm_date
    if due is not None and (period_repeat or preserve_user_date):
        due, body = None, ""
    if due is not None:
        payload.update(facts, due_text=str(asks.get("due_text") or "")[:200], _when_seen=True)
        if round_id is not None and not tracking_only:
            payload.update(recruitment_event_status="scheduled", cancelled=False, date_by="user" if confirm_date else "mail",
                           recruitment_event="meeting" if category == "interview" else "deadline",
                           original_timezone=str(asks.get("due_zone") or "") or None, original_time=str(asks.get("due") or ""))
        if assessment_deadline:
            prior = old.get("deadline") or {}
            if old_date and not prior:
                older = deadlines.evidence({"due_text": old.get("due_text"), "due": old.get("original_time"),
                                            "due_zone": old.get("original_timezone")}, old_date,
                                           {"date_only": bool(old.get("date_only") or old.get("all_day")),
                                            "zone_assumed": bool(old.get("zone_assumed"))}, old.get("message_id"))
                prior = deadlines.resolve({}, older)
            candidate = deadlines.evidence(asks, due, facts, source_mail_id)
            resolution = deadlines.resolve(prior, candidate, replaces=replaces_deadline, confirmed=confirm_date)
            payload["deadline"] = resolution
            due = datetime.fromisoformat(resolution["planning_at"])
            payload["date_only"] = resolution["date_only"]
            payload["assessment_expired"] = False
    if len(links) == 1 and old.get("link_by") != "user":
        payload["link"] = links[0]["url"]
    first_date = due is not None and not has_date
    moved = due is not None and has_date and due != t.due_at
    created = t is None
    if created:
        payload.setdefault("due_text", "")
        payload.setdefault("date_only", False)
        t = Todo(kind=KIND, ref=ref, title=f"{title}：{messages.mail_label(category, 'new')[1]}", body=body,
                 payload=payload, due_at=due, round_id=round_id)
        s.add(t)
        s.flush()
    else:
        t.body = body or t.body
        if due is not None and reopen:
            t.status, t.done_at = "open", None
            payload["recruitment_inactive"] = False
            payload["recruitment_suspended_by_round"] = None
        _keep_schedule(t, {**old, **payload}, due if due is not None else t.due_at, "mail", message_id)
    if round_id is not None and not tracking_only and due is not None:
        if first_date or moved or old.get("end_at", "") != facts.get("end_at", ""):
            recruitment.audit(s, row, "event_rescheduled" if has_date else "event_scheduled", source="mail", at=signal_at, source_mail_id=source_mail_id,
                              before={"start": old_date.isoformat() if old_date else None, "end": old.get("end_at")},
                              after={"id": t.id, "start": due.isoformat(), "end": facts.get("end_at")})
        # A booked meeting no longer needs the separate scheduling-request action.
        if category == "interview":
            for pending in s.query(Todo).filter(Todo.round_id == round_id, Todo.kind == KIND, Todo.status == "open"):
                if pending.id != t.id and (pending.payload or {}).get("tracking_only"):
                    _close_item(pending)
        if assessment_deadline:
            if payload["deadline"]["status"] == "confirmed":
                close_round_review(s, round_id, "deadline")
            else:
                record_round_review(s, row, "deadline", title, summary, message_id)
                _release_held(s, [t.ref, f"todo:{t.id}", f"alarm:todo:{t.id}"])
            if first_date or moved or payload["deadline"]["status"] != "confirmed":
                _close_checkins(s, t, round_id, due if payload["deadline"]["status"] == "confirmed" else None)
    return t.id, MailFollowup(t.id, category, message_id, due, bool(payload.get("date_only")), first_date, moved, created)


def deliver_mail_followup(effect: MailFollowup | None) -> None:
    """Apply reminder, preparation and reply side effects after the follow-up is committed."""
    if effect is None:
        return
    with db.session() as s:
        item = s.get(Todo, effect.todo_id)
        if item is None or item.status != "open" or (item.payload or {}).get("recruitment_inactive"):
            return
        tracking_only = bool((item.payload or {}).get("tracking_only"))
        confirmed = (item.payload or {}).get("deadline", {}).get("status", "confirmed") == "confirmed"
    ref = f"todo:{effect.todo_id}"
    category = effect.category
    if tracking_only:
        return
    if not confirmed:
        return
    if effect.due is not None and (effect.first_date or not alarms.of(ref)):
        alarms.give_defaults(ref, category, effect.due, effect.date_only)
    if category in EVENT_FOLLOWUPS and effect.due is not None and (effect.first_date or effect.moved):
        alarms.announce(ref, effect.due.isoformat(timespec="minutes"))
    if not effect.created:
        return
    if category in EVENT_FOLLOWUPS:
        from .prep import sessions as prep_sessions

        prep_sessions.on_new_round(effect.todo_id)
    if category == "info_request" and effect.message_id:
        from . import tasks

        tasks.enqueue("mail_reply", ref=ref, payload={"todo_id": effect.todo_id}, priority=40)


def from_mail(
    application_id: int, title: str, category: str, event: str, summary: str, asks: dict[str, Any] | None,
    message_id: str, *, round_id: int | None = None, event_key: str = "",
) -> int | None:
    """Compatibility entry point for the existing mail reminder workflow."""
    with db.session() as s:
        tid, effect = store_from_mail(s, application_id, title, category, event, summary, asks, message_id,
                                      round_id=round_id, event_key=event_key)
    deliver_mail_followup(effect)
    return tid


def category_for(round_type: str) -> str:
    if round_type in ("online_assessment", "video_assessment"):
        return "assessment"
    if round_type in ("background_check", "reference_check"):
        return "info_request"
    if round_type == "offer_discussion":
        return "offer"
    return "interview"


def schedule_round(
    s: Any, round_row: RecruitmentRound, *, start: str | datetime | None = None, end: str | datetime | None = None,
    deadline: str | datetime | None = None, original_timezone: str = "", todo_id: int | None = None, status: str | None = None,
) -> Todo:
    """Schedule, change or cancel an actual event using the existing Calendar/Todo record."""
    item = s.get(Todo, todo_id) if todo_id is not None else None
    a = s.get(Application, round_row.application_id)
    if a is None:
        raise KeyError(round_row.application_id)
    if status not in (None, "scheduled", "cancelled"):
        raise ValueError("unknown recruitment event status")
    if todo_id is not None and item is None:
        raise KeyError(todo_id)
    if item is not None:
        p = item.payload or {}
        item_app = str(p.get("application_id") or "")
        if (item.round_id not in (None, round_row.id) or item.kind not in ("followup", "note")
                or p.get("round_review") or (item.round_id is None and item_app not in ("", str(a.id)))):
            raise ValueError("the calendar item does not belong to this application and round")
    if status == "cancelled":
        if item is None:
            raise ValueError("choose the calendar item to cancel")
        _close_item(item, cancelled=True)
        return item
    if recruitment.lifecycle_of(a, has_rounds=True) in recruitment.TERMINAL:
        raise ValueError("the application is closed")
    if start and deadline:
        raise ValueError("choose a start or a deadline")
    if end and not start:
        raise ValueError("an end time requires a start time")
    zone = str(original_timezone or "").strip()
    if zone and zone != clock.APPLICANT and not clock.valid(zone):
        raise ValueError("unknown time zone")
    old = dict(item.payload or {}) if item is not None else {}
    value = start or deadline
    value = value.isoformat() if isinstance(value, datetime) else value
    end = end.isoformat() if isinstance(end, datetime) else end
    due, facts = due_of({"due": value or "", "due_end": end or "", "due_zone": zone or clock.APPLICANT})
    if value and due is None:
        raise ValueError("invalid date or time")
    if end and not facts.get("end_at"):
        raise ValueError("the event end must be after its start and at most 12 hours later")
    if due is None:
        if item is None or item.due_at is None:
            raise ValueError("an event requires a start or a deadline")
        due = item.due_at
    category = category_for(round_row.type)
    payload = {**old, **facts, "application_id": a.id, "category": category, "date_by": "user",
               "recruitment_event_status": "scheduled", "cancelled": False,
               "recruitment_event": "deadline" if deadline else "meeting" if start else old.get("recruitment_event", "meeting"),
               "original_timezone": old.get("original_timezone") if not value else zone or clock.zone_name(),
               "tracking_only": False, "recruitment_inactive": False}
    if start or deadline:
        payload["original_time"] = str(value)
        payload["original_end"] = end or ""
        payload["due_said"] = str(value)
        payload["due_text"] = ""
    if deadline and category == "assessment":
        candidate = deadlines.evidence({"due": value, "due_zone": zone or clock.zone_name()}, due, facts, None)
        payload["deadline"] = deadlines.resolve(old.get("deadline") or {}, candidate, confirmed=True)
        if round_row.assessment_availability != "expired":
            payload.pop("assessment_expired", None)
            payload.pop("recruitment_suspended_by_round", None)
            close_round_review(s, round_row.id, "deadline")
            close_round_review(s, round_row.id, "assessment_expired")
    if item is None:
        title = round_row.name or (a.job.title if a.job is not None else "")
        item = Todo(kind=KIND, ref=f"round:{round_row.id}:manual", title=title, body=round_row.note or "",
                    due_at=due, payload=payload, round_id=round_row.id)
        s.add(item)
    else:
        item.round_id, item.kind = round_row.id, KIND
        item.status, item.done_at = "open", None
        _keep_schedule(item, payload, due, "user")
    if payload.get("recruitment_event") == "meeting":
        for pending in s.query(Todo).filter(Todo.round_id == round_row.id, Todo.kind == KIND, Todo.status == "open"):
            if pending is not item and (pending.payload or {}).get("tracking_only"):
                _close_item(pending)
    s.flush()
    if deadline and category == "assessment":
        _close_checkins(s, item, round_row.id, due)
    if round_row.assessment_availability == "expired":
        mark_assessment_expired(s, round_row.id)
        _stop_actions(s, [item], round_id=round_row.id)
    return item


def schedule_defaults(todo_id: int) -> None:
    with db.session() as s:
        item = s.get(Todo, todo_id)
        if item is None or item.status != "open" or item.due_at is None or not reminders_active(item):
            return
        p = item.payload or {}
        due, category, all_day = item.due_at, p.get("category"), bool(p.get("date_only") or p.get("all_day"))
    if category and not alarms.of(f"todo:{todo_id}"):
        alarms.give_defaults(f"todo:{todo_id}", category, due, all_day)


def reminders_active(item: Todo) -> bool:
    p = item.payload or {}
    return not (p.get("recruitment_inactive") or p.get("cancelled") or p.get("assessment_expired")
                or p.get("deadline", {}).get("status", "confirmed") != "confirmed")


def _close_checkins(s: Any, item: Todo, round_id: int, keep_due: datetime | None) -> None:
    current = keep_due.isoformat(timespec="minutes") if keep_due else None
    for card in s.query(Todo).filter_by(kind="checkin", round_id=round_id, status="open"):
        payload = card.payload or {}
        if payload.get("item_id") == item.id and (current is None or payload.get("for") != current):
            _stop_actions(s, [card])
            # A superseded unanswered card must not prevent a later confirmation of the same date.
            source = dict(item.payload or {})
            if source.get("checkin_asked") == payload.get("for"):
                source.pop("checkin_asked", None)
                item.payload = source


def close_round_review(s: Any, round_id: int, reason: str) -> None:
    for card in s.query(Todo).filter_by(kind=KIND, round_id=round_id, status="open"):
        if (card.payload or {}).get("round_review") == reason:
            _close_item(card)


def record_round_review(s: Any, row: RecruitmentRound, reason: str, title: str, summary: str, message_id: str | None, *,
                        link: str = "", extension_available: bool = False) -> None:
    ref = f"round:{row.id}:review:{reason}"
    card = s.query(Todo).filter_by(kind=KIND, ref=ref, status="open").first()
    label = T("server.recruitment.assessmentExpired", p0=title) if reason == "assessment_expired" else T("server.recruitment.resolveDeadline", p0=title)
    payload = {"application_id": row.application_id, "category": "assessment", "tracking_only": True, "round_review": reason,
               "message_id": message_id, "extension_available": extension_available, "link": link}
    if card is None:
        s.add(Todo(kind=KIND, round_id=row.id, ref=ref, title=label, body=summary, payload=payload))
    else:
        card.body, card.payload = summary, payload


def mark_assessment_expired(s: Any, round_id: int) -> None:
    for item in s.query(Todo).filter_by(round_id=round_id):
        p = item.payload or {}
        if item.due_at is not None and not p.get("tracking_only") and not p.get("cancelled") and p.get("category") == "assessment":
            item.payload = {**p, "assessment_expired": True}


def expire_assessment(s: Any, row: RecruitmentRound, title: str, summary: str, message_id: str, *,
                      link: str = "", extension_available: bool = False) -> None:
    mark_assessment_expired(s, row.id)
    close_round_review(s, row.id, "deadline")
    record_round_review(s, row, "assessment_expired", title, summary, message_id, link=link, extension_available=extension_available)


def _release_held(s: Any, refs: list[str]) -> None:
    if refs:
        for n in s.query(Notification).filter(Notification.ref.in_(refs), Notification.held == 1):
            n.held = 0


def _stop_actions(s: Any, items: list[Todo], *, round_id: int | None = None) -> None:
    refs = []
    for t in items:
        t.status, t.done_at = "done", now()
        p = {**(t.payload or {}), "recruitment_inactive": True}
        if round_id is None:
            t.snoozed_until = None
        else:
            p["recruitment_suspended_by_round"] = round_id
        t.payload = p
        refs.extend((t.ref, f"todo:{t.id}", f"alarm:todo:{t.id}"))
    _release_held(s, refs)


def _stop_auto_preparation(s: Any, sessions: dict[int, PrepSession]) -> None:
    if not sessions:
        return
    for task in s.query(Task).filter(Task.kind == "prep_research", Task.status.in_(("queued", "waiting_human", "held", "running"))):
        row = sessions.get((task.payload or {}).get("session_id"))
        research = (row.research or {}) if row is not None else {}
        if row is None or research.get("task_id") != task.id or research.get("state") not in ("queued", "running"):
            continue
        # A running research observes the cancelled state at its next checkpoint.
        if (task.payload or {}).get("recruitment_auto"):
            finished = now()
            if task.status != "running":
                task.status, task.finished_at = "cancelled", finished
            row.research = {**research, "state": "cancelled", "finished_at": finished.isoformat() if task.status != "running" else None}


def suspend_round(s: Any, round_id: int) -> None:
    """Stop pending actions and automatic research while retaining actual event status and history."""
    _stop_actions(s, s.query(Todo).filter(Todo.round_id == round_id, Todo.status == "open", Todo.kind.in_((KIND, "checkin", "note"))).all(),
                  round_id=round_id)
    _stop_auto_preparation(s, {row.id: row for row in s.query(PrepSession).filter(PrepSession.round_id == round_id)})


def resume_round(s: Any, round_id: int) -> None:
    """Restore actions closed by this round, preserving independent event outcomes."""
    for item in s.query(Todo).filter_by(round_id=round_id, status="done"):
        p = dict(item.payload or {})
        if (p.get("recruitment_suspended_by_round") != round_id or p.get("cancelled")
                or p.get("recruitment_event_status") in {"cancelled", "completed", "superseded"}):
            continue
        p.pop("recruitment_suspended_by_round")
        p.pop("recruitment_inactive", None)
        p.pop("assessment_expired", None)
        item.status, item.done_at, item.payload = "open", None, p


def recruitment_actions(s: Any, application_id: int) -> list[Todo]:
    """The same recruitment actions for preview and settlement."""
    ids = {rid for (rid,) in s.query(RecruitmentRound.id).filter_by(application_id=application_id)}
    return [t for t in s.query(Todo).filter(Todo.status == "open", Todo.kind.in_((KIND, "checkin", "note")))
            if t.round_id in ids or (t.kind != "note" and str((t.payload or {}).get("application_id") or "") == str(application_id))]


def stop_recruitment(s: Any, application_id: int) -> None:
    """Make pending recruitment actions inactive when an application ends."""
    _stop_actions(s, recruitment_actions(s, application_id))
    _stop_auto_preparation(s, {row.id: row for row in s.query(PrepSession).filter(PrepSession.application_id == application_id)})


def snooze(todo_id: int, until: datetime | None) -> None:
    """Show this card again later (None: now)."""
    with db.session() as s:
        t = s.get(Todo, todo_id)
        if t is None:
            raise KeyError(todo_id)
        t.snoozed_until = until
        if until is not None:
            t.payload = {**(t.payload or {}), "_snooze_told": False}


def set_due(todo_id: int, due: datetime | None, *, date_only: bool | None = None) -> None:
    """The applicant corrects (or removes) the date of a card. It is said again for the new date."""
    with db.session() as s:
        t = s.get(Todo, todo_id)
        if t is None:
            raise KeyError(todo_id)
        first_date = due is not None and t.due_at is None
        whole = bool(due) and (bool(date_only) if date_only is not None else due.hour == 0 and due.minute == 0)
        payload = {**(t.payload or {}), "date_only": whole, "date_by": "user"}
        if t.round_id is not None:
            confirm_deadline = payload.get("deadline") and due is not None and not payload.get("assessment_expired")
            if confirm_deadline:
                evidence = deadlines.evidence({"due": due.isoformat(), "due_zone": clock.zone_name()}, due, payload, None)
                payload["deadline"] = deadlines.resolve(payload["deadline"], evidence, confirmed=True)
                close_round_review(s, t.round_id, "deadline")
            if t.due_at != due:
                payload.update(end_at="", original_time=due.isoformat() if due else "", original_timezone=clock.zone_name(),
                               due_zone="", due_said="", due_text="", zone_assumed=False)
                row = s.get(RecruitmentRound, t.round_id)
                if row is not None:
                    row.user_edited_at = row.updated_at = now()
                    recruitment.audit(s, row, "rescheduled", source="user", before={"start": t.due_at.isoformat() if t.due_at else None},
                                      after={"id": t.id, "start": due.isoformat() if due else None})
            _keep_schedule(t, payload, due, "user")
            if confirm_deadline:
                _close_checkins(s, t, t.round_id, due)
        else:
            t.due_at, t.payload = due, payload
        kind = "own" if t.kind == "note" else "contact" if (t.payload or {}).get("contact_id") else str((t.payload or {}).get("category") or "")
        all_day = t.payload["date_only"]
    if first_date and kind:      # a date for the first time: the reminders of its kind (a moved date keeps the ones it has)
        alarms.give_defaults(f"todo:{todo_id}", kind, due, all_day)


def snoozed(t: Todo, at: datetime | None = None) -> bool:
    if at is None:
        from . import clock

        at = clock.now()
    return t.snoozed_until is not None and t.snoozed_until > at


def check(at: datetime | None = None) -> dict[str, int]:
    """Every few minutes: show again what was put off until now, and make a card for a contact whose follow-up day has
    come. (What is coming up is said by its reminders - alarms.py, every minute.)"""
    if at is None:
        from . import clock

        at = clock.now()
    out = {"shown_again": 0, "contacts": 0}
    tell: list[tuple[str, Any, str]] = []
    with db.session() as s:
        for t in s.query(Todo).filter_by(status="open"):
            p = dict(t.payload or {})
            if not p.get("recruitment_inactive") and t.snoozed_until is not None and t.snoozed_until <= at:
                t.snoozed_until = None
                out["shown_again"] += 1
                tell.append(("todo", messages.reminder(t.title, "again", t.due_at, bool(p.get("date_only"))), f"todo:{t.id}"))
        # a contact to get back to: on the day (or the first look after it), a card - once per contact and date
        today = at.date().isoformat()
        for c in s.query(Contact).filter(Contact.follow_up != "", Contact.follow_up <= today):
            ref = f"contact:{c.id}:{c.follow_up}"
            if s.query(Todo).filter_by(kind=KIND, ref=ref).first() is not None:
                continue
            try:
                when = datetime.fromisoformat(c.follow_up)
            except ValueError:
                continue
            s.add(Todo(kind=KIND, ref=ref, title=T("server.reminders.followUp", p0=c.name) + (f"（{c.company}）" if c.company else ""), body=(c.note or "")[:400],
                       payload={"contact_id": c.id, "date_only": True}, due_at=when))
            out["contacts"] += 1
            tell.append(("todo", messages.reminder(T("server.reminders.followUp", p0=c.name) + (f"（{c.company}）" if c.company else ""), "day", when, True), ref))
    for category, card, ref in tell:
        try:
            notify.send(category, card, ref=ref)
        except Exception:  # noqa: BLE001 - the card is there whatever the notice does
            log.exception("a reminder could not be sent")
    try:
        notify.flush_held(at)        # what was held back for the night goes out in the morning
    except Exception:  # noqa: BLE001
        log.exception("held notices could not be sent")
    return out
