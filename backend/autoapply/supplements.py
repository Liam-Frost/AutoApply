"""Application-scoped attachment requests shared by review, the library and the worker."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
from uuid import uuid4

from . import delivery_review as review, fact_review, material_plans, material_versions as versions
from .models import Document, MaterialVersion, SupplementSheet, now

Conflict = review.Conflict
RESUME = re.compile(r"\b(?:r[eé]sum[eé]s?|curriculum vitae|cv)\b|\u7b80\u5386", re.I)
KINDS = {
    "proof": r"(?:proof|confirmation|verification).{0,35}(?:enrol|registration)|(?:enrol\w*|registration).{0,20}(?:proof|certificate)|\u6ce8\u518c\u8bc1\u660e|\u5728\u8bfb\u8bc1\u660e|attestation d.inscription",
    "history": r"work (?:term )?history|employment history|\u5de5\u4f5c\u5386[\u53f2\u7a0b]|\u5de5\u4f5c\u7ecf\u5386|historique d.emploi",
    "portfolio": r"portfolio|\u4f5c\u54c1\u96c6|portefeuille",
    "official": r"certificate|transcripts?\b|reference letter|letter of (?:reference|recommendation)|recommendation letter|relevé de notes|lettre de recommandation|\u6210\u7ee9\u5355|\u8bc1\u660e\u6587\u4ef6|\u63a8\u8350\u4fe1|\u8bc1\u4e66|certificat",
}
LEVELS = {"required", "conditional", "optional", "unknown"}
OFFICIAL = re.compile(r"\bofficial\b|school.issued|issued by|university.issued|signed by|\u5b66\u6821\u51fa\u5177|\u5b98\u65b9|\u7b7e\u53d1|officiel", re.I)


def classify(label):
    if OFFICIAL.search(label) or re.search(KINDS["official"], label, re.I):
        return "proof" if re.search(KINDS["proof"], label, re.I) else "official"
    detected = next((k for k, pattern in KINDS.items() if re.search(pattern, label, re.I)), "other")
    if detected == "portfolio" and re.search(r"url|link only|\u7f51\u5740|\u94fe\u63a5|lien", label, re.I):
        return "link"
    return "resume" if detected == "other" and RESUME.search(label) else detected


def requirement(label, source, *, kind="", level="", question=""):
    label = " ".join(label.split())[:400]
    detected = classify(label)
    if not label or kind and kind not in {*KINDS, "other", "link", "resume"}:
        raise Conflict("invalid_request", 422)
    if detected in ("proof", "official", "link") or not kind:
        kind = detected
    if not level:
        if re.search(r"if applicable|where applicable|le cas échéant|\u9002\u7528|\u5982\u6709", label, re.I):
            level = "conditional"
        elif re.search(r"optional|facultatif|\u53ef\u9009|\u9009\u4f20", label, re.I):
            level = "optional"
        else:
            level = "required" if source == "posting" or re.search(r"\*|required|\u5fc5[\u586b\u4ea4]|obligatoire", label, re.I) else "unknown"
    if level not in LEVELS:
        raise Conflict("invalid_request", 422)
    size = re.search(r"(?<![\d.])(\d{1,9}(?:\.\d{1,6})?)\s*([km])b\b", label, re.I)
    return {"id": uuid4().hex, "label": label, "kind": kind, "level": level, "source": source, "question": question,
            "formats": sorted(set(re.findall(r"\b(?:pdf|docx)\b", label.lower()))),
            "limit": int(float(size[1])*1024**(2 if size[2].lower() == "m" else 1)) if size else 0}


def posting_items(job):
    text = re.sub(r",\s*(?=if applicable)", " ", job.docs_required or "", flags=re.I)
    if not text:
        # Only lines explicitly asking the applicant for documents count.
        text = "\n".join(line for line in (job.jd_text or "").splitlines() if len(line) <= 300 and
                         re.search(r"(?i)^(?:required (?:application )?documents|documents required|please (?:attach|upload|provide))\b", line.strip()))
    return [requirement(x, "posting") for x in re.split(r"[,;\n•|]+", text)
            if classify(x) not in ("other", "resume") and not NOT_ASKED.search(x)]


# "No transcript required", "Transcripts are not required", "do not send references", "no need for a cover letter":
# the posting names the document to say it is NOT wanted.
NOT_ASKED = re.compile(
    r"\b(?:not|no longer|never)\s+(?:be\s+)?(?:required|needed|necessary|accepted|requested)\b|\bno need\b|\bunnecessary\b"
    r"|\bno\s+\w+(?:\s+\w+){0,3}\s+(?:is\s+|are\s+)?(?:required|needed|necessary|requested)\b"
    r"|\b(?:do not|don't|please do not|need not|needn't)\s+(?:\w+\s+){0,2}(?:send|submit|upload|attach|include|provide)\b"
    r"|\u65e0\u9700|\u4e0d\u9700\u8981|\u4e0d\u5fc5|\u4e0d\u7528|pas (?:n[ée]cessaire|requis|obligatoire)|inutile", re.I)


def history(s, app):
    """The experience a work-history document can rest on: every saved item the applicant did not exclude (no grant
    per job first). Its id is the item's own key, stable while the item stands."""
    req = {"channel": channel(app), "direction": material_plans._direction(s, app.job)}
    return [{"id": r["ref"]["fact_key"], "source": r["source_kind"], "text": "\n".join([r["title"], *r["bullets"]])}
            for r in fact_review.usable(s, app.id, req, readonly=True) if r["kind"] == "history"]


