"""The mail reader with case files (iteration 2026-12-07-mail-case-files): ``mail.track`` reads a mail's facts in its
triage, places it by the applications' case files, reads it again for the application it is on when its sender is a
third party of that file, and teaches the file. All employers, vendors and addresses here are made up; the model is a
stand-in (no AI service is called)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

EMPLOYER = "Talent Team <talent@northwind.example>"
VENDOR = "Fictional Checks <noreply@fictionalchecks.example>"
NAMES_VENDOR = ("Thank you for interviewing with Northwind Example. A criminal record check will be done by Fictional Checks. "
                "Please wait for the login e-mail from Fictional Checks, then complete their form.")
RECEIVED = "Received! We have received your online application. Your tracking number is FC-889123. We will be in touch."
RECEIPT_QUOTE = "We have received your online application"


def _sent(company: str, title: str, sid: str, when: datetime) -> int:
    from autoapply import db
    from autoapply.models import Application, Job

    with db.session() as s:
        j = Job(source="manual", source_id=sid, company=company, title=title, apply_url=f"https://jobs.example/{sid}", jd_text="x" * 300)
        s.add(j)
        s.flush()
        a = Application(job_id=j.id, status="submitted", submitted_at=when)
        s.add(a)
        s.flush()
        return a.id


def _msg(mid: str, sender: str, subject: str, body: str, day: int, thread: str = ""):
    from autoapply import mailbox

    return mailbox.Message(mid, sender, subject, body, datetime(2026, 11, day, 10, tzinfo=timezone.utc), thread)


def _employer_triage(company: str, body: str) -> dict:
    """What the small model's triage of an employer's "a check by Fictional Checks is next" would say."""
    return {"category": "info_request", "event": "new", "company": company, "job_title": "", "summary": "背景调查由 Fictional Checks 进行",
            "recruitment": {"kind": "background_check", "round_type": "background_check", "evidence": "A criminal record check will be done by Fictional Checks."},
            "facts": {"about_application": True, "sender_organisation": company, "sender_role": "employer", "acting_for": "",
                      "employers": [{"name": company, "role": "hiring employer", "evidence": ""}], "job_titles": [], "identifiers": [],
                      "third_parties": [{"name": "Fictional Checks", "role": "criminal record check",
                                         "evidence": "A criminal record check will be done by Fictional Checks"}],
                      "asks": "wait for the login e-mail",
                      "next": [{"what": "login e-mail", "party": "Fictional Checks", "evidence": "wait for the login e-mail from Fictional Checks"}]}}


VENDOR_TRIAGE = {"category": "confirmation", "event": "new", "received": True, "company": "Fictional Checks", "job_title": "",
                 "summary": "Fictional Checks 收到了你的在线申请", "recruitment": {"kind": "", "evidence": ""},
                 "facts": {"about_application": True, "sender_organisation": "Fictional Checks", "sender_role": "vendor", "acting_for": "",
                           "employers": [], "job_titles": [], "identifiers": [{"kind": "tracking", "value": "FC-889123"}],
                           "third_parties": [], "asks": "", "next": []}}


class StandIn:
    """The small model, as association (mail_cases.DECIDE_SCHEMA) and characterisation (mail.CHARACTERISE_SCHEMA) call it.
    It chooses the application whose file names the sender, quoting the mail; it reads a receipt as a receipt."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, prompt: str, schema: dict, system: str):
        from autoapply import mail, mail_cases

        if schema is mail_cases.DECIDE_SCHEMA:
            self.calls.append("decide")
            asked = json.loads(prompt)
            text = asked["email"]["text"]
            for f in asked["applications"]:
                if any(p["name"] in asked["email"]["from"] for p in f.get("third_parties", [])):
                    return {"application_id": f["id"], "evidence": RECEIPT_QUOTE if RECEIPT_QUOTE in text else text[:40], "basis": "third_party"}
            return {"application_id": 0, "evidence": "", "basis": "none"}
        if schema is mail.CHARACTERISE_SCHEMA:
            self.calls.append("characterise")
            return {"category": "info_request", "event": "new", "receipt": True, "kind": "completion", "round_type": "background_check",
                    "outcome": "", "evidence": RECEIPT_QUOTE}
        raise AssertionError("a call the stand-in does not know")


