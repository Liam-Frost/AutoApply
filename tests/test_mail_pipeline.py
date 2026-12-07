"""The mail reader with case files (iteration 2026-12-07-mail-case-files): ``mail.track`` reads a mail's facts in its
triage, places it by the applications' case files, reads it again for the application it is on when its sender is a
third party of that file, and teaches the file. All employers, vendors and addresses here are made up; the model is a
stand-in (no AI service is called)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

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
