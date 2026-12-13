"""One confirmed appointment, from the mailbox to the application and its calendar."""
from datetime import datetime, timedelta, timezone

import pytest

from autoapply import agenda, alarms, applications, db, mail, mailbox, reminders
from autoapply.models import Application, Job, MailEvent, RecruitmentRound, Todo

ROLE = "Prototype Designer (8 months)"
URL = "https://example.invalid/room"


@pytest.fixture
def booking(app_env, monkeypatch):
    db.set_setting("time.zone", "UTC")
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    when = (now + timedelta(days=7)).replace(tzinfo=None, hour=0, minute=30)
    with db.session() as s:
        job = Job(source="manual", source_id="fiction", company="Fictional Employer", title=ROLE, apply_url="https://example.invalid/job")
        a = Application(job=job, status="submitted", submitted_at=now - timedelta(days=5))
        s.add(a)
        s.flush()
        aid = a.id

    def send(mid, *, kind="schedule_confirmation", sender="Team <BOOK@example.invalid>", title=ROLE + " (ID: 1234)",
             zone="Asia/Shanghai", timing="appointment", offset=5, thread=None, due=None, number=None, quote=True,
             zone_text="GMT+0800"):
        invite = kind in {"invitation", "scheduling_request", "next_round"}
        subject = f"{mid} interview for {title}" + (f" Round {number}" if number else "")
        stamp = "" if invite else due if due is not None else when.isoformat(timespec="minutes")
        wording = f"{stamp} {zone_text}".strip() if stamp else ""
        data = dict(company=job.company, category="interview", job_title=title, summary=subject, event="new" if invite else "changed",
                    recruitment=dict(kind=kind, round_type="interview", evidence=subject, timing=timing, round_number=number),
                    due=stamp, due_text=wording, due_from="stated", due_zone=zone,
                    due_end="" if invite else (when + timedelta(minutes=30)).isoformat(timespec="minutes"),
                    links=[] if invite else [dict(url=URL, what="Meeting")])
        msg = mailbox.Message(mid, sender, subject, subject + "\n" + (wording if quote else "") + "\n" + URL,
                              now + timedelta(minutes=offset), thread or mid)
        monkeypatch.setattr(mailbox, "fetch", lambda *a, **k: [msg])
        monkeypatch.setattr(mail, "triage", lambda *a: data)
        return mail.track()["new_mail"]

    assert send("invite", kind="invitation", sender="book@example.invalid", title=ROLE, offset=0)
    return aid, when, send


def test_cross_thread_booking_keeps_todo_time_zone_meeting_and_alarms(booking):
    aid, when, send = booking
    with db.session() as s:
        tid = s.query(Todo).filter_by(kind="followup").one().id
    assert send("booked") == 1
    assert send("booked") == 0
    local = when - timedelta(hours=8)
    item, = agenda.items(local.date(), when.date() + timedelta(days=1), kinds=("interview",))
    assert item["id"] == f"todo:{tid}" and item["link"] == URL and item["reminders_active"]
    assert item["start"] == local.isoformat(timespec="minutes")
    assert item["end"] == (local + timedelta(minutes=30)).isoformat(timespec="minutes")
    assert item["due_zone"] == "Asia/Shanghai"
    assert alarms.of(item["id"])
    detail = applications.detail(aid)
    assert detail["pending_recruitment_count"] == 0
    assert "booked" in str(detail["explained"]["message"])
    assert "booked" in str(applications.listing()[0]["last_event"])
    assert all(action["type"] != "schedule" for action in detail["recruitment"]["actions"])
    with db.session() as s:
        row = s.query(RecruitmentRound).one()
        assert row.execution_status == "scheduled"
        assert s.query(MailEvent).filter_by(round_id=row.id).count() == 2


