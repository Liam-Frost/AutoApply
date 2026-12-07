"""Case files (mail_cases.py): a mail from someone acting for the employer - a background-check company, a parent
company's testing centre, a booking service - is placed on the application whose file names that party, and the
applicant's own corrections teach the file. All names and domains here are made up."""
from __future__ import annotations

from datetime import datetime

import pytest

VENDOR = "Fictional Checks <noreply@fictionalchecks.example>"
RECEIVED = "Received! We received your online application. Your tracking number is FC-204518. We will be in touch."


def _sent(company: str, title: str, sid: str, when: datetime) -> int:
    from autoapply import db
    from autoapply.models import Application, Job

    with db.session() as s:
        j = Job(source="manual", source_id=sid, company=company, title=title, apply_url=f"https://jobs.example/{sid}")
        s.add(j)
        s.flush()
        a = Application(job_id=j.id, status="submitted", submitted_at=when)
        s.add(a)
        s.flush()
        return a.id


def _placed(mid: str, app_id: int | None, sender: str, subject: str, received: datetime, *, summary: str = "", category: str = "info_request",
            company: str = "", facts: dict | None = None, linked_by: str = "", thread: str = "") -> None:
    from autoapply import db, mail_cases
    from autoapply.models import MailEvent

    with db.session() as s:
        e = MailEvent(message_id=mid, sender=sender, subject=subject, received_at=received, category=category, summary=summary,
                      company_guess=company, application_id=app_id, facts=facts, linked_by=linked_by, thread_id=thread)
        s.add(e)
        s.flush()
        if app_id is not None:
            mail_cases.record_placed(s, e, app_id)


def _employer_names_the_vendor(app_id: int) -> None:
    """The employer's mail, already on its application: a criminal record check by Fictional Checks, whose login mail is to come."""
    from autoapply import mail_cases

    text = ("Next step: a criminal record check by Fictional Checks. Please wait for the login e-mail from Fictional Checks, "
            "then complete the form.")
    facts = mail_cases.facts_from({
        "about_application": True, "sender_organisation": "Northwind Utilities", "sender_role": "employer",
        "employers": [{"name": "Northwind Utilities", "role": "hiring employer", "evidence": ""}],
        "third_parties": [{"name": "Fictional Checks", "role": "criminal record check", "evidence": "a criminal record check by Fictional Checks"}],
        "next": [{"what": "login e-mail", "party": "Fictional Checks", "evidence": "wait for the login e-mail from Fictional Checks"}],
    }, "Northwind Utilities\n" + text)
    _placed("employer-1", app_id, "Talent Team <talent@northwind.example>", "Next steps", datetime(2026, 11, 1, 9),
            summary="背景调查", company="Northwind Utilities", facts=facts.to_json())


def _vendor_mail(mid: str = "vendor-1", received: datetime = datetime(2026, 11, 3, 15)):
    from autoapply import mail_cases

    mail = mail_cases.MailInput(mid, VENDOR, "Received!", RECEIVED, received, "", company="Fictional Checks", category="confirmation")
    facts = mail_cases.facts_from({"about_application": True, "sender_organisation": "Fictional Checks", "sender_role": "vendor",
                                   "identifiers": [{"kind": "tracking", "value": "FC-204518"}]}, mail.text)
    return mail, facts


