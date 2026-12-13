"""Build and recheck posting-specific inputs without editing library defaults."""

from __future__ import annotations

from pathlib import Path
import re

from fastapi import HTTPException

from . import db, fact_review, knowledge, material_composition, material_selection
from .delivery_review import digest
from .material_language import LANGUAGE
from .models import Application, Document, Job, MaterialInput, MaterialVersion

VERSION = 1


def job_revision(job):
    return digest([job.id, job.source, job.source_id, job.title, job.company, job.jd_text, job.summary, job.docs_required,
                   job.channel, job.apply_url, job.location, job.term, job.months, job.work_type, job.deadline, job.ats,
                   job.online, job.archived_at.isoformat() if job.archived_at else ""])


def identity():
    """Use explicit profile fields, never the first two lines of an arbitrary résumé."""
    names, contacts = set(), []
    for sec in knowledge.split_sections(knowledge.read("profile")):
        if not re.fullmatch(r"identity(?: & contact)?|contact|preamble|identité|"
                            r"(?:\u8eab\u4efd\u4e0e)?\u8054\u7cfb\u65b9\u5f0f", sec["title"], re.I):
            continue
        for line in sec["body"].splitlines():
            if fact_review.SKIP.search(line) or material_selection.PLACEHOLDER.search(line):
                continue
            form_name = re.fullmatch(r"[-* ]*name on forms\s*[:：]\s*\*\*([^*]+)\*\*(?:\s+.*)?", line, re.I)
            if form_name and form_name[1].strip() and line.count("**") == 2:
                names.add(form_name[1].strip())
                continue
            key, _, value = line.replace("**", "").lstrip("-* ").replace("\uff1a", ":").partition(":")
            key, value = key.casefold().strip(), value.strip()
            if value and re.fullmatch(r"(?:full )?name|nom(?: complet)?|\u59d3\u540d", key):
                names.add(value)
            if value and re.fullmatch(r"contact|e-?mail|courriel|(?:t[eé]l[eé])?phone|\u90ae\u7bb1|"
                                      r"\u7535\u8bdd|\u8054\u7cfb\u65b9\u5f0f", key):
                if re.fullmatch(r"e-?mail|courriel|\u90ae\u7bb1", key):
                    address = re.fullmatch(r"([^\s@]+@[^\s@]+)\s+\(.*\)", value)
                    if address:
                        value = address[1]
                contacts.append(value)
    return {"name": next(iter(names)) if len(names) == 1 else "", "contact": " · ".join(dict.fromkeys(contacts))}


def _candidate(s, doc, v):
    from . import material_versions

    perm = material_versions.permission(s, v.id)
    allowed = (perm.allowed_for_json or {}) if perm else {}
    caps = v.capabilities_json or {}
    role = (perm.roles_json or [""])[0] if perm else ""
    valid = material_versions.valid(s, v.id)
    if valid and role and not caps.get("project") and (role != caps.get("role") or not caps):
        caps = material_selection.inspect_file(Path(v.storage_key), doc.kind, role)
    channels = allowed.get("channels", [])
    text = ""
    if valid and caps.get("can_read") and role in {"finished", "source"}:
        try:
            text = material_selection.read_text(Path(v.storage_key))
        except Exception:
            valid = False
    if not channels and doc.kind == "resume_portal":
        channels = ["portal"]
    return {**caps, **allowed, "channels": channels, "text": text, "version_id": v.id,
            "document_id": doc.id, "sha256": v.sha256, "name": doc.name, "kind": doc.kind,
            "derived": bool(v.source_version_id), "size_bytes": v.size_bytes, "valid": valid,
            "role": role, "format": v.format.lstrip("."), "state": perm.state if perm else "",
            "permission_revision": perm.revision if perm else None,
            "permitted": bool(material_versions.permitted(s, v.id) and not (doc.meta or {}).get("overwritten_by")
                              and not (doc.meta or {}).get("problems"))}


def candidates(s, job, method):
    from . import material_versions

    kinds = material_selection.RESUMES - {"tailored_resume"}
    # Keep historical portal jobs on their own channel, even after the preference changes.
    if (job is None or _channel(job) != "portal") and (db.get_setting("persona") or {}).get("portal") != "ubc":
        kinds -= {"resume_portal"}
    if method == "compose":
        kinds = kinds | {"source"}
    for doc in s.query(Document).filter(Document.job_id.is_(None), Document.kind.in_(kinds)):
        v = material_versions.current(s, doc.id)
        if v and doc.active:
            yield _candidate(s, doc, v)