@pytest.mark.parametrize("options", [
    dict(sender="other@example.invalid"), dict(zone=""), dict(due="2035-06-01"),
    dict(timing="deadline"), dict(number=2), dict(quote=False), dict(offset=0),
    dict(zone_text=""), dict(zone_text="GMT-0700"), dict(zone_text="CST"),
])
def test_uncertain_confirmation_is_visible_until_ignored(booking, options):
    aid, _, send = booking
    assert send("uncertain", **options)
    detail = applications.detail(aid)
    assert detail["pending_recruitment_count"] == applications.listing()[0]["pending_recruitment_count"] == 1
    pending, = mail.pending_recruitment_signals(aid)
    assert detail["mails"][0]["review"] == {"id": pending["id"], "reason": pending["signal"]["reason"]}
    mail.resolve_recruitment_signal(aid, pending["id"], {"decision": "ignore"})
    assert applications.detail(aid)["pending_recruitment_count"] == 0
    with db.session() as s:
        assert s.query(Todo).filter_by(kind="followup").one().due_at is None
        assert "invite" in s.get(Application, aid).last_event


def test_manual_link_rolls_back_and_retry_updates_summary_once(booking, monkeypatch):
    aid, _, send = booking
    send("manual", sender="other@example.invalid")
    pending, = mail.pending_recruitment_signals(aid)
    with db.session() as s:
        rid = s.query(RecruitmentRound).one().id
    def resolve():
        mail.resolve_recruitment_signal(aid, pending["id"], {"decision": "link", "round_id": rid})
    with monkeypatch.context() as m:
        def fail(*a, **k):
            raise RuntimeError("rollback")
        m.setattr(reminders, "store_from_mail", fail)
        with pytest.raises(RuntimeError, match="rollback"):
            resolve()
    with db.session() as s:
        assert s.get(RecruitmentRound, rid).execution_status == "invited"
        assert "invite" in s.get(Application, aid).last_event
    resolve()
    with pytest.raises(ValueError):
        resolve()
    with db.session() as s:
        assert s.query(Todo).filter_by(kind="followup").one().due_at is not None
        assert "manual" in s.get(Application, aid).last_event
    assert applications.detail(aid)["mails"][0]["review"] is None


def test_multiple_rounds_and_an_existing_booking_are_not_guessed(booking):
    aid, when, send = booking
    send("booked")
    send("different", due=(when + timedelta(days=1)).isoformat())
    send("another", kind="next_round", offset=9)
    send("ambiguous", offset=11)
    with db.session() as s:
        assert s.query(Todo).filter(Todo.due_at.isnot(None)).one().due_at == when - timedelta(hours=8)
        assert s.query(MailEvent).filter_by(message_id="different").one().recruitment_signal["disposition"] == "review"
        assert s.query(MailEvent).filter_by(message_id="ambiguous").one().recruitment_signal["disposition"] == "review"


def test_conflicting_posting_and_existing_decision_are_preserved(booking):
    aid, _, send = booking
    with db.session() as s:
        invitation = s.query(MailEvent).one()
        invitation.facts = {"identifiers": [{"kind": "requisition", "value": "9999"}]}
    send("conflict")
    pending, = mail.pending_recruitment_signals(aid)
    mail.resolve_recruitment_signal(aid, pending["id"], {"decision": "ignore"})
    assert not send("conflict")
    assert not mail.pending_recruitment_signals(aid)
    with db.session() as s:
        assert s.query(RecruitmentRound).one().execution_status == "invited"


def test_explicit_move_updates_summary_but_old_mail_does_not(booking):
    aid, when, send = booking
    send("initial")
    moved = (when + timedelta(days=1)).isoformat()
    send("moved", kind="reschedule", thread="initial", due=moved, offset=10)
    send("outdated", kind="reschedule", thread="initial", offset=6)
    with db.session() as s:
        assert "moved" in s.get(Application, aid).last_event
        assert s.query(Todo).filter_by(kind="followup").one().due_at == when + timedelta(hours=16)


def test_late_placement_and_stale_confirmation(booking):
    aid, when, send = booking
    send("early", offset=-2)
    with db.session() as s:
        assert s.query(MailEvent).filter_by(message_id="early").one().recruitment_signal["disposition"] == "stale"
        opening = s.query(MailEvent).filter_by(message_id="invite").one()
        signal = dict(opening.recruitment_signal, disposition="unplaced", kind="schedule_confirmation", time_quoted=True)
        s.add(MailEvent(message_id="late", subject=ROLE, category="interview", sender=opening.sender,
                        received_at=opening.received_at + timedelta(hours=1), recruitment_signal=signal, summary="Late placement",
                        asks=dict(due=when.isoformat(), due_zone="UTC", due_text=when.isoformat() + " UTC", due_from="stated")))
    mail.link("late", [aid])
    with db.session() as s:
        assert s.query(Todo).filter_by(kind="followup").one().due_at == when
        assert "Late placement" in s.get(Application, aid).last_event


