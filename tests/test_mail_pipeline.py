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


# --- mail about an application before it is recorded as sent; what the mail names over what earlier mail taught ------------
# (2026-12-14, two real cases described with made-up names: a confirmation read while the run that sent its application
# had not reported yet; a posting's own confirmation sent to the applicant as a "conflict" because two reminders about it
# had been put on the employer's other application and taught that one its number.)
def _facts(employer: str, *, titles: tuple = (), ids: tuple = ()) -> dict:
    return {"about_application": True, "sender_organisation": employer, "sender_role": "employer", "acting_for": "",
            "employers": [{"name": employer, "role": "hiring employer", "evidence": ""}], "job_titles": list(titles),
            "identifiers": [{"kind": "requisition", "value": v} for v in ids], "third_parties": [], "asks": "", "next": []}


def _stored(mid: str, app_id: int | None, subject: str, received: datetime, *, category: str = "confirmation", company: str = "Beta Example",
            sender: str = "Beta Careers <beta@myworkday.example>", thread: str = "", facts: dict | None = None, linked_by: str = "",
            summary: str = "") -> None:
    from autoapply import db, mail_cases
    from autoapply.models import MailEvent

    with db.session() as s:
        e = MailEvent(message_id=mid, sender=sender, subject=subject, received_at=received, category=category, company_guess=company,
                      application_id=app_id, thread_id=thread, facts=facts, linked_by=linked_by, summary=summary or subject)
        s.add(e)
        s.flush()
        if app_id is not None:
            mail_cases.record_placed(s, e, app_id)


def _card(mid: str, subject: str = "Thank you for applying") -> None:
    from autoapply import mail

    mail.ask_which(mid, subject, "confirmation", "new", "收到申请", push=False)


def test_forwarded_invitation_identifies_the_same_title_posting_by_its_public_number(app_env, monkeypatch):
    from autoapply import db, mail
    from autoapply.models import Application, MailEvent

    for number in ("6100001", "6100002"):
        target = _sent("Amazon", "Backend Engineer", "777" + number, datetime(2026, 10, 1))
        with db.session() as s:
            s.get(Application, target).job.apply_url = f"https://www.amazon.jobs/en/jobs/{number}/engineer"
    body = "Please see below.\nBegin forwarded message:\n> Interview for Job ID 6100002."
    triaged = {"category": "interview", "event": "new", "company": "Amazon", "job_title": "", "summary": "Interview",
               "recruitment": {"kind": "invitation", "round_type": "interview", "evidence": "Interview for Job ID 6100002."},
               "facts": _facts("Amazon", ids=("6100002",))}
    _reader(monkeypatch, {"Fwd: Interview": triaged}, [_msg("forward", "staff@example.invalid", "Fwd: Interview", body, 4)])
    assert mail.track()["unmatched"] == 0
    with db.session() as s:
        event = s.query(MailEvent).filter_by(message_id="forward").one()
        assert event.application_id == target
        assert event.facts["identifiers"] == [{"kind": "requisition", "value": "6100002"}]
        assert event.recruitment_signal["evidence"] == "Interview for Job ID 6100002."


def test_a_reply_does_not_borrow_a_posting_title_or_number_from_old_headers_or_a_quoted_forward(app_env, monkeypatch):
    from autoapply import db, mail
    from autoapply.models import MailEvent

    backend = _sent("Acme Example", "Backend Developer", "887001", datetime(2026, 10, 1))
    _sent("Acme Example", "Frontend Developer", "887002", datetime(2026, 10, 2))
    _stored("first", backend, "Interview", datetime(2026, 11, 1), category="interview", company="Acme Example", thread="interview")
    triaged = {"category": "interview", "event": "changed", "company": "Acme Example", "job_title": "Frontend Developer",
               "summary": "Reschedule", "facts": _facts("Acme Example", titles=("Frontend Developer",), ids=("887002",))}
    sender = "Recruiting <recruiting@acme.example>"
    body = "Could we reschedule?\nFrom: staff@example.invalid\nSent: Monday\nFrontend Developer 887002"
    quoted = "Thanks!\n> ---------- Forwarded message ----------\n> Frontend Developer 887002"
    _reader(monkeypatch, {"Re: Interview": triaged, "Re: Fwd: Interview": triaged},
            [_msg("reply", sender, "Re: Interview", body, 4, "interview"),
             _msg("quoted", sender, "Re: Fwd: Interview", quoted, 5, "interview")])
    assert mail.track()["unmatched"] == 0
    with db.session() as s:
        for mid in ("reply", "quoted"):
            event = s.query(MailEvent).filter_by(message_id=mid).one()
            assert event.application_id == backend
            assert not event.facts["job_titles"] and not event.facts["identifiers"]