def _reader(monkeypatch, triaged: dict[str, dict], messages: list):
    from autoapply import mail, mail_cases, mailbox

    model = StandIn()
    monkeypatch.setattr(mailbox, "fetch", lambda *a, **kw: list(messages))
    monkeypatch.setattr(mail, "triage", lambda subject, sender, body, received=None: dict(triaged[subject]))
    monkeypatch.setattr(mail_cases, "small_model", model)
    return model


def test_a_vendors_received_lands_on_the_check_of_the_application_whose_employer_named_it(app_env, monkeypatch):
    """AC-2: the employer's mail names the vendor; the vendor's "Received!" is placed on that application by itself and
    is an event of its background-check round - not an application confirmation, and no move to "confirmed"."""
    from autoapply import db, mail
    from autoapply.models import Application, MailCaseEntry, MailEvent, RecruitmentRound, Todo

    target = _sent("Northwind Example", "Software Developer Co-op", "880001", datetime(2026, 10, 1))
    _sent("Contoso Example", "Data Analyst Co-op", "880002", datetime(2026, 10, 2))
    model = _reader(monkeypatch, {"Next step: criminal record check": _employer_triage("Northwind Example", NAMES_VENDOR), "Received!": VENDOR_TRIAGE},
                    [_msg("employer-1", EMPLOYER, "Next step: criminal record check", NAMES_VENDOR, 2),
                     _msg("vendor-1", VENDOR, "Received!", RECEIVED, 4)])

    got = mail.track()
    assert got["new_mail"] == 2 and got["unmatched"] == 0
    with db.session() as s:
        employer = s.query(MailEvent).filter_by(message_id="employer-1").one()
        vendor = s.query(MailEvent).filter_by(message_id="vendor-1").one()
        check = s.query(RecruitmentRound).filter_by(application_id=target).one()
        assert employer.application_id == target and employer.placement["how"] == "legacy" and employer.facts["third_parties"][0]["name"] == "Fictional Checks"
        # placed by the file, with the model's quote
        assert vendor.application_id == target and vendor.placement["how"] == "case_model" and vendor.placement["evidence"] == RECEIPT_QUOTE
        # ... and read for that application: the check's round, not a confirmation
        assert vendor.category != "confirmation" and check.type == "background_check" and vendor.round_id == check.id
        assert vendor.recruitment_signal["kind"] == "completion" and vendor.recruitment_signal["disposition"] == "applied"
        assert (check.execution_status, check.outcome) == ("completed", "pending_feedback")      # (Q7, decided: the applicant's part is done)
        assert [t.status for t in s.query(Todo).filter_by(round_id=check.id, kind="followup")] == ["done"]   # (... and the card that asked for it closed)
        a = s.get(Application, target)
        assert a.status == "submitted" and "vendor-1" not in json.dumps(a.evidence or {})
        # the file learned the vendor's address, and the wait for its mail is over
        assert s.query(MailCaseEntry).filter_by(application_id=target, kind="address", value="noreply@fictionalchecks.example").count() == 1
        assert s.query(MailCaseEntry).filter_by(application_id=target, kind="waiting_for").one().closed_at is not None
        assert s.query(Todo).filter_by(kind="mail_unmatched").count() == 0
    assert model.calls == ["decide", "characterise"]      # (the employer's own mail: no call beyond its triage)


def test_with_q7_switched_the_receipt_only_joins_the_round(app_env, monkeypatch):
    from autoapply import db, mail
    from autoapply.models import MailEvent, RecruitmentRound, Todo

    target = _sent("Northwind Example", "Software Developer Co-op", "881001", datetime(2026, 10, 1))
    _reader(monkeypatch, {"Next step: criminal record check": _employer_triage("Northwind Example", NAMES_VENDOR), "Received!": VENDOR_TRIAGE},
            [_msg("employer-1", EMPLOYER, "Next step: criminal record check", NAMES_VENDOR, 2), _msg("vendor-1", VENDOR, "Received!", RECEIVED, 4)])
    monkeypatch.setattr(mail, "receipt_completes_step", lambda: False)
    mail.track()
    with db.session() as s:
        vendor = s.query(MailEvent).filter_by(message_id="vendor-1").one()
        check = s.query(RecruitmentRound).filter_by(application_id=target).one()
        assert vendor.round_id == check.id and vendor.recruitment_signal["disposition"] == "associated"
        assert check.execution_status == "pending"
        assert [t.status for t in s.query(Todo).filter_by(round_id=check.id, kind="followup")] == ["open"]