def test_a_vendors_mail_goes_to_the_application_whose_file_names_it(app_env):
    from autoapply import db, mail_cases
    from autoapply.models import MailCaseEntry, MailEvent

    target = _sent("Northwind Utilities", "Data Analyst Co-op", "300001", datetime(2026, 10, 1))
    _sent("Contoso Foods", "Developer Co-op", "300002", datetime(2026, 10, 2))
    _employer_names_the_vendor(target)
    mail, facts = _vendor_mail()
    with db.session() as s:
        rows = s.query(MailCaseEntry).count()
        mails = [(m.message_id, m.application_id) for m in s.query(MailEvent)]

    # without a model: not placed, but the applicant is asked with the right application first, and why
    got = mail_cases.associate(mail, facts)
    assert got.application_id is None and got.reason == "no_model"
    assert got.candidates[0].application_id == target and {"third_party", "waiting_for"} <= set(got.candidates[0].reasons)

    # with a model that quotes the mail: placed, by the case file
    asked = []

    def model(prompt, schema, system):
        asked.append(prompt)
        return {"application_id": target, "evidence": "We received your online application", "basis": "third_party"}

    got = mail_cases.associate(mail, facts, model=model)
    assert (got.application_id, got.how, got.evidence) == (target, "case_model", "We received your online application")
    assert "criminal record check" in asked[0] and "Fictional Checks" in asked[0]
    # a quote that is not in the mail places nothing; the model's choice is offered first
    got = mail_cases.associate(mail, facts, model=lambda *a: {"application_id": target, "evidence": "Your background check is complete", "basis": "third_party"})
    assert got.application_id is None and got.reason == "evidence_not_found" and got.suggested == target
    # what characterises it afterwards: the sender is the party this application waits for
    ctx = mail_cases.context_for(mail_cases.CaseIndex.load(), target, mail, facts)
    assert ctx["sender_is_awaited"] == {"party": "Fictional Checks", "what": "login e-mail"}
    assert ctx["sender_is_third_party"] == {"name": "Fictional Checks", "role": "criminal record check"}

    # association wrote nothing
    with db.session() as s:
        assert s.query(MailCaseEntry).count() == rows
        assert [(m.message_id, m.application_id) for m in s.query(MailEvent)] == mails

    # placed: the wait is over, and the tracking number is the application's - the vendor's next mail places itself
    _placed("vendor-1", target, VENDOR, "Received!", mail.received_at, category="confirmation", company="Fictional Checks", facts=facts.to_json())
    index = mail_cases.CaseIndex.load()
    assert index.case(target).waiting_for == []
    later = mail_cases.MailInput("vendor-2", "Fictional Checks <results@fictionalchecks.example>", "Update on FC-204518",
                                 "Your check FC-204518 is complete.", datetime(2026, 11, 9), category="info_request", company="Fictional Checks")
    got = mail_cases.associate(later, None, index=index)
    assert (got.application_id, got.how) == (target, "identifier")


def test_the_same_vendor_for_two_employers_is_asked_not_guessed(app_env):
    from autoapply import mail_cases

    first = _sent("Northwind Utilities", "Data Analyst Co-op", "310001", datetime(2026, 10, 1))
    second = _sent("Contoso Foods", "Developer Co-op", "310002", datetime(2026, 10, 2))
    _employer_names_the_vendor(first)
    named = mail_cases.facts_from({"about_application": True, "third_parties": [{"name": "Fictional Checks", "role": "criminal record check", "evidence": ""}]},
                                  "a check by Fictional Checks")
    _placed("employer-2", second, "hr@contoso.example", "Background check", datetime(2026, 11, 2), company="Contoso Foods", facts=named.to_json())
    mail, vfacts = _vendor_mail()
    says_first = lambda *a: {"application_id": first, "evidence": "We received your online application", "basis": "third_party"}  # noqa: E731
    # only the first waits for the vendor's mail: that tells them apart
    assert mail_cases.associate(mail, vfacts, model=says_first).application_id == first
    # both wait for it: the mail says nothing that tells which - the applicant is asked
    waits = mail_cases.facts_from({"about_application": True, "next": [{"what": "login e-mail", "party": "Fictional Checks", "evidence": ""}]},
                                  "wait for the login e-mail from Fictional Checks")
    _placed("employer-3", second, "hr@contoso.example", "Background check", datetime(2026, 11, 2, 1), company="Contoso Foods", facts=waits.to_json())
    got = mail_cases.associate(mail, vfacts, model=says_first)
    assert got.application_id is None and got.reason == "ambiguous" and got.suggested == first
    assert {c.application_id for c in got.candidates} >= {first, second}