def test_an_employers_code_before_its_name_is_not_part_of_the_name():
    from autoapply.mail_identity import same_employer

    assert same_employer("Acme Bank of Example", "0000012345 Acme Bank of Example")
    assert same_employer("ABE", "0000012345 Acme Bank of Example")       # (its initials, once the code is not read as a word)
    assert not same_employer("Acme Bank of Example", "0000012345 Globex Example")
    assert same_employer("3000 Example Labs", "3000 Example Labs")        # (a name that is only words after a number stays itself)


def test_a_confirmation_read_before_its_run_reported_is_its_applications(app_env):
    """The agent pressed Submit; the employer's "Thank you for applying" (its exact title and requisition) came seconds
    later and was read while the application was still in "recon" - the run had not reported. Only sent applications
    were candidates: the employer's older application for another posting was the only one offered, the right one was
    not even a choice."""
    from autoapply import mail_cases

    start = datetime(2026, 12, 14, 9, 27)
    going = _app("0000012345 Acme Bank of Example", "Summer Student, Trading Systems - Software Developer", "acme:R-0000123456",
                 status="recon", created=datetime(2026, 12, 14, 9), changes=((start - timedelta(hours=3), "draft_ready", "recon", "run"),))
    older = _app("ABE Financial Group", "Machine Learning Research Intern", "150001", submitted=datetime(2026, 12, 4), created=datetime(2026, 12, 3))
    title = "Summer Student, Trading Systems - Software Developer"
    mi = _in("a-1", "Thank You For Applying!", start + timedelta(minutes=4), company="ABE", sender="ABE Recruitment <abe@myworkday.example>",
             summary=f"Thank you for applying to {title} (R-0000123456).")
    facts = mail_cases.MailFacts.from_json(_facts("ABE", titles=(title,), ids=("R-0000123456",)))
    got = mail_cases.associate(mi, facts)
    assert got.application_id == going and got.candidates[0].application_id == going
    # the employer's name alone stays with its sent application: an application being prepared is one only by what is
    # its posting's own (its number, its title, the run sending it)
    got = mail_cases.associate(_in("a-2", "An update from ABE", start + timedelta(minutes=5), company="ABE", category="rejection",
                                   sender="ABE Recruitment <abe@myworkday.example>"),
                               mail_cases.MailFacts.from_json(_facts("ABE")))
    assert going not in {c.application_id for c in got.candidates} and older in {c.application_id for c in got.candidates}


def test_a_card_is_placed_again_when_its_application_goes_out(app_env, monkeypatch):
    """A confirmation that could not be placed while its application was in the run is placed again when the application
    is recorded as "submit_unknown" (without waiting for the next mail) - and settles it as sent."""
    from autoapply import db, handlers, lifecycle, mail
    from autoapply.models import Application, MailEvent, Task, Todo

    target = _app("Acme Example", "Payments Platform Developer Intern", "acme:R-0000777001", status="recon", created=datetime(2026, 12, 14, 9),
                  changes=((datetime(2026, 12, 14, 5), "draft_ready", "recon", "run"),))
    _app("Acme Example", "Data Analyst Intern", "150002", submitted=datetime(2026, 12, 4), created=datetime(2026, 12, 3))
    # read then (the application not yet a candidate): on a card, the program's reading of it kept with it
    _stored("acme-ty", None, "Thank you for applying", datetime(2026, 12, 14, 9, 31), company="Acme Example",
            sender="Acme Careers <acme@myworkday.example>", facts=_facts("Acme Example", titles=("Payments Platform Developer Intern",), ids=("R-0000777001",)))
    _card("acme-ty")
    with db.session() as s:
        lifecycle.move(s.get(Application, target), "submit_unknown", source="recover")
    mail.watch_for_confirmation(target)
    with db.session() as s:
        task = s.query(Task).filter_by(kind="mail", ref="place").one()
        payload = dict(task.payload)
    monkeypatch.setattr(mail, "track", lambda **kw: (_ for _ in ()).throw(AssertionError("the mailbox is not read")))
    out = handlers._mail(Task(kind="mail", ref="place", payload=payload))
    assert out["placed_again"] == 1
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="acme-ty").one()
        a = s.get(Application, target)
        assert e.application_id == target and e.linked_by == "match" and e.placement["application_id"] == target and e.placement["again"]
        assert a.status == "confirmed" and a.submitted_at is not None and "acme-ty" in str(a.evidence)
        assert s.query(Todo).filter_by(kind="mail_unmatched", status="open").count() == 0


