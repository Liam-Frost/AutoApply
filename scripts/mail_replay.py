"""Replay the stored mail through the old and the new association, on a COPY of a database.

The question it answers (docs/iterations/2026-12-07-mail-case-files/contract.md, AC-1): of the mails whose application
is known, how many does each logic place on the right application - and does the new one (mail_cases.associate) move
any mail the old one (the name matcher, mail._match_mail) placed right?

    uv run python scripts/mail_replay.py --db D:/scratch/app-copy.db
    uv run python scripts/mail_replay.py --db D:/scratch/app-copy.db --mode both --model none --facts summary --out D:/scratch/replay.json

What it does and does not do:

- It copies the given file (sqlite's backup, the source opened read-only) into a temporary folder and points the program
  at that copy (AUTOAPPLY_DATA) before anything of the program is imported. Nothing it does reaches the given file, and
  it refuses a live database: the configured data folder's app.db, or any ``data/app.db`` (an installation's own file).
  Make a copy first, e.g. ``sqlite3.connect('file:.../app.db?mode=ro', uri=True).backup(sqlite3.connect('copy.db'))``.
- It never opens the mailbox and never sends anything. ``--model small`` calls the applicant's small model (the AI
  service configured in the copied database), only with ``--yes`` after saying how many calls it may make.
- The answer it scores against is each mail's final application (``mail_events.application_id``, the applicant's own
  links included). A mail the applicant said is about none of them (linked by the applicant, no application) is counted
  apart. A mail never placed has no known answer: what the new logic would do with it is reported as candidates for the
  applicant to look at, not as right or wrong.
- Modes: ``oracle`` - the case files are built from the final placements of the mails received before each one
  (optimistic: every earlier mail already on its right application); ``self`` - from the new logic's own earlier
  decisions, plus the applicant's own links (what it would really have known).
- The old logic is scored in each mode the same way: its conversation lookup sees the final placements (oracle), or
  its own earlier answers and the applicant's links (self).
- Facts: ``none`` - no facts at all; ``summary`` - the facts stored with the mail (none for mail read before case
  files), or with ``--model small`` read by the model from the subject and the stored summary. The database keeps no
  bodies: the mail's text here is its subject and summary (MailInput.from_event). ``mailbox`` (re-reading bodies) is
  not implemented.

The default output has numbers and ids only - a short hash of the message id, dates, application ids, how and why.
No subject, sender, summary or employer: ``--show`` adds the subject and the employers, for the owner's own eyes on
their own machine. ``--out FILE`` writes the same numbers as JSON (never any mail text); not inside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
MODES = ("oracle", "self")
MODELS = ("none", "stand-in", "small")
FACTS = ("none", "summary", "mailbox")
NOT_ASKED = ("not_about_an_application", "no_candidate")     # unplaced and not put to the applicant with candidates


# --- the database: refuse the live one, work on a copy ------------------------------------------------------------------
def _same_file(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))


def live_database() -> Path:
    """The configured data folder's database (AUTOAPPLY_DATA, or this checkout's data folder)."""
    data = os.environ.get("AUTOAPPLY_DATA") or str(Path(os.environ.get("AUTOAPPLY_ROOT", ROOT)) / "data")
    return Path(data) / "app.db"


def refusal(path: Path) -> str | None:
    """Why this file may not be replayed (None: it may)."""
    if not path.is_file():
        return f"no such file: {path}"
    if _same_file(path, live_database()):
        return "this is the live database of the configured data folder: give a copy"
    if path.name.lower() == "app.db" and path.parent.name.lower() == "data":
        return "this looks like an installation's live database (data/app.db): copy it elsewhere first and give the copy"
    return None


def copy_database(src: Path, folder: Path) -> Path:
    """The given database, copied by sqlite's backup with the source opened read-only, to folder/data/app.db."""
    (folder / "data").mkdir(parents=True, exist_ok=True)
    dst = folder / "data" / "app.db"
    source = sqlite3.connect(f"file:{quote(src.resolve().as_posix(), safe='/:')}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    return dst


def point_at_copy(folder: Path) -> None:
    """Make the program use the copy in folder (before or after it was imported)."""
    os.environ["AUTOAPPLY_DATA"] = str(folder / "data")
    os.environ["AUTOAPPLY_KNOWLEDGE"] = str(folder / "knowledge")
    if str(ROOT / "backend") not in sys.path:
        sys.path.insert(0, str(ROOT / "backend"))
    from autoapply import config, db

    importlib.reload(config)
    db.reset_engine()
    if not _same_file(Path(config.DB_PATH), folder / "data" / "app.db"):
        raise SystemExit("mail_replay: the program does not point at the copy; stopped")
    db.init_db()


# --- models ---------------------------------------------------------------------------------------------------------------
def stand_in(prompt: str, schema: dict[str, Any], system: str) -> dict[str, Any]:
    """A scripted model for tests: no facts; for the choice of application, the first one whose file's name (employer,
    third party, awaited party, an organisation it was written for, an identifier) is in the mail, quoted with a little
    of the text around it."""
    try:
        data = json.loads(prompt)
    except ValueError:
        return {}
    if not isinstance(data, dict) or "applications" not in data:
        return {}
    text = " ".join(str((data.get("email") or {}).get("text") or "").split())
    low = text.casefold()
    for app in data["applications"]:
        names = [app.get("employer") or "", *(p.get("name", "") for p in app.get("third_parties") or []),
                 *(w.get("party", "") for w in app.get("waiting_for") or []), *(app.get("has_written_as") or []), *(app.get("identifiers") or [])]
        for name in (n for n in names if n and len(n) >= 3):
            i = low.find(name.casefold())
            if i >= 0:
                quote_ = text[max(0, i - 20): i + len(name) + 20].strip()
                if len(quote_) >= 12:
                    return {"application_id": int(app["id"]), "evidence": quote_, "basis": "third_party"}
    return {"application_id": 0, "evidence": "", "basis": "none"}


@dataclass
class Meter:
    calls: int = 0
    failed: int = 0


def metered(model: Any, meter: Meter) -> Any:
    def call(prompt: str, schema: dict[str, Any], system: str) -> Any:
        meter.calls += 1
        try:
            return model(prompt, schema, system)
        except Exception:
            meter.failed += 1
            raise
    return call


# --- the replay ---------------------------------------------------------------------------------------------------------
@dataclass
class Mail:
    key: str                     # short hash of the message id
    message_id: str
    received_at: datetime | None
    mi: Any                      # mail_cases.MailInput
    truth: int | None
    linked_by: str
    stored_facts: dict[str, Any] | None
    note: Any                    # mail_cases.MailNote
    subject: str
    company: str
    triage: dict[str, Any]

    @property
    def kind(self) -> str:
        """known: placed, its application is the answer; none: the applicant said it is about none; unknown."""
        if self.truth is not None:
            return "known"
        return "none" if self.linked_by == "user" else "unknown"


def short(message_id: str) -> str:
    return hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:10]