def history_keys(s, refs):
    """References to work-history items, as the items' own keys. Before the upgrade a reference was the confirmed
    revision's id (an integer); a document written and a generation queued then still hold those, so each is read as
    the key of the item it confirmed."""
    from .models import FactRevision

    out = []
    for ref in refs or []:
        if type(ref) is int:
            f = s.get(FactRevision, ref)
            ref = f.fact_key if f else ref
        out.append(ref)
    return out


def channel(app):
    return "mail" if app.job.channel == "email" else review._web_channel(app.job)


def update(sheet, items, phase, action, key=""):
    sheet.revision = (sheet.revision or 0) + 1
    sheet.items, sheet.phase = items, phase
    sheet.events = [*(sheet.events or []), {"at": now().isoformat(), "action": action, "item": key,
                    "versions": [i.get("choice", {}).get("version_id") for i in items]}]


def pending(s, aid):
    sheet = s.get(SupplementSheet, aid)
    return sheet if sheet and sheet.phase not in ("prepared", "returned") else None


def slot(label):
    text = re.sub(r"\b(?:required|optional|if applicable|pdf|docx|upload|attach)\b", " ", label.casefold())
    return " ".join(re.findall(r"\w+", text))


def matches_slot(entry, label):
    expected = slot(entry.get("target") or entry["label"])
    return bool(expected and slot(label) == expected)


def attach(s, app, raw):
    sheet = s.get(SupplementSheet, app.id)
    items = deepcopy(sheet.items) if sheet else []
    for entry in raw:
        previous = next((x for x in items if x["label"].casefold() == entry["label"].casefold()
                         and x.get("target") == entry.get("target") and x.get("control") == entry.get("control")), None)
        if previous:
            continue
        matches = [x for x in items if x["kind"] == entry["kind"] and not x.get("target")
                   and matches_slot(x, entry.get("target") or entry["label"])]
        if entry.get("target") and len(matches) == 1:
            prior = matches[0]
            prior["target"] = entry["target"]
            prior["control"] = entry.get("control", "")
            if entry["level"] == "required":
                prior["level"] = "required"
                prior.pop("skip", None)
            if entry["formats"]:
                prior["formats"] = entry["formats"]
            if entry["limit"]:
                prior["limit"] = entry["limit"]
        else:
            items.append(entry)
    if items and (not sheet or items != sheet.items):
        if not sheet:
            sheet = SupplementSheet(application_id=app.id, posting=material_plans.job_revision(app.job))
            s.add(sheet)
        update(sheet, items, "waiting", "found")
        s.flush()
    return sheet