def _beta_history():
    """Beta's two applications: X sent weeks ago (its confirmation named its number); Y being prepared, about which two
    "complete your application" reminders came in X's conversation and were put on X - one by the program, one by the
    applicant's own hand."""
    x = _app("Beta Example", "Embedded Firmware Developer", "beta:R-40211", status="confirmed", submitted=datetime(2026, 11, 20),
             created=datetime(2026, 11, 20))
    y = _app("Beta Example", "Mobile Application Developer", "beta:R-40210", status="needs_input", created=datetime(2026, 12, 1))
    _stored("x-conf", x, "Thank you for applying", datetime(2026, 11, 20, 1), thread="beta-thread",
            facts=_facts("Beta Example", titles=("Embedded Firmware Developer",), ids=("R-40211",)))
    reminder = _facts("Beta Example", titles=("Mobile Application Developer Co-Op",), ids=("R-40210",))
    reminder["job_titles"] = ["Mobile Application Developer"]
    _stored("y-rem-1", x, "Complete your application", datetime(2026, 12, 13, 8), category="other", thread="beta-thread", facts=reminder, linked_by="thread")
    _stored("y-rem-2", x, "Complete your application", datetime(2026, 12, 13, 20), category="other", thread="beta-thread", facts=reminder)
    _stored("y-rem-3", x, "Complete your application", datetime(2026, 12, 13, 21), category="other", thread="beta-thread", facts=reminder, linked_by="user")
    return x, y


def test_the_mails_own_title_and_number_outweigh_what_earlier_mail_taught_another_file(app_env):
    """Y's own confirmation names Y's exact title and Y's posting number; X "owns" the number only because the reminders
    about Y were put on X, and holds the conversation and the address. What the mail names decides - recorded, no card."""
    from autoapply import db, lifecycle, mail_cases
    from autoapply.models import Application

    x, y = _beta_history()
    with db.session() as s:
        lifecycle.move(s.get(Application, y), "submitted", source="run")
    mi = _in("y-conf", "Thank you for applying", datetime(2026, 12, 14, 13, 6), company="Beta Example",
             sender="Beta Careers <beta@myworkday.example>", thread="beta-thread")
    facts = mail_cases.MailFacts.from_json(_facts("Beta Example", titles=("Mobile Application Developer",), ids=("R-40210",)))
    got = mail_cases.associate(mi, facts)
    assert got.application_id == y and got.reason == "" and got.candidates[0].application_id == y
    assert any(w.endswith(f":{x}") for w in got.to_json()["outweighed"])
    # the number alone, in X's conversation: a conversation is not outweighed by a number (a recruiter's reply that
    # names another requisition) - the applicant is asked, as before
    got = mail_cases.associate(mi, mail_cases.MailFacts.from_json(_facts("Beta Example", ids=("R-40210",))))
    assert got.application_id is None and got.reason == "conflict"


def test_mails_the_program_put_on_the_wrong_application_are_moved_to_the_one_they_name(app_env):
    from autoapply import db, mail
    from autoapply.models import MailCaseEntry, MailEvent

    x, y = _beta_history()
    with db.session() as s:
        assert s.query(MailCaseEntry).filter_by(application_id=x, kind="identifier", value="r-40210", active=True).count() == 1
    assert mail.move_misplaced() == 2
    with db.session() as s:
        got = {m.message_id: (m.application_id, m.linked_by, (m.placement or {}).get("moved_from")) for m in s.query(MailEvent)}
        assert got["y-rem-1"] == (y, "match", x) and got["y-rem-2"] == (y, "match", x)
        assert got["y-rem-3"] == (x, "user", None)          # (placed by the applicant's own hand: never moved)
        assert got["x-conf"][0] == x
        # what the moved mails taught X is taken back (the applicant's own placement still teaches it)
        holders = {e.application_id for e in s.query(MailCaseEntry).filter_by(kind="identifier", value="r-40210", active=True)}
        assert y in holders and all(e.source == "user" for e in s.query(MailCaseEntry).filter_by(application_id=x, kind="identifier", value="r-40210", active=True))
    assert mail.move_misplaced() == 0       # (a second pass finds nothing more)


