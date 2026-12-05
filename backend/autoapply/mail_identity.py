"""Employer and job-title identities used to place recruiting email."""
from __future__ import annotations

import re
import unicodedata

_ARTICLES = {"the", "a", "an"}
_CONNECTORS = _ARTICLES | {"and", "of", "for", "de", "du", "des", "et", "la", "le"}
_LEGAL = {"inc", "ltd", "limited", "corp", "corporation", "co", "company", "llc", "llp", "plc", "gmbh", "ag", "sa"}
_UNITS = {"administration", "centre", "center", "department", "division", "engineering", "faculty", "finance", "hr", "human",
          "information", "it", "lab", "laboratory", "legal", "operations", "recruitment", "research", "school", "services", "team", "unit"}
_SEASONS = {"winter": "winter", "spring": "spring", "summer": "summer", "fall": "fall", "autumn": "fall"}
_TERM = re.compile(r"\b(winter|spring|summer|fall|autumn)[\s/-]+(20\d{2})\b", re.I)
_SUBJECT_START = re.compile(r"^(?:(?:re|fw|fwd):\s*)*(?:(?:your (?:recent )?(?:job )?application|interview (?:invite|invitation)) for\s+)?", re.I)
_SUBJECT_END = re.compile(r"\s+[–—-]\s+(?:interview (?:invite|invitation|request)|(?:job )?application (?:update|confirmation|received))\b.*$", re.I)


def _tokens(text: str) -> tuple[str, ...]:
    folded = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return tuple(re.findall(r"[^\W_]+", folded))


def _company_tokens(name: str) -> tuple[str, ...]:
    words = _tokens(re.sub(r"\b(?:[a-zA-Z]\.){2,}[a-zA-Z]?\b\.?", lambda m: m[0].replace(".", ""), name or ""))
    while words and words[-1] in _LEGAL:
        words = words[:-1]
    return tuple(w for w in words if w not in _ARTICLES)


def _contains(short: tuple[str, ...], long: tuple[str, ...]) -> bool:
    return bool(short and (long[:len(short)] == short or long[-len(short):] == short))


def _acronym_tail(words: tuple[str, ...], acronym: str) -> tuple[str, ...] | None:
    if not 2 <= len(acronym) <= 8 or not acronym.isalpha():
        return None
    initials = ""
    for i, word in enumerate(words):
        if word not in _CONNECTORS:
            initials += word[0]
        if initials == acronym:
            return words[i + 1:]
        if not acronym.startswith(initials):
            break
    return None


def _same_department(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    return (not a or not b or _contains(a, b) or _contains(b, a)
            or (len(a) == 1 and _acronym_tail(b, a[0]) == ())
            or (len(b) == 1 and _acronym_tail(a, b[0]) == ()))


def same_employer(left: str, right: str) -> bool:
    """Match complete employer names and anchored acronyms without merging separate departments."""
    a, b = _company_tokens(left), _company_tokens(right)
    if not a or not b:
        return False
    if _contains(a, b) or _contains(b, a):
        return True
    if a[0] == b[0] and len(a) > 1 and len(b) > 1 and _same_department(a[1:], b[1:]):
        return True
    for short, long in ((a, b), (b, a)):
        expanded = _acronym_tail(long, short[0])
        if expanded is None:
            continue
        department = short[1:]
        if expanded[:1] == short[:1]:
            expanded = expanded[1:]
        # A suffix can be another brand (for example, Hydro), rather than an organizational unit.
        if department and not expanded and not set(department).intersection(_UNITS):
            continue
        if _same_department(department, expanded):
            return True
    return False


# Verified organizations that may handle recruitment for a subsidiary. Keep their applicants separate.
# https://powertechlabs.com/about-us/board-of-directors/
_RECRUITING_PARENTS = ((frozenset({("bc", "hydro"), ("british", "columbia", "hydro", "and", "power", "authority")}),
                        frozenset({("powertech",), ("powertech", "labs")})),)


def recruiting_parent(sender_employer: str, posting_employer: str) -> bool:
    sender, posting = _company_tokens(sender_employer), _company_tokens(posting_employer)
    return any(sender in parent and posting in subsidiary
               for parent, subsidiary in _RECRUITING_PARENTS)


def hiring_terms(text: str) -> set[tuple[str, str]]:
    return {(_SEASONS[season.casefold()], year) for season, year in _TERM.findall(text or "")}


def role_title(text: str) -> tuple[str, ...]:
    cleaned = _SUBJECT_END.sub("", _SUBJECT_START.sub("", text or "", count=1))
    cleaned = _TERM.sub("", cleaned)
    cleaned = re.sub(r"\bco[- ]op\b", "coop", cleaned, flags=re.I)
    return _tokens(cleaned)
