"""Who a letter is signed by, and the optional conventions of the applicant's Word template.

Nothing here must be filled in before a letter can be written. The name and contact line come from what the applicant
already gave: what they told the agent (a saved correction), their profile, their résumé - and a Word template's own
name lines are left as they are. The three template conventions (bold terms, links, fixed replacements) are optional.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re

from fastapi import HTTPException

from . import convert, db
from .delivery_review import digest
from .material_language import LANGUAGE
from .material_selection import PLACEHOLDER, open_docx, paragraphs, safe_link

OPTIONS = ("bold_terms", "links", "replace")
FIXED = (2, 3, 20)
BODY = (12, 14, 16, 18)
PREFS = "cover_letter.preferences"
_L = LANGUAGE["labels"]      # label words in the three document languages (templates/application/language.json)
# "<some> name[ on forms]: **Value**" anywhere in a line ("Name on forms: **A** ... Legal name: **B**")
NAMES = re.compile(r"(" + _L["person_name"] + r")\s*" + _L["colon"] + r"\s*\*\*([^*\n]{1,80})\*\*", re.I)
# "- Preferred name: Value" as the whole line
LABEL = re.compile(r"^\s*(?:[-*+]\s+)?\**(" + _L["person_name"] + r")\**\s*" + _L["colon"] + r"\s*(.{1,80})$", re.I)
NOT_A_PERSON = re.compile(r"\b(?:user|company|employer|school|file|account|business|domain|host|display|screen)\b", re.I)
# What the applicant told the agent: "Sign letters as Robin Vale", "Signature: Robin Vale"
TOLD = re.compile(r"(?:\bsign(?:ed|ing)?\b[^:\n]{0,30}?\bletters?\b[^:\n]{0,20}?\b(?:as|with)\b|\bsignature(?:\s+name)?\s*" + _L["colon"] + r")\s*[\"\u201c']?([^\"\u201d'()\n,;]{2,80})", re.I)
CONTACT = re.compile(r"^\s*(?:[-*+]\s+)?\**(?:" + _L["contact_line"] + r")\**\s*" + _L["colon"] + r"\s*(.{3,200})$", re.I)


def _rank(label: str) -> int:
    label = label.casefold().strip()
    if "on forms" in label or label.startswith(("preferred", "used", "known")):
        return 0
    if re.fullmatch(_L["plain_name"], label):
        return 1
    if label.startswith("legal"):
        return 2
    return 3


def _clean(value: str) -> str:
    value = re.sub(r"\s*\((?:agent|user|profile)[^)]*\)\s*$", "", value.replace("**", "")).strip(" .\t")
    return "" if PLACEHOLDER.search(value) or not re.search(r"\w", value) else value


def _from_profile(profile: str) -> tuple[str, str]:
    """(name, where it came from). A correction the applicant saved wins; then the best name line of the profile."""
    from . import knowledge

    told = ""
    for line in profile.splitlines():
        if m := TOLD.search(line.replace("**", "")):
            told = _clean(m.group(1)) or told      # the latest line wins
    if told:
        return told, "told"
    found = []
    for section in knowledge.split_sections(profile):
        for line in section["body"].splitlines():
            plain = line.replace("：", ":")
            pairs = [(m.group(1), m.group(2)) for m in NAMES.finditer(plain)]
            if not pairs and (m := LABEL.match(plain)):
                pairs = [(m.group(1), m.group(2))]
            for label, value in pairs:
                value = _clean(value)
                if value and not NOT_A_PERSON.search(label) and len(value.split()) <= 6:
                    found.append((_rank(label), len(found), value))
    return (min(found)[2], "profile") if found else ("", "")


def _from_resume() -> str:
    """The first line of the applicant's newest résumé, as the built-in layout of 2.2.0 signed with."""
    from . import material_selection, material_versions
    from .models import Document

    with db.session() as s:
        for d in s.query(Document).filter(Document.active == 1, Document.job_id.is_(None),
                                          Document.kind.in_(("resume_site", "resume_docx", "resume_portal"))).order_by(Document.id.desc()):
            v = material_versions.current(s, d.id)
            if not v or not v.storage_key:
                continue
            try:
                text = material_selection.read_text(Path(v.storage_key))
            except Exception:  # noqa: BLE001 - an unreadable file: the next one
                continue
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if lines:
                name = re.split(r"\s*[(|·,]", lines[0])[0].strip()
                if name and len(name.split()) <= 6 and not PLACEHOLDER.search(name):
                    return name
    return ""