def test_without_the_model_a_third_partys_receipt_is_still_not_a_confirmation(app_env):
    """characterise is pure; asked nothing (read back, the replay without a model), the receipt rule alone decides."""
    from autoapply import mail, mail_cases

    mi = mail_cases.MailInput("vendor-1", VENDOR, "Received!", RECEIVED, datetime(2026, 11, 4), company="Fictional Checks", category="confirmation")
    triage = {**VENDOR_TRIAGE}
    context = {"case": {"id": 1}, "sender_is_third_party": {"name": "Fictional Checks", "role": "criminal record check"}, "sender_is_awaited": None}
    out = mail.characterise(mi, triage, context, model=None)
    assert out["category"] == "info_request" and out["received"] is False and out["recruitment"]["kind"] == "completion"
    assert out["recruitment"]["round_type"] == "background_check" and out["recruitment"]["evidence"] in mi.text
    # a mail whose sender is no third party of the file is the triage as it was (the same dict)
    assert mail.characterise(mi, triage, {"case": {}, "sender_is_third_party": None, "sender_is_awaited": None}, model=None) is triage


def test_a_hand_link_teaches_the_file_and_an_unlink_takes_it_back_through_the_api(app_env, monkeypatch):
    """AC-3: placed by hand once, the next mail from that sender places itself; taken off again, it asks again."""
    from fastapi.testclient import TestClient

    from autoapply import db, mail
    from autoapply.api.main import app
    from autoapply.models import MailEvent

    clinic = _sent("Lakeside Example", "IT Support Co-op", "882001", datetime(2026, 10, 1))
    _sent("Contoso Example", "Data Analyst Co-op", "882002", datetime(2026, 10, 2))
    booking = "SlotFinder <bookings@slotfinder.example>"
    said = {s: {"category": "info_request", "event": "new", "company": "SlotFinder", "job_title": "", "summary": "预约"}
            for s in ("Book your session", "Your session is booked", "Your session moved")}
    messages: list = [_msg("booking-1", booking, "Book your session", "Please book your session with us.", 2)]
    _reader(monkeypatch, said, messages)
    c = TestClient(app)

    assert mail.track()["unmatched"] == 1
    card = next(t for t in c.get("/api/todos").json() if t["kind"] == "mail_unmatched")
    assert card["why"] == "no_candidate" and {x["id"] for x in card["candidates"]} >= {clinic}
    assert c.post(f"/api/todos/{card['id']}/link", json={"application_ids": [clinic]}).status_code == 200

    messages[:] = [_msg("booking-2", booking, "Your session is booked", "Your session is booked for Monday.", 4)]
    assert mail.track()["unmatched"] == 0
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="booking-2").one()
        assert e.application_id == clinic and e.placement["how"] == "address"

    for mid in ("booking-2", "booking-1"):
        assert c.post(f"/api/applications/{clinic}/mails/unlink", json={"message_id": mid}).json() == {"ok": True}
    messages[:] = [_msg("booking-3", booking, "Your session moved", "Your session moved to Tuesday.", 6)]
    assert mail.track()["unmatched"] == 1
    with db.session() as s:
        assert s.query(MailEvent).filter_by(message_id="booking-3").one().application_id is None