def test_an_application_taken_away_takes_its_case_file_with_it(app_env):
    from autoapply import db, drafts, mail_cases
    from autoapply.models import Application, MailCaseEntry, MailEvent

    gone = _sent("Northwind Utilities", "Data Analyst Co-op", "315001", datetime(2026, 10, 1))
    kept = _sent("Contoso Foods", "Developer Co-op", "315002", datetime(2026, 10, 2))
    _employer_names_the_vendor(gone)
    _placed("employer-k", kept, "hr@contoso.example", "Next steps", datetime(2026, 11, 2), company="Contoso Foods")
    with db.session() as s:
        assert s.query(MailCaseEntry).filter_by(application_id=gone).count() > 0
        theirs = sorted((e.kind, e.value) for e in s.query(MailCaseEntry).filter_by(application_id=kept))

    drafts.undo(gone)           # (the foreign key has no cascade: the entries must go first, or the delete fails)
    with db.session() as s:
        assert s.get(Application, gone) is None
        assert s.query(MailCaseEntry).filter_by(application_id=gone).count() == 0       # no not_address left behind either
        assert s.query(MailCaseEntry).filter_by(kind=mail_cases.NOT_ADDRESS).count() == 0
        assert sorted((e.kind, e.value) for e in s.query(MailCaseEntry).filter_by(application_id=kept)) == theirs
        assert s.query(MailEvent).filter_by(message_id="employer-1").one().application_id is None
    assert gone not in mail_cases.CaseIndex.load().entries


def test_a_hand_link_teaches_the_file_and_an_unlink_takes_it_back(app_env):
    from autoapply import db, mail_cases
    from autoapply.models import MailCaseEntry, MailEvent

    clinic = _sent("Lakeside Clinic", "IT Support Co-op", "320001", datetime(2026, 10, 1))
    other = _sent("Contoso Foods", "Developer Co-op", "320002", datetime(2026, 10, 2))
    booking = "SlotFinder <bookings@slotfinder.example>"
    _placed("booking-1", None, booking, "Book your session", datetime(2026, 11, 1), company="SlotFinder")
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="booking-1").one()
        e.application_id, e.linked_by = clinic, "user"
        assert mail_cases.learn_from_link(s, e, clinic) > 0
        assert s.query(MailCaseEntry).filter_by(application_id=clinic, kind="address", source="user").count() == 1

    nxt = mail_cases.MailInput("booking-2", booking, "Your session is booked", "Your session is booked for Monday.", datetime(2026, 11, 4),
                               company="SlotFinder", category="info_request")
    got = mail_cases.associate(nxt)
    assert (got.application_id, got.how) == (clinic, "address")
    # a mail that names another application's employer is not placed by the address
    named = mail_cases.MailInput("booking-3", booking, "Session for Contoso Foods", "Your Contoso Foods session is booked.", datetime(2026, 11, 5),
                                 company="Contoso Foods", category="info_request")
    assert mail_cases.associate(named).how != "address"
    assert mail_cases.associate(named).application_id in (None, other)

    # the applicant takes it off: what it taught is taken back, and that address is not this application's
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="booking-1").one()
        e.application_id, e.linked_by = None, "user"
        mail_cases.forget_mail(s, e, clinic)
    got = mail_cases.associate(nxt)
    assert got.application_id is None
    index = mail_cases.CaseIndex.load()
    assert "address" not in index.reasons(nxt, None).get(clinic, [])


def test_an_address_says_which_employer_not_which_of_its_applications(app_env):
    from autoapply import mail_cases

    one = _sent("Lakeside Clinic", "IT Support Co-op", "330001", datetime(2026, 10, 1))
    two = _sent("Lakeside Clinic", "Data Co-op", "330002", datetime(2026, 10, 5))
    _placed("hr-1", one, "Jordan <jordan@lakeside.example>", "Interview", datetime(2026, 10, 20), company="Lakeside Clinic", category="interview")
    mail = mail_cases.MailInput("hr-2", "Jordan <jordan@lakeside.example>", "Following up", "Thanks for your time.", datetime(2026, 11, 1),
                                category="info_request")
    got = mail_cases.associate(mail)
    assert got.application_id is None and got.reason == "no_model"
    assert got.candidates[0].application_id == one and "address" in got.candidates[0].reasons
    assert mail_cases.CaseIndex.load().siblings(one) == {two}