def _channel(job):
    return "mail" if job.channel == "email" else "portal" if job.channel == "PD Portal" or job.ats == "pdportal" else "web"


def _formats(job):
    required = job.docs_required or ""
    return [fmt for fmt in ("docx", "pdf") if re.search(
        LANGUAGE["format_only"].format(fmt=fmt),
        required, re.I)]


def _requirements(job, body):
    channel = body.get("channel") or _channel(job)
    if channel not in {"web", "mail", "portal"}:
        raise HTTPException(422, "channel")
    req = {k: body[k] for k in ("method", "version_id", "direction", "language", "formats", "max_bytes",
                               "excluded_versions", "original", "reviewed") if k in body}
    required = _formats(job)
    if required:
        if len(required) > 1 or req.get("formats") and required[0] not in req["formats"]:
            req["unknown"] = True
        req["formats"] = required
    return {**req, "channel": channel}


def _choice(job, rows, requirements):
    if requirements.get("method") in ("adjust", "compose"):
        # Limits on the delivered attachment do not apply to a local template or a project archive.
        sources = ["docx", "zip", "tex"] if requirements["method"] == "compose" else ["docx"]
        requirements = {**requirements, "formats": sources, "max_bytes": None}
    return material_selection.select(rows, {**requirements, "description": f"{job.title}\n{job.jd_text or job.summary}"})


def output_problems(job, constraints, fmt, size_bytes, channel=""):
    """Check the actual attachment, including when it is selected again for another channel."""
    req = constraints.get("requirements", {})
    reasons = []
    if req.get("channel") and req["channel"] != (channel or _channel(job)):
        reasons.append("channel")
    required = _formats(job)
    fmt = fmt.lower().lstrip(".")
    if (req.get("unknown") or len(required) > 1 or required and fmt not in required
            or req.get("formats") and fmt not in req["formats"] or fmt not in ("docx", "pdf")):
        reasons.append("format")
    if req.get("max_bytes") and size_bytes > req["max_bytes"]:
        reasons.append("too_large")
    return reasons


def _ref(row):
    return {k: row[k] for k in ("version_id", "document_id", "sha256", "role", "permission_revision", "kind")}


def _direction(s, job):
    from . import persona

    return (persona.directions(job, s) or {}).get("selected_id") or ""


def _history(facts):
    return [p for p in facts if p["kind"] == "history"]


def _settings():
    from . import tailor

    return tailor.settings()