def test_a_vendor_that_serves_two_applications_asks_with_both_and_why(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply import db, mail
    from autoapply.api.main import app
    from autoapply.models import MailEvent

    north = _sent("Northwind Example", "Software Developer Co-op", "883001", datetime(2026, 10, 1))
    globex = _sent("Globex Example", "Platform Co-op", "883002", datetime(2026, 10, 2))
    _sent("Contoso Example", "Data Analyst Co-op", "883003", datetime(2026, 10, 3))
    globex_body = NAMES_VENDOR.replace("Northwind Example", "Globex Example")
    model = _reader(monkeypatch, {"Next step: criminal record check": _employer_triage("Northwind Example", NAMES_VENDOR),
                                  "Background check": _employer_triage("Globex Example", globex_body), "Received!": VENDOR_TRIAGE},
                    [_msg("north-1", EMPLOYER, "Next step: criminal record check", NAMES_VENDOR, 2),
                     _msg("globex-1", "People <people@globex.example>", "Background check", globex_body, 3),
                     _msg("vendor-1", VENDOR, "Received!", RECEIVED, 5)])

    got = mail.track()
    assert got["unmatched"] == 1
    with db.session() as s:
        vendor = s.query(MailEvent).filter_by(message_id="vendor-1").one()
        assert vendor.application_id is None and vendor.placement["reason"] == "ambiguous"
    assert model.calls == ["decide"]
    card = next(t for t in TestClient(app).get("/api/todos").json() if t["kind"] == "mail_unmatched")
    assert {x["id"] for x in card["candidates"][:2]} == {north, globex} and card["suggested"] is None and card["why"] == "ambiguous"
    assert all("third_party" in x["reasons"] for x in card["candidates"][:2]) and card["candidates_near"]
    assert all(x["reasons"] == [] for x in card["candidates"][2:])


def test_a_thread_of_one_posting_and_the_number_of_another_ask_the_applicant(app_env, monkeypatch):
    """Found by the replay on real mail: a mail in one application's conversation that gives the posting number of the
    employer's other application was placed by the number. Keys that disagree place nothing; the applicant is asked."""
    from fastapi.testclient import TestClient

    from autoapply import db, mail
    from autoapply.api.main import app
    from autoapply.models import MailEvent

    backend = _sent("Acme Example", "Backend Developer Co-op", "885001", datetime(2026, 10, 1))
    frontend = _sent("Acme Example", "Frontend Developer Co-op", "885002", datetime(2026, 10, 2))
    with db.session() as s:
        s.add(MailEvent(message_id="acme-1", sender="Recruiting <recruiting@acme.example>", subject="Interview", received_at=datetime(2026, 11, 1),
                        category="interview", company_guess="Acme Example", application_id=backend, thread_id="acme-thread"))
    model = _reader(monkeypatch, {"Re: Interview": {"category": "interview", "event": "changed", "company": "Acme Example", "job_title": "",
                                                    "summary": "面试改期"}},
                    [_msg("acme-2", "Recruiting <recruiting@acme.example>", "Re: Interview", "About requisition 885002: the interview moved to Friday.",
                          4, "acme-thread")])
    assert mail.track()["unmatched"] == 1
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="acme-2").one()
        assert e.application_id is None and e.placement["reason"] == "conflict"
    assert model.calls == []
    card = next(t for t in TestClient(app).get("/api/todos").json() if t["kind"] == "mail_unmatched")
    assert {x["id"] for x in card["candidates"][:2]} == {backend, frontend} and card["suggested"] is None and card["why"] == "conflict"


def test_ordinary_employer_mail_is_read_as_before(app_env, monkeypatch):
    from autoapply import db, mail
    from autoapply.models import Application, MailCaseEntry, MailEvent

    acme = _sent("Acme Example", "Backend Developer Co-op", "884001", datetime(2026, 10, 1))
    body = "We would like to invite you to an interview for the Backend Developer Co-op position at Acme Example."
    model = _reader(monkeypatch, {"Interview invitation": {"category": "interview", "event": "new", "company": "Acme Example",
                                                           "job_title": "Backend Developer Co-op", "summary": "面试邀请"}},
                    [_msg("acme-1", "Recruiting <recruiting@acme.example>", "Interview invitation", body, 2)])
    assert mail.track()["unmatched"] == 0
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="acme-1").one()
        assert e.application_id == acme and e.placement["how"] == "legacy" and e.category == "interview"
        assert s.get(Application, acme).status == "interview"
        assert s.query(MailCaseEntry).filter_by(application_id=acme, kind="address", value="recruiting@acme.example").count() == 1
    assert model.calls == []


