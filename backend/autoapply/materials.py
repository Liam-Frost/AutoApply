"""Application materials: cover-letter generation, verification, rendering, PDF merge.

The letter is the model's writing from the applicant's whole profile, stories and résumé; a second model call checks
it, and what that check objects to is kept with the letter as notes and told to the agent.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from pypdf import PdfReader

from . import config, db, llm
from . import prompts
from .material_language import LANGUAGE
from .models import Application, Document, Job

SCRIPTS = config.ROOT / "scripts"
log = logging.getLogger("autoapply.materials")
MAX_REWRITES = 2
GENERATED = ("cover_letter", "tailored_resume")      # written by the program, for one posting


# --- a file written for a posting is written once ---------------------------------------------
#
# A draft is approved with the letter it shows, and an application is sent with it. The record of that letter - the
# Document row the draft names - has to stay that letter. Every writing went to the same path (job_12/Acme_123/
# Acme_123.pdf): the rows of the earlier letters, and the drafts that named them, opened whatever had been written
# last, and a writing that failed half-way left them with half a file. So: each writing gets a folder of its own, a
# row is added only when the file is there, and nothing writes to a folder that has a row.


@contextlib.contextmanager
def version_dir(job_id: int, kind: str) -> Iterator[Path]:
    """A new folder for one writing of a ``kind`` of file for a posting: ``job_12/cover_letter_v3``.

    The file keeps the name it is sent to the employer under (Acme_123.pdf); what differs is the folder. A writing
    that fails takes its folder with it - nothing names it."""
    root = config.MATERIALS / f"job_{job_id}"
    with db.session() as s:
        n = s.query(Document).filter_by(kind=kind, job_id=job_id).count() + 1      # what was there before is the versions before
    while (root / f"{kind}_v{n}").exists():
        n += 1
    out = root / f"{kind}_v{n}"
    out.mkdir(parents=True)
    try:
        yield out
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise


def publish(kind: str, job_id: int, pdf: str, meta: dict[str, Any], *, current: bool = True, input_id: int | None = None) -> int:
    """Record a file that was written for a posting. ``current``: it is the one the next draft uses, in place of the
    one before - decided here, in the same step as the record, and only for a file that is there to be read."""
    path = Path(pdf)
    if not path.is_file() or not path.stat().st_size:
        raise RuntimeError(f"the file was not written: {path.name}")
    with db.session() as s:
        from . import delivery_review, material_inputs, material_plans, material_versions

        delivery_review.writer(s)
        material_inputs.check_task(s)
        sources = list(meta.get("source_version_ids", []))
        if meta.get("source_version_id"):
            sources.append(meta["source_version_id"])
        if input_id:
            job = s.get(Job, job_id)
            record = material_plans.require_input(s, job, input_id)
            if current and kind == "tailored_resume":
                problems = material_plans.output_problems(job, record.constraints_json, path.suffix, path.stat().st_size)
                if problems:
                    raise ValueError(problems[0])
            sources.extend(ref["version_id"] for ref in record.file_refs_json)
            for ref in record.fact_refs_json:
                if "source_kind" not in ref and ref.get("id"):      # a plan recorded before references carried their source
                    from .models import FactRevision

                    fact = s.get(FactRevision, ref["id"])
                    ref = {"source_kind": fact.source_kind, "source_ref": fact.source_ref} if fact else {}
                if ref.get("source_kind") == "document":
                    sources.append(int(ref["source_ref"]))
            meta = {**meta, "input_id": input_id}
        if sources:
            ids = list(dict.fromkeys(sources))
            if any(not material_versions.permitted(s, vid) or not material_versions.valid(s, vid) for vid in ids):
                raise ValueError("permission")
            meta = {**meta, "source_version_ids": ids}
        if current:
            for old in s.query(Document).filter_by(kind=kind, job_id=job_id, active=1):
                old.active = 0
        d = Document(kind=kind, name=path.name, path=str(path), job_id=job_id, active=int(current), meta=meta)
        s.add(d)
        s.flush()
        material_versions.ensure(s, d)
        return d.id


def use_version(doc_id: int) -> None:
    """The applicant picks an earlier writing: it is the one in use, and the others of its kind for that posting are not."""
    with db.session() as s:
        d = s.get(Document, doc_id)
        if d is None or d.kind not in GENERATED or not d.job_id:
            return
        for other in s.query(Document).filter(Document.kind == d.kind, Document.job_id == d.job_id, Document.active == 1, Document.id != d.id):
            other.active = 0
        d.active = 1


def versions() -> dict[int, int]:
    """Which writing each of these files is, counted per posting and kind: {document id: 1, 2, 3...} - for the files
    that have been written more than once (a single letter is not "version 1" of anything)."""
    nth: dict[int, int] = {}
    of: dict[int, tuple[str, int]] = {}
    seen: dict[tuple[str, int], int] = {}
    with db.session() as s:
        for i, kind, job_id in s.query(Document.id, Document.kind, Document.job_id).filter(Document.kind.in_(GENERATED), Document.job_id.isnot(None)).order_by(Document.id):
            of[i] = (kind, job_id)
            seen[of[i]] = nth[i] = seen.get(of[i], 0) + 1
    return {i: n for i, n in nth.items() if seen[of[i]] > 1}


def held_by_drafts() -> set[int]:
    """The files the latest draft of each application names: what would be sent, or was. A version that is no longer
    the one in use can still be one of these (the applicant went back to an earlier letter after a draft was made)."""
    from .models import Draft

    latest: dict[int, list[dict[str, Any]]] = {}
    with db.session() as s:
        for app_id, _, mats in s.query(Draft.application_id, Draft.version, Draft.materials).order_by(Draft.application_id, Draft.version):
            latest[app_id] = mats or []
    return {int(m["document_id"]) for mats in latest.values() for m in mats if m.get("document_id")}


GENERATED = ("cover_letter", "tailored_resume", "made")      # written or put together for one posting
ENDED = ("rejected", "withdrawn")
STALE_DAYS = 30        # an application sent this long ago, with nothing heard, is over as far as its files are concerned


def _key(path: str) -> str:
    return str(Path(path)).lower()


_WORDS_IN = (re.compile(r"""has-text\(\s*["'](.+?)["']\s*\)"""), re.compile(r"""aria-label\s*[*^$|~]?=\s*["'](.+?)["']"""),
             re.compile(r"^@label:\s*(.+)$"), re.compile(r"""^text\s*=\s*["']?(.+?)["']?$"""))