def load_mails(limit: int | None = None) -> list[Mail]:
    from autoapply import db, mail_cases
    from autoapply.models import MailEvent

    out = []
    with db.session() as s:
        rows = s.query(MailEvent).order_by(MailEvent.received_at, MailEvent.id).all()
        rows.sort(key=lambda e: (e.received_at is None, e.received_at or datetime.min, e.id))
        for e in rows[:limit] if limit else rows:
            facts = mail_cases.MailFacts.from_json(e.facts)
            signal = e.recruitment_signal or {}
            out.append(Mail(short(e.message_id), e.message_id, e.received_at, mail_cases.MailInput.from_event(e), e.application_id, e.linked_by or "",
                            e.facts if isinstance(e.facts, dict) else None,
                            mail_cases.MailNote(e.message_id, e.received_at, e.category or "", e.event or "new", e.summary or "",
                                                (facts.sender_organisation if facts else "") or e.company_guess or ""),
                            e.subject or "", e.company_guess or "",
                            {"category": e.category or "", "event": e.event or "new", "summary": e.summary or "", "company": e.company_guess or "",
                             "recruitment": bool(signal), "job_title": str(signal.get("job_title") or ""), "asks": e.asks or {}}))
    return out


def outcome(pred: int | None, mail: Mail, *, asked: bool = False) -> str:
    if mail.kind == "known":
        if pred == mail.truth:
            return "right"
        return "wrong" if pred is not None else ("asked" if asked else "not_placed")
    if mail.kind == "none":
        return "wrong" if pred is not None else "right"
    return "placed" if pred is not None else ("asked" if asked else "not_placed")