def sender() -> dict:
    """The name a letter is signed with and its contact line, chosen without asking: what the applicant told the agent
    (a saved correction) -> the profile (a "name on forms" line first) -> the résumé's first line. Empty when none of
    them has one: the built-in layout then has no name line, and a Word template keeps its own."""
    from . import knowledge

    saved = db.get_setting(PREFS) or {}
    profile = knowledge.read("profile")
    told = saved.get("name") or {}
    if told.get("state") in ("accepted", "manual") and _clean(str(told.get("value") or "")):
        name, source = _clean(told["value"]), "told"      # a name the applicant set before this was automatic
    else:
        name, source = _from_profile(profile)
    if not name:
        name = _from_resume()
        source = "resume" if name else ""
    contacts = []
    for section in knowledge.split_sections(profile):
        for line in section["body"].splitlines():
            if (m := CONTACT.match(line.replace("：", ":"))) and not PLACEHOLDER.search(line):
                contacts.append(m.group(1).replace("**", "").strip())
    details = bare(contacts)
    return {"name": name, "source": source, "contact": contact_line(details), "details": details}


# --- the letterhead's contact details --------------------------------------------------------
#
# The profile is free text written by the applicant and by agents: a contact line there can carry a note for the agent
# ("(older letters misspell it - never copy that)", "(Canada)"). The letterhead prints the details themselves. The writer
# model returns them (it reads the notes as notes); what it returns is kept only when it is literally in the applicant's
# materials, and when it gives nothing the bare address, number and link are taken from the profile's contact lines.

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"\+?\(?\d[\d ().-]{6,}\d")
LINK = re.compile(r"https?://[^\s<>\"'()，。]+|\b(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/[^\s<>\"'()，。]*)?", re.I)
DATE = re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b")
FIELDS = ("email", "phone", "link")


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _phone(text: str) -> str:
    for m in PHONE.finditer(DATE.sub(" ", text)):
        value = m.group(0).strip(" .-")
        if 9 <= len(_digits(value)) <= 15:
            return value
    return ""


def _link(text: str) -> str:
    for m in LINK.finditer(EMAIL.sub(" ", text)):
        value = m.group(0).rstrip(".,;:/")
        if value and not re.fullmatch(r"[\d.]+", value):
            return value
    return ""


def bare(lines) -> dict:
    """The first e-mail address, phone number and link in these lines, each without the words around it."""
    out = {key: "" for key in FIELDS}
    for line in lines:
        text = str(line or "")
        if not out["email"] and (m := EMAIL.search(text)):
            out["email"] = m.group(0)
        if not out["phone"]:
            out["phone"] = _phone(EMAIL.sub(" ", text))
        if not out["link"]:
            out["link"] = _link(text)
    return out


def contact_line(details: dict) -> str:
    return " · ".join(dict.fromkeys(v for v in (str(details.get(k) or "").strip() for k in FIELDS) if v))


def _in(value: str, materials: str) -> bool:
    squash = lambda t: re.sub(r"\s+", "", t).casefold()  # noqa: E731
    return bool(value) and squash(value) in squash(materials)


def checked(proposed, materials: str, fallback: dict) -> tuple[dict, list[str]]:
    """The letterhead's contact details: what the writer returned, each kept only when it is the bare detail (an
    address, a number, a link - no words around it) and literally in the applicant's materials; the profile's own
    details when the writer returned none at all. Returns (details, what was not taken, for the record)."""
    proposed = proposed if isinstance(proposed, dict) else {}
    given = {k: str(proposed.get(k) or "").strip() for k in FIELDS}
    if not any(given.values()):
        return dict(fallback), []
    out, dropped = {}, []
    phones = {_digits(m.group(0)) for m in PHONE.finditer(DATE.sub(" ", materials))}
    for key, value in given.items():
        if not value:
            out[key] = ""
            continue
        if key == "email":
            ok = bool(EMAIL.fullmatch(value)) and _in(value, materials)
        elif key == "phone":
            ok = bool(re.fullmatch(r"\+?[\d ().-]{7,24}", value)) and 9 <= len(_digits(value)) <= 15 and (
                _in(value, materials) or any(p.endswith(_digits(value)) or _digits(value).endswith(p) for p in phones if len(p) >= 9))
        else:
            core = re.sub(r"^https?://", "", value, flags=re.I).rstrip("/")
            ok = " " not in value and bool(LINK.fullmatch(value)) and _in(core, materials)
        out[key] = value if ok else fallback.get(key, "")
        if not ok:
            dropped.append(key)
    return out, dropped