def resume_request(item):
    # Existing sheets predate the resume category. Respect manual corrections.
    return item["kind"] == "resume" or (item["kind"] == "other" and item["source"] == "form"
                                        and classify(item["label"]) == "resume" and not item.get("corrected"))


def candidate(s, app, item, vid, *, ingredient=False):
    v = s.get(MaterialVersion, vid) if type(vid) is int else None
    doc = s.get(Document, v.document_id) if v else None
    if not doc or doc.job_id not in (None, app.job_id) or not doc.active:
        raise Conflict("material_missing")
    meta = doc.meta or {}
    if meta.get("supplement") and meta["supplement"] != item["id"]:
        raise Conflict("material_changed")
    if item["kind"] in ("history", "portfolio") and not ingredient and (doc.kind.startswith("resume") or doc.kind == "tailored_resume"):
        raise Conflict("invalid_format")
    if item["kind"] in ("proof", "official") and (meta.get("generated") or meta.get("source_version_ids") or doc.kind not in ("other", "certificate", "reference", "summary_sheet", "transcript")):
        raise Conflict("unverified_attachment")
    if not ingredient and (item["formats"] and v.format not in item["formats"] or item["limit"] and v.size_bytes > item["limit"]):
        raise Conflict("invalid_format")
    # review.data checks sendability after validating application-local redaction proofs.
    if not versions.permitted(s, vid):
        raise Conflict("material_revoked")
    entry = review._items(s, [{"version_id": vid, "name": doc.name}])[0]
    if resume_request(item) and not ingredient:
        from .agent import pdf_redaction, work
        if pdf_redaction.requirement_path(work.folder_of(app.id), entry["name"]).exists():
            raise Conflict("redaction_required")
    review._scope(s, entry, app.job, channel(app), app.id)
    review.data(s, entry)
    return {"version_id": vid, "document_id": doc.id, "revision": v.revision, "name": Path(v.storage_key).name,
            "permissions": entry["permissions"], "sha256": v.sha256, "pages": v.capabilities_json.get("pages"),
            "generated": bool(meta.get("generated"))}


def checked(s, app, item, ref):
    info = candidate(s, app, item, ref["version_id"])
    if info["sha256"] != ref["sha256"] or any(not versions.grant_intact(s, int(k), rev) for k, rev in ref["permissions"].items()):
        raise Conflict("material_changed")
    doc = s.get(Document, info["document_id"])
    meta = doc.meta or {}
    if meta.get("history_refs"):
        available = {x["id"] for x in history(s, app)}
        if not set(history_keys(s, meta["history_refs"])) <= available:
            raise Conflict("facts_changed")
    if any(not versions.grant_intact(s, int(k), r) for k, r in meta.get("ingredient_grants", {}).items()):
        raise Conflict("material_revoked")
    return s.get(MaterialVersion, info["version_id"])


def ready(s, app, sheet):
    # (the posting's text being read again changes nothing about the documents chosen for it)
    names = set()
    for item in sheet.items:
        if item.get("building") or item.get("preview"):
            raise Conflict("material_pending")
        if item.get("choice"):
            checked(s, app, item, item["choice"])
            name = item["choice"]["name"].casefold()
            if name in names:
                raise Conflict("ambiguous_attachment")
            names.add(name)
        elif not (item.get("skip") or item.get("url") or item["level"] == "optional"):
            raise Conflict("material_missing")


def verify(s, app, manifest):
    """Before a record is approved or sent: a document only the applicant can provide is still missing (the run asked
    for it at the form and nothing fits). Which of the chosen files went out is the run's to judge; what it gave is
    checked as every attachment is."""
    sheet = pending(s, app.id)
    if not sheet:
        return
    for item in sheet.items:
        if item.get("choice") or item.get("skip") or item.get("url") or item["level"] == "optional" or item.get("building"):
            continue
        if item["level"] == "required":
            raise Conflict("material_missing")