def _date(d: datetime | None) -> str:
    return d.date().isoformat() if d else "-"


class Facts:
    """The facts of each mail, as --facts says, read once and shared by the modes."""

    def __init__(self, source: str, model: Any) -> None:
        self.source, self.model, self.cache = source, model, {}

    def __call__(self, mail: Mail) -> Any:
        from autoapply import mail_cases

        if self.source == "none":
            return None
        if mail.message_id not in self.cache:
            facts = mail_cases.MailFacts.from_json(mail.stored_facts)
            if facts is None and self.model is not None:
                facts = mail_cases.extract_facts(mail.mi, model=self.model)
            self.cache[mail.message_id] = facts
        return self.cache[mail.message_id]


def _naive(d: datetime | None) -> datetime | None:
    """A time as UTC without a zone (the database stores naive UTC; a mail may carry its zone)."""
    if d is None or d.tzinfo is None:
        return d
    return d.astimezone(timezone.utc).replace(tzinfo=None)


def _take_sent_threads(index: Any) -> list[Any]:
    """The conversations of the program's sent mails (source "application") in a file index, taken out of it."""
    from autoapply import mail_cases

    taken = []
    for app_id, entries in index.entries.items():
        for key, e in list(entries.items()):
            if e.kind == mail_cases.THREAD and e.source == "application":
                del entries[key]
                index.holders[key].discard(app_id)
                taken.append(e)
    return taken