def test_a_parent_companys_testing_centre_is_placed_by_the_subsidiarys_file(app_env):
    """What mail_identity._RECRUITING_PARENTS did for one pair by hand: the subsidiary's file names the parent's
    testing centre, so the parent's mail about a test goes to the subsidiary's application - not to the parent's own."""
    from autoapply import mail_cases

    sub = _sent("Brightline Labs", "Systems Developer Co-op", "340001", datetime(2026, 10, 1))
    parent = _sent("Brightline Power", "Grid Designer", "340002", datetime(2026, 10, 10))
    text = "Your next step is pre-employment testing at the Brightline Power Testing Centre; they will send you a booking link."
    facts = mail_cases.facts_from({"about_application": True, "sender_role": "employer", "sender_organisation": "Brightline Labs",
                                   "third_parties": [{"name": "Brightline Power Testing Centre", "role": "pre-employment testing", "evidence": ""}],
                                   "next": [{"what": "booking link", "party": "Brightline Power Testing Centre", "evidence": ""}]}, text)
    _placed("sub-1", sub, "careers@brightlinelabs.example", "Next steps", datetime(2026, 11, 1), company="Brightline Labs", facts=facts.to_json())
    mail = mail_cases.MailInput("test-1", "Testing Centre <testing@brightlinepower.example>", "Book your pre-employment test",
                                "Brightline Power Testing Centre: please book your test using the link below.", datetime(2026, 11, 3),
                                company="Brightline Power", category="assessment")
    vfacts = mail_cases.facts_from({"about_application": True, "sender_organisation": "Brightline Power Testing Centre", "sender_role": "employer"}, mail.text)
    # the old matcher alone would put it on the parent's own application, by the employer's name
    assert mail_cases.CaseIndex.load().legacy(mail) == parent
    got = mail_cases.associate(mail, vfacts)
    assert got.application_id is None and got.suggested == parent and got.reason == "ambiguous"
    got = mail_cases.associate(mail, vfacts, model=lambda *a: {"application_id": sub, "evidence": "please book your test using the link", "basis": "waiting_for"})
    assert (got.application_id, got.how) == (sub, "case_model")


def test_the_old_matcher_still_places_what_it_placed(app_env):
    from autoapply import mail_cases

    app = _sent("Contoso Foods", "Developer Co-op", "350001", datetime(2026, 10, 1))
    _sent("Northwind Utilities", "Data Analyst Co-op", "350002", datetime(2026, 10, 2))
    mail = mail_cases.MailInput("c-1", "Contoso Careers <careers@contoso.example>", "Thank you for applying",
                                "Thank you for applying to Developer Co-op at Contoso Foods.", datetime(2026, 10, 2),
                                company="Contoso Foods", job_title="Developer Co-op", category="confirmation")
    got = mail_cases.associate(mail)
    assert (got.application_id, got.how) == (app, "legacy")
    # a newsletter is placed only by its conversation
    news = mail_cases.MailInput("n-1", "careers@contoso.example", "Our newsletter", "News", datetime(2026, 10, 3), category="other")
    assert mail_cases.associate(news).reason == "not_about_an_application"


def test_the_files_as_of_a_time_and_from_chosen_placements(app_env):
    from autoapply import db, mail_cases

    target = _sent("Northwind Utilities", "Data Analyst Co-op", "360001", datetime(2026, 10, 1))
    _employer_names_the_vendor(target)
    mail, facts = _vendor_mail()
    before = mail_cases.CaseIndex.load(as_of=datetime(2026, 10, 31))
    assert before.case(target).third_parties == []
    assert mail_cases.associate(mail, facts, index=before).reason == "no_candidate"
    with db.session() as s:
        replay = mail_cases.CaseIndex.from_placements(s, {"employer-1": target}, as_of=mail.received_at)
    assert replay.case(target).third_parties == [{"name": "Fictional Checks", "role": "criminal record check"}]
    assert mail_cases.associate(mail, facts, index=replay).candidates[0].application_id == target


def test_backfill_builds_the_files_once_and_again_changes_nothing(app_env):
    from autoapply import db, mail_cases
    from autoapply.models import MailCaseEntry, MailEvent

    app = _sent("Contoso Foods", "Developer Co-op", "370001", datetime(2026, 10, 1))
    with db.session() as s:
        s.add(MailEvent(message_id="old-1", sender="Sam <sam@contoso.example>", subject="Interview", received_at=datetime(2026, 10, 10),
                        category="interview", application_id=app, company_guess="Contoso Foods", thread_id="t-1"))
        s.add(MailEvent(message_id="old-2", sender=VENDOR, subject="Received!", received_at=datetime(2026, 10, 12), category="confirmation",
                        application_id=app, company_guess="Fictional Checks", linked_by="user"))
    assert mail_cases.backfill() > 0
    with db.session() as s:
        kinds = {(e.kind, e.value, e.source) for e in s.query(MailCaseEntry)}
    assert ("address", "sam@contoso.example", "mail") in kinds and ("thread", "t-1", "mail") in kinds
    assert ("address", "noreply@fictionalchecks.example", "user") in kinds and ("organisation", "fictional checks", "user") in kinds
    assert mail_cases.backfill() == 0
    assert mail_cases.backfill(force=True) == 0