def create(s, job, body):
    if not body.get("expected_revision"):
        raise HTTPException(428, "version_required")
    if body["expected_revision"] != job_revision(job):
        raise HTTPException(409, "version_changed")
    method, app_id = body.get("method", "direct"), body.get("application_id")
    if method not in ("direct", "adjust", "compose"):
        raise HTTPException(422, "method")
    if any(key in body and (type(body[key]) is not int or body[key] < 1) for key in ("application_id", "version_id")):
        raise HTTPException(422, "invalid_reference")
    if "excluded_versions" in body and (not isinstance(body["excluded_versions"], list)
                                        or not all(type(v) is int for v in body["excluded_versions"])):
        raise HTTPException(422, "invalid_reference")
    if app_id is not None:
        app = s.get(Application, app_id)
        if not app or app.job_id != job.id:
            raise HTTPException(409, "application")
    for key, limit in (("capacity", 40), ("pages", 20), ("max_bytes", 2 ** 31)):
        if key in body and (type(body[key]) is not int or not 1 <= body[key] <= limit):
            raise HTTPException(422, key)
    for key in ("locked", "excluded", "formats"):
        if key in body and (not isinstance(body[key], list) or not all(isinstance(v, str) for v in body[key])):
            raise HTTPException(422, key)
    for key in ("direction", "channel", "language", "instructions"):
        if key in body and not isinstance(body[key], str):
            raise HTTPException(422, key)
    for key in ("original", "reviewed", "complete_history"):
        if key in body and type(body[key]) is not bool:
            raise HTTPException(422, key)
    req = _requirements(job, {**body, "method": method})
    chosen_direction = _direction(s, job)
    if req.get("direction", chosen_direction) != chosen_direction:
        raise HTTPException(409, "direction")
    req["direction"] = chosen_direction
    rows = list(candidates(s, job, method))
    selection = _choice(job, rows, req)
    constraints = {"method": method, "requirements": req, "pages": body.get("pages", 1),
                   "entry": body.get("entry", ""), "instructions": str(body.get("instructions") or "")[:4000]}
    refs, reasons = [], []
    if method == "compose" and not req.get("version_id"):
        selection = {"selected": None, "reasons": ["builtin"], "alternatives": []}
    elif selection["selected"]:
        chosen = next(r for r in rows if r["version_id"] == selection["selected"])
        refs.append(_ref(chosen))
        if method == "adjust":
            if chosen["role"] == "template" or not chosen.get("can_read"):
                reasons.append("mapping")
            constraints["settings"] = _settings()
        if method == "compose":
            if body.get("entry"):
                entry = body["entry"]
                if not isinstance(entry, str) or entry not in (chosen.get("entries") or {}):
                    raise HTTPException(422, "mapping")
                chosen = {**chosen, "entry": entry, **chosen["entries"][entry]}
            mapping = chosen.get("fields") if isinstance(chosen.get("fields"), dict) else {}
            constraints["fields"] = mapping
            if chosen["format"] in {"tex", "zip"}:
                constraints.update(latex=True, entry=chosen.get("entry", ""), engine=chosen.get("engine", ""))
                if not constraints["entry"] or not mapping:
                    reasons.append("mapping")
    else:
        reasons.extend(selection["reasons"])
    constraints["selection"] = selection
    facts = fact_review.permitted(s, app_id, req) if method == "compose" or body.get("complete_history") else []
    selected = []
    if method == "compose":
        choices = [p for p in facts if p["kind"] == "project"] or facts
        locked = [p["key"] for p in choices if p["scope"] == "lock"] + body.get("locked", [])
        result = material_composition.choose(choices, f"{job.title}\n{job.jd_text or job.summary}",
                                             locked=locked, excluded=body.get("excluded", []), capacity=body.get("capacity", 3))
        reasons += result["reasons"]
        selected = result["selected"]
        material_composition.validate_claims(selected, choices)
        constraints.update(locked=locked, excluded=body.get("excluded", []), capacity=body.get("capacity", 3),
                           alternatives=result["alternatives"], projects=[p["key"] for p in selected],
                           matches={p["key"]: {"hits": p["hits"], "reason": p["reason"]} for p in selected},
                           identity=digest(identity()))
        if not identity()["name"]:
            reasons.append("identity")
        if selected and not reasons and not constraints.get("latex"):
            path = Path(s.get(MaterialVersion, refs[0]["version_id"]).storage_key) if refs else None
            try:
                material_composition.compose({**identity(), "selected": selected}, path, constraints.get("fields"))
            except ValueError as exc:
                reasons.append(str(exc))
    if body.get("complete_history"):
        constraints["complete_history"] = True
        constraints["history"] = [p["ref"] for p in _history(facts)]
        constraints["history_digest"] = _history_digest(s)
    if method != "direct":
        formats = req.get("formats") or ["pdf"]
        constraints["output_format"] = "pdf" if "pdf" in formats or constraints.get("latex") else "docx"
        for reason in output_problems(job, constraints, constraints["output_format"], 0):
            if reason not in reasons:
                reasons.append(reason)
    constraints["reasons"] = reasons
    inputs = {"job_id": job.id, "job_digest": job_revision(job), "application_id": app_id, "file_refs_json": refs,
              "fact_refs_json": [p["ref"] for p in selected], "constraints_json": constraints,
              "renderer_json": {"name": "application", "revision": VERSION}}
    key = digest(inputs)
    record = s.query(MaterialInput).filter_by(request_key=key).first()
    if record is None:
        record = MaterialInput(request_key=key, **inputs)
        s.add(record)
        s.flush()
    return record


def _history_digest(s):
    return digest([(item["key"], item["source_revision"]) for item in fact_review._snapshot(s)["items"]
                   if item["kind"] == "history" and not item.get("missing")])


