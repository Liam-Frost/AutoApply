"""The applicant's saved experience, item by item, and the exclusions they set.

Everything the applicant saved (profile, stories, résumés) is the agent's to use. A choice recorded here can only
take an item out ("exclude"); nothing has to be granted first. Explicit grants ("applications", "once", "lock") are
still recorded and returned by ``permitted`` for the callers that pin exactly what an approval rested on."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re

from fastapi import HTTPException

from . import db, knowledge, material_selection
from .delivery_review import digest
from .models import Application, CandidateStory, Document, FactRevision, MaterialVersion, now

SENSITIVE = re.compile(r"\b(?:visa|sponsor(?:ship)?|citizenship|salary|compensation|demographic|gender|consent|"
                       r"password|api[_ -]?key|authorization|ethnicity|disability|secret|passport|work permit|"
                       r"salaire|citoyennet[eé]|permis de travail|passeport|mot de passe)\b|"
                       r"\u7b7e\u8bc1|\u62a4\u7167|\u85aa\u8d44|\u85aa\u916c|\u5de5\u4f5c\u8bb8\u53ef|\u5bc6\u7801", re.I)
SECTION = re.compile(r"^(?:[\w-]+ )?(?:experience|employment|projects?|projets?|expériences?|work history|"
                     r"\u9879\u76ee(?:\u7ecf\u5386)?|\u5de5\u4f5c\u7ecf\u5386)$", re.I)
SKIP = re.compile(r"(?:^|\s)(?:TODO|TBD|example only|sample project|lorem ipsum)\b", re.I)


def _parts(text):
    """Group Markdown projects and simple résumé headings. Do not guess ownership across sections."""
    label = kind = ""
    lines = []
    for lineno, raw in enumerate([*text.splitlines(), "## "], 1):
        line = raw.strip()
        if line.startswith("## ") or raw == "## ":
            if label and lines:
                yield kind, label, lines
            heading = line.lstrip("# ").strip()
            kind = ("project" if re.search(r"proj|\u9879\u76ee", heading, re.I) else "history") if SECTION.fullmatch(heading) else ""
            label, lines = "", []
        elif kind and line and not SKIP.search(line):
            bullet = re.match(r"^[-+*•▪]\s+(.+)$", line)
            if not bullet or line.startswith("### "):
                if label and lines:
                    yield kind, label, lines
                label, lines = line.strip("# *"), []
            elif label:
                lines.append([lineno, bullet[1]])
            else:
                title, sep, body = bullet[1].partition(": ")
                yield kind, title if sep else "", [[lineno, body if sep else title]]


def _item(source, ref, kind, title, lines, revision=None):
    bullets = [line for _, line in lines]
    if not bullets or any(material_selection.PLACEHOLDER.search(t) for t in [title, *bullets]):
        return None
    identity = (title or bullets[0]).strip().casefold()
    key = digest([source, ref, identity])
    return {"key": key, "group": digest(identity), "title": title, "bullets": bullets, "kind": kind,
            "source_kind": source, "source_ref": str(ref), "ranges": [n for n, _ in lines],
            "source_revision": digest([kind, title, bullets, revision])}


def _sources(s, *, readonly=False):
    for kind, title, lines in _parts(knowledge.read("profile")):
        yield _item("profile", "profile", kind, title, lines)
    for sec in knowledge.split_sections(knowledge.stories()):
        if sec["title"] != "preamble":
            lines = [[i, line] for i, line in enumerate(sec["body"].splitlines(), 1) if line.strip()]
            yield _item("stories", sec["title"], "project", sec["title"], lines)
    for row in s.query(CandidateStory).filter(CandidateStory.confirmed_at.isnot(None), CandidateStory.reusable.is_(True)):
        lines = [[field, getattr(row, field)] for field in ("situation", "task", "action", "result")]
        yield _item("story", row.id, "project", row.title, lines, row.revision)
    from . import material_versions

    for doc in s.query(Document).filter(Document.active == 1, Document.job_id.is_(None),
                                        Document.kind.in_(material_selection.RESUMES | {"source"})):
        v = (s.query(MaterialVersion).filter_by(document_id=doc.id).order_by(MaterialVersion.revision.desc()).first()
             if readonly else material_versions.current(s, doc.id))
        if not v or not material_versions.valid(s, v.id):
            continue
        permission = material_versions.permission(s, v.id)
        if (not material_versions.permitted(s, v.id) or not set(permission.roles_json) & {"finished", "source"}
                or not v.capabilities_json.get("can_read")
                or "placeholder" in v.capabilities_json.get("reasons", [])):
            continue
        try:
            path = Path(v.storage_key)
            if v.format.lstrip(".") == "docx":
                from . import tailor

                for section in tailor.parse(str(path))["sections"]:
                    if SECTION.fullmatch(section["name"]):
                        kind = "project" if re.search(r"proj|\u9879\u76ee", section["name"], re.I) else "history"
                        for entry in section["entries"]:
                            yield _item("document", v.id, kind, entry["title"],
                                        [[b["id"], b["text"]] for b in entry["bullets"]], v.sha256)
            else:
                text = material_selection.read_text(path)
                md = "\n".join("## " + ln if SECTION.fullmatch(ln.strip()) else ln for ln in text.splitlines())
                for kind, title, lines in _parts(md):
                    yield _item("document", v.id, kind, title, lines, v.sha256)
        except (ValueError, OSError, KeyError):
            continue


def _latest(s):
    return {f.fact_key: f for f in s.query(FactRevision).order_by(FactRevision.id)}


def _snapshot(s, *, readonly=False):
    records = _latest(s)
    groups, copies = defaultdict(set), defaultdict(int)
    rows = [row for row in _sources(s, readonly=readonly) if row]
    for row in rows:
        groups[row["group"]].add(digest(row["bullets"]))
        copies[row["key"]] += 1
    excluded = {f.evidence_json.get("group") for f in records.values()
                if not f.revoked_at and f.permitted_scope == "exclude" and f.evidence_json}
    for row in rows:
        prior = records.get(row["key"])
        current = prior and not prior.revoked_at and prior.source_digest == row["source_revision"]
        row.update(conflict=len(groups[row["group"]]) > 1, ambiguous=copies[row["key"]] > 1, excluded=row["group"] in excluded,
                   scope=prior.permitted_scope if current else "", application_id=prior.application_id if current else None,
                   revision=prior.revision if prior else 0)
    for key, prior in records.items():
        if not copies[key] and not prior.revoked_at:
            rows.append({**prior.evidence_json, "key": key, "revision": prior.revision, "scope": prior.permitted_scope,
                         "source_revision": prior.source_digest, "missing": True})
    return {"items": rows, "revision": digest(rows)}


def snapshot():
    with db.session() as s:
        return _snapshot(s)


def review(s, body):
    items = body.get("items")
    if not isinstance(items, list) or not items or any(not isinstance(item, dict) for item in items):
        raise HTTPException(422, "items")
    if not body.get("expected_revision") or any(not item.get("source_revision") or "revision" not in item for item in items):
        raise HTTPException(428, "version_required")
    snap = _snapshot(s)
    if body["expected_revision"] != snap["revision"]:
        raise HTTPException(409, "version_changed")
    rows, records = {row["key"]: row for row in snap["items"]}, _latest(s)
    keys = set()
    for item in items:
        key, scope = item.get("key"), item.get("scope")
        if not isinstance(key, str) or type(item.get("revision")) is not int:
            raise HTTPException(422, "items")
        row = rows.get(key)
        if (not row or item["revision"] != row["revision"] or item["source_revision"] != row["source_revision"]
                or key in keys or (scope != "revoke" and (row.get("missing") or row.get("ambiguous")))):
            raise HTTPException(409, "version_changed")
        keys.add(key)
        if scope not in ("applications", "once", "exclude", "lock", "revoke"):
            raise HTTPException(422, "scope")
        app_id = item.get("application_id") if scope == "once" else None
        if scope == "once" and (type(app_id) is not int or not s.get(Application, app_id)):
            raise HTTPException(422, "application")
        prior = records.get(key)
        if prior and not prior.revoked_at:
            if prior.source_digest == row["source_revision"] and prior.permitted_scope == scope and prior.application_id == app_id:
                continue
            prior.revoked_at = now()
        if scope == "revoke":
            continue
        evidence = {k: row[k] for k in ("kind", "title", "bullets", "ranges", "source_kind", "source_ref", "group")}
        s.add(FactRevision(fact_key=key, revision=row["revision"] + 1, project_key=key, source_kind=row["source_kind"],
                           source_ref=row["source_ref"], source_digest=row["source_revision"], evidence_json=evidence,
                           permitted_scope=scope, application_id=app_id, confirmed_at=now()))
    s.flush()
    return _snapshot(s)


def permitted(s, application_id=None, requirements=None, *, readonly=False):
    """Return only exact, current evidence. Conflicting confirmed variants are not blended."""
    records = _latest(s)
    result = {}
    for row in _snapshot(s, readonly=readonly)["items"]:
        if row.get("missing") or row.get("ambiguous") or row["scope"] in ("", "exclude"):
            continue
        f = records[row["key"]]
        if not f.confirmed_at or f.revoked_at or f.permitted_scope not in {"once", "lock", "applications"}:
            continue
        if f.permitted_scope == "once" and (not application_id or application_id != f.application_id):
            continue
        if f.source_kind == "document":
            from . import material_versions

            perm = material_versions.permission(s, int(f.source_ref))
            if material_selection.scope_problem(perm.allowed_for_json, requirements or {}):
                continue
        group = row["group"]
        if group in result:
            prior = result[group]
            if not prior or prior["bullets"] != row["bullets"]:
                result[group] = None
                continue
            if row["scope"] != "lock":
                continue
        result[group] = {**row, "ref": {"id": f.id, "fact_key": f.fact_key, "revision": f.revision, "project_key": f.project_key}}
    return [p for p in result.values() if p]


def _excluded(s):
    """The items the applicant took out, by identity: a new wording of an excluded project stays out."""
    return {f.evidence_json.get("group") for f in _latest(s).values()
            if not f.revoked_at and f.permitted_scope == "exclude" and f.evidence_json}


def _scoped_out(s, row, requirements):
    """A file the applicant limited to some channels or directions lends its experience only there."""
    if row["source_kind"] != "document":
        return False
    from . import material_versions

    perm = material_versions.permission(s, int(row["source_ref"]))
    return bool(perm and material_selection.scope_problem(perm.allowed_for_json, requirements or {}))


def usable(s, application_id=None, requirements=None, *, readonly=False, snap=None):
    """Every saved item the applicant did not exclude, each with a reference to what it rests on. Two wordings of one
    project are both kept; only identical copies are given once."""
    records, excluded = _latest(s), _excluded(s)
    snap = snap or _snapshot(s, readonly=readonly)
    out, seen = [], set()
    for row in snap["items"]:
        if row.get("missing") or row["key"] in seen or row["group"] in excluded or _scoped_out(s, row, requirements):
            continue
        seen.add((row["group"], tuple(row["bullets"])))
        seen.add(row["key"])
        f = records.get(row["key"])
        if (f and not f.revoked_at and f.source_digest == row["source_revision"]
                and f.permitted_scope in {"applications", "once", "lock"}):
            ref = {"id": f.id, "fact_key": f.fact_key, "revision": f.revision, "project_key": f.project_key}
        else:
            ref = {"id": None, "fact_key": row["key"], "revision": 0, "project_key": row["key"]}
        out.append({**row, "ref": {**ref, "source_kind": row["source_kind"], "source_ref": row["source_ref"],
                                   "source_revision": row["source_revision"]}})
    unique = {}
    for row in out:
        unique.setdefault((row["group"], tuple(row["bullets"])), row)
    return list(unique.values())


def application_context(s, application_id, requirements, *, used=None):
    """The applicant's whole profile and stories as they saved them, every section whatever its title, plus the
    experience their résumés list. Only what the applicant excluded is left out; nothing needs a grant first."""
    snap = _snapshot(s)
    excluded = _excluded(s)
    gone = {line.strip().casefold() for row in snap["items"] if row["group"] in excluded and row["source_kind"] == "profile"
            for line in [row["title"], *row["bullets"]] if line}

    def kept(line):
        text = re.sub(r"^\s*(?:#+|[-+*\u2022\u25aa]|\d+[.)])\s*", "", line).strip().strip("*").strip().casefold()
        return not text or text not in gone

    profile = "\n".join(line for line in knowledge.read("profile").splitlines() if kept(line)).strip()
    stories = [sec for sec in knowledge.split_sections(knowledge.stories())
               if sec["title"] == "preamble" or digest(sec["title"].strip().casefold()) not in excluded]
    story_text = knowledge.join_sections(stories).strip()
    resume, extra = [], []
    for item in usable(s, application_id, requirements, snap=snap):
        if used is not None:
            used.append(item["ref"])
        block = "\n".join([*([f"### {item['title']}"] if item["title"] else []), *["- " + line for line in item["bullets"]]])
        if item["source_kind"] == "document":
            resume.append(block)
        elif item["source_kind"] == "story":
            extra.append(block)
    if resume:
        profile = (profile + "\n\n## Experience listed in the résumé\n\n" + "\n\n".join(resume)).strip()
    return profile, "\n\n".join(filter(None, [story_text, *extra]))