def replay(*, modes: tuple[str, ...] = MODES, model: str = "none", facts: str = "summary", limit: int | None = None,
           show: bool = False, yes: bool = False, model_fn: Any = None, say: Any = print, known_only: bool = False,
           only: Any = None) -> dict[str, Any]:
    """Replay the database the program points at (a copy). Returns the report; ``say`` gets the lines to print."""
    from autoapply import db, llm, mail_cases

    if facts == "mailbox":
        raise SystemExit("mail_replay: --facts mailbox (re-reading the bodies from the mailbox) is not implemented; use summary")
    mails = load_mails(limit)
    only = {x.strip() for x in only if x and x.strip()} if only else None

    def spends(m: Mail) -> bool:
        """--known-only / --only: the mails the model is spent on (the others go through the deterministic steps)."""
        return not (known_only and m.kind == "unknown") and (only is None or m.key in only)

    meter = Meter()
    decide_model = None
    facts_model = None
    if model == "stand-in":
        decide_model = metered(model_fn or stand_in, meter)
    elif model == "small":
        asked = [m for m in mails if spends(m)]
        without = sum(1 for m in asked if m.stored_facts is None) if facts == "summary" else 0
        most = without + 2 * len(asked) * len(modes)
        say(f"--model small: up to {most} calls to the small model ({without} to read facts; per mail and mode at most one to choose "
            f"the application and one to characterise it (mail.characterise)).")
        if not yes:
            raise SystemExit("mail_replay: give --yes to make these calls")
        llm.reset_usage()
        decide_model = metered(model_fn or mail_cases.small_model, meter)
        facts_model = decide_model
    facts_of = Facts(facts, facts_model)
    plain_facts = Facts(facts, None)

    with db.session() as s:
        # one set of files for the new logic and one for the old per mode: in "oracle" the old logic's conversation
        # lookup sees the final placements too; in "self" it sees its own earlier answers (and the applicant's links)
        indexes = {mode: mail_cases.CaseIndex.load(s, as_of=None, learned=False) for mode in modes}
        old_indexes = {mode: indexes[mode] if mode == "oracle" else mail_cases.CaseIndex.load(s, as_of=None, learned=False) for mode in modes}
    # The conversations of the program's own sent mails are known from when each was sent, not before: taken out of
    # the loaded files and put back as the replay reaches their time (a reply sent on the 3rd decides nothing on the 1st).
    files = list({id(x): x for x in (*indexes.values(), *old_indexes.values())}.values())
    sent = sorted({e for index in files for e in _take_sent_threads(index)},
                  key=lambda e: (e.seen_at is not None, _naive(e.seen_at) or datetime.min))
    from autoapply import mail as reader
    characterise = getattr(reader, "characterise", None) if decide_model is not None else None

    olds: dict[str, dict[str, int | None]] = {mode: {} for mode in modes}
    results: dict[str, dict[str, Any]] = {mode: {} for mode in modes}
    category_changes: Counter = Counter()
    for m in mails:
        while sent and (sent[0].seen_at is None or m.received_at is None or _naive(sent[0].seen_at) < _naive(m.received_at)):
            e = sent.pop(0)
            for index in files:
                index.add(e)
        spend = spends(m)
        f = facts_of(m) if spend else plain_facts(m)
        for mode in modes:
            olds[mode][m.message_id] = old_indexes[mode].legacy(m.mi)
        for mode in modes:
            index = indexes[mode]
            assoc = mail_cases.associate(m.mi, f, index=index, model=decide_model if spend else None)
            results[mode][m.message_id] = assoc
            if spend and characterise is not None and assoc.application_id is not None:
                try:
                    t = characterise(m.mi, dict(m.triage), mail_cases.context_for(index, assoc.application_id, m.mi, f), model=decide_model)
                    if (t or {}).get("category") != m.triage["category"]:
                        category_changes[mode] += 1
                except Exception:  # noqa: BLE001 - a failed characterisation is counted, the replay goes on
                    category_changes[mode + ":failed"] += 1
            # what the file knows before the next mail
            if mode == "oracle":
                placed, source = m.truth, ("user" if m.linked_by == "user" else "mail")
            elif m.linked_by == "user":
                placed, source = m.truth, "user"            # the applicant's correction, whatever the logic did
            else:
                placed, source = assoc.application_id, "mail"
            if placed is not None:
                index.add_mail(placed, m.mi, f, source=source, note=m.note)
            if mode != "oracle":
                was = m.truth if m.linked_by == "user" else olds[mode][m.message_id]
                if was is not None:
                    old_indexes[mode].add_mail(was, m.mi, f, source="user" if m.linked_by == "user" else "mail", note=m.note)

    report = _report(mails, olds, results, modes, meter, model, facts, category_changes)
    if model == "small":
        u = llm.usage()
        report["model"]["input_tokens"], report["model"]["output_tokens"] = u.input_tokens, u.output_tokens
    for line in render(report, _private(mails, report) if show else None):
        say(line)
    return report