# --- what the applications' own record says (2026-12-07: hand-linked mails of a replay on real data) ---------------------
def _app(company: str, title: str, sid: str, *, status: str = "submitted", submitted: datetime | None = None, created: datetime | None = None,
         changes: tuple = ()) -> int:
    """An application with its record: ``changes`` are its status changes (at, old, new, source), as the program logs them."""
    from autoapply import db
    from autoapply.models import Application, ApplicationEvent, Job

    with db.session() as s:
        j = Job(source="manual", source_id=sid, company=company, title=title, apply_url="", jd_text="")
        s.add(j)
        s.flush()
        a = Application(job_id=j.id, status=status, submitted_at=submitted, created_at=created or datetime(2026, 9, 1))
        s.add(a)
        s.flush()
        s.query(ApplicationEvent).filter_by(application_id=a.id).delete()
        for at, old, new, source in changes:
            s.add(ApplicationEvent(application_id=a.id, at=at, old=old, new=new, source=source))
        return a.id


def _sent_by_run(company: str, title: str, sid: str, start: datetime, sent: datetime) -> int:
    return _app(company, title, sid, status="confirmed", submitted=sent,
                changes=((start, "draft_ready", "recon", "run"), (sent, "recon", "submitted", "run"), (sent + timedelta(minutes=3), "submitted", "confirmed", "mail")))


def _in(mid: str, subject: str, received: datetime, *, company: str = "Globex Example", category: str = "confirmation", summary: str = "",
        sender: str = "noreply@globex.example", job_title: str = "", thread: str = ""):
    from autoapply import mail_cases

    return mail_cases.MailInput(mid, sender, subject, summary, received, thread, company=company, job_title=job_title, category=category)


def test_a_confirmation_sent_while_the_program_was_sending_one_application_is_that_ones(app_env):
    """The site sends its "thanks for applying" at the click; the program records the sending only after reading the
    confirmation page - minutes later. Three applications to one employer, sent one after another: each confirmation
    (no title in it) belongs to the one whose run was going when it came; two runs at once are asked."""
    from autoapply import mail_cases

    day = datetime(2026, 11, 19)
    first = _sent_by_run("Globex Example", "Research Intern, Lake Office", "500101", day.replace(hour=11, minute=41), day.replace(hour=12, minute=3, second=55))
    second = _sent_by_run("Globex Example", "Research Intern, River Office", "500102", day.replace(hour=13, minute=48), day.replace(hour=13, minute=55, second=4))
    third = _sent_by_run("Globex Example", "Deployment Engineering Intern", "500103", day.replace(hour=14, minute=3), day.replace(hour=14, minute=6, second=47))
    for mid, at, want in (("g-1", day.replace(hour=11, minute=55), first), ("g-2", day.replace(hour=13, minute=54, second=5), second),
                          ("g-3", day.replace(hour=14, minute=5, second=55), third), ("g-4", day.replace(hour=13, minute=57), second)):
        got = mail_cases.associate(_in(mid, "Thanks for applying to Globex Example", at))
        assert (got.application_id, got.how) == (want, "sending"), mid
    # long after every run: the employer's name says which employer, not which application
    got = mail_cases.associate(_in("g-5", "Thanks for applying to Globex Example", day.replace(hour=18)))
    assert got.application_id is None and got.reason == "no_model"
    # a decision is not what a site sends at the click: a rejection during a run is not placed by it
    got = mail_cases.associate(_in("g-6", "An update on your application", day.replace(hour=13, minute=50), category="rejection"))
    assert got.application_id is None


def test_two_runs_sending_to_one_employer_at_once_are_asked(app_env):
    from autoapply import mail_cases

    day = datetime(2026, 11, 21)
    a = _sent_by_run("Initech Example", "Platform Intern", "500201", day.replace(hour=6, minute=6), day.replace(hour=6, minute=28))
    b = _sent_by_run("Initech Example", "Tools Intern", "500202", day.replace(hour=6, minute=25), day.replace(hour=6, minute=29, second=34))
    got = mail_cases.associate(_in("i-1", "Thank you for applying to Initech Example", day.replace(hour=6, minute=26), company="Initech Example",
                                   sender="careers@initech.example", category="info_request"))
    assert got.application_id is None and {c.application_id for c in got.candidates[:2]} == {a, b}
    assert all("sending" in c.reasons for c in got.candidates[:2])


