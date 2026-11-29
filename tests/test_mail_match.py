"""A mail is placed by what it says about the posting - its number, its title - also when the employer's name in it is
not the one the program has (an abbreviation, the university's name for one of its centres, a recruiting agency's)
(2026-11-29: two such mails went to "which application is this?", one with its posting's exact title, one with its
posting's number in the subject - and that one was not even among the card's choices)."""
from __future__ import annotations

from datetime import datetime


def _sent(company: str, title: str, sid: str, when: datetime) -> int:
    from autoapply import db
    from autoapply.models import Application, Job

    with db.session() as s:
        j = Job(source="pdportal", source_id=sid, company=company, title=title, apply_url=f"https://jobs.example/{sid}", jd_text="x" * 300)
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