def _report(mails: list[Mail], olds: dict[str, dict[str, int | None]], results: dict[str, dict[str, Any]], modes: tuple[str, ...], meter: Meter,
            model: str, facts: str, category_changes: Counter) -> dict[str, Any]:
    kinds = Counter(m.kind for m in mails)
    truth_by = Counter((m.linked_by or "program") for m in mails if m.kind == "known")
    report: dict[str, Any] = {
        "mails": len(mails), "known": kinds["known"], "said_none": kinds["none"], "unknown": kinds["unknown"],
        "unknown_about": sum(1 for m in mails if m.kind == "unknown" and m.mi.about),
        "known_by": dict(truth_by), "facts": facts, "facts_stored": sum(1 for m in mails if m.stored_facts is not None),
        "model": {"kind": model, "calls": meter.calls, "failed": meter.failed},
        "modes": {},
    }
    for mode in modes:
        res, old = results[mode], olds[mode]
        known, none_, unknown, trans, how, why, changed = Counter(), Counter(), Counter(), Counter(), Counter(), Counter(), []
        asked_right_first = 0
        for m in mails:
            a = res[m.message_id]
            asked = a.application_id is None and a.reason not in NOT_ASKED
            new_out = outcome(a.application_id, m, asked=asked)
            old_out = outcome(old[m.message_id], m)
            {"known": known, "none": none_, "unknown": unknown}[m.kind][new_out] += 1
            if a.application_id is not None:
                how[a.how] += 1
            else:
                why[a.reason or "none"] += 1
            first = a.suggested if a.suggested is not None else (a.candidates[0].application_id if a.candidates else None)
            if m.kind == "known" and asked and first == m.truth:
                asked_right_first += 1
            if m.kind == "known":
                trans[f"{old_out}->{new_out}"] += 1
            if a.application_id != old[m.message_id] or old_out != new_out:
                changed.append({"id": m.key, "received": _date(m.received_at), "truth": m.truth if m.kind == "known" else ("none" if m.kind == "none" else "?"),
                                "old": old[m.message_id], "new": a.application_id, "suggested": a.suggested if a.application_id is None else None,
                                "how": a.how, "reason": a.reason, "change": f"{old_out}->{new_out}",
                                "linked_by": m.linked_by or ("program" if m.kind == "known" else "-")})
        report["modes"][mode] = {
            "old": {"known": _fill(Counter(outcome(old[m.message_id], m) for m in mails if m.kind == "known"), ("right", "wrong", "not_placed")),
                    "said_none": _fill(Counter(outcome(old[m.message_id], m) for m in mails if m.kind == "none"), ("right", "wrong")),
                    "unknown": _fill(Counter(outcome(old[m.message_id], m) for m in mails if m.kind == "unknown"), ("placed", "not_placed"))},
            "known": _fill(known, ("right", "wrong", "asked", "not_placed")), "asked_right_first": asked_right_first,
            "said_none": _fill(none_, ("right", "wrong")), "unknown": _fill(unknown, ("placed", "asked", "not_placed")),
            "transitions": dict(sorted(trans.items())), "how": dict(how), "reason": dict(why),
            "right_to_wrong": [c for c in changed if c["change"] == "right->wrong"],
            "changed": changed,
            "category_changes": {k: v for k, v in category_changes.items() if k.split(":")[0] == mode},
        }
    return report


def _fill(c: Counter, keys: tuple[str, ...]) -> dict[str, int]:
    return {k: c.get(k, 0) for k in keys}


def _private(mails: list[Mail], report: dict[str, Any]) -> dict[str, str]:
    """--show only: the subject and the employers of the changed mails (printed, never written to --out)."""
    from autoapply import db
    from autoapply.models import Application, Job

    with db.session() as s:
        employer = {a.id: j.company or "" for a, j in s.query(Application, Job).join(Job, Application.job_id == Job.id)}
    out = {}
    for m in mails:
        apps = {c.get(k) for mode in report["modes"].values() for c in mode["changed"] if c["id"] == m.key for k in ("truth", "old", "new", "suggested")}
        names = sorted({employer.get(a, "") for a in apps if isinstance(a, int)} - {""})
        out[m.key] = f"  [{m.subject[:90]!r}; said: {m.company!r}; employers: {', '.join(names)}]"
    return out


