"""Confirmed recruitment facts and their derived application actions."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import clock
from .models import Application, MailEvent, PrepExperience, PrepSession, RecruitmentAudit, RecruitmentRound, Todo, now

TYPES = (
    "online_assessment", "video_assessment", "recruiter_screening", "technical_interview",
    "behavioral_interview", "hiring_manager_interview", "system_design_interview", "case_interview",
    "panel_interview", "portfolio_review", "final_interview", "team_matching", "background_check",
    "reference_check", "offer_discussion", "interview", "other",
)
ASSESSMENTS = {"online_assessment", "video_assessment"}
INFORMATION = {"background_check", "reference_check"}
TERMINAL = {"accepted", "rejected", "withdrawn", "closed"}
EXECUTIONS = {"unknown", "invited", "awaiting_scheduling", "scheduled", "pending", "in_progress", "completed", "cancelled", "missed"}
OUTCOMES = {"unknown", "pending_feedback", "passed", "failed", "not_applicable"}
AVAILABILITY = {"unknown", "available", "expired"}
INACTIVE = {"cancelled", "missed"}
FINAL_OUTCOMES = {"passed", "failed"}
DATE_FIELDS = ("invited_at", "started_at", "completed_at", "outcome_recorded_at")
EDITABLE = ("type", "name", "round_number", "number_source", "sequence", "priority", "execution_status", "outcome",
            "assessment_availability", "application_inactive", "note", *DATE_FIELDS)


class RevisionConflict(ValueError):
    pass


def lifecycle_of(application, has_rounds=False, *, inactive=False):
    status = application.status
    if application.recruitment_end:
        return application.recruitment_end
    if status in {"rejected", "withdrawn"}:
        return status
    if status == "returned":
        return "closed"
    if status == "offer":
        return "offer_received"
    if inactive:
        return "inactive"
    if has_rounds or status in {"assessment", "interview"}:
        return "in_process"
    if status in {"submitted", "confirmed"}:
        return "submitted"
    return "submitting" if status in {"executing", "ready_to_submit", "submit_unknown"} else "preparing"


def lifecycle_for_rounds(application, rounds):
    return lifecycle_of(application, bool(rounds), inactive=any(row.application_inactive for row in rounds))


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value is None:
        return None
    if not isinstance(value, datetime):
        raise ValueError("invalid timestamp")
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _iso(value):
    return value.isoformat() if value is not None else None


def _snapshot(row):
    return {k: _iso(getattr(row, k)) if k in DATE_FIELDS else getattr(row, k) for k in EDITABLE}


def _stopped(execution, outcome, availability):
    return execution in INACTIVE | {"completed"} or outcome in FINAL_OUTCOMES or availability == "expired"


def round_stopped(row):
    return _stopped(row.execution_status, row.outcome, row.assessment_availability)


def audit(s, row, change, *, source, at=None, before=None, after=None, source_mail_id=None):
    s.add(RecruitmentAudit(round_id=row.id, at=at or now(), source=source, change=change,
                           before=before or {}, after=after or {}, source_mail_id=source_mail_id))


def _apply(row, fields, source, at):
    values = {k: fields[k] for k in EDITABLE if k in fields}
    for key in DATE_FIELDS:
        if key in values:
            values[key] = _utc(values[key])
    for key, allowed in (("type", TYPES), ("execution_status", EXECUTIONS), ("outcome", OUTCOMES),
                         ("assessment_availability", AVAILABILITY)):
        if key in values and (not isinstance(values[key], str) or values[key] not in allowed):
            raise ValueError("invalid " + key)
    for key in ("round_number", "sequence", "priority"):
        if key in values and values[key] is not None:
            value = values[key]
            if type(value) is not int or not (1 if key == "round_number" else 0) <= value <= 10000:
                raise ValueError("invalid " + key)
    for key, size in (("name", 180), ("note", 4000)):
        if key in values:
            value = values[key]
            if value is not None and (not isinstance(value, str) or len(value) > size):
                raise ValueError("invalid " + key)
            values[key] = (value or "").strip()
    if values.get("priority", 0) is None:
        values["priority"] = 0
    if "application_inactive" in values and type(values["application_inactive"]) is not bool:
        raise ValueError("invalid application_inactive")
    if row.type in ASSESSMENTS and values.get("type", row.type) not in ASSESSMENTS:
        values.setdefault("assessment_availability", "unknown")
    availability = values.get("assessment_availability", row.assessment_availability)
    if availability != "unknown" and values.get("type", row.type) not in ASSESSMENTS:
        raise ValueError("assessment availability requires an assessment round")
    if availability != "expired":
        if values.get("application_inactive"):
            raise ValueError("an application pause requires an expired assessment")
        if row.application_inactive:
            values["application_inactive"] = False
    values.pop("number_source", None)
    if "round_number" in values and values["round_number"] != row.round_number:
        values["number_source"] = ("employer" if source == "mail" else "user") if values["round_number"] is not None else None
    execution = values.get("execution_status", row.execution_status)
    outcome = values.get("outcome", row.outcome)
    if source == "mail":
        if row.execution_status in {"completed", "missed"} and execution != row.execution_status:
            raise ValueError("conflicting execution status")
        if row.outcome in {"passed", "failed"} and outcome != row.outcome:
            raise ValueError("conflicting result")
    if execution in INACTIVE:
        if outcome not in {"unknown", "not_applicable"}:
            raise ValueError("result conflicts with execution status")
        values["outcome"] = "not_applicable"
    elif outcome == "not_applicable" and "execution_status" in values and row.execution_status in INACTIVE:
        values["outcome"] = "unknown"
    if execution == "completed" and execution != row.execution_status and source != "migration":
        values.setdefault("completed_at", at)
        if outcome == "unknown" and "outcome" not in fields:
            values["outcome"] = "pending_feedback"
    elif execution != "completed" and execution != row.execution_status and row.completed_at:
        values.setdefault("completed_at", None)
    if execution == "in_progress" and row.started_at is None and source != "migration":
        values.setdefault("started_at", at)
    if values.get("outcome", row.outcome) != row.outcome:
        values.setdefault("outcome_recorded_at", at if values["outcome"] in {"passed", "failed"} else None)
    for key, value in values.items():
        setattr(row, key, value)


def create(s, application, *, source="user", at=None, source_mail_id=None, migration_key=None, **fields):
    at = _utc(at or now())
    row = RecruitmentRound(application_id=application.id, type="other", name="", priority=0, note="",
                           execution_status="unknown", outcome="unknown", assessment_availability="unknown",
                           application_inactive=False, source=source,
                           migration_key=migration_key, created_at=at, updated_at=at)
    _apply(row, fields, source, at)
    if source == "user":
        row.user_edited_at = at
    s.add(row)
    s.flush()
    if source != "migration":
        audit(s, row, "created", source=source, at=at, after=_snapshot(row), source_mail_id=source_mail_id)
    return row


def update(s, row, *, source="user", at=None, revision=None, source_mail_id=None, **fields):
    if revision is not None and revision != row.revision:
        raise RevisionConflict("round changed")
    at = _utc(at or now())
    before = _snapshot(row)
    _apply(row, fields, source, at)
    after = _snapshot(row)
    if before != after:
        if source == "user":
            row.user_edited_at = at
        row.updated_at = _utc(now())
        s.flush()
        audit(s, row, "updated", source=source, at=at, before=before, after=after, source_mail_id=source_mail_id)
        from . import reminders

        stopped_before = _stopped(before["execution_status"], before["outcome"], before["assessment_availability"])
        stopped_after = round_stopped(row)
        if stopped_before != stopped_after:
            if stopped_after:
                reminders.suspend_round(s, row.id)
            elif (application := s.get(Application, row.application_id)) is not None and lifecycle_of(application) not in TERMINAL:
                if before["assessment_availability"] != "expired" or row.assessment_availability == "unknown":
                    reminders.resume_round(s, row.id)
                reminders.close_round_review(s, row.id, "assessment_expired")
        if before["assessment_availability"] != "expired" and row.assessment_availability == "expired":
            reminders.mark_assessment_expired(s, row.id)
            if source == "user" and source_mail_id is None and (application := s.get(Application, row.application_id)) is not None:
                title = f"{application.job.company} · {application.job.title}"
                reminders.record_round_review(s, row, "assessment_expired", title, "", None)
    return row


def _event_input(when, original_zone, applicant_zone, all_day):
    if not when:
        return None
    value = datetime.fromisoformat(when) if isinstance(when, str) else when
    if all_day:
        return value.date().isoformat()
    if original_zone and applicant_zone:
        value = value.replace(tzinfo=ZoneInfo(applicant_zone)).astimezone(ZoneInfo(original_zone))
    return value.replace(tzinfo=None).isoformat(timespec="minutes")


def event_json(todo, *, applicant_zone=None):
    p = todo.payload or {}
    category = p.get("category") or todo.kind
    meeting = p.get("recruitment_event", "meeting" if category == "interview" else "deadline") == "meeting"
    original_zone = p.get("original_timezone") or p.get("due_zone") or None
    applicant_zone = clock.zone_name() if applicant_zone is None else applicant_zone
    original_zone_for_input = original_zone if original_zone and applicant_zone and clock.valid(original_zone) and clock.valid(applicant_zone) else None
    all_day = bool(p.get("date_only"))
    input_date = _event_input(todo.due_at, original_zone_for_input, applicant_zone, all_day)
    input_end = _event_input(p.get("end_at"), original_zone_for_input, applicant_zone, all_day)
    status = event_status(todo)
    return {"id": todo.id, "kind": category, "status": status,
            "start_at": _iso(todo.due_at) if meeting else None, "end_at": p.get("end_at") or None,
            "due_at": _iso(todo.due_at) if not meeting else None, "timezone": p.get("original_timezone") or p.get("due_zone") or None,
            "original_time": p.get("original_time") or p.get("due_said") or None, "original_end": p.get("original_end") or None,
            "all_day": all_day, "input_start_at": input_date if meeting else None,
            "input_due_at": input_date if not meeting else None, "input_end_at": input_end,
            "input_timezone": original_zone_for_input, "deadline": p.get("deadline")}


def event_status(todo):
    p = todo.payload or {}
    if p.get("cancelled"):
        return "cancelled"
    status = p.get("recruitment_event_status")
    if status in {"completed", "missed", "superseded"}:
        return status
    if p.get("assessment_expired"):
        return "expired"
    if (deadline := p.get("deadline")) and deadline.get("status") != "confirmed":
        return "deadline_" + deadline["status"]
    return status or todo.status


def _temporal(events, at):
    dated = []
    for event in events:
        if event["status"] in {"cancelled", "dismissed", "superseded", "expired", "deadline_conflict", "deadline_candidate"}:
            continue
        date = event["end_at"] or event["start_at"] or event["due_at"]
        if date:
            when = datetime.fromisoformat(date)
            if when.tzinfo:
                when = clock.to_local(when)
            if event["all_day"]:
                when += timedelta(days=1)
            dated.append((when, event))
    if not dated:
        return None, None
    upcoming = [(when, event) for when, event in dated if when >= at]
    when, event = min(upcoming, key=lambda pair: pair[0]) if upcoming else max(dated, key=lambda pair: pair[0])
    if upcoming:
        return ("due_soon" if when - at <= timedelta(hours=24) else "upcoming"), event
    return ("past_scheduled_time" if event["start_at"] else "overdue"), event


def _action(aid, rid, kind, owner, priority, *, due_at=None, target_ref=None):
    return dict(type=kind, owner=owner, application_id=aid, round_id=rid, due_at=due_at,
                priority=priority, target_ref=target_ref, reason_code=kind)


def _round_action(row, prep, reviewed, temporal, event, pending, information_sent, recovery, deadline_review, deadline, historical):
    execution, outcome = row.execution_status, row.outcome
    aid, rid = row.application_id, row.id
    if row.assessment_availability == "expired" and execution != "completed" and outcome not in FINAL_OUTCOMES:
        kind = "review_extension" if recovery and (recovery.payload or {}).get("extension_available") else "review_expired_assessment"
        return _action(aid, rid, kind, "user", 5,
                       target_ref=f"todo:{recovery.id}" if recovery and recovery.status == "open" else f"round:{rid}")
    if execution in INACTIVE:
        return None
    due = (event["due_at"] or event["start_at"]) if event else None
    prep_ref = f"prep:{prep.id}" if prep else None
    if execution == "completed":
        if prep and not reviewed:
            return _action(aid, rid, "record_retrospective", "user", 60, target_ref=prep_ref)
        return _action(aid, rid, "wait_for_feedback", "employer", 90) if outcome in {"unknown", "pending_feedback"} else None
    if outcome in {"passed", "failed"}:
        return None
    if deadline and deadline["status"] != "confirmed":
        return _action(aid, rid, "resolve_deadline", "user", 12,
                       target_ref=f"todo:{deadline_review.id}" if deadline_review else f"round:{rid}")
    if pending and (pending.payload or {}).get("category") == "info_request":
        return _action(aid, rid, "provide_information", "user", 15,
                       due_at=_iso(pending.due_at), target_ref=f"todo:{pending.id}")
    if row.type in INFORMATION or (row.type == "other" and (pending or information_sent)):
        if information_sent and not pending:
            owner = "external_party" if row.type in INFORMATION else "employer"
            return _action(aid, rid, "wait_for_feedback", owner, 90)
        return _action(aid, rid, "provide_information", "user", 15,
                       due_at=due or (_iso(pending.due_at) if pending else None), target_ref=f"todo:{pending.id}" if pending else None)
    if temporal in {"overdue", "past_scheduled_time"}:
        return _action(aid, rid, "confirm_completion", "user", 10, due_at=due)
    if row.type == "offer_discussion":
        return _action(aid, rid, "review_offer", "user", 20, due_at=due)
    if execution == "awaiting_scheduling" or (execution == "invited" and row.type not in ASSESSMENTS and not event):
        return _action(aid, rid, "schedule", "user", 20, due_at=_iso(pending.due_at) if pending else None,
                       target_ref=f"todo:{pending.id}" if pending else None)
    if execution == "unknown" and not event:
        if historical:
            return None
        if row.type in ASSESSMENTS and row.invited_at:
            return _action(aid, rid, "complete_assessment", "user", 30, target_ref=f"round:{rid}")
        return _action(aid, rid, "update_recruitment_status", "user", 55, target_ref=f"round:{rid}")
    if execution == "unknown" and row.type in ASSESSMENTS:
        return _action(aid, rid, "complete_assessment", "user", 15 if temporal == "due_soon" else 30,
                       due_at=due, target_ref=f"todo:{event['id']}")
    if row.type in ASSESSMENTS and (execution == "in_progress" or temporal == "due_soon" or (prep and prep.status == "done")):
        return _action(aid, rid, "complete_assessment", "user", 15 if temporal == "due_soon" else 30, due_at=due)
    if prep and prep.status in {"done", "to_review"}:
        return (_action(aid, rid, "attend_interview", "user", 30, due_at=due, target_ref=f"todo:{event['id']}")
                if event and event["start_at"] else None)
    return _action(aid, rid, "continue_preparation" if prep else "prepare", "user",
                   30 if temporal == "due_soon" else 45, due_at=due, target_ref=prep_ref)


def context(s, application_id=None):
    query = s.query(RecruitmentRound).order_by(RecruitmentRound.id)
    if application_id is not None:
        query = query.filter_by(application_id=application_id)
    rounds = defaultdict(list)
    for row in query:
        rounds[row.application_id].append(row)
    ids = [row.id for rows in rounds.values() for row in rows]
    todos, mails, preps = defaultdict(list), defaultdict(list), {}
    reviewed = set()
    if ids:
        for row in s.query(Todo).filter(Todo.round_id.in_(ids)).order_by(Todo.id):
            todos[row.round_id].append(row)
        for rid, mid in s.query(MailEvent.round_id, MailEvent.message_id).filter(MailEvent.round_id.in_(ids)).order_by(MailEvent.id):
            mails[rid].append(mid)
        # Match the canonical session used by the Calendar and Preparation entry points.
        for prep in s.query(PrepSession).filter(PrepSession.round_id.in_(ids)).order_by(PrepSession.id):
            preps.setdefault(prep.round_id, prep)
        if preps:
            reviewed = {sid for (sid,) in s.query(PrepExperience.session_id).filter(
                PrepExperience.session_id.in_([p.id for p in preps.values()]), PrepExperience.confirmed_at.isnot(None))}
    return rounds, todos, mails, preps, reviewed


def overview(application, data, *, at=None, applicant_zone=None):
    from .prep.sessions import plan_progress

    rounds, todos, mails, preps, reviewed = data
    rows = rounds.get(application.id, ())
    lifecycle = lifecycle_for_rounds(application, rows)
    at = at or clock.now()
    applicant_zone = clock.zone_name() if applicant_zone is None else applicant_zone
    items, actions, active = [], [], []
    for row in sorted(rows, key=lambda r: (r.sequence is None, r.sequence or 0, r.id)):
        related = todos.get(row.id, ())
        events = [event_json(t, applicant_zone=applicant_zone) for t in related if t.kind in {"followup", "note"} and t.due_at is not None and not (t.payload or {}).get("tracking_only")]
        temporal, event = _temporal(events, at) if row.execution_status not in INACTIVE | {"completed"} and row.assessment_availability != "expired" else (None, None)
        prep = preps.get(row.id)
        open_cards = [t for t in related if t.status == "open" and not (t.payload or {}).get("round_review")]
        pending = next((t for t in open_cards if (t.payload or {}).get("category") == "info_request"), None)
        if pending is None:
            pending = next((t for t in open_cards if (t.payload or {}).get("tracking_only")), None)
        recovery = next((t for t in reversed(related) if (t.payload or {}).get("round_review") == "assessment_expired"), None)
        deadline_review = next((t for t in related if t.status == "open" and (t.payload or {}).get("round_review") == "deadline"), None)
        deadline = next((e["deadline"] for e in events if e["status"] not in {"cancelled", "dismissed", "superseded"}
                         and e["deadline"]), None)
        information_sent = any(t.kind == "followup" and t.status == "done" and
                               (t.payload or {}).get("category") == "info_request" and not (t.payload or {}).get("recruitment_inactive")
                               for t in related)
        historical = bool(events) and all(e["status"] in {"cancelled", "dismissed", "superseded"} for e in events)
        action = _round_action(row, prep, prep and prep.id in reviewed, temporal, event, pending, information_sent,
                               recovery, deadline_review, deadline, historical) if lifecycle not in TERMINAL else None
        if action:
            actions.append(action)
        if lifecycle not in TERMINAL and row.execution_status not in INACTIVE and row.assessment_availability != "expired" and (
            row.execution_status != "completed" and row.outcome not in {"passed", "failed"} or row.outcome in {"unknown", "pending_feedback"} or action
        ):
            active.append(row.id)
        items.append({**_snapshot(row), "id": row.id, "application_id": row.application_id, "revision": row.revision,
                      "source": row.source, "temporal_status": temporal, "events": events, "mail_ids": mails.get(row.id, []), "deadline": deadline,
                      "preparation": {"id": prep.id, "status": prep.status, "progress": plan_progress(prep)} if prep else None})
    if lifecycle == "offer_received" and not any(a["type"] == "review_offer" for a in actions):
        actions.append(_action(application.id, None, "review_offer", "user", 20))
    priorities = {item["id"]: item["priority"] for item in items}
    actions.sort(key=lambda a: (a["priority"], a["due_at"] is None, a["due_at"] or "", -priorities.get(a["round_id"], 0), a["round_id"] or 0))
    primary = next((a["round_id"] for a in actions if a["round_id"] in active or a["type"] in {"review_extension", "review_expired_assessment"}), None)
    if primary is None:
        primary = max(active, key=priorities.get) if active else items[-1]["id"] if items else None
    return lifecycle, {"rounds": items, "active_round_ids": active, "primary_round_id": primary, "actions": actions, "today": at.date().isoformat()}


def reassign(s, row, *, event_ids=(), mail_ids=(), preparation_id=None):
    """Move selected evidence inside one application while preserving its row IDs and history."""
    from . import mail_outcomes
    from .reminders import category_for

    preparation = {}
    for event_id in event_ids:
        item = s.get(Todo, event_id)
        if item is None or item.kind not in {"followup", "note"} or item.due_at is None:
            raise ValueError("invalid calendar reference")
        p = item.payload or {}
        previous = s.get(RecruitmentRound, item.round_id) if item.round_id is not None else None
        previous_application = previous.application_id if previous else p.get("application_id")
        if str(previous_application or "") != str(row.application_id):
            raise ValueError("calendar references must belong to this application")
        if item.round_id == row.id:
            continue
        old_id = item.round_id
        item.round_id = row.id
        item.kind = "followup"
        item.payload = {**p, "application_id": row.application_id, "category": category_for(row.type)}
        for card in s.query(Todo).filter(Todo.kind == "checkin", Todo.payload["item_id"].as_integer() == item.id):
            card.round_id = row.id
        for prep in s.query(PrepSession).filter_by(todo_id=item.id, application_id=row.application_id):
            preparation[prep.id] = prep
        audit(s, row, "linked", source="user", before={"round_id": old_id}, after={"round_id": row.id, "event_id": item.id})
    for message_id in mail_ids:
        mail = s.query(MailEvent).filter_by(application_id=row.application_id, message_id=message_id).one_or_none()
        if mail is None or not mail_outcomes.can_reassign_to_round(mail):
            raise ValueError("invalid mail reference")
        old_id = mail.round_id
        if old_id != row.id:
            mail.round_id = row.id
            if mail.recruitment_signal:
                mail.recruitment_signal = {**mail.recruitment_signal, "disposition": "associated", "reason": ""}
            audit(s, row, "linked", source="user", before={"round_id": old_id},
                  after={"round_id": row.id}, source_mail_id=message_id)
    if preparation_id is not None:
        prep = s.get(PrepSession, preparation_id)
        if prep is None or prep.application_id != row.application_id:
            raise ValueError("invalid preparation reference")
        if prep.todo_id is not None and (item := s.get(Todo, prep.todo_id)) is not None and item.round_id not in (None, row.id):
            prep.todo_id = None
        preparation[prep.id] = prep
    for prep in preparation.values():
        old_id = prep.round_id
        if old_id != row.id:
            prep.round_id = row.id
            if prep.key == f"round:{old_id}":
                prep.key = f"transferred:{prep.id}"
            audit(s, row, "linked", source="user", before={"round_id": old_id},
                  after={"round_id": row.id, "preparation_id": prep.id})
    row.user_edited_at = row.updated_at = _utc(now())


def audit_entries(s, application_id):
    for e in s.query(RecruitmentAudit).join(RecruitmentRound).filter(RecruitmentRound.application_id == application_id):
        yield {"at": _iso(e.at), "kind": "recruitment", "round_id": e.round_id, "change": e.change, "source": e.source,
               "before": e.before, "after": e.after, "source_mail_id": e.source_mail_id}
