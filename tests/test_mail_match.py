"""A mail is placed by what it says about the posting - its number, its title - also when the employer's name in it is
not the one the program has (an abbreviation, the university's name for one of its centres, a recruiting agency's)
(2026-11-29: two such mails went to "which application is this?", one with its posting's exact title, one with its
posting's number in the subject - and that one was not even among the card's choices)."""
from __future__ import annotations

from datetime import datetime


def _sent(company: str, title: str, sid: str, when: datetime, *, term: str = "") -> int:
    from autoapply import db
    from autoapply.models import Application, Job

    with db.session() as s:
        j = Job(source="pdportal", source_id=sid, company=company, title=title, term=term,
                apply_url=f"https://jobs.example/{sid}", jd_text="x" * 300)
        s.add(j)
        s.flush()
        a = Application(job_id=j.id, status="submitted", submitted_at=when)
        s.add(a)
        s.flush()
        return a.id


def test_a_mail_is_placed_by_its_postings_number_or_its_own_title_when_the_employer_is_named_otherwise(app_env):
    from fastapi.testclient import TestClient

    from autoapply import db, mail
    from autoapply.api.main import app
    from autoapply.models import MailEvent

    agency = _sent("Northern Aviation Organization", "Internship - AI Developer (5 positions) (IMS/ADB)", "151382", datetime(2026, 11, 20))
    centre = _sent("UVC CC", "Cloud Computing Centre (CCC) Developer", "147880", datetime(2026, 9, 26))
    one = _sent("Acme", "Software Developer Intern", "200001", datetime(2026, 11, 1))
    two = _sent("Globex", "Software Developer Intern", "200002", datetime(2026, 11, 2))
    when = datetime(2026, 11, 28)
    # a sentence where the employer's name should be: no name; the posting's own title, word for word, is this one's alone
    said = "未注明（联合国相关招聘机构，发件域名为 example.org）"
    assert mail.employer_said(said) == "" and mail.employer_said("北京某某科技有限公司") == "北京某某科技有限公司"
    assert mail.employer_said("Acme（Canada）") == "Acme（Canada）"                  # (brackets a name may have)
    assert mail.match_application(said, "Internship – AI Developer (5 positions) (IMS/ADB)", when,
                                  "Your recent job application for Internship – AI Developer (5 positions) (IMS/ADB) - 37817") == agency
    # the university's name for one of its centres: the posting's number in the subject settles it
    assert mail.match_application("Cloud Computing Centre (CCC), University of the Valley", "Cloud Computing Centre (CCC) Developer - Co-op student",
                                  datetime(2026, 10, 6), "Interview-147880 - Cloud Computing Centre (CCC) Developer - Co-op student") == centre
    # a title every employer has, from an employer by another name: not placed (the card asks)
    assert mail.match_application("Some Agency", "Software Developer Intern", when, "Thank you for applying") is None
    # (and a mail older than the application is not about it)
    assert mail.match_application("Unknown", "Internship - AI Developer (5 positions) (IMS/ADB)", datetime(2026, 11, 1), "") is None

    # the card's choices: the likeliest first, and offered as chosen when the mail says something about it
    with db.session() as s:
        s.add(MailEvent(message_id="m-centre", subject="Interview-147880 - Cloud Computing Centre (CCC) Developer - Co-op student", received_at=datetime(2026, 10, 6),
                        category="interview", company_guess="Cloud Computing Centre (CCC), University of the Valley", summary="An interview"))
    mail.ask_which("m-centre", "Interview-147880 - Cloud Computing Centre (CCC) Developer", "interview", "new", "An interview", push=False)
    c = TestClient(app)
    card = next(t for t in c.get("/api/todos").json() if t["kind"] == "mail_unmatched")
    assert card["candidates"][0]["id"] == centre and card["suggested"] == centre and {one, two, agency} <= {x["id"] for x in card["candidates"]}
    # at start, a card from before is placed again: the mail goes on its application, the card closes
    assert mail.rematch_unplaced() == 1
    with db.session() as s:
        assert s.query(MailEvent).filter_by(message_id="m-centre").one().application_id == centre
    assert [t for t in c.get("/api/todos").json() if t["kind"] == "mail_unmatched"] == []


def test_a_cancellation_placed_again_at_start_does_not_call_off_a_newer_invitation(app_env):
    from autoapply import db, mail
    from autoapply.models import Application, MailEvent

    app_id = _sent("UVC CC", "Cloud Computing Centre (CCC) Developer", "147880", datetime(2026, 9, 26))
    with db.session() as s:
        s.get(Application, app_id).status = "interview"
        s.add(MailEvent(message_id="m-new", subject="Interview", received_at=datetime(2026, 10, 10), category="interview", application_id=app_id))
        s.add(MailEvent(message_id="m-old", subject="Interview-147880 cancelled", received_at=datetime(2026, 10, 1), category="interview", event="cancelled",
                        company_guess="Someone else", summary="Called off"))
    mail.ask_which("m-old", "Interview-147880 cancelled", "interview", "cancelled", "Called off", push=False)
    assert mail.rematch_unplaced() == 1
    with db.session() as s:
        assert s.get(Application, app_id).status == "interview"                                # the newer invitation stands
        assert s.query(MailEvent).filter_by(message_id="m-old").one().application_id == app_id  # (kept on it, as read)


