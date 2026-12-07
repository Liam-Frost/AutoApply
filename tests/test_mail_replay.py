"""The replay of stored mail through the old and the new association (scripts/mail_replay.py), on a small made-up
history: no real AI, no real site, no mailbox. All names and domains are made up."""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ("Thank you for applying", "Next steps", "Fictional Checks", "Received!", "Your check is complete", "Interview invitation",
         "Northwind", "Contoso", "talent@", "noreply@", "criminal record check", "Weekly jobs digest")


def _script():
    spec = importlib.util.spec_from_file_location("mail_replay", ROOT / "scripts" / "mail_replay.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["mail_replay"] = m          # (its dataclasses look their module up)
    spec.loader.exec_module(m)
    return m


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


def _mail(mid: str, app_id: int | None, sender: str, subject: str, received: datetime, *, summary: str = "", category: str = "info_request",
          company: str = "", facts: dict | None = None, linked_by: str = "") -> None:
    from autoapply import db
    from autoapply.models import MailEvent

    with db.session() as s:
        s.add(MailEvent(message_id=mid, sender=sender, subject=subject, received_at=received, category=category, summary=summary,
                        company_guess=company, application_id=app_id, facts=facts, linked_by=linked_by))


def _history() -> tuple[int, int]:
    """Two applications. Northwind's mail names a background-check company; that company's first mail is placed by
    the applicant, its second comes from another address at the same domain, its third was never placed."""
    from autoapply import mail_cases

    northwind = _sent("Northwind Utilities", "Data Analyst Co-op", "400001", datetime(2026, 10, 1))
    contoso = _sent("Contoso Foods", "Developer Co-op", "400002", datetime(2026, 10, 2))
    # both logics place it: the employer's own confirmation
    _mail("m-confirm", northwind, "Northwind Careers <careers@northwind.example>", "Thank you for applying to Northwind Utilities",
          datetime(2026, 10, 1, 12), category="confirmation", company="Northwind Utilities", summary="Application received.")
    text = "Next step: a criminal record check by Fictional Checks. Please wait for the login e-mail from Fictional Checks."
    facts = mail_cases.facts_from({
        "about_application": True, "sender_organisation": "Northwind Utilities", "sender_role": "employer",
        "third_parties": [{"name": "Fictional Checks", "role": "criminal record check", "evidence": "a criminal record check by Fictional Checks"}],
        "next": [{"what": "login e-mail", "party": "Fictional Checks", "evidence": "wait for the login e-mail from Fictional Checks"}]},
        "Northwind Utilities\n" + text)
    _mail("m-employer", northwind, "Talent Team <talent@northwind.example>", "Next steps", datetime(2026, 11, 1, 9),
          company="Northwind Utilities", summary=text, facts=facts.to_json())
    # the vendor's first mail: the old logic cannot place it; the new one has no key yet, and asks (no model)
    _mail("m-vendor-1", northwind, "Fictional Checks <noreply@fictionalchecks.example>", "Received!", datetime(2026, 11, 3, 15),
          category="confirmation", company="Fictional Checks", summary="Fictional Checks received the online application.", linked_by="user")
    # its second: the old logic cannot place it; the new one places it by the domain the applicant's link taught
    _mail("m-vendor-2", northwind, "Fictional Checks <results@fictionalchecks.example>", "Your check is complete", datetime(2026, 11, 9, 10),
          company="Fictional Checks", summary="The check is complete.", linked_by="user")
    _mail("m-contoso", contoso, "Contoso Foods <hr@contoso.example>", "Interview invitation - Developer Co-op", datetime(2026, 11, 10),
          category="interview", company="Contoso Foods", summary="Interview on Friday.")
    # never placed: no answer known
    _mail("m-vendor-3", None, "Fictional Checks <results@fictionalchecks.example>", "Reminder", datetime(2026, 11, 12),
          company="Fictional Checks", summary="A reminder.")
    # the applicant said it is about none of them
    _mail("m-none", None, "Jobs Board <digest@jobsboard.example>", "Weekly jobs digest", datetime(2026, 11, 13), category="other",
          summary="New postings.", linked_by="user")
    return northwind, contoso


def test_the_replay_counts_what_each_logic_places_right(app_env):
    northwind, _ = _history()
    lines: list[str] = []
    report = _script().replay(model="none", facts="summary", say=lines.append)

    assert (report["mails"], report["known"], report["said_none"], report["unknown"]) == (7, 5, 1, 1)
    for mode in ("oracle", "self"):
        r = report["modes"][mode]
        assert r["old"]["known"] == {"right": 3, "wrong": 0, "not_placed": 2}, mode
        assert r["known"] == {"right": 4, "wrong": 0, "asked": 1, "not_placed": 0}, mode
        assert r["asked_right_first"] == 1
        assert r["right_to_wrong"] == []
        assert r["transitions"] == {"not_placed->asked": 1, "not_placed->right": 1, "right->right": 3}
        # m-vendor-2 by the domain the applicant's link taught, the never-placed m-vendor-3 by m-vendor-2's address
        assert r["how"] == {"legacy": 3, "domain": 1, "address": 1} and r["reason"] == {"no_model": 1, "not_about_an_application": 1}
        assert r["said_none"] == {"right": 1, "wrong": 0}
        assert r["unknown"] == {"placed": 1, "asked": 0, "not_placed": 0}
        changed = {c["change"] for c in r["changed"]}
        assert changed == {"not_placed->asked", "not_placed->right", "not_placed->placed"}
        assert all(c["new"] in (northwind, None) for c in r["changed"])

    out = "\n".join(lines)
    assert "RIGHT -> WRONG: 0" in out
    assert not [t for t in TEXTS if t.lower() in out.lower()]           # numbers and ids only


def test_a_stand_in_model_places_what_the_files_support(app_env):
    northwind, _ = _history()
    report = _script().replay(modes=("oracle",), model="stand-in", facts="summary", say=lambda _: None)
    r = report["modes"]["oracle"]
    assert r["known"] == {"right": 5, "wrong": 0, "asked": 0, "not_placed": 0}
    assert r["how"].get("case_model") == 1 and report["model"]["calls"] >= 1      # (and mail.characterise, once it is there)
    assert r["right_to_wrong"] == []


def test_the_command_works_on_a_copy_and_writes_no_mail_text(app_env, tmp_path, capsys):
    import sqlite3

    from autoapply import config, db

    _history()
    db.reset_engine()
    copy = tmp_path / "copies" / "replay-copy.db"
    copy.parent.mkdir()
    src = sqlite3.connect(str(config.DB_PATH))
    dst = sqlite3.connect(str(copy))
    src.backup(dst)
    dst.close()
    src.close()
    before = copy.read_bytes()
    out = tmp_path / "replay.json"

    m = _script()
    assert m.main(["--db", str(copy), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    written = out.read_text(encoding="utf-8")
    assert "RIGHT -> WRONG: 0" in printed
    assert json.loads(written)["modes"]["self"]["right_to_wrong"] == []
    assert not [t for t in TEXTS if t.lower() in (printed + written).lower()]
    assert copy.read_bytes() == before                                   # the given file is only read

    assert m.main(["--db", str(copy), "--show", "--mode", "oracle"]) == 0
    assert "Your check is complete" in capsys.readouterr().out          # --show: for the owner's own eyes


def test_it_refuses_a_live_database(app_env, tmp_path):
    from autoapply import config

    m = _script()
    assert m.main(["--db", str(config.DB_PATH)]) == 2                    # the configured data folder's own
    other = tmp_path / "install" / "data" / "app.db"
    other.parent.mkdir(parents=True)
    other.write_bytes(config.DB_PATH.read_bytes())
    assert m.main(["--db", str(other)]) == 2                             # any installation's data/app.db
    copy = tmp_path / "copy.db"
    copy.write_bytes(b"")
    assert m.main(["--db", str(copy), "--out", str(ROOT / "replay.json")]) == 2   # no output into the repository
    assert m.main(["--db", str(copy), "--facts", "mailbox"]) == 2
    assert not (ROOT / "replay.json").exists()


def test_only_spends_the_model_on_the_mails_named(app_env):
    """--only: the model is called for the named mails (their short ids) and no other; the rest go the deterministic way."""
    _history()
    m = _script()
    seen: list[str] = []

    def model(prompt, schema, system):
        seen.append(prompt)
        return m.stand_in(prompt, schema, system)

    from autoapply import db
    from autoapply.models import MailEvent

    with db.session() as s:
        vendor = m.short(s.query(MailEvent).filter_by(message_id="m-vendor-1").one().message_id)
    report = m.replay(modes=("oracle",), model="stand-in", facts="summary", say=lambda _: None, model_fn=model, only=[vendor])
    r = report["modes"]["oracle"]
    assert r["how"].get("case_model") == 1 and seen and all("Fictional Checks" in p for p in seen)
    none = m.replay(modes=("oracle",), model="stand-in", facts="summary", say=lambda _: None, model_fn=model, only=["0000000000"])
    assert "case_model" not in none["modes"]["oracle"]["how"] and none["model"]["calls"] == 0


def test_a_reply_the_program_sent_later_does_not_place_an_earlier_mail(app_env):
    """The conversation of a mail the program sent is the application's from when it was sent: a mail received before
    that, in the same conversation, is not placed by it (no knowledge from the future); one received after is."""
    from autoapply import db
    from autoapply.models import MailEvent, Outgoing

    northwind = _sent("Northwind Utilities", "Data Analyst Co-op", "410001", datetime(2026, 10, 1))
    _sent("Contoso Foods", "Developer Co-op", "410002", datetime(2026, 10, 2))
    with db.session() as s:
        s.add(Outgoing(application_id=northwind, kind="reply", status="sent", thread_id="reply-thread", sent_at=datetime(2026, 11, 3)))
        s.add(MailEvent(message_id="m-early", sender="Someone <someone@unknown.example>", subject="Hello", received_at=datetime(2026, 11, 1),
                        category="info_request", summary="A question.", thread_id="reply-thread"))
        s.add(MailEvent(message_id="m-late", sender="Someone <someone@unknown.example>", subject="Re: Hello", received_at=datetime(2026, 11, 5),
                        category="info_request", summary="Thanks.", thread_id="reply-thread", application_id=northwind))
    report = _script().replay(model="none", facts="summary", say=lambda _: None)
    for mode in ("oracle", "self"):
        r = report["modes"][mode]
        assert r["unknown"]["placed"] == 0, mode                 # m-early: the reply was not sent yet
        assert r["known"]["right"] == 1, mode                    # m-late: in the conversation of the reply sent before it
        assert r["old"]["unknown"]["placed"] == 0 and r["old"]["known"]["right"] == 1, mode
