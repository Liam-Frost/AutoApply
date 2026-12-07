"""Resolve evidence copied from recruitment mail against an application's rounds."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from . import db, llm
from .models import Application, MailEvent, RecruitmentRound, Todo


KINDS = (
    "", "invitation", "reminder", "scheduling_request", "schedule_confirmation", "reschedule", "cancellation",
    "completion", "outcome", "next_round", "additional_information", "background_check", "reference_check", "offer",
    "assessment_expired", "assessment_extended",
)
ROUND_TYPES = (
    "", "online_assessment", "video_assessment", "recruiter_screening", "interview", "technical_interview",
    "behavioral_interview", "hiring_manager_interview", "system_design_interview", "case_interview",
    "panel_interview", "portfolio_review", "final_interview", "team_matching", "background_check",
    "reference_check", "offer_discussion", "other",
)
OUTCOMES = ("", "pending_feedback", "passed", "failed", "not_applicable")
CANCELLATIONS = ("", "event", "round")
TIMING = ("", "appointment", "deadline")
OPENING = {"invitation", "next_round", "scheduling_request", "background_check", "reference_check"}
SCHEDULING = {"invitation", "next_round", "scheduling_request", "schedule_confirmation", "reschedule"}
ASSESSMENTS = {"online_assessment", "video_assessment"}
CLOSED = {"completed", "cancelled", "missed"}
AVAILABILITY_SIGNALS = {"assessment_expired", "assessment_extended"}
_EXPIRED_WORDS = re.compile(r"(?:^|[.!。]\s*)(?:(?:your|the) )?(?:assessment(?: link| invitation)?|test link) (?:has |had |is |was |already )*expired(?=[.!。]|$)|"
                            r"(?:^|[。！])(?:您的|你的)?(?:测评|测试)(?:链接|邀请)?(?:已|已经)过期(?=[。！]|$)|"
                            r"(?:^|[.!]\s*)(?:votre |l’)?(?:évaluation|lien d’évaluation) (?:a|est) expiré[e]?(?=[.!]|$)", re.I)
_PAUSE_WORDS = re.compile(r"\bapplication (?:is |has become )?(?:temporarily inactive|currently inactive|no longer active|no longer valid)\b|"
                          r"申请(?:目前|当前|暂时)?(?:已)?(?:失效|无效)", re.I)
_EXTENSION_WORDS = re.compile(r"\b(?:you may|you can|you are able to) (?:request an extension|extend|reactivate|restore)\b|"
                              r"(?:你|您)?可以(?:申请)?(?:续期|延期|恢复)", re.I)
_CANCELLATION_WORDS = re.compile(r"\bcancell?ed\b|取消|annulé", re.I)
_INVITATION_REFERENCE = re.compile(r"\b(?:original|first|initial|assessment) invitation\b|\b(?:the|your) invitation\b|"
                                   r"\binvitation initiale\b|原(?:始)?邀请|首次邀请", re.I)

SCHEMA = llm.obj({
    "kind": {"type": "string", "enum": KINDS,
             "description": "The recruitment fact stated by the sender, or empty. next_round is an explicitly NEW round. "
                            "outcome concerns one round. Only use completion when the sender confirms actual completion. "
                            "Use assessment_expired when the sender states assessment access has expired, even if the "
                            "application is temporarily inactive. Use assessment_extended only for a confirmed renewal "
                            "of the same assessment, never when it is merely offered or requested."},
    "round_type": {"type": "string", "enum": ROUND_TYPES},
    "timing": {"type": "string", "enum": TIMING,
               "description": "appointment for a booked meeting; deadline for work to complete or time to respond."},
    "assessment_link": {"type": "string", "description": "The exact personalized launch URL for this assessment only, "
                                                         "never a generic login, booking or guide URL. Empty if absent."},
    "round_number": {"type": "integer", "description": "The explicitly written ordinal, or 0. Never guess."},
    "round_name": {"type": "string", "description": "Exact employer wording for the recruiting activity, or empty."},
    "external_id": {"type": "string", "description": "Exact provider round/assessment identifier as written in the mail, "
                                                  "not a job reference, URL or access code. Empty if absent."},
    "schedule_id": {"type": "string", "description": "Exact calendar invitation UID or explicit session identifier, "
                                                  "distinct from the round id. Empty if absent."},
    "cancellation_scope": {"type": "string", "enum": CANCELLATIONS,
                           "description": "event if one appointment is called off, round only when the whole activity is "
                                          "explicitly cancelled, otherwise empty."},
    "outcome": {"type": "string", "enum": OUTCOMES,
                "description": "An explicit outcome for only this round. Empty if none or if only a later invitation."},
    "application_pause": {"type": "string", "description": "Exact quote explicitly stating this application is temporarily inactive "
                                                                "or invalid because the assessment expired. Empty otherwise."},
    "extension_evidence": {"type": "string", "description": "Exact quote stating the applicant may extend or restore an expired "
                                                                 "assessment. Empty if no recovery is offered."},
    "extension_link": {"type": "string", "description": "Exact URL for the user to review the offered assessment extension. "
                                                             "Not an assessment launch URL. Empty if absent."},
    "evidence": {"type": "string",
                 "description": "One contiguous quote from the latest message that states this fact. Ignore quoted "
                                "older messages and forwarded content. Empty if no fact."},
})


def _choice(value: Any, valid: tuple[str, ...]) -> str:
    return value if isinstance(value, str) and value in valid else ""


def _literal(value: Any, text: str, limit: int = 300) -> str:
    value = " ".join(str(value or "").split())
    return value[:limit] if value and value in text else ""


def _explicit_number(number: Any, text: str) -> int | None:
    if type(number) is not int or not 0 < number < 100:
        return None
    markers = rf"(?:round|stage|étape|entretien|assessment|évaluation)\s*(?:(?:no\.?|n°|#)\s*)?{number}\b|\b{number}(?:st|nd|rd|th|e|ème)[ -]+(?:round|assessment|interview|entretien|étape)|第\s*{number}\s*(?:轮|輪|次)|\b(?:oa|va)\s*{number}\b"
    return number if re.search(markers, text, re.I) else None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest() if value else ""


def latest_text(subject: str, body: str) -> str:
    latest = []
    for line in body[:8000].splitlines():
        if re.match(r"^\s*(?:On .+ wrote:|Le .+ a écrit\s*:|[-_ ]{4,}\s*Original Message\s*[-_ ]{4,}|Begin forwarded message:)", line, re.I):
            break
        if not line.lstrip().startswith(">"):
            latest.append(line)
    return " ".join((subject + " " + " ".join(latest)).split())


def legacy_expiry(evidence: str) -> dict[str, str]:
    """Recover an old cancellation only from the stored source quote."""
    if not _EXPIRED_WORDS.search(evidence) or _CANCELLATION_WORDS.search(evidence):
        return {}
    return {"kind": "assessment_expired", "application_pause": evidence if _PAUSE_WORDS.search(evidence) else "",
            "extension_evidence": evidence if _EXTENSION_WORDS.search(evidence) else "", "extension_link": "", "cancellation_scope": ""}


def extract(facts: dict[str, Any], subject: str, body: str, links: list[dict[str, str]]) -> dict[str, Any] | None:
    """Validate copied identifiers and evidence against text supplied to triage."""
    raw = facts.get("recruitment")
    if not isinstance(raw, dict):
        return None
    kind = _choice(raw.get("kind"), KINDS)
    round_type = _choice(raw.get("round_type"), ROUND_TYPES)
    category = facts.get("category")
    round_type = {"background_check": "background_check", "reference_check": "reference_check"}.get(kind, round_type)
    text = latest_text(subject, body)
    evidence = _literal(raw.get("evidence"), text)
    expiry = legacy_expiry(evidence) if category == "assessment" and kind == "cancellation" else {}
    kind = expiry.get("kind", kind)
    if kind in AVAILABILITY_SIGNALS:
        round_type = round_type if round_type in ASSESSMENTS else "online_assessment"
    elif kind == "offer" or category in {"offer", "confirmation", "other"} or (category == "rejection" and kind != "outcome"):
        return None
    if not round_type and category in {"interview", "assessment"}:
        round_type = "interview" if category == "interview" else ""
    if not kind and category not in {"assessment", "interview"}:
        return None
    if kind == "additional_information" and not round_type:
        return None
    personalized = raw.get("assessment_link") if round_type in ASSESSMENTS else None
    launch_key = next((_digest(link["url"]) for link in links if link["url"] == personalized), "")
    recovery = _literal(raw.get("extension_evidence"), text) if kind == "assessment_expired" else ""
    return {
        "kind": kind,
        "round_type": round_type,
        "round_number": _explicit_number(raw.get("round_number"), text) if evidence else None,
        "round_name": _literal(raw.get("round_name"), text, 120),
        "job_title": _literal(facts.get("job_title"), text, 200),
        "external_id": _digest(_literal(raw.get("external_id"), text)),
        "schedule_id": _digest(_literal(raw.get("schedule_id"), text)),
        "link_keys": [launch_key] if launch_key else [],
        "timing": _choice(raw.get("timing"), TIMING),
        "cancellation_scope": _choice(raw.get("cancellation_scope"), CANCELLATIONS),
        "outcome": _choice(raw.get("outcome"), OUTCOMES),
        "application_pause": _literal(raw.get("application_pause"), text) if kind == "assessment_expired" else "",
        "extension_evidence": recovery,
        "extension_link": next((link["url"] for link in links if link["url"] == raw.get("extension_link")), "") if recovery else "",
        "evidence": evidence,
        "disposition": "unplaced",
        **expiry,
    }


def dated_asks(asks: dict[str, Any], subject: str, body: str, received: datetime | None, *,
               invitation: datetime | None = None) -> dict[str, Any]:
    """Resolve an explicitly stated relative deadline with the sender's original wording as evidence."""
    if asks.get("due_from") != "period":
        return asks
    from . import clock

    result = dict(asks)
    result.pop("due", None)
    result.pop("due_end", None)
    phrase = _literal(asks.get("due_text"), latest_text(subject, body)).lower()
    found = re.search(r"(\d{1,3}|one|a|an|un|une|一|两)\s*(business[ -]+)?(days?|jours?|weeks?|semaines?|hours?|heures?|天|周|週|小时)", phrase)
    if not found or found.group(2):
        return result
    if _INVITATION_REFERENCE.search(phrase):
        result["due_anchor"] = "invitation"
        received = invitation
    if received is None:
        return result
    amount, _, units = found.groups()
    quantity = int(amount) if amount.isdigit() else 2 if amount == "两" else 1
    if not 0 < quantity <= 90:
        return result
    result["due_reference_at"] = received.isoformat()
    if units.startswith(("hour", "heure", "小时")):
        deadline = clock.to_local(_time(received) + timedelta(hours=quantity))
        result["due"] = deadline.isoformat(timespec="minutes")
        result["due_zone"] = "applicant"
        result["due_offset"] = {"hours": quantity}
    else:
        days = quantity * (7 if units.startswith(("week", "semaine", "周", "週")) else 1)
        zone = str(asks.get("due_zone") or "")
        if clock.valid(zone):
            reference_day = _time(received).astimezone(ZoneInfo(zone)).date()
        elif zone == clock.APPLICANT or received.tzinfo is None:
            reference_day = clock.to_local(received).date()
        else:
            reference_day = received.date()
        result["due"] = (reference_day + timedelta(days=days)).isoformat()
        result["due_offset"] = {"days": days}
    return result