_SELECTOR = re.compile(r"^[#.\[]|^\w+\[|\binput\b|\[type=|::|>>|:nth-|^//")


def field_words(label: str) -> str:
    """The form field a file was given to, as the applicant reads it. The agent's record names it as it found it: in
    words ("Resume/CV", "Other Documents (step 6, the site shows ...)") or by the selector it used ("@label:Upload
    Resume", 'button:has-text("Upload transcript")', "input[type=file]", "#resume"). A selector's words are kept, one
    without words is left out, and the agent's note in brackets after the words goes."""
    s = str(label or "").strip()
    for pat in _WORDS_IN:
        m = pat.search(s)
        if m:
            s = m.group(1).strip()
            break
    else:
        if _SELECTOR.search(s):
            return ""
    return re.split(r"\s*[（(]", s, maxsplit=1)[0].strip()[:80]


def whereabouts() -> tuple[dict[int, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Where the files went: the applications whose records name them (by the file's record or its path) - with the
    form field they were for, and whether the application went out - and the mails sent with them. By document id and
    by path."""
    from collections import defaultdict

    from .models import SENT, Application, Draft, Outgoing

    by_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
    by_path: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen: dict[tuple[Any, ...], dict[str, Any]] = {}
    with db.session() as s:
        apps = {a.id: a for a in s.query(Application)}
        for d in s.query(Draft).order_by(Draft.id.desc()):
            a = apps.get(d.application_id)
            if a is None:
                continue
            for m in d.materials or []:
                doc, path = m.get("document_id"), str(m.get("path") or "")
                if not (doc or path):
                    continue
                key = (a.id, doc, _key(path) if path else "")
                field = field_words(str(m.get("label") or m.get("slot") or ""))
                if key in seen:      # (the same file in another field of the same application: one line, both fields)
                    had = seen[key]
                    if field and field not in had["field"].split("、"):
                        had["field"] = "、".join(x for x in (had["field"], field) if x)
                    continue
                row = seen[key] = {"application_id": a.id, "company": a.job.company, "title": a.job.title, "status": a.status, "how": "record",
                                   "field": field, "sent": a.status in SENT or a.submitted_at is not None}
                (by_id[int(doc)] if doc else by_path[_key(path)]).append(row)
        for o in s.query(Outgoing).filter(Outgoing.status == "sent"):
            a = apps.get(o.application_id) if o.application_id else None
            for att in o.attachments or []:
                if att.get("path"):
                    by_path[_key(att["path"])].append({"application_id": a.id if a else None, "company": a.job.company if a else "", "title": a.job.title if a else "",
                                                       "status": a.status if a else "", "how": "mail", "field": o.subject[:120], "sent": True})
    return by_id, by_path


def ended(a: Any) -> bool:
    """Is the application a file was made for over (as far as the file is concerned)?"""
    from datetime import datetime, timedelta, timezone

    if a is None:
        return False
    if a.status in ENDED or a.job.archived_at is not None or not a.job.online:
        return True
    sent = a.submitted_at
    return sent is not None and a.status in ("submitted", "confirmed") and sent < datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=STALE_DAYS)


def register_made(path: Path, name: str, job_id: int | None, made_from: list[str], *,
                  source_version_ids: list[int] | None = None, recipe: dict | None = None) -> int:
    """A file the agent put together from the applicant's own (make_file) - in the library, saying what it holds."""
    from . import delivery_review, material_inputs, material_versions

    with db.session() as s:
        delivery_review.writer(s)
        material_inputs.check_task(s)
        d = s.query(Document).filter(Document.path == str(path)).first()
        replace = d is not None
        if d is None:
            d = Document(kind="made", name=name, path=str(path), job_id=job_id, meta={})
            s.add(d)
        d.meta = {**(d.meta or {}), "made_from": list(made_from)[:20],
                  "source_version_ids": list(dict.fromkeys(source_version_ids or []))}
        d.active = 1
        s.flush()
        version = material_versions.ensure(s, d, replace=replace)
        if job_id and recipe and source_version_ids:
            from .models import Application

            app = s.query(Application).filter_by(job_id=job_id).one()
            if recipe["output"] != version.sha256:
                raise delivery_review.Conflict("material_changed")
            # Keep the exact ingredients and redaction choices with this version. A later
            # rebuild under the same filename must not replace their permissions.
            version.capabilities_json = {**version.capabilities_json, "assembly": {
                **recipe, "application_id": app.id, "versions": d.meta["source_version_ids"]}}
        return d.id


def mark_overwritten() -> int:
    """The records from before each writing had a folder of its own: those of one posting share one file, and it holds
    what was written last. The earlier ones are marked - "overwritten_by": the record whose content the file has -
    so that the library and the drafts that name them can say that what opens is not what was approved then."""
    n = 0
    with db.session() as s:
        by_path: dict[str, list[Document]] = {}
        for d in s.query(Document).filter(Document.kind.in_(GENERATED)).order_by(Document.id):
            by_path.setdefault(d.path, []).append(d)
        for rows in by_path.values():
            for d in rows[:-1]:
                if (d.meta or {}).get("overwritten_by") != rows[-1].id:
                    d.meta = {**(d.meta or {}), "overwritten_by": rows[-1].id}
                    n += 1
    return n


def overwritten(ids: list[int]) -> set[int]:
    """Which of these records no longer have the file they were made with (see mark_overwritten)."""
    ids = [int(i) for i in ids if i]
    if not ids:
        return set()
    with db.session() as s:
        return {d.id for d in s.query(Document).filter(Document.id.in_(ids)) if (d.meta or {}).get("overwritten_by")}

LETTER_SCHEMA = llm.obj(
    {
        "recipient": {"type": "string", "description": "2-3 lines separated by \\n: team/person, the exact company name (and division), city"},
        "re_line": {"type": "string", "description": "the subject line: the exact job title, and the Job ID when one is given"},
        "salutation": {"type": "string"},
        "paragraphs": {"type": "array", "items": {"type": "string"},
                       "description": "the body only, normally 4 paragraphs: no salutation, no complimentary close and no signature"},
        "closing": {"type": "string", "description": "the complimentary close alone, e.g. 'Sincerely,'; the program prints it once "
                                                     "after the body, with the applicant's name below it"},
        "contact": llm.obj({
            "email": {"type": "string", "description": "the e-mail address alone, exactly as the profile or résumé writes it; '' if none"},
            "phone": {"type": "string", "description": "the phone number alone, exactly as the profile or résumé writes it; '' if none"},
            "link": {"type": "string", "description": "at most one link (the one that matters most for this role), the URL alone; '' if none"},
        }),
    }
)

CHECK_SCHEMA = llm.obj(
    {
        "unsupported_claims": {"type": "array", "items": {"type": "string"}, "description": "statements about the applicant not supported by the résumé/profile"},
        "wrong_names": {"type": "array", "items": {"type": "string"}, "description": "company / title / job id errors"},
        "missed_requirements": {"type": "array", "items": {"type": "string"}, "description": "explicit cover-letter instructions in the posting that the letter ignores"},
    }
)

WRITE_SYSTEM = """You write one-page cover letters for a job applicant.
Write the way the applicant's own approved letters read (examples are provided): specific, plain, confident.
Open with something tied to this company and this role; use the applicant's strongest matching work as evidence;
end the body with availability and a short thank-you.
You write every part yourself: the recipient lines, the subject line, the salutation, the opening, the body and the
complimentary close. Choose, combine and rephrase what the applicant's materials say as a good writer would.
The letter is an argument, not a résumé: each body paragraph makes one point about why the applicant fits this role
and backs it with one or two concrete pieces of work, told in full sentences with what was done and why it matters
here. Do not walk through résumé bullets one after another, and do not list tools for their own sake.
The paragraphs are the body only. The program prints the date, the letterhead, your `closing` and the applicant's
name below the body, each once: never end a paragraph with a sign-off or the applicant's name.
The subject line names the role as the posting titles it (and the Job ID when one is given), without the location,
country or term tags a job board appends to the title, and without repeating the company name. Recipient lines name the team and the company, and the city
only when the posting gives one.
`contact` is the letterhead: the e-mail address, the phone number and at most one link, each copied exactly as the
profile or résumé writes it and nothing else - the profile is written for agents, and words around a detail there
(remarks, warnings, a country in brackets, a label) are notes, never part of the detail.
Write in the language of the posting, whatever language the applicant's materials or this program are in.
Every statement about the applicant must come from the résumé or the profile. Do not invent metrics, tools, or experience.
Honour any explicit instructions in the posting about what the letter must contain.
Body length: 280-350 words in plain text (no markdown, no bullet points) so it fits one page."""


def _doc_text(path: str) -> str:
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        try:
            return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages)
        except Exception:  # noqa: BLE001
            return ""
    if p.suffix.lower() == ".docx":
        from .material_selection import read_text
        return read_text(p)
    return p.read_text(encoding="utf-8", errors="ignore")


def _docs(kind: str, active_only: bool = True, *, requirements=None) -> list[Document]:
    """The applicant's active files of a kind, newest first. One the applicant limited or withdrew is left out."""
    from . import material_selection, material_versions

    with db.session() as s:
        q = s.query(Document).filter_by(kind=kind)
        if active_only:
            q = q.filter_by(active=1)
        rows = []
        for d in q.order_by(Document.id.desc()):
            version = material_versions.current(s, d.id)
            permission = material_versions.permission(s, version.id)
            if not material_versions.permitted(s, version.id) or not material_versions.valid(s, version.id):
                continue
            if kind == "cl_example" and ("example" not in permission.roles_json or not version.capabilities_json.get("can_reference")):
                continue
            if requirements is not None and material_selection.scope_problem(permission.allowed_for_json, requirements):
                continue
            if kind == "cl_template" and not set(permission.roles_json) & {"template", "source"}:
                continue
            s.expunge(d)
            d.path = version.storage_key
            d.meta = {**(d.meta or {}), "version_id": version.id, "options": permission.allowed_for_json}
            rows.append(d)
        return rows


def resume_text(job: Job, input_id: int | None = None) -> str:
    from . import material_composition, material_plans, material_versions
    from .models import MaterialVersion

    with db.session() as s:
        if input_id:
            plan = material_plans.require_input(s, job, input_id)
            if plan.constraints_json["method"] == "compose":
                return "\n".join(material_composition.lines(material_plans.describe(s, job, plan)["projects"]))
            v = s.get(MaterialVersion, plan.file_refs_json[0]["version_id"]) if plan.file_refs_json else None
        else:
            result = material_plans.files_for_job(s, job)
            v = material_versions.current(s, result["document_ids"][0]) if result["document_ids"] else None
        return _doc_text(v.storage_key) if v else ""


def needs_cover_letter(job: Job, schema_labels: list[tuple[str, bool]]) -> bool:
    """Write a letter only when the posting or the form requires one."""
    if re.search(r"cover letter", job.docs_required or "", re.I):
        return True
    if any(req and "cover" in label.lower() for label, req in schema_labels):
        return True
    return bool(re.search(r"(include|submit|attach|provide)[^.]{0,60}cover letter", job.jd_text or "", re.I))


def _public_id(job: Job) -> str:
    """A job number a recruiter would recognise (PD Portal ids, requisition numbers) - not a URL or an internal UUID."""
    sid = str(job.source_id or "").split(":")[-1]
    return sid if job.source in ("pdportal", "workday") and re.fullmatch(r"[A-Za-z]{0,4}[-_]?\d{3,10}", sid) else ""


def _job_id_line(job: Job) -> str:
    pid = _public_id(job)
    return f"Job ID: {pid}\n" if pid else ""


def _letter_headers(job):
    """Conventional forms of address and subject lines: examples for the writer, never a list it must pick from."""
    pid = _public_id(job)
    subject = job.title + (f", Job ID {pid}" if pid else "")
    return {
        "recipient": [form.format(company=job.company) for form in LANGUAGE["recipient"]],
        "re_line": [prefix + subject for prefix in LANGUAGE["subject"]],
        "salutation": list(LANGUAGE["salutation"]),
    }


CHECK_RULES = """Check the letter against the résumé and profile. List every claim about the applicant that is not supported,
every wrong company/title/job-id, and every explicit cover-letter instruction in the posting that the letter ignores.
Rewording, combining and summarising what the résumé and profile say is supported; a new fact is not.
Rounding a number the résumé gives (e.g. '50+' -> 'over 50') is supported.
Contact details and standard closing lines that also appear in previous_letters (the applicant's own earlier letters) are supported;
claims about experience are not supported by previous_letters alone."""


def write_letter(job: Job, *, feedback: str = "", previous: dict[str, Any] | None = None, input_id=None) -> dict[str, Any]:
    examples = _examples_text(job, input_id)
    prompt = (
        f"<resume>\n{resume_text(job, input_id)}\n</resume>\n\n<profile>\n{_profile(job, input_id)}\n</profile>\n\n"
        f"<approved_example_letters>\n{examples or '(none uploaded)'}\n</approved_example_letters>\n\n"
        f"<job>\nCompany: {job.company}\nTitle: {job.title}\n{_job_id_line(job)}Term: {job.term} ({job.months} months)\n"
        f"Location: {job.location or job.work_type}\n\n{job.jd_text or job.summary}\n</job>\n"
    )
    if previous:
        prompt += f"\n<previous_draft>\n{json.dumps(previous, ensure_ascii=False)}\n</previous_draft>\n<problems_to_fix>\n{feedback}\n</problems_to_fix>\n"
    elif feedback:
        prompt += f"\n<instructions_from_applicant>\n{feedback}\n</instructions_from_applicant>\n"
    prompt += ("\nForms of address and subject lines that suit (examples only; write your own in the posting's language):\n"
               + json.dumps(_letter_headers(job), ensure_ascii=False) + "\n")
    letter = llm.json(prompt, LETTER_SCHEMA, system=prompts.get("letter_write", job_id=job.id))
    return settle(letter, f"{_profile(job, input_id)}\n{resume_text(job, input_id)}")


_CLOSE = "|".join(sorted((re.escape(c) for c in LANGUAGE["closing"]), key=len, reverse=True))
CLOSING_LINE = re.compile(rf"^\s*(?:{_CLOSE})\s*[,，:：]?\s*$", re.I)
CLOSING_END = re.compile(rf"(?<=[.!?。！？])\s+((?:{_CLOSE})\s*[,，])\s*(?P<name>[^\n.,!?]{{0,60}})$", re.I)


def _sign_off(paragraphs: list[str], name: str) -> tuple[list[str], str]:
    """The body without a sign-off the writer put at its end (a close such as "Sincerely," and/or the applicant's
    name): the renderer prints the close and the name once, so one written into the body would print them twice.
    Returns (body, the close that was found there or '')."""
    body = [str(p) for p in paragraphs]
    found = ""
    names = {n.casefold() for n in (name,) if n}

    def short(line: str) -> str:
        line = line.strip().strip("*").strip()
        return line if line and len(line.split()) <= 5 and not re.search(r"[.!?:;。！？]", line) else ""

    while body:
        lines = body[-1].rstrip().split("\n")
        while lines:
            last = lines[-1].strip()
            prev = lines[-2].strip() if len(lines) > 1 else ""
            if not last:
                lines.pop()
            elif CLOSING_LINE.match(last):
                found = last
                lines.pop()
            elif short(last) and (short(last).casefold() in names or CLOSING_LINE.match(prev)):
                lines.pop()      # the name under a close, or the applicant's name on a line of its own
            elif (m := CLOSING_END.search(last)) and (not m.group("name").strip() or short(m.group("name"))):
                found = m.group(1).strip()
                lines[-1] = last[:m.start()].rstrip()
                break
            else:
                break
        text = "\n".join(lines).strip()
        if text and text == body[-1].strip():
            break
        if text:
            body[-1] = text
            break
        body.pop()
    return body, found


def settle(letter: dict[str, Any], materials_text: str) -> dict[str, Any]:
    """What the writer returned, made ready to render: the body without a sign-off at its end (the close is printed
    once, by the renderer) and the letterhead's contact details checked against the applicant's materials."""
    from . import material_letters

    signed = material_letters.sender()
    body, found = _sign_off(list(letter.get("paragraphs") or []), signed["name"])
    closing = str(letter.get("closing") or "").strip()
    if signed["name"] and closing.casefold().endswith(signed["name"].casefold()):
        closing = closing[: -len(signed["name"])].strip()
    closing = closing.split("\n")[0].strip() if closing else ""
    if not CLOSING_LINE.match(closing) and not (closing and len(closing) <= 40 and closing.endswith((",", "，", "："))):
        closing = found or LANGUAGE["closing"][0] + ","
    contact, dropped = material_letters.checked(letter.get("contact"), materials_text, signed["details"])
    out = {**letter, "paragraphs": body, "closing": closing, "contact": contact}
    if dropped:
        out["contact_replaced"] = dropped
    return out


def _profile(job, input_id):
    """The applicant's whole profile and stories (what they excluded aside), and the name the letter is signed with."""
    from . import fact_review, material_letters

    requirements = _requirements(job, input_id)
    with db.session() as s:
        app = s.query(Application).filter_by(job_id=job.id).first()
        profile, stories = fact_review.application_context(s, app.id if app else None, requirements)
    signed = material_letters.sender()
    head = [f"The letter is signed with the name: {signed['name']}"] if signed["name"] else []
    return "\n\n".join(filter(None, ["\n".join(head), profile, stories])).strip()


def _requirements(job, input_id):
    from . import material_plans

    with db.session() as s:
        if input_id:
            try:
                return material_plans.require_input(s, job, input_id).constraints_json["requirements"]
            except Exception:  # noqa: BLE001 - a plan that no longer holds: the posting's own requirements
                pass
        return material_plans._requirements(job, {"method": "direct", "direction": material_plans._direction(s, job)})


def _examples_text(job, input_id) -> str:
    examples = _docs("cl_example", requirements=_requirements(job, input_id))[:2]
    return "\n\n---\n\n".join(_doc_text(d.path)[:4000] for d in examples)


def reference_names() -> list[str]:
    return [f"{d.kind}: {d.name}" for k in ("cl_template", "cl_example") for d in _docs(k)]


def check_letter(job: Job, letter: dict[str, Any], *, input_id=None) -> list[str]:
    """The independent check (a second model call). Its objections are notes on the letter, not a verdict on it."""
    body = "\n\n".join(letter["paragraphs"])
    resume, profile = resume_text(job, input_id), _profile(job, input_id)
    prompt = (
        f"<resume>\n{resume}\n</resume>\n<profile>\n{profile}\n</profile>\n"
        f"<job>\nCompany: {job.company}\nTitle: {job.title}\n{_job_id_line(job)}{(job.jd_text or job.summary)}\n</job>\n"
        f"<previous_letters>\n{_examples_text(job, input_id)}\n</previous_letters>\n"
        f"<letter>\n{letter['recipient']}\n{letter['re_line']}\n{letter['salutation']}\n\n{body}\n</letter>\n\n"
    )
    r = llm.json(prompt, CHECK_SCHEMA, system=prompts.get("letter_check"))
    return (
        [f"unsupported: {c}" for c in r.get("unsupported_claims") or []]
        + [f"wrong name: {c}" for c in r.get("wrong_names") or []]
        + [f"missed requirement: {c}" for c in r.get("missed_requirements") or []]
    )


# --- rendering (Word template via COM; same approach the user's letters already use) ---


def _fits_layout(path: Path) -> bool:
    """The Word script fills a fixed paragraph layout (name, title, contact, date, recipient, Re:, salutation,
    four body paragraphs, 'Sincerely,', name). An earlier letter in that layout works as a template."""
    if path.suffix.lower() != ".docx":
        return False
    try:
        from docx import Document as Docx

        ps = [p.text.strip() for p in Docx(str(path)).paragraphs]
    except Exception:  # noqa: BLE001
        return False
    return len(ps) >= 21 and ps[19].lower().startswith("sincerely") and ps[7].lower().startswith("re")


def _template() -> Path | None:
    """The layout of every letter, as in 2.2.0: the template marked default, else the newest template, else the newest
    of the applicant's own example letters that is in the layout the Word script fills - their letters look like
    their own. A template that does not fit that layout is not used; with none of them the built-in layout is."""
    templates = _docs("cl_template")
    templates.sort(key=lambda d: (bool(d.meta["options"].get("default")), d.id), reverse=True)
    for d in templates:
        path = Path(d.path)
        if path.suffix.lower() in {".tex", ".zip"} or _fits_layout(path):
            return path
    for d in _docs("cl_example"):      # newest first
        if _fits_layout(Path(d.path)):
            return Path(d.path)
    return None


def _template_doc(path: Path, requirements=None) -> Document | None:
    return next((d for kind in ("cl_template", "cl_example") for d in _docs(kind, requirements=requirements) if Path(d.path) == path), None)


def _identity(letter: dict[str, Any]) -> dict[str, str]:
    """Who signs and the letterhead's contact line: the details settled with the letter (see settle), else the bare
    details of the profile."""
    from . import material_letters

    signed = material_letters.sender()
    details = letter.get("contact") if isinstance(letter.get("contact"), dict) else signed["details"]
    return {"name": signed["name"], "contact": material_letters.contact_line(details)}


def _closing(letter: dict[str, Any]) -> str:
    return str(letter.get("closing") or "").strip() or LANGUAGE["closing"][0] + ","


def _render_builtin(letter: dict[str, Any], docx: Path, today: str) -> None:
    """Plain one-page business letter, used when there is neither a template nor a usable example."""
    from docx import Document as Docx
    from docx.shared import Pt

    who = _identity(letter)
    name, contact = who["name"], who["contact"]
    doc = Docx()
    for sec in doc.sections:
        sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Pt(64)
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    st.paragraph_format.space_after = Pt(8)

    def para(text: str, *, bold: bool = False, size: float | None = None, after: float | None = None):  # noqa: ANN202
        p = doc.add_paragraph()
        for i, line in enumerate(text.split("\n")):
            r = p.add_run(line)
            r.bold = bold
            if size:
                r.font.size = Pt(size)
            if i < text.count("\n"):
                r.add_break()
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        return p

    if name:
        para(name, bold=True, size=16, after=2)
    if contact:
        para(contact, after=14)
    para(today, after=10)
    para(letter["recipient"], after=10)
    para(letter["re_line"], bold=True)
    para(letter["salutation"])
    for p in letter["paragraphs"]:
        if p.strip():
            para(p.strip())
    para(_closing(letter), after=2)
    if name:
        para(name)
    docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(docx))


def _closings(pdf) -> int:
    """How many complimentary closes ("Sincerely,") the rendered letter prints: one is right."""
    try:
        text = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(pdf)).pages)
    except Exception:  # noqa: BLE001
        return -1
    return sum(1 for line in text.splitlines() if CLOSING_LINE.match(line))