def _suggestions(s, settings, template):
    """Optional conventions the template could use: its own links, the applicant's links, a fixed text to correct."""
    from . import fact_review, knowledge

    result = {field: [] for field in OPTIONS}

    def add(field, value, origin, excerpt):
        if value == "" or value is None:
            return
        proof = digest([field, value, origin, excerpt, template["template"]])
        if not any(row["proof"] == proof for row in result[field]):
            result[field].append({"source": origin, "value": value, "excerpt": excerpt, "proof": proof})

    profile = knowledge.read("profile")
    for item in fact_review.usable(s, readonly=True):
        if item["title"] and item["source_kind"] == "profile":
            add("bold_terms", item["title"], "experience", item["title"])
    for link in template["links"]:
        add("links", link, "template", link["text"])
    for line in profile.splitlines():
        m = CONTACT.match(line.replace("：", ":"))
        if not m or PLACEHOLDER.search(line):
            continue
        value = m.group(1).replace("**", "").strip()
        if re.fullmatch(r"[\w-]+(?:\.[\w-]+)+(?:/\S*)?", value) and "@" not in value:
            value = "https://" + value        # ("github.com/someone": the address they mean)
        url = value if safe_link(value) else "mailto:" + value
        if safe_link(url) and (url.startswith("mailto:") and "@" in value or not url.startswith("mailto:")):
            add("links", {"text": value, "url": url}, "profile", line.strip())
            if url.startswith("mailto:"):
                for old in re.findall(r"[\w.+-]+@[\w.-]+\.\w+", template["fields"].get(3, "")):
                    if old != value:
                        add("replace", {"find": old, "with": value, "template": template["template"]}, "profile", line.strip())
    return result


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
    stored = settings.get(PREFS) or {}
    saved = {key: stored[key] for key in OPTIONS if key in stored}
    for key in OPTIONS:
        value = settings.get("cover_letter." + key)
        if value:
            saved.setdefault(key, {"state": "manual", "value": value})
    signed = sender()
    with db.session() as s:
        latest = s.query(PreferenceRevision).filter_by(scope="letter").order_by(PreferenceRevision.revision.desc()).first()
        previous = {k: v for k, v in (latest.values_json["previous"] if latest else {}).items() if k in OPTIONS}
        out.update(suggestions=_suggestions(s, settings, out), saved=saved, previous=previous)
    # Read-only: who the letter is signed as, and where that came from. Changing it is a word to the agent.
    out["signature"] = {"name": signed["name"], "source": signed["source"]}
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
        if value != [proposal["value"]]:
            raise HTTPException(422, "preference")
        return {**proposal, "value": value, "state": state}
    if state == "empty":
        return {"state": state, "value": []}
    if state != "manual":
        raise HTTPException(422, "preference")
    return {"state": state, "value": value}


def save_settings(settings):
    """Consume the optional template conventions together, leaving unrelated settings for the normal handler."""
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
        kept = stored.get(PREFS) if isinstance(stored.get(PREFS), dict) else {}
        if not isinstance(incoming, dict):
            raise HTTPException(422, "preference")
        # Preferences saved before the upgrade hold fields this page no longer edits (the signature name among them).
        # The page sends the stored preferences back as they are: those are not a change, and are left out here. Only
        # setting one of them to something else is refused - it is not a setting any more.
        if any(k not in OPTIONS and v != kept.get(k) for k, v in incoming.items()):
            raise HTTPException(422, "preference")
        incoming = {k: v for k, v in incoming.items() if k in OPTIONS}
        before = current["saved"]
        saved, previous = dict(before), dict(current["previous"])
        for field in OPTIONS:
            row = incoming.get(field)
            if field in incoming and row != before.get(field):
                saved[field] = _preference(field, row, current)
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
        # A signature name the applicant set before signing became automatic is still what sender() signs with: it
        # stays with the preferences. The other fields of that time are no longer read and are dropped.
        stays = {"name": kept["name"]} if "name" in kept else {}
        for key, value in {PREFS: {**stays, **saved}, **options}.items():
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
    settings = db.all_settings()
    pairs = settings.get("cover_letter.replace")
    if isinstance(pairs, list):
        # A correction saved for another template is not this one's. One saved before corrections were tied to a
        # template (2.2.0: "fix this typo in my letters") is the applicant's for every letter, as it was then - it
        # must not cost them their own layout.
        settings = {**settings, "cover_letter.replace": [
            {**p, "template": fingerprint} if isinstance(p, dict) and not p.get("template") else p
            for p in pairs if not (isinstance(p, dict) and p.get("template") and p["template"] != fingerprint)]}
    options = _options(settings, fingerprint)
    fields = {**_source(template), **dict(zip(BODY, body))}
    return {**options, "template": fingerprint, "hits": hits(fields, options)}


def verify_word(template, rendered, options, body):
    """Inspect the saved file, independently of the result of Word's Find/Replace calls. The template's own lines
    (its name lines among them) are the applicant's and are not checked against anything."""
    from collections import Counter

    source, doc = _source(template), open_docx(rendered)
    if len(doc.paragraphs) < 21:
        raise ValueError("layout")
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