def _time(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _compatible(round_type: str, row: RecruitmentRound, *, availability_notice: bool = False) -> bool:
    return not round_type or row.type == round_type or (
        availability_notice and round_type in ASSESSMENTS and row.type in ASSESSMENTS
    ) or (
        "interview" in {round_type, row.type}
        and all(value == "interview" or value.endswith("_interview") for value in (round_type, row.type))
    )


def _identifiers(signal: dict[str, Any]) -> set[tuple[str, str]]:
    keys = {(key, signal[key]) for key in ("external_id", "schedule_id") if signal.get(key)}
    keys.update(("launch", value) for value in signal.get("link_keys") or [])
    return keys


def _external_ids(linked: list[MailEvent], round_id: int) -> set[str]:
    return {(event.recruitment_signal or {})["external_id"] for event in linked
            if event.round_id == round_id and (event.recruitment_signal or {}).get("external_id")}


def _identity(rows: list[RecruitmentRound], linked: list[MailEvent], mail: MailEvent, signal: dict[str, Any]) -> tuple[RecruitmentRound | None, str]:
    compatible = [row for row in rows if _compatible(signal["round_type"], row, availability_notice=signal["kind"] in AVAILABILITY_SIGNALS)]
    ids, number, opening = _identifiers(signal), signal.get("round_number"), signal["kind"] in OPENING
    by_id = {event.round_id for event in linked if ids & _identifiers(event.recruitment_signal or {})}
    if by_id:
        direct = [row for row in compatible if row.id in by_id and (not number or row.round_number in (None, number))]
        return (direct[0], "") if len(direct) == len(by_id) == 1 else (None, "conflicting_identity")

    if number and signal["round_type"]:
        numbered = [row for row in compatible if row.round_number == number]
        if len(numbered) > 1:
            return None, "ambiguous_round"
        if numbered:
            other_ids = _external_ids(linked, numbered[0].id)
            if signal.get("external_id") and other_ids and signal["external_id"] not in other_ids:
                return None, "conflicting_identity"
            return numbered[0], ""

    if not opening and mail.thread_id:
        threaded = {event.round_id for event in linked if event.thread_id == mail.thread_id}
        matches = [row for row in compatible if row.id in threaded and (not number or row.round_number in (None, number))]
        if len(matches) == 1:
            other_ids = _external_ids(linked, matches[0].id)
            if signal.get("external_id") and other_ids and signal["external_id"] not in other_ids:
                return None, "conflicting_identity"
            return matches[0], ""
        if matches:
            return None, "ambiguous_round"

    if not opening and signal.get("via_party"):
        # A third party the application's file names writes about the step it does, in a conversation of its own: the
        # one open round of that step is the one. None yet: its own mail says the step is under way - the round is made.
        # (Only when nothing above ties it to a round: in the conversation of a finished round, it is that round's.)
        open_ = [row for row in compatible if row.execution_status not in CLOSED]
        if len(open_) == 1:
            return open_[0], ""
        if not compatible and signal.get("round_type"):
            return None, ""

    if not opening:
        return (None, "") if not compatible and signal["kind"] == "schedule_confirmation" else (None, "unidentified_round")
    if not compatible or signal["kind"] == "next_round":
        return None, ""
    if number and all(row.round_number and row.round_number != number for row in compatible):
        return None, ""
    external = signal.get("external_id")
    if external and all(_external_ids(linked, row.id) for row in compatible):
        return None, ""
    return None, "ambiguous_round"


def _fact_fields(signal: dict[str, Any], asks: dict[str, Any]) -> dict[str, str]:
    kind = signal["kind"]
    if kind == "completion":
        return {"execution_status": "completed", "outcome": signal.get("outcome") or "pending_feedback"}
    if kind == "assessment_expired":
        fields = {"assessment_availability": "expired"}
        if signal.get("application_pause"):
            fields["application_inactive"] = True
        return fields
    if kind == "assessment_extended":
        return {"assessment_availability": "available", "application_inactive": False}
    if kind == "outcome":
        return {"outcome": signal["outcome"]} if signal.get("outcome") else {}
    if kind == "cancellation":
        if signal.get("cancellation_scope") == "round":
            return {"execution_status": "cancelled", "outcome": "not_applicable"}
        return {}
    if kind in {"background_check", "reference_check"}:
        return {"execution_status": "pending"}
    if kind in SCHEDULING:
        from .reminders import due_of

        due, facts = due_of(asks)
        if signal["round_type"] in ASSESSMENTS:
            return {"execution_status": "pending", "assessment_availability": "available"} if kind in OPENING else {"execution_status": "pending"}
        if kind == "scheduling_request":
            return {"execution_status": "awaiting_scheduling"}
        if signal.get("timing") != "deadline" and due is not None and not facts["date_only"]:
            return {"execution_status": "scheduled"}
        return {"execution_status": "invited"} if kind in OPENING else {}
    return {}


def _record(mail: MailEvent, signal: dict[str, Any], disposition: str, reason: str = "") -> str:
    mail.recruitment_signal = {**signal, "disposition": disposition, "reason": reason}
    return disposition


def apply(s: Any, application: Application, mail: MailEvent, *, decision: str = "", target: RecruitmentRound | None = None) -> str:
    """Associate one source mail and apply only attributable facts. All writes belong to the caller's transaction."""
    from . import recruitment

    signal = dict(mail.recruitment_signal or {})
    if not signal:
        return "legacy"
    if signal.get("disposition") in {"applied", "associated", "ignored", "stale"} and not decision:
        return str(signal["disposition"])
    if decision == "ignore":
        mail.round_id = None
        return _record(mail, signal, "ignored")
    if not decision and (not signal.get("kind") or not signal.get("evidence")):
        return _record(mail, signal, "review", "insufficient_evidence")

    rows = s.query(RecruitmentRound).filter_by(application_id=application.id).all()
    linked = [event for event in s.query(MailEvent).filter(MailEvent.application_id == application.id,
                                                           MailEvent.round_id.isnot(None), MailEvent.id != mail.id)
              if not event.recruitment_signal or event.recruitment_signal.get("disposition") in {"applied", "associated"}]
    if decision:
        row, doubt = target, ""
    else:
        row, doubt = _identity(rows, linked, mail, signal)
    if doubt:
        return _record(mail, signal, "review", doubt)
    if signal.get("acknowledged_only") and not decision:
        # (mail.receipt_completes_step: a third party's receipt only joins the round of its step, which stays as it was)
        if row is None:
            return _record(mail, signal, "review", "unidentified_round")
        mail.round_id = row.id
        return _record(mail, signal, "associated")

    kind, received = signal["kind"], mail.received_at
    asks = dict(mail.asks or {})
    if asks.get("due_anchor") == "invitation":
        invitation = row.invited_at if row is not None else received if kind in OPENING else None
        if invitation is not None:
            asks = dated_asks(asks, "", asks.get("due_text") or "", received, invitation=_time(invitation))
            mail.asks = asks
    fields = _fact_fields(signal, asks)
    source = {"source": "user" if decision else "mail", "at": None if decision else received, "source_mail_id": mail.message_id}
    if not decision and kind == "outcome" and not signal.get("outcome"):
        return _record(mail, signal, "review", "insufficient_evidence")
    if row is None:
        if not signal.get("round_type"):
            return _record(mail, signal, "review", "unknown_round_type")
        row = recruitment.create(s, application, **source, **fields, type=signal["round_type"], name=signal.get("round_name") or "",
                                 round_number=signal.get("round_number"), number_source="employer" if signal.get("round_number") else None,
                                 invited_at=received if kind in OPENING else None)
        mail.round_id = row.id
        return _record(mail, signal, "applied")

    mail.round_id = row.id
    if kind == "reminder" and (row.type not in ASSESSMENTS or not asks.get("due") or row.assessment_availability == "expired"
                               or row.execution_status in CLOSED or row.outcome in recruitment.FINAL_OUTCOMES):
        return _record(mail, signal, "associated")
    newer = [event for event in linked if event.round_id == row.id
             and (event.recruitment_signal or {}).get("disposition") == "applied"]
    # Dates and execution are ordered against newer execution notices. Outcome notices can arrive independently.
    relevant = [event for event in newer if ((event.recruitment_signal or {}).get("kind") == "outcome") == (kind == "outcome")]
    chronology = [event for event in relevant if (event.recruitment_signal or {}).get("kind") != "reminder"]
    if not decision and (any(_time(event.received_at) > _time(received) for event in chronology)
                         or (row.user_edited_at and _time(row.user_edited_at) >= _time(received))):
        return _record(mail, signal, "stale", "newer_fact")
    if not decision and kind in {"reschedule", "cancellation", "schedule_confirmation"} | AVAILABILITY_SIGNALS and chronology and (
        received is None or any(event.received_at is not None and _time(event.received_at) == _time(received)
                                for event in chronology)
    ):
        return _record(mail, signal, "review", "uncertain_chronology")
    if not decision and row.user_edited_at and (kind in SCHEDULING | {"cancellation"} | AVAILABILITY_SIGNALS or
                                                any(getattr(row, key) != value for key, value in fields.items())):
        return _record(mail, signal, "review", "manual_conflict")
    active_events = [event for event in s.query(Todo).filter_by(round_id=row.id, kind="followup", status="open")
                     if event.due_at is not None and not (event.payload or {}).get("tracking_only")]
    if not decision and kind in SCHEDULING | {"cancellation"} | AVAILABILITY_SIGNALS and any(
        (event.payload or {}).get("date_by") == "user" for event in active_events
    ):
        return _record(mail, signal, "review", "manual_conflict")
    if not decision and row.assessment_availability == "expired" and kind in SCHEDULING:
        return _record(mail, signal, "review", "closed_round")
    if row.execution_status in CLOSED and kind in SCHEDULING and not decision:
        if kind != "reschedule" or row.execution_status != "cancelled":
            return _record(mail, signal, "review", "closed_round")
        fields["outcome"] = "unknown"
    if kind in AVAILABILITY_SIGNALS:
        if row.execution_status in CLOSED or row.outcome in recruitment.FINAL_OUTCOMES:
            return _record(mail, signal, "associated")
        if kind == "assessment_extended":
            from .reminders import due_of

            due, facts = due_of(asks)
            if due is None or facts.get("zone_assumed"):
                return _record(mail, signal, "review", "insufficient_evidence")
    if kind == "completion" and not signal.get("outcome") and row.outcome in {"passed", "failed"}:
        fields.pop("outcome", None)

    if kind == "cancellation":
        if not signal.get("cancellation_scope"):
            return _record(mail, signal, "review", "unknown_cancellation_scope")
        if signal["cancellation_scope"] == "event":
            if signal.get("schedule_id"):
                # A cancellation carrying an identifier for an unrelated event changes nothing.
                if not any((event.recruitment_signal or {}).get("schedule_id") == signal["schedule_id"] for event in newer):
                    return _record(mail, signal, "review", "unidentified_schedule")
            else:
                if len(active_events) > 1:
                    return _record(mail, signal, "review", "ambiguous_schedule")
            if len(active_events) <= 1 and row.execution_status == "scheduled":
                fields["execution_status"] = "awaiting_scheduling"
    if kind in {"reschedule", "schedule_confirmation"} and not signal.get("schedule_id"):
        if len(active_events) > 1:
            return _record(mail, signal, "review", "ambiguous_schedule")
    try:
        if fields and any(getattr(row, field) != value for field, value in fields.items()):
            recruitment.update(s, row, **source, **fields)
    except ValueError:
        if decision:
            raise
        return _record(mail, signal, "review", "conflicting_state")
    return _record(mail, signal, "applied")


def _row(mail: MailEvent) -> dict[str, Any]:
    signal = mail.recruitment_signal or {}
    public = {key: signal.get(key) for key in ("kind", "round_type", "round_number", "round_name", "reason", "evidence", "disposition")}
    return {"id": mail.id, "subject": mail.subject, "received_at": _time(mail.received_at).isoformat() if mail.received_at else None,
            "category": mail.category, "round_id": mail.round_id, "signal": public}


def pending(application_id: int) -> list[dict[str, Any]]:
    with db.session() as s:
        if s.get(Application, application_id) is None:
            raise LookupError(application_id)
        mails = s.query(MailEvent).filter_by(application_id=application_id).order_by(MailEvent.received_at.desc(), MailEvent.id.desc())
        return [_row(mail) for mail in mails if (mail.recruitment_signal or {}).get("disposition") == "review"]


def resolve(application_id: int, mail_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from . import mail as reader

    decision = body.get("decision")
    if decision not in ("link", "create", "ignore"):
        raise ValueError("Unknown recruitment mail decision")
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        application, mail = s.get(Application, application_id), s.get(MailEvent, mail_id)
        if application is None or mail is None or mail.application_id != application_id:
            raise LookupError(mail_id)
        signal = dict(mail.recruitment_signal or {})
        if not signal or signal.get("disposition") != "review":
            raise ValueError("This mail signal no longer needs review")
        for key in ("round_type", "round_number", "round_name"):
            if key in body:
                signal[key] = body[key]
        if signal.get("round_type") and signal["round_type"] not in ROUND_TYPES:
            raise ValueError("Unknown recruitment round type")
        mail.recruitment_signal = signal
        row = None
        if decision == "link":
            target_id = body.get("round_id")
            row = s.get(RecruitmentRound, target_id) if type(target_id) is int else None
            if row is None or row.application_id != application_id:
                raise LookupError(target_id)
        if decision == "create" and not signal.get("round_type"):
            raise ValueError("Choose a recruitment round type")
        disposition = apply(s, application, mail, decision=decision, target=row)
        if disposition == "review":
            raise ValueError("This operation needs a clearer recruitment signal")
        _, _, effect = reader._store_recruitment_followup(s, application, mail, disposition, confirmed=True)
        result = _row(mail)

    reader._deliver_recruitment_followup(effect)
    return result