def test_review_of_older_confirmation_links_history_without_replacing_newer_booking(booking):
    aid, when, send = booking
    send("older", sender="another@example.invalid", offset=2, due=(when + timedelta(days=1)).isoformat())
    send("newer")
    pending, = mail.pending_recruitment_signals(aid)
    with db.session() as s:
        rid = s.query(RecruitmentRound).one().id
        tid = s.query(Todo).filter_by(kind="followup").one().id
    before = alarms.of(f"todo:{tid}")
    result = mail.resolve_recruitment_signal(aid, pending["id"], {"decision": "link", "round_id": rid})
    assert result["signal"]["disposition"] == "associated"
    assert alarms.of(f"todo:{tid}") == before
    with db.session() as s:
        assert "newer" in s.get(Application, aid).last_event
        assert s.get(Todo, tid).due_at == when - timedelta(hours=8)


def test_booking_does_not_replace_newer_ordinary_mail(booking):
    aid, _, send = booking
    with db.session() as s:
        t = s.query(MailEvent).one().received_at + timedelta(hours=2)
        s.add(MailEvent(message_id="offer", category="offer", received_at=t, application_id=aid, summary="New offer"))
        mail._record(aid, "offer", "New offer", t, "offer", session=s)
    send("booked", thread="invite")
    with db.session() as s:
        assert s.get(Application, aid).last_event == "offer: New offer"


def test_finished_application_cannot_be_scheduled_by_review(booking):
    aid, _, send = booking
    send("uncertain", sender="another@example.invalid")
    pending, = mail.pending_recruitment_signals(aid)
    with db.session() as s:
        s.get(Application, aid).recruitment_end = "closed"
        rid = s.query(RecruitmentRound).one().id
    for decision in ("link", "create"):
        with pytest.raises(ValueError):
            mail.resolve_recruitment_signal(aid, pending["id"], {"decision": decision, "round_id": rid})
    with db.session() as s:
        assert s.query(RecruitmentRound).one().execution_status == "invited"
        assert s.query(Todo).filter_by(kind="followup").one().due_at is None


def test_programming_language_punctuation_distinguishes_roles(booking):
    from autoapply.mail_recruitment import _same_invitation

    invitation = MailEvent(sender="team@example.invalid", recruitment_signal={"job_title": "C++ Developer"})
    confirmation = MailEvent(sender=invitation.sender, recruitment_signal={"job_title": "C# Developer"})
    assert not _same_invitation(Job(title="C++ Developer"), invitation, confirmation)


def test_review_can_create_a_distinct_round(booking):
    aid, _, send = booking
    send("panel", sender="another@example.invalid")
    pending, = mail.pending_recruitment_signals(aid)
    result = mail.resolve_recruitment_signal(aid, pending["id"], {"decision": "create", "round_type": "panel_interview"})
    assert not mail.pending_recruitment_signals(aid)
    with db.session() as s:
        assert s.query(RecruitmentRound).count() == 2
        assert s.get(RecruitmentRound, result["round_id"]).execution_status == "scheduled"
        assert "panel" in s.get(Application, aid).last_event
        assert s.query(Todo).filter_by(round_id=result["round_id"]).one().due_at is not None


def test_another_message_cannot_duplicate_the_same_appointment_or_alarms(booking):
    aid, _, send = booking
    send("original")
    with db.session() as s:
        tid = s.query(Todo).filter_by(kind="followup").one().id
    alarms_before = alarms.of(f"todo:{tid}")
    send("copy", offset=9)
    assert alarms.of(f"todo:{tid}") == alarms_before
    with db.session() as s:
        assert s.query(Todo).filter_by(kind="followup").one().id == tid
        assert "original" in s.get(Application, aid).last_event