def test_a_confirmation_kept_on_an_application_being_prepared_counts_once_the_run_says_it_was_pressed(app_env):
    """A confirmation placed on an application the program had not filled yet does not by itself make it confirmed (sites
    send "we have your application" when one is only started). When the run's own record then says Submit was pressed
    (submit_unknown), the mail on it counts - without waiting for the next mail check."""
    from autoapply import db, handlers, lifecycle, mail
    from autoapply.models import Application, Task

    target = _app("Acme Example", "Payments Platform Developer Intern", "acme:R-0000777002", status="needs_input", created=datetime(2026, 12, 14, 9))
    _stored("acme-early", target, "Thank you for applying", datetime(2026, 12, 14, 9, 31), company="Acme Example",
            sender="Acme Careers <acme@myworkday.example>")
    with db.session() as s:
        mail._record(target, "confirmation", "收到申请", datetime(2026, 12, 14, 9, 31), "acme-early", session=s)
        assert s.get(Application, target).status == "needs_input"
        lifecycle.move(s.get(Application, target), "submit_unknown", source="run")
    mail.watch_for_confirmation(target)
    with db.session() as s:
        payload = dict(s.query(Task).filter_by(kind="mail", ref="place").one().payload)
    assert handlers._mail(Task(kind="mail", ref="place", payload=payload))["settled"] == 1
    with db.session() as s:
        a = s.get(Application, target)
        assert a.status == "confirmed" and "acme-early" in str(a.evidence)


def test_a_moved_mail_takes_what_it_asked_for_with_it(app_env):
    """A mail moved to the application it names leaves no follow-up behind on the one it was on: the same mail would
    otherwise remind about two files."""
    from autoapply import db, mail, reminders
    from autoapply.models import Todo

    x, y = _beta_history()
    with db.session() as s:
        s.add(Todo(kind=reminders.KIND, ref=f"followup:{x}:info_request", title="Beta Example: complete your application", body="",
                   status="open", payload={"application_id": x, "message_id": "y-rem-2", "category": "info_request"}))
        s.add(Todo(kind=reminders.KIND, ref=f"followup:{x}:interview", title="Beta Example: interview", body="",
                   status="open", payload={"application_id": x, "message_id": "x-conf", "category": "interview"}))
    assert mail.move_misplaced() == 2
    with db.session() as s:
        left = {t.payload["message_id"]: t.status for t in s.query(Todo).filter(Todo.ref.like(f"followup:{x}:%"))}
    assert left == {"y-rem-2": "done", "x-conf": "open"}       # (only what the moved mail asked for)


def test_a_title_and_number_of_another_employers_posting_do_not_place_a_mail(app_env):
    """Two employers with a posting of the same title and the same site number: the mail names its employer, and a
    match of title and number on the other one's application is not enough."""
    from autoapply import mail_cases

    _app("Contoso Example", "Firmware Engineer Intern", "contoso:R-50001", status="confirmed", submitted=datetime(2026, 12, 1),
         created=datetime(2026, 12, 1))
    _app("Northwind Example", "Data Platform Intern", "northwind:R-77001", status="confirmed", submitted=datetime(2026, 12, 1),
         created=datetime(2026, 12, 1))
    mi = _in("nw-conf", "Thank you for applying", datetime(2026, 12, 10, 9), company="Northwind Example",
             sender="Northwind Careers <nw@myworkday.example>")
    facts = mail_cases.MailFacts.from_json(_facts("Northwind Example", titles=("Firmware Engineer Intern",), ids=("R-50001",)))
    assert mail_cases.CaseIndex.load().named(mi, facts) is None


def test_the_title_as_written_with_its_qualifier_names_the_application(app_env):
    """Two postings of one title at one employer, told apart by a qualifier; the sent one is not chosen for a mail that
    writes out the other one's whole title."""
    from autoapply import mail_cases

    _app("Beta Example", "Firmware Engineer (Platform A)", "beta:R-60001", status="confirmed", submitted=datetime(2026, 12, 1),
         created=datetime(2026, 12, 1))
    b = _app("Beta Example", "Firmware Engineer (Platform B)", "beta:R-60002", status="needs_input", created=datetime(2026, 12, 5))
    mi = _in("b-conf", "Thank you for applying", datetime(2026, 12, 10, 9), company="Beta Example",
             sender="Beta Careers <beta@myworkday.example>")
    facts = mail_cases.MailFacts.from_json(_facts("Beta Example", titles=("Firmware Engineer (Platform B)",)))
    assert mail_cases.CaseIndex.load().named(mi, facts) == (b, "title")