def test_employer_expansion_and_exact_short_title_match_the_right_employer(app_env):
    from autoapply import mail

    when = datetime(2027, 1, 8)
    sent = datetime(2026, 12, 4)
    title = "Programmer Analyst Co-op"
    target = _sent("UCP Information Technology", title, "700001", sent, term="Winter 2027")
    other = _sent("Fictional Institute", title, "700002", sent, term="Winter 2027")
    subject = f"{title} (Winter 2027) - Interview Invite"
    for company in ("The University of Central Prairie", "U.C.P.", "University of Central Prairie IT", "UCP IT"):
        assert mail.match_recruitment_application(company, subject, when, subject) == target
        assert mail.candidates(company) == [target]
    assert mail.match_application("Fictional Institute", title, when) == other
    assert mail.match_recruitment_application("", title, when, subject) is None
    assert mail.match_recruitment_application("Fictional Institute", title, when, "Requisition 700001") is None


def test_an_acronym_plus_a_brand_is_not_another_employer_with_those_initials(app_env):
    from autoapply import mail

    title = "Full-Stack Developer"
    target = _sent("NAC Yukon", title, "700007", datetime(2026, 11, 4))
    when = datetime(2027, 1, 8)
    assert mail.candidates("NY Power") == []
    assert mail.match_recruitment_application("NY Power", title, when, "Interview", thread_application=target) is None


def test_exact_short_title_has_its_own_evidence_and_ties_need_disambiguation(app_env):
    from fastapi.testclient import TestClient

    from autoapply import db, mail
    from autoapply.api.main import app
    from autoapply.models import MailEvent

    when = datetime(2027, 1, 8)
    title = "Programmer Analyst Co-op"
    company = "Fictional Employer"
    winter = _sent(company, title, "700003", datetime(2026, 11, 4), term="Winter 2027")
    assert mail.match_recruitment_application("", title, when, "Interview") == winter
    assert mail.match_recruitment_application("Unrelated Company", title, when, "Interview") is None
    summer = _sent(company, title, "700004", datetime(2026, 12, 4), term="Summer 2027")
    assert mail.match_recruitment_application(company, title, when, "Interview") is None
    assert mail.match_application(company, title, when) is None
    assert mail.match_recruitment_application(company, title, when, "Interview", thread_application=winter) == winter
    assert mail.match_recruitment_application(company, title, when, "Interview for Summer 2027", thread_application=winter) is None
    assert mail.match_recruitment_application(company, title, when, "Interview for Summer 2027") == summer
    assert mail.match_recruitment_application(company, title, when, "Interview for requisition 700003") == winter
    assert mail.match_recruitment_application(company, title, when, "700003 and 700004") is None
    assert mail.match_recruitment_application(company, "Financial Analyst Co-op", when, "Interview") is None

    with db.session() as s:
        s.add(MailEvent(message_id="ambiguous-title", subject=title, category="interview", company_guess=company, received_at=when))
    mail.ask_which("ambiguous-title", title, "interview", "new", "Interview", push=False)
    card = next(t for t in TestClient(app).get("/api/todos").json() if t["kind"] == "mail_unmatched")
    assert card["suggested"] is None
    assert {c["id"] for c in card["candidates"]} == {winter, summer}


def test_old_messages_do_not_follow_a_thread_across_requisitions(app_env):
    from autoapply import db, mail
    from autoapply.models import MailEvent

    company = "Fictional Employer"
    title = "Programmer Analyst Co-op"
    sent, received = datetime(2026, 12, 4), datetime(2027, 1, 8)
    first = _sent(company, title, "700005", sent)
    _sent(company, title, "700006", sent)
    with db.session() as s:
        s.add_all([MailEvent(message_id=mid, subject=subject, company_guess=company, category="interview", received_at=received,
                             thread_id="thread") for mid, subject in (("current", "Interview invitation"), ("other", "Interview for requisition 700006"))])
    mail.link("current", [first])
    with db.session() as s:
        assert s.query(MailEvent).filter_by(message_id="other").one().application_id is None