def runtime(s, app, task_id, mode):
    """The documents chosen on the application's sheet, for any run that fills the form: what the applicant chose is
    given to it. A chosen file that changed or is gone since is left out (the run uses the library). Never a stop."""
    sheet = s.get(SupplementSheet, app.id)
    if not sheet or mode == "verify":
        return []
    usable = []
    for item in deepcopy(sheet.items):
        if item.get("building") or item.get("preview"):
            continue
        if item.get("choice"):
            try:
                checked(s, app, item, item["choice"])
            except Conflict:
                continue
        usable.append(item)
    if task_id and sheet.phase != "queued":
        sheet.task_id = task_id
        update(sheet, sheet.items, "queued", "queued")
    elif task_id:
        sheet.task_id = task_id
    return usable


def supply(s, app, entries, applicant, answers):
    targets = {}
    for entry in entries:
        label = entry["label"]
        if entry.get("url"):
            answers[label] = entry["url"]
        elif entry.get("skip") or entry["level"] == "optional" and not entry.get("choice"):
            answers[label] = "Omit this optional or inapplicable item."
        if choice := entry.get("choice"):
            v = checked(s, app, entry, choice)
            name = next((n for n, path in applicant.files.items() if path == v.storage_key), choice["name"])
            # A library suggestion with the same filename must not shadow an explicit selection.
            for alias in list(applicant.files):
                if alias.casefold() == name.casefold() and applicant.files[alias] != v.storage_key:
                    del applicant.files[alias]
                    applicant.file_notes.pop(alias, None)
            applicant.files[name] = v.storage_key
            applicant.file_notes[name] = f"Selected ONLY for {label}. Verify its attachment row after upload."
            if (v.capabilities_json.get("assembly") or {}).get("sources", {}).get(name):
                applicant.file_notes[name] += " This is the verified redacted copy. Use it directly, without another redaction."
            if entry.get("evidence") in ("site", "library", "package"):
                applicant.file_notes[name] += " Previously observed. Check this version before proceeding. Do not upload a duplicate."
            targets.setdefault(name, []).append(entry)
    applicant.supplement_targets = targets
    applicant.package_id = (app.job.source_id or "") if channel(app) == "portal" else None
    applicant.converted = [i["question"] for i in entries if i.get("question")]


def outcome(s, app, record, status, materials):
    """Use browser observations, never a model's assertion that its upload succeeded."""
    sheet = s.get(SupplementSheet, app.id)
    if sheet and sheet.phase == "queued":
        # What the browser showed of each chosen document is kept with it. Whether it is all there is the record's
        # to show: a document that is not read back is a note, not a stop - only one the run asked for and that
        # nothing fits keeps the sheet waiting.
        items = deepcopy(sheet.items)
        observed = record.get("supplement_evidence", {})
        for item in items:
            if item.get("choice"):
                ev = observed.get(item["id"], "")
                item["evidence"] = ev or "unverified"
                anchor = record.get("supplement_anchors", {}).get(item["id"])
                if anchor and ev in ("library", "package", "site"):
                    item["anchor"] = anchor
        update(sheet, items, "prepared", "prepared")
    if record.get("supplements"):
        sheet = attach(s, app, record["supplements"])
        if sheet and sheet.phase != "waiting":
            update(sheet, sheet.items, "waiting", "check")
    if sheet and sheet.phase == "waiting":
        return "needs_input"
    return status


def sync_card(s, d, sheet):
    from .models import Todo
    from .say import say as T

    ref = f"draft:{d.id}"
    card = s.query(Todo).filter_by(kind="answer", ref=ref, status="open").first()
    if sheet.phase != "waiting":
        if card:
            card.status, card.done_at = "done", now()
        return
    if not card:
        job = d.application.job
        card = Todo(kind="answer", title=f"{job.company} · {job.title}", ref=ref)
        s.add(card)
    card.payload = {"draft_id": d.id, "application_id": d.application_id, "supplements": True,
                    "questions": len(d.unresolved), **review.reference(review.current(s, d))}
    card.body = T("server.supplements.required", names=", ".join(i["label"] for i in sheet.items))