def _render_word(letter, tpl, paras, out_dir, basename, docx, today):
    from . import material_letters

    options = material_letters.prepare(tpl, paras)
    spec = [{
        "id": basename, "folder": basename, "file": basename,
        "recipient": letter["recipient"].replace("\n", "\u000b"),
        "re": letter["re_line"], "salutation": letter["salutation"],
        "p1": paras[0], "p2": paras[1], "p3": paras[2], "p4": paras[3],
        # conventions of the applicant's own template (Settings): names set in bold, links to restore, fixed text to correct
        "bold": options.get("bold_terms", []), "links": options.get("links", []),
        "replace": options.get("replace", []), "template": options.get("template", ""),
    }]
    out_dir.mkdir(parents=True, exist_ok=True)
    spec_path = out_dir / f"{basename}.letters.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPTS / "gen_cover_letters.ps1"),
         "-Letters", str(spec_path), "-OutBase", str(out_dir), "-Date", today, "-Template", str(tpl)],
        capture_output=True, text=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode or not docx.exists():
        raise RuntimeError("word_failed")
    material_letters.verify_word(tpl, docx, options, paras)
    return options


def render_letter(letter: dict[str, Any], out_dir: Path, basename: str, *, requirements=None) -> dict[str, Any]:
    """Fill the applicant's template and export a PDF; when that cannot be done (no Word, a template that does not fit,
    a failed export), the built-in layout is used and the result names the layout and why. Returns {docx, pdf, pages}."""
    from . import convert

    tpl = _template()
    who = _identity(letter)
    paras = _sign_off(list(letter["paragraphs"]), who["name"])[0]      # the close and the name are printed once, below
    source = _template_doc(tpl, requirements) if tpl else None
    fallback = ""
    if tpl and requirements is not None and source is None:
        tpl, fallback = None, "scope"       # the applicant limited the template to other postings
    source_id = source.meta["version_id"] if source else None
    if tpl and tpl.suffix.lower() in {".tex", ".zip"}:
        from . import latex_project

        options = source.meta["options"] if source else {}
        if options.get("entry") and (options.get("fields") or {}).get("body"):
            try:
                body = [letter["recipient"], letter["re_line"], letter["salutation"], *paras]

                def draw(lines):  # noqa: ANN001, ANN202
                    return latex_project.render(tpl, out_dir, entry=options["entry"], fields=options["fields"], projects=[],
                                                identity=who, pages=1, engine=options.get("engine", ""), body=lines)

                result = draw(body)
                if not result.get("problems") and _closings(result["pdf"]) == 0:
                    # the template's own sign-off was inside the part the letter replaces: the close and name go at its end
                    Path(result["project"]).unlink(missing_ok=True)
                    closed = draw([*body, _closing(letter), *([who["name"]] if who["name"] else [])])
                    if closed.get("problems"):      # the template could not draw them: the letter as it drew it
                        Path(closed["project"]).unlink(missing_ok=True)
                        closed = draw(body)
                    result = closed
                if not result.get("problems"):
                    return {**result, "layout": "latex", "layout_source": source.kind if source else "", "fallback": "",
                            "source_version_id": source_id, "closings": _closings(result["pdf"])}
                # The template did not draw the letter as written (text missing, a token left): the built-in layout does.
                log.info("LaTeX letter fell back to the built-in layout: %s", result["problems"][:3])
                fallback = "latex_failed"
            except Exception as exc:  # noqa: BLE001 - the letter is still written, in the built-in layout
                log.info("LaTeX letter fell back to the built-in layout: %s", type(exc).__name__)
                fallback = "latex_failed"
        else:
            fallback = "mapping"
        tpl, source_id = None, None
    body = list(paras)
    while len(paras) < 4:
        paras.append("")
    if len(paras) > 4:  # the template has four body slots
        paras = paras[:3] + [" ".join(paras[3:])]
    docx = out_dir / basename / f"{basename}.docx"
    docx.unlink(missing_ok=True)
    today = date.today().strftime("%B %d, %Y").replace(" 0", " ")
    options: dict[str, Any] = {}
    if tpl is not None and not convert.available()["word"]:
        tpl, source_id, fallback = None, None, "no_word"
    if tpl is not None:
        try:
            options = _render_word(letter, tpl, paras, out_dir, basename, docx, today)
            pdf = convert.docx_to_pdf(docx)
        except Exception as exc:  # noqa: BLE001 - Word failed on this template: the built-in layout writes the letter
            log.info("Word letter fell back to the built-in layout: %s", type(exc).__name__)
            tpl, source_id, options, fallback = None, None, {}, "word_failed"
            shutil.rmtree(docx.parent, ignore_errors=True)
    if tpl is None:
        _render_builtin({**letter, "paragraphs": body}, docx, today)
        pdf = convert.docx_to_pdf(docx)
    return {"docx": str(docx), "pdf": str(pdf), "pages": len(PdfReader(str(pdf)).pages),
            "layout": "word" if tpl else "builtin", "layout_source": source.kind if tpl and source else "", "fallback": fallback, "hits": options.get("hits", []),
            "source_version_id": source_id, "template": options.get("template"), "closings": _closings(pdf)}