@pytest.mark.parametrize("sender, keys", [
    ("no-reply@us.greenhouse-mail.io", []),
    ("contoso@myworkday.com", [("address", "contoso@myworkday.com")]),
    ("Jo <jo@hr.contoso.co.uk>", [("address", "jo@hr.contoso.co.uk"), ("domain", "contoso.co.uk")]),
    ("someone@gmail.com", [("address", "someone@gmail.com")]),
])
def test_what_a_sender_gives_as_keys(sender, keys):
    from autoapply import mail_cases

    assert mail_cases.sender_keys(sender) == keys


def test_facts_are_kept_only_where_the_mail_bears_them_out():
    from autoapply import mail_cases

    text = "Contoso Foods asked Fictional Checks to run a criminal record check. Reference REQ-55120."
    got = mail_cases.facts_from({
        "about_application": True, "sender_role": "made-up", "sender_organisation": "Fictional Checks", "acting_for": "Contoso Foods",
        "employers": [{"name": "Contoso Foods", "role": "hiring employer", "evidence": "Contoso Foods asked"}, {"name": "Globex", "role": "x", "evidence": ""}],
        "identifiers": [{"kind": "requisition", "value": "REQ-55120"}, {"kind": "tracking", "value": "ZZ-000001"}, {"kind": "other", "value": "abc"}],
        "third_parties": [{"name": "Fictional Checks", "role": "criminal record check", "evidence": "an invented quote"}],
        "next": [{"what": "login e-mail", "party": "Nobody Inc", "evidence": ""}],
    }, text)
    assert got.sender_role == "unknown" and got.acting_for == "Contoso Foods"
    assert [p.name for p in got.employers] == ["Contoso Foods"]
    assert [(i.kind, i.value) for i in got.identifiers] == [("requisition", "REQ-55120")]
    assert got.third_parties[0].evidence == "" and got.next[0].party == ""
    assert mail_cases.MailFacts.from_json(got.to_json()) == got


def test_taking_off_the_mail_that_ended_a_wait_opens_it_again(app_env):
    """The employer's mail says the application waits for Fictional Checks; a mail of theirs placed here ends the wait.
    Taken off (it was another application's), the application waits again - unless another of their mails is still on it."""
    from autoapply import db, mail_cases
    from autoapply.models import MailCaseEntry, MailEvent

    target = _sent("Northwind Utilities", "Data Analyst Co-op", "340001", datetime(2026, 10, 1))
    _employer_names_the_vendor(target)
    mail, facts = _vendor_mail()
    _placed("vendor-1", target, VENDOR, "Received!", mail.received_at, category="confirmation", company="Fictional Checks", facts=facts.to_json())
    assert mail_cases.CaseIndex.load().case(target).waiting_for == []

    def take_off(mid: str) -> None:
        with db.session() as s:
            e = s.query(MailEvent).filter_by(message_id=mid).one()
            e.application_id, e.linked_by = None, "user"
            mail_cases.forget_mail(s, e, target)

    take_off("vendor-1")
    assert mail_cases.CaseIndex.load().case(target).waiting_for == [{"party": "Fictional Checks", "what": "login e-mail"}]
    with db.session() as s:
        assert s.query(MailCaseEntry).filter_by(application_id=target, kind="waiting_for").one().closed_at is None

    # put back, and a second mail of theirs: taking the first off leaves the wait over
    with db.session() as s:
        e = s.query(MailEvent).filter_by(message_id="vendor-1").one()
        e.application_id, e.linked_by = target, "user"
        mail_cases.record_placed(s, e, target)
    _placed("vendor-2", target, "Fictional Checks <results@fictionalchecks.example>", "Your check is complete", datetime(2026, 11, 6),
            company="Fictional Checks")
    take_off("vendor-1")
    assert mail_cases.CaseIndex.load().case(target).waiting_for == []
