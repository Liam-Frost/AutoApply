"""Validate settings against the current template. Preview exactly the ranges Word may edit."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re

from fastapi import HTTPException

from . import convert, db
from .material_language import LANGUAGE
from .delivery_review import digest
from .material_selection import PLACEHOLDER, open_docx, paragraphs, safe_link

OPTIONS = ("bold_terms", "links", "replace")
FIXED = (2, 3, 20)
BODY = (12, 14, 16, 18)
PREFS = "cover_letter.preferences"
FIELDS = ("name", "contact", "major", "portfolio", "direction", "regions", "language", "pages", "writing")
# "<some> name[ on forms]: **Value**" anywhere in a line of the identity section
NAMES = re.compile(r"((?:[A-Za-z][A-Za-z-]* ){0,2}name(?: on forms)?)\s*:\s*\*\*([^*\n]{1,80})\*\*", re.I)


def _suggestions(s, settings, template):
    """Only labelled fields from an applicant-saved profile qualify. Login mail has a distinct source."""
    from . import knowledge, persona, fact_review
    from .models import ProfileVersion

    result = {field: [] for field in (*FIELDS, *OPTIONS)}

    def add(field, value, origin, excerpt):
        if value == "" or value is None:
            return
        proof = digest([field, value, origin, excerpt, template["template"] if field in OPTIONS else ""])
        if not any(row["proof"] == proof or (field == "name" and row["value"] == value) for row in result[field]):
            result[field].append({"source": origin, "value": value, "excerpt": excerpt, "proof": proof})

    profile = knowledge.read("profile")
    latest = s.query(ProfileVersion).filter_by(doc="profile").order_by(ProfileVersion.id.desc()).first()
    if latest and latest.source == "user" and latest.content == profile:
        keys = LANGUAGE["labels"]
        for section in knowledge.split_sections(profile):
            if section["title"].casefold() not in LANGUAGE["sections"]:
                continue
            for line in section["body"].splitlines():
                label, _, value = line.lstrip("-* ").replace("**", "").replace("：", ":").partition(":")
                value = value.strip()
                if not fact_review.SENSITIVE.search(line) and not PLACEHOLDER.search(line):
                    # One line may give several names, each for its own use ("Name on forms: **A** ... Legal name:
                    # **B** ..."). Each is offered with the words it stands in; the applicant picks, nothing is chosen.
                    for found in NAMES.finditer(line.replace("：", ":")):
                        add("name", found.group(2).strip(), "profile", f"{found.group(1).strip()}: {found.group(2).strip()}")
                if not value or len(value) > 500 or fact_review.SENSITIVE.search(line) or PLACEHOLDER.search(line):
                    continue
                for field, pattern in keys.items():
                    if re.fullmatch(pattern, label.strip(), re.I):
                        if field == "portfolio" and (not safe_link(value) or value.casefold().startswith("mailto:")):
                            continue
                        add(field, value, "profile", line)
        grants = fact_review._latest(s)
        for kind, title, lines in fact_review._parts(profile):
            item = fact_review._item("profile", "profile", kind, title, lines)
            grant = grants.get(item["key"]) if item else None
            if (title and grant and grant.confirmed_at and not grant.revoked_at and grant.permitted_scope in ("applications", "lock")
                    and grant.source_digest == item["source_revision"]):
                add("bold_terms", title, "experience", title)
    mail = settings.get("account.email")
    if isinstance(mail, str) and safe_link("mailto:" + mail):
        add("contact", mail, "account", mail)
    p = settings.get("persona") or {}
    if p:
        targets = ", ".join(p.get("targets") or [p.get("field") or ""])
        add("direction", targets, "search", targets)
        regions = ", ".join(p.get("countries") or [])
        add("regions", regions, "search", regions)
        if p.get("stage") in persona.STAGES:
            add("pages", str(persona.template(p)["tailor.target_pages"]), "stage", p["stage"])
        add("writing", persona.writing_guide(p), "search", " / ".join(filter(None, [p.get("stage"), p.get("field")])))
    language = settings.get("ui.lang")
    add("language", language, "interface", language)
    for link in template["links"]:
        add("links", link, "template", link["text"])
    for row in [*result["contact"], *result["portfolio"]]:
        if row["source"] != "profile":
            continue
        value = row["value"]
        url = value if safe_link(value) else "mailto:" + value
        if safe_link(url):
            add("links", {"text": value, "url": url}, "profile", row["excerpt"])
        if url.startswith("mailto:") and safe_link(url):
            for old in re.findall(r"[\w.+-]+@[\w.-]+\.\w+", template["fields"].get(3, "")):
                if old != value:
                    add("replace", {"find": old, "with": value, "template": template["template"]}, "profile", row["excerpt"])
    return result


def sender():
    from .material_plans import identity

    profile, saved = identity(), db.get_setting(PREFS) or {}

    def value(key):
        row = saved.get(key) or {}
        return row.get("value", "") if row.get("state") in ("accepted", "manual", "empty") else profile.get(key, "")

    return {"name": value("name"), "contact": " · ".join(dict.fromkeys(filter(None, [value("contact"), value("portfolio")])))}


def writing():
    saved = db.get_setting(PREFS) or {}
    return {key: saved[key]["value"] for key in ("major", "direction", "regions", "language", "writing")
            if saved.get(key, {}).get("state") in ("accepted", "manual")}


def _options(settings, template):
    result = {}
    for key in OPTIONS:
        value = settings.get("cover_letter." + key) or []
        if not isinstance(value, list):
            raise ValueError("format")
        seen = set()
        for pair in value:
            if key == "bold_terms":
                needle = pair
            else:
                k, v = ("text", "url") if key == "links" else ("find", "with")
                if not isinstance(pair, dict) or not isinstance(pair.get(v), str) or not pair[v].strip():
                    raise ValueError("pair")
                if key == "links" and not safe_link(pair[v]):
                    raise ValueError("unsafe_link")
                if key == "replace" and (not template or pair.get("template") != template):
                    raise ValueError("template")
                needle = pair.get(k)
            if (not isinstance(needle, str) or not needle.strip() or len(needle) > 180
                    or needle in seen or any(c in needle for c in "\n\r^")):
                raise ValueError("pair")
            seen.add(needle)
        result[key] = value
    return result


def hits(paragraphs, options):
    """Literal, case-sensitive, non-overlapping matches, exactly as in gen_cover_letters.ps1."""
    changes = []
    for key in OPTIONS:
        for pair in options[key]:
            find = pair if key == "bold_terms" else pair["text" if key == "links" else "find"]
            for index in (FIXED if key == "replace" else BODY):
                text = paragraphs.get(index, "")
                start = text.find(find)
                while start >= 0:
                    changes.append({"key": key, "paragraph": index, "start": start, "find": find,
                                    "value": pair.get("url", pair.get("with")) if isinstance(pair, dict) else find})
                    if key == "bold_terms":
                        break
                    start = text.find(find, start + len(find))
    return changes


def _source(template):
    doc = open_docx(template)
    return {i: p.text for i, p in enumerate(doc.paragraphs, 1) if i in (*FIXED, *BODY)}


def preview():
    from . import materials
    from .models import PreferenceRevision

    word = convert.available()["word"]
    settings = db.all_settings()
    out = {"layout": "builtin", "word": word, "template": "", "fields": {}, "links": [], "hits": []}
    try:
        template = materials._template()
        if template and template.suffix.lower() in {".tex", ".zip"}:
            out.update(layout="latex", template=sha256(template.read_bytes()).hexdigest())
        elif template:
            out.update(layout="word" if word else "no_word", template=sha256(Path(template).read_bytes()).hexdigest(),
                       fields=_source(template))
            doc = open_docx(template)
            out["links"] = [{"text": link.text, "url": link.address} for p in doc.paragraphs
                            for link in p.hyperlinks if link.address and safe_link(link.address)]
        if out["layout"] == "word":
            options = _options(settings, out["template"])
            out["hits"] = hits(out["fields"], options)
    except (ValueError, OSError, RuntimeError):
        out["review"] = True
        if not out["template"]:
            out["layout"] = "invalid"
    saved = dict(settings.get(PREFS) or {})
    for key in OPTIONS:
        value = settings.get("cover_letter." + key)
        if value:
            saved.setdefault(key, {"state": "manual", "value": value})
    pages = str(settings.get("tailor.target_pages", 0))
    if (pages != "0" or "pages" in saved) and (saved.get("pages", {}).get("value") or "0") != pages:
        saved["pages"] = {"state": "manual", "value": pages}
    with db.session() as s:
        latest = s.query(PreferenceRevision).filter_by(scope="letter").order_by(PreferenceRevision.revision.desc()).first()
        out.update(suggestions=_suggestions(s, settings, out), saved=saved, previous=latest.values_json["previous"] if latest else {})
    out["digest"] = digest([out["template"], out["layout"], out["fields"], saved, out["suggestions"],
                            [settings.get("cover_letter." + key) for key in OPTIONS]])
    return out


def validate_settings(settings, current=None):
    """Consume a version witness. Only the server associates replacements with a template."""
    seen = settings.pop("letter_preview", None)
    if not any(key.startswith("cover_letter.") for key in settings):
        return
    current = current or preview()
    if not isinstance(seen, dict) or not seen.get("digest"):
        raise HTTPException(428, "version_required")
    if seen["digest"] != current["digest"] or seen.get("template") != current["template"]:
        raise HTTPException(409, "version_changed")
    if not any("cover_letter." + k in settings for k in OPTIONS):
        return []
    for key in OPTIONS:
        value = settings.get("cover_letter." + key)
        if value and current["layout"] != "word":
            raise HTTPException(409, "template")
    if "cover_letter.replace" in settings:
        pairs = settings["cover_letter.replace"]
        if not isinstance(pairs, list) or any(not isinstance(p, dict) for p in pairs):
            raise HTTPException(422, "pair")
        if any(pair.get("template") and pair["template"] != current["template"] for pair in pairs):
            raise HTTPException(409, "template")
        settings["cover_letter.replace"] = [{**pair, "template": current["template"]} for pair in pairs]
    try:
        options = _options({**db.all_settings(), **settings}, current["template"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    matches = hits(current["fields"], options)
    for pair in options["replace"]:
        if (not any(m["key"] == "replace" and m["find"] == pair["find"] for m in matches)
                or any(ch in pair["with"] for ch in "\n\r^")
                or any(other["find"] in pair["with"] for other in options["replace"])):
            raise HTTPException(422, "replacement")
    return matches


def _preference(key, row, current):
    if not isinstance(row, dict):
        raise HTTPException(422, "preference")
    if row.get("restore"):
        if key not in current["previous"]:
            raise HTTPException(409, "version_changed")
        return current["previous"][key]
    proposal = next((r for r in current["suggestions"][key] if r["proof"] == row.get("proof")), None)
    state, value = row.get("state"), row.get("value")
    if state == "decline":
        if not proposal:
            raise HTTPException(409, "version_changed")
        before = current["saved"].get(key, {"state": "unset"})
        return {**before, "dismissed": list(dict.fromkeys([*before.get("dismissed", []), proposal["proof"]]))}
    if state == "accepted":
        if not proposal:
            raise HTTPException(409, "version_changed")
        expected = [proposal["value"]] if key in OPTIONS else proposal["value"]
        if value != expected:
            raise HTTPException(422, "preference")
        return {**proposal, "value": value, "state": state}
    if state == "empty":
        return {"state": state, "value": [] if key in OPTIONS else ""}
    if state != "manual":
        raise HTTPException(422, "preference")
    if key not in OPTIONS:
        if not isinstance(value, str) or not value.strip() or len(value) > 500 or any(c in value for c in "\r\n\x00"):
            raise HTTPException(422, "preference")
        value = value.strip()
        if key == "portfolio" and re.fullmatch(r"[\w-]+(?:\.[\w-]+)+(?:/\S*)?", value):
            value = "https://" + value        # ("github.com/someone": the address they mean)
        if key == "portfolio" and (not safe_link(value) or value.lower().startswith("mailto:")):
            raise HTTPException(422, "unsafe_link")
        if key == "pages" and not re.fullmatch("[0-5]", value):
            raise HTTPException(422, "preference")
    return {"state": state, "value": value}


def save_settings(settings):
    """Consume the letter settings together, leaving unrelated settings for the normal handler."""
    keys = [k for k in settings if k.startswith("cover_letter.")]
    seen = settings.pop("letter_preview", None)
    if not keys:
        return
    from . import delivery_review, onboarding_fields
    from .models import PreferenceRevision

    if any(k not in [PREFS, *("cover_letter." + opt for opt in OPTIONS)] for k in keys):
        raise HTTPException(400, "unknown_setting")
    with db.session() as s:
        delivery_review.writer(s)
        stored = db.all_settings()
        patch = {k: settings.pop(k) for k in keys}
        if all(v == stored.get(k) for k, v in patch.items()):
            return
        current = preview()
        patch["letter_preview"] = seen
        validate_settings(patch, current)
        incoming = patch.get(PREFS, {})
        if not isinstance(incoming, dict) or set(incoming) - set(FIELDS + OPTIONS):
            raise HTTPException(422, "preference")
        before = current["saved"]
        saved, previous = dict(before), dict(current["previous"])
        for field in (*FIELDS, *OPTIONS):
            row = incoming.get(field)
            if field in incoming and row != before.get(field):
                saved[field] = _preference(field, row, current)
            if field in OPTIONS:
                key = "cover_letter." + field
                if key in patch and patch[key] != stored.get(key):
                    if row == before.get(field) or field not in incoming:
                        saved[field] = {"state": "manual" if patch[key] else "empty", "value": patch[key]}
                    elif saved[field].get("state") == "manual":
                        # Replacement pairs receive a server-bound template digest during validation.
                        saved[field]["value"] = patch[key]
                    elif saved[field].get("value") != patch[key]:
                        raise HTTPException(422, "preference")
            if saved.get(field) != before.get(field):
                previous[field] = before.get(field, {"state": "unset"})
        if saved == before:
            return
        options = {"cover_letter." + field: saved[field].get("value", []) for field in OPTIONS
                   if saved.get(field) != before.get(field)}
        if options:
            options["letter_preview"] = seen
            validate_settings(options, current)
            for key, value in options.items():
                saved[key.removeprefix("cover_letter.")]["value"] = value
        if saved.get("pages") != before.get("pages"):
            pages = int(saved["pages"].get("value") or 0)
            if settings.pop("tailor.target_pages", pages) != pages:
                raise HTTPException(409, "version_changed")
            onboarding_fields._write(s, "tailor.target_pages", pages)
        for key, value in {PREFS: saved, **options}.items():
            onboarding_fields._write(s, key, value)
        prior = s.query(PreferenceRevision).filter_by(scope="letter").order_by(PreferenceRevision.revision.desc()).first()
        s.add(PreferenceRevision(scope="letter", revision=prior.revision + 1 if prior else 1,
                                 values_json={"saved": saved, "previous": previous},
                                 origins_json={k: v.get("source", v["state"]) for k, v in saved.items()},
                                 previous_id=prior.id if prior else None))


def prepare(template, body):
    if not convert.available()["word"]:
        raise convert.NoConverter("no_word")
    fingerprint = sha256(Path(template).read_bytes()).hexdigest()
    options = _options(db.all_settings(), fingerprint)
    fields = {**_source(template), **dict(zip(BODY, body))}
    return {**options, "template": fingerprint, "hits": hits(fields, options)}


def verify_word(template, rendered, options, body, name):
    """Inspect the saved file, independently of the result of Word's Find/Replace calls."""
    from collections import Counter

    source, doc = _source(template), open_docx(rendered)
    if len(doc.paragraphs) < 21 or any(doc.paragraphs[i].text.strip() != name for i in (0, 20)):
        raise ValueError("identity")
    if any(PLACEHOLDER.search(text) for _, _, text in paragraphs(doc)):
        raise ValueError("placeholder")
    for line in FIXED:
        expected = source[line]
        for pair in options["replace"]:
            expected = expected.replace(pair["find"], pair["with"])
        if doc.paragraphs[line - 1].text != expected:
            raise ValueError("replacement")
    for line, expected in zip(BODY, body):
        paragraph = doc.paragraphs[line - 1]
        if paragraph.text != expected:
            raise ValueError("missing_text")
        links = Counter((link.text, link.address) for link in paragraph.hyperlinks)
        wanted = Counter((hit["find"], hit["value"]) for hit in options["hits"]
                         if hit["key"] == "links" and hit["paragraph"] == line)
        if links != wanted:
            raise ValueError("unsafe_link")