def test_an_application_being_sent_now_takes_its_confirmation(app_env):
    """Read while the run is still going (the application is not yet recorded as sent)."""
    from autoapply import mail_cases

    start = datetime(2026, 12, 3, 12, 33)
    going = _app("Umbrella Example", "Games Engineering Intern II", "500301", status="recon", created=datetime(2026, 12, 3, 1),
                 changes=((start, "draft_ready", "recon", "run"),))
    _app("Umbrella Example", "Games Engineering Intern I", "500302", submitted=datetime(2026, 12, 2), created=datetime(2026, 12, 1))
    got = mail_cases.associate(_in("u-1", "Thank you for applying to Umbrella Example Early Careers", start + timedelta(minutes=38),
                                   company="Umbrella Example Early Careers", sender="no-reply@umbrella.example"))
    assert (got.application_id, got.how) == (going, "sending")


def test_a_hand_recorded_application_is_found_by_its_number_and_title(app_env):
    """Recorded by hand weeks after it was sent (no date of sending): its record's start says nothing about its mail. Its
    number was filed with a prefix the mail does not write."""
    from autoapply import mail, mail_cases
    from autoapply.models import Job

    assert mail._numbers(Job(source_id="FX-482913")) == ["FX-482913", "482913"] and mail._numbers(Job(source_id="FX-4829")) == ["FX-4829"]
    target = _app("Hooli Example", "Vision Systems Developer Intern", "FX-482913", status="rejected", created=datetime(2026, 11, 13))
    _app("Hooli Example", "Data Scientist Intern", "500402", submitted=datetime(2026, 11, 25, 16), created=datetime(2026, 11, 25))
    _app("Hooli Example", "Software Developer Intern", "500403", submitted=datetime(2026, 11, 25, 16), created=datetime(2026, 11, 25))
    when = datetime(2026, 10, 2, 3, 56)
    got = mail_cases.associate(_in("h-1", "Action Required: Coding Assessment - 482913 - Vision Systems Developer Intern", when,
                                   company="Hooli Example", category="assessment", sender="talent@hooli.example"))
    assert (got.application_id, got.how) == (target, "legacy")      # (the old matcher reads the number now, too)
    # no number, the title written out: the one application of that employer with that title
    got = mail_cases.associate(_in("h-2", "Your application: next steps", when, company="Hooli Example", category="assessment",
                                   sender="talent@hooli.example", summary="You applied for Vision Systems Developer Intern; please take the test."))
    assert got.application_id == target


def test_the_posting_title_places_a_mail_among_an_employers_applications(app_env):
    """The employer's two applications, the mail giving one's title (what is in brackets left out). And an outcome is not
    about the application that had already ended when it came."""
    from autoapply import mail_cases

    mine = _app("Contoso Example", "Systems Engineer Co-op Student (4-months contract)", "500501", created=datetime(2026, 11, 13))
    ended = _app("Contoso Example", "Systems Engineer Co-op Student (AI) (4-month contract)", "500502", status="rejected", created=datetime(2026, 11, 13),
                 changes=((datetime(2026, 11, 20), "submitted", "rejected", "user"),))
    got = mail_cases.associate(_in("c-1", "Thank you for applying at Contoso Example", datetime(2026, 12, 6), company="Contoso Example",
                                   category="rejection", job_title="Systems Engineer Co-op Student", sender="contoso@myworkday.example",
                                   summary="R-7741 Systems Engineer Co-op Student: not selected."))
    assert (got.application_id, got.how) == (mine, "title")
    # before that one had ended, both fit: asked
    got = mail_cases.associate(_in("c-2", "Thank you for applying at Contoso Example", datetime(2026, 11, 15), company="Contoso Example",
                                   category="rejection", job_title="Systems Engineer Co-op Student", sender="contoso@myworkday.example"))
    assert got.application_id is None and {c.application_id for c in got.candidates[:2]} == {mine, ended}
    # a digest naming one posting's exact title
    other = _app("Contoso Example", "Data Platform Developer Co-op", "500503", submitted=datetime(2026, 10, 2, 4), created=datetime(2026, 11, 13))
    got = mail_cases.associate(_in("c-3", "Inbox - Your Daily Digest", datetime(2026, 10, 3), company="Contoso Example", category="assessment",
                                   sender="digest@contoso.example", summary="Received your application for Data Platform Developer Co-op; take the test."))
    assert (got.application_id, got.how) == (other, "title")