def render(report: dict[str, Any], private: dict[str, str] | None = None) -> list[str]:
    lines = [f"mails: {report['mails']}  known answer: {report['known']} ({', '.join(f'{k} {v}' for k, v in sorted(report['known_by'].items()))})  "
             f"applicant said none: {report['said_none']}  never placed: {report['unknown']} (about an application: {report['unknown_about']})",
             f"facts: {report['facts']} (stored with {report['facts_stored']} mails)  model: {report['model']['kind']} ({report['model']['calls']} calls"
             + (f", {report['model'].get('input_tokens', 0)} in / {report['model'].get('output_tokens', 0)} out tokens" if report["model"]["kind"] == "small" else "") + ")",
             ""]
    for mode, r in report["modes"].items():
        k, old = r["known"], r["old"]
        lines += [f"== {mode} ==",
                  f"{'known answer (' + str(report['known']) + ')':<28}{'old':>6}{'new':>6}",
                  f"{'  placed right':<28}{old['known']['right']:>6}{k['right']:>6}",
                  f"{'  placed wrong':<28}{old['known']['wrong']:>6}{k['wrong']:>6}",
                  f"{'  asked (right one first)':<28}{'-':>6}{str(k['asked']) + ' (' + str(r['asked_right_first']) + ')':>12}",
                  f"{'  not placed':<28}{old['known']['not_placed']:>6}{k['not_placed']:>6}",
                  f"{'said none: right / wrong':<28}{str(old['said_none']['right']) + '/' + str(old['said_none']['wrong']):>6}"
                  f"{str(r['said_none']['right']) + '/' + str(r['said_none']['wrong']):>6}",
                  f"{'never placed: placed':<28}{old['unknown']['placed']:>6}{r['unknown']['placed']:>6}",
                  f"{'never placed: asked':<28}{'-':>6}{r['unknown']['asked']:>6}",
                  f"transitions (known): {', '.join(f'{t} {n}' for t, n in r['transitions'].items())}",
                  f"new placed by: {', '.join(f'{h} {n}' for h, n in sorted(r['how'].items())) or '-'}",
                  f"new not placed because: {', '.join(f'{w} {n}' for w, n in sorted(r['reason'].items())) or '-'}"]
        if r["category_changes"]:
            lines.append(f"category changed after association: {r['category_changes']}")
        lines.append(f"RIGHT -> WRONG: {len(r['right_to_wrong'])}")
        for c in r["right_to_wrong"]:
            lines.append("  " + _line(c) + (private.get(c["id"], "") if private else ""))
        lines.append(f"changed ({len(r['changed'])}):")
        for c in r["changed"]:
            lines.append("  " + _line(c) + (private.get(c["id"], "") if private else ""))
        lines.append("")
    return lines


def _line(c: dict[str, Any]) -> str:
    sug = f" suggested={c['suggested']}" if c.get("suggested") is not None else ""
    return (f"{c['id']} {c['received']} truth={c['truth']} ({c['linked_by']}) old={c['old']} new={c['new']}{sug} "
            f"how={c['how']}{' reason=' + c['reason'] if c['reason'] else ''} {c['change']}")


# --- the command ----------------------------------------------------------------------------------------------------------
def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Replay stored mail through the old and the new association, on a copy of a database.")
    p.add_argument("--db", required=True, type=Path, help="a COPY of an AutoApply database (never the live data/app.db)")
    p.add_argument("--mode", choices=(*MODES, "both"), default="both")
    p.add_argument("--model", choices=MODELS, default="none", help="none: the deterministic steps only; stand-in: a scripted model; small: the real small model")
    p.add_argument("--facts", choices=FACTS, default="summary")
    p.add_argument("--limit", type=int, default=None, help="only the first N mails, oldest first")
    p.add_argument("--out", type=Path, default=None, help="write the numbers as JSON here (not inside the repository)")
    p.add_argument("--show", action="store_true", help="also print the subject and the employers of the changed mails (your own eyes only)")
    p.add_argument("--yes", action="store_true", help="with --model small: make the calls")
    p.add_argument("--known-only", action="store_true", help="with --model small: call the model only for mails whose application is known")
    p.add_argument("--only", default="", help="with a model: call it only for these mails (short ids as the output lists them, comma-separated)")
    a = p.parse_args(argv)
    why = refusal(a.db)
    if why:
        print(f"mail_replay: refused: {why}", file=sys.stderr)
        return 2
    if a.out is not None and _inside(a.out, ROOT):
        print("mail_replay: refused: --out inside the repository (replay output stays out of it)", file=sys.stderr)
        return 2
    if a.facts == "mailbox":
        print("mail_replay: --facts mailbox (re-reading the bodies from the mailbox) is not implemented; use summary", file=sys.stderr)
        return 2
    folder = Path(tempfile.mkdtemp(prefix="mail-replay-"))
    try:
        copy_database(a.db, folder)
        point_at_copy(folder)
        modes = MODES if a.mode == "both" else (a.mode,)
        report = replay(modes=modes, model=a.model, facts=a.facts, limit=a.limit, show=a.show, yes=a.yes, known_only=a.known_only,
                        only=[x for x in a.only.split(",") if x.strip()] or None)
        if a.out is not None:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        return 0
    finally:
        if "autoapply.db" in sys.modules:
            sys.modules["autoapply.db"].reset_engine()      # (release the copy before it is removed)
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