def letter_request_key(job: Job, instructions: str, *, input_id=None) -> str:
    import hashlib
    from . import material_inputs

    input_id = input_id or material_inputs.active_input()

    inputs = [job.id, job.company, job.title, job.term, job.months, job.location, job.work_type,
              job.jd_text or job.summary, input_id, resume_text(job, input_id), _profile(job, input_id), instructions.strip(),
              [(d.id, d.meta["version_id"], d.meta["options"], hashlib.sha256(Path(d.path).read_bytes()).hexdigest())
               for kind in ("cl_template", "cl_example") for d in _docs(kind, requirements=_requirements(job, input_id))],
              [db.get_setting("cover_letter." + key) for key in ("links", "bold_terms", "replace")]]
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def existing_cover_letter(job_id: int) -> dict[str, Any] | None:
    """The active letter already written for this job, if its file is still there."""
    with db.session() as s:
        d = s.query(Document).filter_by(kind="cover_letter", job_id=job_id, active=1).order_by(Document.id.desc()).first()
        if d is None or not Path(d.path).exists():
            return None
        return {"id": d.id, "name": d.name, "path": d.path, "kind": d.kind,
                "request_key": (d.meta or {}).get("request_key"), "input_id": (d.meta or {}).get("input_id"),
                "problems": (d.meta or {}).get("problems", []), "letter": (d.meta or {}).get("letter")}