def test_the_organisation_in_a_postings_title_is_its_employer_for_mail(app_env):
    """A posting filed under another name, the organisation it is for in brackets in its title."""
    from autoapply import mail_cases

    target = _app("Board Example", "Firmware Engineering Co-op (Fictional Energy)", "500601", status="submitted", submitted=datetime(2026, 10, 16))
    _app("Board Example", "Hardware Co-op", "500602", submitted=datetime(2026, 10, 16))
    got = mail_cases.associate(_in("f-1", "Important information about your application to Fictional Energy", datetime(2026, 12, 3),
                                   company="Fictional Energy", category="rejection", sender="people@fictionalenergy.example",
                                   summary="Fictional Energy offered the Firmware Engineering Co-op position to another student."))
    assert (got.application_id, got.how) == (target, "title")


def test_a_date_of_sending_without_a_time_is_that_whole_day(app_env):
    from autoapply import mail
    from autoapply.models import Application

    assert mail.began_at(Application(status="submitted", submitted_at=datetime(2026, 10, 1), created_at=datetime(2026, 11, 13))) == \
        datetime(2026, 9, 30, tzinfo=timezone.utc)
    assert mail.began_at(Application(status="rejected", submitted_at=None, created_at=datetime(2026, 11, 13))) is None
    assert mail.began_at(Application(status="recon", submitted_at=None, created_at=datetime(2026, 11, 13))) == datetime(2026, 11, 13, tzinfo=timezone.utc)


def test_one_sites_automatic_mails_in_one_conversation_are_not_one_application(app_env):
    """A site's "thanks for applying" mails share one subject, and the mailbox puts them in one conversation whichever
    posting each is about: the posting title in the mail outweighs the conversation."""
    from autoapply import db, mail_cases
    from autoapply.models import MailEvent

    first = _app("Vandelay Example", "Systems Software Engineering Intern", "500701", submitted=datetime(2026, 10, 8, 14))
    second = _app("Vandelay Example", "Computer Architecture Intern", "500702", submitted=datetime(2026, 10, 8, 15))
    with db.session() as s:
        e = MailEvent(message_id="v-1", sender="Vandelay HR <vandelay@myworkday.example>", subject="Thank you for your interest in Vandelay Example",
                      received_at=datetime(2026, 10, 8, 14, 42), category="confirmation", company_guess="Vandelay Example", application_id=first,
                      thread_id="v-thread", summary="Received your application for Systems Software Engineering Intern.")
        s.add(e)
        s.flush()
        mail_cases.record_placed(s, e, first)
    later = _in("v-2", "Thank you for your interest in Vandelay Example", datetime(2026, 10, 8, 15, 38), company="Vandelay Example",
                sender="Vandelay HR <vandelay@myworkday.example>", thread="v-thread", summary="Received your application for Computer Architecture Intern.")
    got = mail_cases.associate(later)
    assert got.application_id is None and got.reason == "conflict" and got.candidates[0].application_id == second
    # the title stated by the reading of the mail: the conversation is no evidence, the title places it
    later.job_title = "Computer Architecture Intern"
    assert mail_cases.associate(later).application_id == second


# --- review of PR #190 ----------------------------------------------------------------------------------------------------
import pytest  # noqa: E402


@pytest.mark.parametrize("by", ["user", "match"])
def test_a_vendors_receipt_placed_after_it_was_read_is_read_for_its_application(app_env, monkeypatch, by):
    """A vendor's "Received!" two applications wait for stays unplaced, read alone as a confirmation. Placed later - by
    the applicant on the card, or by rematch_unplaced (link by "match") - it is read for the application it is put on:
    the check's round, not the employer's confirmation."""
    from autoapply import db, mail
    from autoapply.models import Application, MailEvent, RecruitmentRound

    north = _sent("Northwind Example", "Software Developer Co-op", "886001", datetime(2026, 10, 1))
    _sent("Globex Example", "Platform Co-op", "886002", datetime(2026, 10, 2))
    globex_body = NAMES_VENDOR.replace("Northwind Example", "Globex Example")
    _reader(monkeypatch, {"Next step: criminal record check": _employer_triage("Northwind Example", NAMES_VENDOR),
                          "Background check": _employer_triage("Globex Example", globex_body), "Received!": VENDOR_TRIAGE},
            [_msg("north-1", EMPLOYER, "Next step: criminal record check", NAMES_VENDOR, 2),
             _msg("globex-1", "People <people@globex.example>", "Background check", globex_body, 3),
             _msg("vendor-1", VENDOR, "Received!", RECEIVED, 5)])
    assert mail.track()["unmatched"] == 1
    with db.session() as s:
        vendor = s.query(MailEvent).filter_by(message_id="vendor-1").one()
        assert vendor.application_id is None and vendor.category == "confirmation"

    mail.link("vendor-1", [north], by=by)
    with db.session() as s:
        vendor = s.query(MailEvent).filter_by(message_id="vendor-1").one()
        check = s.query(RecruitmentRound).filter_by(application_id=north).one()
        assert vendor.application_id == north and vendor.category != "confirmation"
        assert vendor.round_id == check.id and vendor.recruitment_signal["kind"] == "completion"
        assert vendor.recruitment_signal["disposition"] == "applied" and check.execution_status == "completed"
        a = s.get(Application, north)
        assert a.status == "submitted" and "vendor-1" not in json.dumps(a.evidence or {})