def test_parent_and_provider_mail_lists_subsidiary_beyond_sixty_choices(app_env):
    """A parent company's testing centre writes about the subsidiary's application. That used to be a hand-written table
    of one parent and its subsidiary (mail_identity._RECRUITING_PARENTS, removed 2026-12-07 with the owner's approval);
    now the subsidiary's case file names the parent as a third party of its application (mail_cases)."""
    from fastapi.testclient import TestClient

    from autoapply import db, mail, mail_cases
    from autoapply.api.main import app
    from autoapply.models import Application, Job, MailEvent

    target = _sent("Fictional Grid Labs Inc.", "Systems Developer Co-op", "701001", datetime(2026, 10, 1))
    parent = _sent("Northgrid Power", "Grid Designer", "701002", datetime(2026, 11, 1))
    # the subsidiary's own mail, on its application: the parent's testing department does the pre-employment testing
    said = "Your pre-employment testing will be run by Northgrid Power."
    facts = mail_cases.facts_from({"about_application": True, "sender_organisation": "Fictional Grid Labs", "sender_role": "employer",
                                   "third_parties": [{"name": "Northgrid Power", "role": "pre-employment testing", "evidence": said}]}, said)
    with db.session() as s:
        for i in range(65):
            posting = Job(source="manual", source_id=f"unrelated-{i}", company="Other Employer", title="Other Role")
            s.add(posting)
            s.flush()
            s.add(Application(job_id=posting.id, status="submitted", submitted_at=datetime(2026, 11, 1)))
        own = MailEvent(message_id="subsidiary", sender="hr@fictionalgridlabs.example", subject="Next steps", summary=said, received_at=datetime(2026, 11, 20),
                        category="info_request", company_guess="Fictional Grid Labs", application_id=target, facts=facts.to_json(), thread_id="grid-thread")
        s.add(own)
        s.flush()
        mail_cases.record_placed(s, own, target)
    for mid, sender in (("parent", "recruiting@parent.example"), ("provider", "screening@provider.example")):
        e = MailEvent(message_id=mid, company_guess="Northgrid Power", sender=sender, subject="Pre-employment testing",
                      received_at=datetime(2026, 11, 28), category="info_request")
        placed = mail_cases.associate(mail_cases.MailInput.from_event(e))      # (as the mail reader does when it comes)
        assert placed.application_id is None and placed.reason == "ambiguous"
        with db.session() as s:
            e.placement = placed.to_json()
            s.add(e)
    for mid in ("parent", "provider"):
        mail.ask_which(mid, "Pre-employment testing", "info_request", "new", "Screening", push=False)
    cards = [t for t in TestClient(app).get("/api/todos").json() if t["kind"] == "mail_unmatched"]
    assert len(cards) == 2
    for card in cards:
        assert len(card["candidates"]) == 67
        assert [c["id"] for c in card["candidates"][:2]] == [parent, target] and "third_party" in card["candidates"][1]["reasons"]
        assert card["suggested"] is None
    when = datetime(2026, 11, 28)

    def mail_from_parent(mid: str, subject: str, body: str = "", *, thread: str = "", title: str = "") -> mail_cases.MailInput:
        return mail_cases.MailInput(mid, "recruiting@parent.example", subject, body, when, thread, company="Northgrid Power", job_title=title,
                                    category="interview", recruitment=True)

    # in the subsidiary's conversation: its application
    assert mail_cases.associate(mail_from_parent("in-thread", "Pre-employment testing", thread="grid-thread")).application_id == target
    # naming the subsidiary's posting: the model's choice, with the quote that the subsidiary's file bears out
    quote = "Interview for Systems Developer Co-op"

    def stand_in(prompt, schema, system):
        return {"application_id": target, "evidence": quote, "basis": "title"}

    assert mail_cases.associate(mail_from_parent("titled", quote, title="Systems Developer Co-op"), model=stand_in).application_id == target
    # its posting's number: the subsidiary's alone
    assert mail_cases.associate(mail_from_parent("numbered", "Interview", "Requisition 701001")).application_id == target


def test_small_model_can_suggest_an_unresolved_mail_without_applying_it(app_env, monkeypatch):
    from datetime import timezone

    from fastapi.testclient import TestClient

    from autoapply import db, mail, mailbox
    from autoapply.api.main import app
    from autoapply.models import Application, MailEvent

    target = _sent("Fictional Labs", "Systems Developer Co-op", "710001", datetime(2026, 10, 1))
    _sent("Unrelated Employer", "Engineer Co-op", "710002", datetime(2026, 11, 1))
    quote = "The lab's software team asked us to book your screening"
    msg = mailbox.Message("match-hint", "screening@provider.example", "Arrange a screening", quote,
                          datetime(2026, 11, 28, tzinfo=timezone.utc), "")
    monkeypatch.setattr(mailbox, "fetch", lambda *a, **kw: [msg])
    monkeypatch.setattr(mail, "triage", lambda *a: {
        "category": "info_request", "company": "Fictional Screening Provider", "job_title": "", "summary": "Screening",
    })

    def infer(prompt, schema, **options):
        assert options["small"] and quote in prompt and "Fictional Labs" in prompt
        return {"application_id": target, "evidence": f'"{quote}"'}

    monkeypatch.setattr(mail.llm, "json", infer)
    assert mail.track()["unmatched"] == 1
    with db.session() as s:
        entry = s.query(MailEvent).filter_by(message_id="match-hint").one()
        assert entry.application_id is None and entry.asks["match_hint"] == target
        assert s.get(Application, target).status == "submitted"
    card = next(t for t in TestClient(app).get("/api/todos").json() if t["kind"] == "mail_unmatched")
    assert card["candidates"][0]["id"] == target and card["suggested"] is None
    monkeypatch.setattr(mail.llm, "json", lambda *a, **kw: {"application_id": target, "evidence": "The model invented this quote"})
    assert mail.model_match_hint("", "", msg.subject, quote, msg.date) is None