def make_cover_letter(job: Job, *, instructions: str = "", request_key: str = "", input_id=None) -> dict[str, Any]:
    """Write -> check -> render -> (rewrite once more with what the check said). Stores a Document and returns its dict.

    The letter is rendered in a folder of its own (version_dir) and becomes the one in use once it is there as a PDF;
    until then, and if anything fails on the way, the letter before it is untouched and still the one in use. What
    the check still objects to after the rewrites is kept with it as notes and told to the agent: the letter is the
    one the next draft carries, as the applicant's own letter would be. A profile saved while it was written does not
    discard it; the record says which profile revision it was written from."""
    from . import material_inputs

    input_id = input_id or material_inputs.active_input()
    key = request_key or (letter_request_key(job, instructions, input_id=input_id) if input_id else "")
    used_profile = material_inputs.profile_revision()
    base = re.sub(r"[^A-Za-z0-9]+", "_", f"{job.company}_{_public_id(job) or job.title}").strip("_")[:60]
    ref = {"input_id": input_id} if input_id else {}
    letter = write_letter(job, feedback=instructions, **ref)
    problems: list[str] = []
    rendered: dict[str, Any] = {}
    with version_dir(job.id, "cover_letter") as out_dir:
        for attempt in range(MAX_REWRITES + 1):
            problems = check_letter(job, letter, **ref)
            rendered = render_letter(letter, out_dir, base, requirements=_requirements(job, input_id))
            problems.extend(rendered.get("problems", []))
            if rendered["pages"] != 1:
                words = sum(len(p.split()) for p in letter["paragraphs"])
                problems.append(f"renders to {rendered['pages']} pages at {words} words; must be exactly one page - shorten")
            if not problems or attempt == MAX_REWRITES:
                break
            letter = write_letter(job, feedback="\n".join(problems), previous=letter, **ref)
        meta = {"letter": letter, "request_key": key, **rendered, "problems": problems, "profile_revision": used_profile}
        doc_id = publish("cover_letter", job.id, rendered["pdf"], meta, **ref)
    return {"id": doc_id, "name": Path(rendered["pdf"]).name, "path": rendered["pdf"], "kind": "cover_letter", "problems": problems,
            "letter": letter, "layout": rendered.get("layout"), "fallback": rendered.get("fallback", ""),
            "meta": {k: meta.get(k) for k in ("layout", "layout_source", "fallback", "pages", "closings", "problems")}}


# --- PDF utilities -----------------------------------------------------------------------