def test_a_third_partys_mail_in_a_finished_rounds_conversation_is_that_rounds():
    """A testing company's result, sent in the conversation of the first assessment while a second one is open: the
    conversation says which round; the one open round of that kind is only for a mail in a conversation of its own."""
    from autoapply import mail_recruitment
    from autoapply.models import MailEvent, RecruitmentRound

    first = RecruitmentRound(id=1, application_id=1, type="online_assessment", execution_status="completed")
    second = RecruitmentRound(id=2, application_id=1, type="online_assessment", execution_status="pending")
    invitation = MailEvent(id=10, message_id="invite-1", thread_id="tests-thread-1", round_id=1, recruitment_signal={"disposition": "applied"})
    signal = {"kind": "outcome", "round_type": "online_assessment", "outcome": "passed", "via_party": "TestCentre Example", "round_number": None}
    in_thread = MailEvent(id=11, message_id="result-1", thread_id="tests-thread-1")
    assert mail_recruitment._identity([first, second], [invitation], in_thread, signal) == (first, "")
    own = MailEvent(id=12, message_id="result-2", thread_id="testcentre-own-thread")
    assert mail_recruitment._identity([first, second], [invitation], own, signal) == (second, "")


def test_a_number_only_in_the_quoted_older_mail_is_no_key(app_env, monkeypatch):
    """A reply in one application's conversation quotes an older mail that gave the employer's other posting number:
    the number is the quoted mail's, not this one's - the conversation places it (with the number in the latest message
    it is a conflict: test_a_thread_of_one_posting_and_the_number_of_another_ask_the_applicant)."""
    from autoapply import db, mail
    from autoapply.models import MailCaseEntry, MailEvent

    backend = _sent("Acme Example", "Backend Developer Co-op", "887001", datetime(2026, 10, 1))
    _sent("Acme Example", "Frontend Developer Co-op", "887002", datetime(2026, 10, 2))
    with db.session() as s:
        s.add(MailEvent(message_id="acme-1", sender="Recruiting <recruiting@acme.example>", subject="Interview", received_at=datetime(2026, 11, 1),
                        category="interview", company_guess="Acme Example", application_id=backend, thread_id="acme-thread"))
    body = ("The interview moved to Friday.\n\nOn Mon, Nov 2, 2026 at 9:00 AM Recruiting <recruiting@acme.example> wrote:\n"
            "> We also have requisition 887002 open, if you are interested.")
    triaged = {"category": "interview", "event": "changed", "company": "Acme Example", "job_title": "", "summary": "面试改期",
               "facts": {"about_application": True, "sender_organisation": "Acme Example", "sender_role": "employer",
                         "identifiers": [{"kind": "requisition", "value": "887002"}]}}
    _reader(monkeypatch, {"Re: Interview": triaged}, [_msg("acme-2", "Recruiting <recruiting@acme.example>", "Re: Interview", body, 4, "acme-thread")])
    assert mail.track()["unmatched"] == 0
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="acme-2").one()
        assert e.application_id == backend and e.placement["reason"] == "" and e.facts["identifiers"] == []
        assert s.query(MailCaseEntry).filter_by(kind="identifier", value="887002").count() == 0