def verify_input(s, job, record):
    from . import material_versions

    if not job or not record or record.job_id != job.id or record.renderer_json.get("name") != "application":
        return ["input"]
    c = record.constraints_json
    reasons = list(c["reasons"])
    if record.job_digest != job_revision(job):
        reasons.append("job")
    if c["requirements"].get("direction", "") != _direction(s, job):
        reasons.append("direction")
    if c.get("identity") and digest(identity()) != c["identity"]:
        reasons.append("identity")
    if c.get("settings") is not None and c["settings"] != _settings():
        reasons.append("settings")
    for ref in record.file_refs_json:
        v = s.get(MaterialVersion, ref["version_id"])
        doc = s.get(Document, ref["document_id"])
        if not doc or not v or not material_versions.valid(s, v.id) or v.document_id != doc.id:
            reasons.append("changed")
            continue
        row = _candidate(s, doc, v)
        if c["method"] == "compose":
            if c.get("latex") and c.get("entry") in (row.get("entries") or {}):
                row = {**row, "entry": c["entry"], **row["entries"][c["entry"]]}
            fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
            if (c["fields"] != fields or c.get("latex") and
                    (c["entry"] != row.get("entry") or c["engine"] != row.get("engine", ""))):
                reasons.append("mapping")
        # A change of default affects future choices only. Recheck the actual restrictions
        # against this job instead of treating every new permission revision as a revocation.
        if (not material_versions.grant_intact(s, v.id, ref["permission_revision"])
                or ref["sha256"] != row["sha256"] or ref["role"] != row["role"] or ref.get("kind", doc.kind) != doc.kind
                or not _choice(job, [row], c["requirements"])["selected"]):
            reasons.append("permission")
    if record.fact_refs_json or "history" in c:
        facts = fact_review.permitted(s, record.application_id, c["requirements"])
        if not all(ref in [p["ref"] for p in facts] for ref in record.fact_refs_json):
            reasons.append("evidence")
        if "history" in c and (c["history"] != [p["ref"] for p in _history(facts)]
                               or c["history_digest"] != _history_digest(s)):
            reasons.append("history")
    return reasons


def require_input(s, job, input_id):
    if not input_id:
        raise HTTPException(428, "version_required")
    record = s.get(MaterialInput, input_id)
    reasons = verify_input(s, job, record)
    if reasons:
        raise HTTPException(409, reasons[0])
    return record


def describe(s, job, record):
    c = record.constraints_json
    facts = fact_review.permitted(s, record.application_id, c["requirements"])
    by_id = {p["ref"]["id"]: p for p in facts}
    projects = [{**by_id[r["id"]], **c.get("matches", {}).get(r["project_key"], {})}
                for r in record.fact_refs_json if r["id"] in by_id]
    reasons = verify_input(s, job, record)
    return {"input_id": record.id, "revision": record.job_digest, "method": c["method"], "selection": c["selection"],
            "projects": projects, "alternatives": c.get("alternatives", []), "can_act": not reasons,
            "complete_history": c.get("complete_history", False),
            "history": material_composition.lines(_history(facts)), "reasons": reasons}


def files_for_job(s, job, input_id=None, *, channel=""):
    """No guessing by filename, replacement date or current application defaults."""
    from . import material_versions

    if not input_id:
        direction = _direction(s, job)
        req = _requirements(job, {"method": "direct", "channel": channel, "direction": direction})
        rows = list(candidates(s, job, "direct"))
        choice = _choice(job, rows, req)
        return {"document_ids": [r["document_id"] for r in rows if r["version_id"] == choice["selected"]],
                "version_ids": [choice["selected"]] if choice["selected"] else [],
                "reason": "" if choice["selected"] else choice["reasons"][0], "projects": [], "history": []}
    record = require_input(s, job, input_id)
    if channel and record.constraints_json["requirements"]["channel"] != channel:
        raise HTTPException(409, "channel")
    info = describe(s, job, record)
    if info["method"] == "direct":
        ids = [r["document_id"] for r in record.file_refs_json]
        versions = [r["version_id"] for r in record.file_refs_json]
    else:
        ids = [d.id for d in s.query(Document).filter_by(job_id=job.id, active=1, kind="tailored_resume")
               if (d.meta or {}).get("input_id") == input_id]
        rows = [material_versions.current(s, did) for did in ids]
        for v in rows:
            problems = output_problems(job, record.constraints_json, v.format, v.size_bytes, channel)
            if problems or not material_versions.sendable(s, v.id):
                return {"document_ids": [], "version_ids": [], "reason": problems[0] if problems else "permission",
                        "projects": info["projects"], "history": info["history"]}
        versions = [v.id for v in rows]
    return {"document_ids": ids, "version_ids": versions, "reason": "" if ids else "generate",
            "projects": info["projects"], "history": info["history"]}
