"""The research of a round: what is publicly known about it, as claims with their sources.

What is in place for it:
- the route ``POST /api/preparation/sessions/{id}/research`` {mode} queues a ``prep_research`` task (ref
  ``prep.ref_research(id)``, payload {session_id, mode}) and writes research {state: "queued", mode, task_id, error: "",
  finished_at: null} with ``sessions.note_research``; the handler (handlers.py) calls ``run`` and, when run raises,
  writes state "failed" with the error;
- ``sessions.note_research(session_id, step=..., **fields)`` to write state / provider / started_at / finished_at /
  queries / unknown and add progress steps;
- ``search.state() / search() / read()``; the tables PrepSource and PrepClaim (models.py), the constants in prep/__init__.

The rules (the contract's "Research"): the invitation's own claims first (status "confirmed", from the mail event and
the calendar item - no page is fetched for them); "confirmed" only for what the employer or the platform says about
this round, "reported" for candidates, "inferred" says from what, "unknown" listed; a quote is copied or left empty; the
program checks each quote against the page it read itself (whitespace / quote marks normalised) and sets ``verified``;
nothing is dropped for being unverifiable.

Two ways of finding things (search.state()):
- provider "model": the model searches and reads the web itself (llm_sdk.research: the Claude command line with only
  WebSearch / WebFetch) and answers with the claims; the program then reads the pages of the quotes itself to check them;
- provider "browser" / "brave" / "searxng": the program asks the configured model (any service, llm.json) for a few
  queries (or makes them plainly when no model answers), searches, picks pages (the employer's and the platform's first,
  then candidates' reports and guides; one per site; reposts grouped), reads them, and asks the model to take the claims
  out of the page texts with the same rules.
With neither there is no web search: the research is still "done", with the invitation's claims and an unknown that
says so.

Progress steps (research.steps[].text) are short and of one form - "<code>" or "<code>: <detail>" - so that the page can
word them in the applicant's language: started: <mode> <provider>, invitation: <n claims>, asking_model, model_done:
<searches> searches, <pages> pages, model_failed: <reason>, fallback: <the program's own search: browser | brave |
searxng> (the model's own search could not be used), queries: <n>, searching: <i>/<n>, blocked: <engine>,
search_failed: <reason>, reading: <i>/<n> <host>, extracting: <n pieces>, stored: <n> claims, checking: <n pages>,
checked: <n> verified, time_limit, no_search: <why code>, cancel_asked (written by cancel()), cancelled, done.

Modes: quick (about 2 searches / 3 pages / a minute and a half), standard (about 4 searches / 8 pages / four minutes).
Costs go through metering (feature prep_research). Between steps it looks whether the session's research.state became
"cancelled" and stops if so, keeping what was stored.

A research of one part (``focus``: {component?, claim_id?, text?}) searches for that part only - a part of the round
as the summary names it, whether one claim holds, or what the applicant typed - and adds what it finds to the claims
there are (none is replaced, a claim already there is not added twice; only the new ones are checked); what was
unknown and the searches before stay listed.

The summary (``synthesize``): one structured call over the claims (an applicant's correction wins) and what is unknown,
written to ``PrepSession.assessment`` - the overview of the round, its parts when the claims show parts, each value
citing its claims, conflicting claims as status "conflict". It runs at the end of every research that finished (a
failure there is logged: the research is done either way) and on its own from the route.
"""
from __future__ import annotations

import hashlib
import html
import json as _json
import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import text

from .. import db, employers
from ..models import Application, MailEvent, PrepClaim, PrepSession, PrepSource, Task, Todo, now
from . import CLAIM_STATUSES, RESEARCH_MODES, SOURCE_KINDS, ref_research, search, sessions

log = logging.getLogger("autoapply.prep")

# How much one research may do. "seconds" is the wall clock of the whole run; the model's own research gets most of it
# and the program's check of the quotes the rest. "checks": how many pages the program reads to check quotes.
LIMITS: dict[str, dict[str, int]] = {
    "quick": {"searches": 2, "pages": 3, "checks": 6, "seconds": 360, "turns": 14},
    "standard": {"searches": 4, "pages": 8, "checks": 12, "seconds": 840, "turns": 30},
}
# (Measured on real rounds: the model's own search of one round took 30 s to over 3 minutes. A limit under that lost
# everything it had found - so the limit leaves room, and what is left of it is for reading the pages again.)
MODEL_SHARE = 0.6           # of the wall clock, for the model's own research
EXCERPT = 4000
STAGE_WORDS = {"oa": "online assessment", "va": "recorded video assessment", "screen": "screening call", "manager": "hiring manager interview",
               "technical": "technical interview", "behavioral": "behavioral interview", "system_design": "system design interview", "case": "case interview",
               "portfolio": "portfolio review", "final": "final round interview", "other": "interview"}
# Assessment platforms an invitation may name (also how a page of a platform is told apart).
PLATFORMS = {"hackerrank": "HackerRank", "codility": "Codility", "codesignal": "CodeSignal", "hirevue": "HireVue", "shl": "SHL", "pymetrics": "pymetrics",
             "harver": "Harver", "mettl": "Mercer Mettl", "testgorilla": "TestGorilla", "criteriacorp": "Criteria", "arcticshores": "Arctic Shores",
             "sonru": "Sonru", "sparkhire": "Spark Hire", "willo": "Willo", "vidcruiter": "VidCruiter", "karat": "Karat", "coderpad": "CoderPad",
             "imocha": "iMocha", "talview": "Talview", "cappfinity": "Cappfinity", "modernhire": "Modern Hire", "plum": "Plum", "leetcode": "LeetCode",
             "qualified": "Qualified", "hackerearth": "HackerEarth", "devskiller": "DevSkiller", "testdome": "TestDome", "aon": "Aon", "talogy": "Talogy",
             "wonderlic": "Wonderlic", "revelian": "Revelian", "spotted zebra": "Spotted Zebra", "microsoft teams": "Microsoft Teams", "zoom": "Zoom",
             "google meet": "Google Meet", "webex": "Webex"}
_PLATFORM_HOSTS = ("hackerrank.com", "codility.com", "codesignal.com", "hirevue.com", "shl.com", "pymetrics.ai", "harver.com", "mettl.com", "testgorilla.com",
                   "criteriacorp.com", "arcticshores.com", "sonru.com", "sparkhire.com", "willo.video", "vidcruiter.com", "karat.com", "coderpad.io", "imocha.io",
                   "talview.com", "cappfinity.com", "modernhire.com", "plum.io", "qualified.io", "hackerearth.com", "devskiller.com", "testdome.com",
                   "talogy.com", "wonderlic.com")
_CANDIDATE_HOSTS = ("reddit.com", "glassdoor.", "leetcode.com", "1point3acres.com", "teamblind.com", "prachub.com", "fastprep.io", "nowcoder.com",
                    "indeed.com", "levels.fyi", "quora.com", "medium.com", "dev.to", "substack.com", "blind.com", "xiaohongshu.com", "zhihu.com")
_ORDER = {"employer": 0, "platform": 1, "candidate": 2, "guide": 3, "other": 4}

RULES = """Rules:
- "confirmed" only for what the employer or the assessment platform itself says about this round (their own pages, the invitation).
- "reported" for what candidates report. Reports that disagree are kept as separate claims, side by side.
- "inferred" for what is worked out rather than said; the statement says from what.
- "unknown" for something looked for and not found (or list it under "unknown").
- "quote": a short sentence copied word for word from the page the claim comes from. Never invent or reword a quote: copy it, or leave it empty.
- "source_kind": employer | platform | candidate | guide | other; "search_snippet" when only a search result's snippet was seen and the page was not opened.
- "date": when the source was published or the experience happened, if the page says; "scope": the year / region / role it applies to, if known.
- One fact per statement. {language}"""



def rules() -> str:
    """The rules, with the language the applicant reads in (statements, topics and what is unknown; a quote stays as the page has it)."""
    from ..say import language_name

    lang = language_name(str(db.get_setting("ui.lang") or "zh"))
    return RULES.replace("{language}", f"Write the statements, and what could not be found, in {lang}; keep names, technical terms and the platform's "
                                       "own words as they are. A quote is never translated: it is the page's own words.")


SHAPE = """{"claims": [{"topic": "platform|duration|format|questions|topics|scoring|process|preparation|...", "statement": "...",
  "status": "confirmed|reported|inferred|unknown", "url": "the page it comes from", "quote": "copied word for word, or empty",
  "source_kind": "employer|platform|candidate|guide|other|search_snippet", "date": "...", "scope": "..."}],
 "unknown": ["what you could not find"], "queries": ["the searches you ran"]}"""

MODEL_PROMPT = """You research one hiring round for a candidate who is preparing for it. Use web search and fetch pages.
{round}

What the invitation already says (the program has recorded this; do not repeat it as claims):
{known}

Find what is publicly known about THIS round: the platform, the duration, the number and kind of questions or tasks, the topics,
how it is scored or reviewed, what candidates report, and what helps to prepare. Still open: {open}.
Prefer the employer's own pages, then the assessment platform's own pages, then candidates' first-hand reports, then guides.
Search with the company, the role, the stage and topic words only. Use at most {searches} web searches and open at most {pages} pages,
then answer at once with what you have - an answer that comes late is lost.

Answer ONLY with JSON (no prose around it):
{shape}
{rules}"""

QUERY_PROMPT = """Write {n} web search queries to find what is publicly known about this hiring round: its platform, format, duration,
questions or tasks, and candidates' reports of it. Use only the company, the role title, the stage and topic words - nothing else.
{round}
Already known from the invitation: {known}
Return JSON {{"queries": [...]}}, the most useful first."""

EXTRACT_PROMPT = """Below are pages the program found and read about one hiring round, and search results it did not open. Take out what
they say about THIS round, as claims.
{round}

What the invitation already says (do not repeat it as claims): {known}

Each claim's "url" must be one of the addresses given below. A claim from a search result that was not opened has source_kind
"search_snippet" and its quote, if any, is copied from the snippet. List under "unknown" what these sources do not say (platform, duration,
format, questions, scoring...).

Answer with JSON: {shape}
{rules}

{material}"""


# --- the session's round ------------------------------------------------------------------------------------------------

def _round_text(row: PrepSession) -> str:
    comps = ", ".join(c.replace("_", " ") for c in (row.components or []))
    out = [f"Company: {row.company or 'unknown'}", f"Role: {row.role or 'unknown'}", f"Stage: {STAGE_WORDS.get(row.stage, row.stage)}"]
    if comps:
        out.append(f"What it is thought to test: {comps}")
    if row.level and row.level != "unknown":
        out.append(f"Level: {row.level}")
    return "\n".join(out)


def _scrub(text: str) -> str:
    """The invitation's summary as it may be given to a model that searches: without an e-mail address or the
    applicant's name."""
    text = search.EMAIL.sub("[e-mail]", text or "")
    for item in sorted(search._personal(), key=len, reverse=True):
        if "@" in item:
            continue
        text = re.sub(r"(?i)(?<!\w)" + re.escape(item) + r"(?!\w)", "[applicant]", text)
    return text


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence of ``text`` around [start, end): the quote of an invitation's claim."""
    a = max(text.rfind(c, 0, start) for c in ".!?\n") + 1
    ends = [i for i in (text.find(c, end) for c in ".!?\n") if i >= 0]
    b = min(ends) + 1 if ends else len(text)
    return " ".join(text[a:b].split())[:400]


def _invitation(s: Any, row: PrepSession) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str]:
    """What the invitation itself says: (its source, its claims [{topic, statement, quote, said_on}], a short summary
    for the model). From the mail event (subject, summary, what it asks) and the calendar item (its date, title, body,
    links) - nothing is fetched."""
    due, _, t = sessions._when(s, row)
    p = dict(t.payload or {}) if t is not None else {}
    mid = row.message_id or str(p.get("message_id") or "") or None
    m = s.query(MailEvent).filter_by(message_id=mid).first() if mid else None
    if t is None and m is None:
        return None, [], ""
    asks = dict((m.asks or {}) if m is not None else {})
    texts = [x for x in ((m.subject if m else ""), (m.summary if m else ""), str(asks.get("action") or ""), str(asks.get("due_text") or p.get("due_text") or ""),
                         (t.title if t else ""), (t.body if t else "")) if x]
    whole = "\n".join(texts)
    said_on = m.received_at.date().isoformat() if m is not None and m.received_at else ""
    claims: list[dict[str, Any]] = []
    category = str(p.get("category") or (m.category if m is not None else "") or "")
    due_text = str(asks.get("due_text") or p.get("due_text") or "").strip()
    if due is not None or due_text:
        when = (due.strftime("%Y-%m-%d") if (p.get("date_only") or p.get("all_day") or row.date_only) else due.strftime("%Y-%m-%d %H:%M")) if due else ""
        statement = when + (f" ({due_text})" if due_text and when else due_text)
        claims.append({"topic": "deadline" if category == "assessment" or row.stage in ("oa", "va") else "date", "statement": statement, "quote": due_text})
    action = str(asks.get("action") or "").strip()
    if action:
        claims.append({"topic": "what to do", "statement": action[:600], "quote": action[:400]})
    dm = re.search(r"\b(\d{1,3}(?:\.\d+)?(?:\s*(?:-|–|to)\s*\d{1,3})?)\s*(minutes?|mins?|hours?|hrs?)\b", whole, re.I)
    if dm:
        claims.append({"topic": "duration", "statement": " ".join(dm.group(0).split()), "quote": _sentence(whole, dm.start(), dm.end())})
    hosts = " ".join(urlparse(str(x.get("url") if isinstance(x, dict) else x)).hostname or "" for x in ([p.get("link")] + list(p.get("links") or [])) if x)
    named = []
    for key, name in PLATFORMS.items():
        mm = re.search(r"(?<![\w-])" + re.escape(key) + r"(?![\w-])", whole, re.I)
        if mm or key.replace(" ", "") in hosts.lower():
            named.append(name)
            claims.append({"topic": "platform", "statement": name, "quote": _sentence(whole, mm.start(), mm.end()) if mm else ""})
    for c in claims:
        c["said_on"] = said_on
        c["quote"] = c["quote"] if c["quote"] and c["quote"] in whole else ""
    source = {"title": ((m.subject if m is not None else "") or (t.title if t is not None else "") or "The invitation")[:300],
              "excerpt": "\n".join(x for x in ((m.summary if m is not None else ""), action, due_text) if x)[:EXCERPT],
              "fetched_at": m.received_at if m is not None and m.received_at else None, "published": said_on}
    summary = _scrub(" ".join(((m.summary or "") if m is not None else "").split()))[:1200]
    return source, claims, summary


def _known_text(claims: list[dict[str, Any]], summary: str) -> str:
    lines = [f"- {c['topic']}: {c['statement']}" for c in claims if c["topic"] != "what to do"]
    if summary:
        lines.append(f"- summary of the invitation: {summary}")
    return "\n".join(lines) or "- nothing beyond the round itself"


def _open_items(claims: list[dict[str, Any]]) -> str:
    have = {c["topic"] for c in claims}
    want = [w for w, t in (("the platform", "platform"), ("the duration", "duration")) if t not in have]
    return ", ".join(want + ["the format", "the kind of questions or tasks", "how it is scored or reviewed", "candidates' reports"])


# --- what the model says -----------------------------------------------------------------------------------------------

def parse(text: str) -> dict[str, Any]:
    """The JSON object in a model's answer ({claims, unknown, queries}), whatever prose or code fence is around it; {}
    when there is none."""
    text = (text or "").strip()
    try:
        got = _json.loads(text)
        if isinstance(got, dict):
            return got
    except ValueError:
        pass
    dec = _json.JSONDecoder()
    best: dict[str, Any] = {}
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and ("claims" in obj or "unknown" in obj):
            return obj
        best = best or (obj if isinstance(obj, dict) else {})
    return best


def _claims_of(data: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for c in data.get("claims") or []:
        if not isinstance(c, dict):
            continue
        statement = " ".join(str(c.get("statement") or "").split())[:2000]
        if not statement:
            continue
        status = str(c.get("status") or "").lower()
        out.append({"topic": " ".join(str(c.get("topic") or "other").split())[:100] or "other", "statement": statement,
                    "status": status if status in CLAIM_STATUSES else "reported", "url": str(c.get("url") or "").strip()[:2000],
                    "quote": " ".join(str(c.get("quote") or "").split())[:1000], "source_kind": str(c.get("source_kind") or "").lower(),
                    "said_on": str(c.get("date") or "").strip()[:40], "scope": str(c.get("scope") or "").strip()[:300]})
    return out


def _strings(xs: Any, n: int = 40, width: int = 300) -> list[str]:
    return [" ".join(str(x).split())[:width] for x in (xs or []) if str(x or "").strip()][:n]


# --- the program's check -------------------------------------------------------------------------------------------------

_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "`": "'", "´": "'", "“": '"', "”": '"',
                         "„": '"', "″": '"', "«": '"', "»": '"', "–": "-", "—": "-", "−": "-", " ": " "})


def norm(text: str) -> str:
    """Text as quotes are compared in: entities read, quote marks and dashes made one kind, spaces collapsed, lower case."""
    t = html.unescape(text or "").translate(_QUOTES).replace('"', "'")
    return " ".join(t.split()).lower()


def quote_in(quote: str, text: str) -> bool:
    """Is the quote in the page's text? (A quote with "..." in it: each part of it, in order.)"""
    q, t = norm(quote).strip(" '"), norm(text)
    if not q or not t:
        return False
    parts = [x.strip(" '") for x in re.split(r"\.\.\.|…|\[\.\.\.\]", q)]
    parts = [x for x in parts if x]
    if not parts or sum(len(x) for x in parts) < 4:
        return False
    at = 0
    for x in parts:
        i = t.find(x, at)
        if i < 0:
            return False
        at = i + len(x)
    return bool(parts)


def fingerprint(text: str) -> str:
    return hashlib.sha256(norm(text).encode("utf-8")).hexdigest() if (text or "").strip() else ""


def _key(url: str) -> str:
    try:
        u = urlparse((url or "").strip())
    except ValueError:
        return ""
    host = (u.hostname or "").lower().removeprefix("www.")
    return f"{host}{u.path.rstrip('/')}" + (f"?{u.query}" if u.query else "") if host else (url or "").strip()


def _site(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _company_words(company: str) -> list[str]:
    words = [w for w in re.split(r"[^a-z0-9]+", (company or "").lower()) if w]
    stop = {"inc", "ltd", "llc", "corp", "corporation", "co", "company", "group", "the", "technologies", "technology", "limited", "plc", "gmbh", "sa", "ag", "of", "and"}
    main = [w for w in words if w not in stop]
    out = ["".join(main)] if main else []
    out += [w for w in main if len(w) >= 4]
    return [w for w in dict.fromkeys(out) if len(w) >= 3]


def _domain(url: str) -> str:
    labels = _site(url).split(".")
    suffix = 2 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in ("com", "co", "org", "net") else 1
    return ".".join(labels[-suffix - 1:]) if len(labels) > suffix else ""


def kind_of(url: str, company: str, title: str = "", *, application_url: str = "") -> str:
    """What kind of source an address is: the employer's own site, an assessment platform's, candidates' reports, a
    guide, or other."""
    host = _site(url)
    if any(host == h or host.endswith("." + h) for h in _PLATFORM_HOSTS):
        return "platform"
    if any(host == h or host.endswith("." + h) for h in _CANDIDATE_HOSTS) or "glassdoor" in host.split("."):
        return "candidate"
    company_words = _company_words(company)
    domain = _domain(url)
    if domain and (domain == _domain(application_url) or (company_words and domain.split(".")[0].replace("-", "") == company_words[0])):
        return "employer"
    if re.search(r"\b(guide|how to|prep|practice|questions|tips)\b", title or "", re.I) or re.search(r"prep|guide|practice|career", host):
        return "guide"
    return "other"


def pick(results: list[search.Result], company: str, n: int) -> list[tuple[search.Result, str]]:
    """The pages to read: the employer's and the platform's first, then candidates' reports, then guides and the rest;
    one per site; in the engines' order within each kind."""
    seen: set[str] = set()
    ranked = []
    for i, r in enumerate(results):
        site = _site(r.url)
        if not site or site in seen:
            continue
        seen.add(site)
        k = kind_of(r.url, company, r.title)
        ranked.append((_ORDER[k], i, r, k))
    ranked.sort(key=lambda x: (x[0], x[1]))
    return [(r, k) for _, _, r, k in ranked[:n]]


# --- running it ----------------------------------------------------------------------------------------------------------

class _Run:
    """One research run: its session, limits, clock and what it has learned so far."""

    def __init__(self, sid: int, mode: str) -> None:
        self.sid, self.mode = sid, mode
        self.lim = LIMITS[mode]
        self.t0 = time.monotonic()
        self.deadline = self.t0 + self.lim["seconds"]
        self.pages: dict[str, search.Page] = {}         # _key(url) -> the page as the program read it
        self.snippets: dict[str, search.Result] = {}    # _key(url) -> a search result that was not read
        self.queries: list[str] = []
        self.unknown: list[str] = []
        # a research of one part: what it looks for, what was listed before it (kept), the claims it added (checked)
        self.focus = ""
        self.was: dict[str, list[str]] = {"queries": [], "unknown": []}
        self.check_ids: set[int] = set()
        self.confirmable: set[int] = set()
        self._asked = 0.0
        self._was = False

    def step(self, code: str, detail: Any = "") -> None:
        sessions.note_research(self.sid, step=f"{code}: {detail}" if detail not in ("", None) else code)

    def cancelled(self) -> bool:
        try:
            return sessions.research_state(self.sid) == "cancelled"
        except KeyError:
            return True         # (the session was deleted meanwhile)

    def polled(self) -> bool:
        """cancelled(), asked of the database at most every two seconds (while the model is at work)."""
        if time.monotonic() - self._asked >= 2:
            self._asked, self._was = time.monotonic(), self.cancelled()
        return self._was

    def late(self) -> bool:
        return time.monotonic() >= self.deadline

    def left(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def read(self, url: str) -> search.Page:
        from . import source_browser

        k = _key(url)
        if k not in self.pages:
            with search.source_reader(source_browser.read):
                self.pages[k] = search.read(url)
            if self.pages[k].handoff is not None:
                _park_source(self, url, self.pages[k])
            if self.pages[k].read == "ok":
                self.pages[_key(self.pages[k].final_url)] = self.pages[k]
        return self.pages[k]


def _iso() -> str:
    return now().isoformat(timespec="seconds")


def _focus_of(s: Any, row: PrepSession, focus: Any) -> tuple[str, str]:
    """What a research of one part looks for, as the model reads it, and a few words of it for a plain query."""
    if not isinstance(focus, dict):
        return "", ""
    parts, words = [], []
    key = str(focus.get("component") or "")
    if key:
        part = next((p for p in (row.assessment or {}).get("components") or [] if isinstance(p, dict) and p.get("key") == key), None)
        if part is not None:
            parts.append(f"the part \"{part.get('name')}\" of the round (format: {part.get('format') or 'unknown'}; areas: {', '.join(part.get('areas') or []) or 'unknown'})")
            words.append(str(part.get("name") or ""))
        else:
            parts.append(f"the part \"{key.replace('-', ' ')}\" of the round")
            words.append(key.replace("-", " "))
    if str(focus.get("claim_id") or "").isdigit():
        c = s.get(PrepClaim, int(focus["claim_id"]))
        if c is not None and c.session_id == row.id:
            said = str((c.correction or {}).get("statement") or c.statement or "")
            parts.append(f"whether this holds, and the details of it: {c.topic}: {said}")
            words.append(c.topic or "")
    text = " ".join(str(focus.get("text") or "").split())[:500]
    if text:
        parts.append(text)
        words.append(text[:60])
    return "; ".join(parts), " ".join(w for w in words if w)[:80]


def run(session_id: int, mode: str = "quick", focus: dict[str, Any] | None = None) -> dict[str, Any]:
    """The body of a ``prep_research`` task: research the session's round in ``mode`` ("quick" | "standard") - or,
    with ``focus`` ({component?, claim_id?, text?}), only that part of it.

    Writes the session's research record as it goes (state "running" -> "done" | "failed" | "cancelled", provider,
    started_at, finished_at, steps, queries, unknown, error) and adds to the PrepSource / PrepClaim rows. A run that
    finished ends with the summary of the claims (``synthesize``).

    Returns (the task's result) {"session_id": int, "state": "done" | "failed" | "cancelled", "provider": str,
    "sources": <number of sources>, "claims": <number of claims>, "verified": <claims whose quote was found>,
    "unknown": <number of unknown items>}. KeyError: no such session."""
    sid = int(session_id)
    mode = mode if mode in RESEARCH_MODES else "quick"
    with db.session() as s:
        row = s.get(PrepSession, sid)
        if row is None:
            raise KeyError(session_id)
        if sessions.research_of(row)["state"] == "cancelled":       # cancelled while it waited in the queue
            return _result(sid, "cancelled", sessions.research_of(row).get("provider") or "")
        inv_source, inv_claims, summary = _invitation(s, row)
        facts = {"round": _round_text(row), "company": row.company or "", "role": row.role or "", "stage": row.stage, "focus_words": ""}
        looks_for, facts["focus_words"] = _focus_of(s, row, focus) if focus else ("", "")
        was = sessions.research_of(row)
    st = search.state()
    provider = st["provider"] if st["ready"] else "none"
    r = _Run(sid, mode)
    if looks_for:
        r.focus = looks_for
        r.was = {"queries": _strings(was.get("queries")), "unknown": _strings(was.get("unknown"), 60, 500)}
        facts["round"] += f"\nThis research looks ONLY for: {looks_for}. Leave everything else of the round aside."
    sessions.note_research(sid, state="running", mode=mode, provider=provider, started_at=_iso(), finished_at=None, error="", steps=[],
                           **({} if r.focus else {"queries": [], "unknown": []}))
    r.step("started", f"{mode} {provider}")
    r.step("invitation", len(inv_claims))
    known = _known_text(inv_claims, summary)

    found: list[dict[str, Any]] = []
    error = ""
    if provider == "model":
        found, error = _by_model(r, facts, known, inv_claims)
        own = st.get("search") or "none"
        if error and own in ("browser", "brave", "searxng") and not r.cancelled():
            # (the model's own search could not be used - its login, its command line, its limit: the program's own
            # search does the research instead; it fails only when neither can be used)
            log.info("research of session %s: %s; the program's own search (%s) is used", sid, error, own)
            r.step("fallback", own)
            provider, error = own, ""
            sessions.note_research(sid, provider=provider)
            found = _by_program(r, facts, known)
    elif provider in ("browser", "brave", "searxng"):
        found = _by_program(r, facts, known)
    else:
        r.step("no_search", st.get("why") or "none")
        r.unknown.append(f"Web search was not available for this research ({st.get('why') or 'no way of searching is set up'}); "
                         "what is known comes from the invitation only.")
    if error:
        _store(sid, inv_source, inv_claims, [], r, store_web=False)
        return _finish(r, "failed", provider, error=error)
    if r.cancelled():
        _store(sid, inv_source, inv_claims, [], r, store_web=False)
        return _finish(r, "cancelled", provider)
    _store(sid, inv_source, inv_claims, found, r)
    _check(r, provider)
    if r.cancelled():
        return _finish(r, "cancelled", provider)
    out = _finish(r, "done", provider)
    try:
        synthesize(sid)
    except KeyError:
        pass        # (the session was deleted meanwhile)
    except Exception:  # noqa: BLE001 - the research is done whatever the summary does; the page offers to sum it up again
        log.exception("could not sum up the research of session %s", sid)
    return out


def _result(sid: int, state: str, provider: str) -> dict[str, Any]:
    with db.session() as s:
        sources = s.query(PrepSource).filter_by(session_id=sid).count()
        claims = s.query(PrepClaim).filter_by(session_id=sid).all()
        row = s.get(PrepSession, sid)
        unknown = len(sessions.research_of(row)["unknown"]) if row is not None else 0
        return {"session_id": sid, "state": state, "provider": provider, "sources": sources, "claims": len(claims),
                "verified": sum(1 for c in claims if c.verified), "unknown": unknown}


def _finish(r: _Run, state: str, provider: str, *, error: str = "") -> dict[str, Any]:
    # (a research of one part keeps what the whole one listed, and adds its own)
    queries = list(dict.fromkeys([*r.was["queries"], *r.queries]))[-40:]
    unknown = list(dict.fromkeys([*r.was["unknown"], *r.unknown]))[:60]
    try:
        if state == "cancelled":
            r.step("cancelled")
            sessions.note_research(r.sid, state="cancelled", finished_at=_iso(), queries=queries, unknown=unknown)
        else:
            if state == "done":
                r.step("done")
            sessions.note_research(r.sid, state=state, finished_at=_iso(), error=error[:500], queries=queries, unknown=unknown)
    except KeyError:
        return {"session_id": r.sid, "state": state, "provider": provider, "sources": 0, "claims": 0, "verified": 0, "unknown": 0}
    return _result(r.sid, state, provider)


# --- the model researches -----------------------------------------------------------------------------------------------

def _by_model(r: _Run, facts: dict[str, Any], known: str, inv_claims: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """The model searches and reads itself (the Claude command line with only WebSearch / WebFetch). (claims, error)."""
    from .. import llm_sdk

    prompt = MODEL_PROMPT.format(round=facts["round"], known=known, open=_open_items(inv_claims), searches=r.lim["searches"], pages=r.lim["pages"],
                                 shape=SHAPE, rules=rules())
    r.step("asking_model")
    try:
        res = llm_sdk.research(prompt, max_turns=r.lim["turns"], timeout=max(20.0, r.left() * MODEL_SHARE), should_stop=r.polled)
    except llm_sdk.SDKError as e:
        r.step("model_failed", str(e)[:200])
        return [], f"the model's web search could not be used: {str(e)[:300]}"
    r.step("model_done", f"{res.searches} searches, {res.fetches} pages")
    if res.stopped == "cancelled":
        return [], ""
    data = parse(res.text)
    r.queries = _strings(data.get("queries")) or _strings(res.queries)
    r.unknown += _strings(data.get("unknown"), 60, 500)
    if res.stopped == "timeout":
        r.step("time_limit")
    claims = _claims_of(data)
    if not claims and res.stopped != "end_turn" or not data:
        # no answer to keep (out of time, out of steps, or not a list of claims): the pages it opened are not lost -
        # the program reads them itself and has the claims taken out of them
        claims = _from_pages(r, facts, known, _strings(res.urls, 20, 2000)[:r.lim["pages"]])
        if not claims:
            r.unknown.append("The research reached its time limit before the model answered; what it searched for is listed, nothing it found could be kept."
                             if res.stopped == "timeout" else "The model's answer could not be read as a list of claims.")
    return claims, ""


def _from_pages(r: _Run, facts: dict[str, Any], known: str, urls: list[str]) -> list[dict[str, Any]]:
    """The pages the model opened before it ran out of time, read by the program and given to the model once more -
    this time only to take the claims out of them."""
    material: list[str] = []
    prints: set[str] = set()
    allowed: set[str] = set()
    for i, url in enumerate(urls):
        if r.cancelled() or r.late():
            break
        r.step("reading", f"{i + 1}/{len(urls)} {_site(url)}")
        page = r.read(url)
        page.extra = {**page.extra, "kind": kind_of(url, facts["company"]), "title": page.title, "url": url}     # (a source, whatever is taken out of it)
        fp = fingerprint(page.text)
        if page.read == "ok" and fp not in prints:
            prints.add(fp)
            allowed.update((url, page.final_url or url))
            material.append(f"=== PAGE (read by the program) {page.final_url or url}\nTitle: {page.title}\n{page.text[:8000]}")
    if not material or r.cancelled():
        return []
    return _extract(r, facts, known, material, allowed_urls=allowed)


# --- the program researches ---------------------------------------------------------------------------------------------

def _queries(r: _Run, facts: dict[str, Any], known: str) -> list[str]:
    """A few queries: asked of the configured model (any service); made plainly from the round when no model answers.
    Each goes through search.clean_query - what fails it is not searched for."""
    from .. import llm

    n = r.lim["searches"]
    asked: list[str] = []
    try:
        if r.late():        # (the time went on the model's own search before the fall back: plain queries, no further model call)
            raise llm.LLMError("no time left")
        got = llm.json(QUERY_PROMPT.format(n=n, round=facts["round"], known=known), llm.obj({"queries": {"type": "array", "items": {"type": "string"}}}), small=True,
                       max_tokens=800)
        asked = _strings((got or {}).get("queries") if isinstance(got, dict) else [], 10, 200)
    except llm.LLMError as e:
        log.info("research: no model for the queries (%s); plain ones are used", str(e)[:200])
    words = STAGE_WORDS.get(facts["stage"], "interview")
    plain = [f"{facts['company']} {words}", f"{facts['company']} {facts['role']} {words} experience", f"{facts['company']} {facts['role']} interview questions",
             f"{facts['company']} {words} reddit"]
    if facts.get("focus_words"):        # (a research of one part: the plain queries ask for that part)
        plain = [f"{facts['company']} {words} {facts['focus_words']}", f"{facts['company']} {facts['focus_words']} reddit"]
    out: list[str] = []
    allowed = f"{facts['company']} {facts['role']}"
    for q in asked + plain:
        try:
            q = search.clean_query(q, allowed=allowed)
        except ValueError:
            continue
        if q.lower() not in {x.lower() for x in out}:
            out.append(q)
        if len(out) >= n:
            break
    return out


def _by_program(r: _Run, facts: dict[str, Any], known: str) -> list[dict[str, Any]]:
    """The program searches and reads; the configured model takes the claims out of what was read."""
    allowed: set[str] = set()
    with search.browsing():
        r.queries = _queries(r, facts, known)
        r.step("queries", len(r.queries))
        results: list[search.Result] = []
        for i, q in enumerate(r.queries):
            if r.cancelled() or r.late():
                break
            r.step("searching", f"{i + 1}/{len(r.queries)}")
            try:
                results += search.search(q, limit=8)
            except search.Blocked as e:
                r.step("blocked", str(e)[:200])
                break           # (every engine showed a check: searching again would only show it again)
            except Exception as e:  # noqa: BLE001 - one search that failed is said; the others go on
                r.step("search_failed", f"{type(e).__name__}: {str(e)[:160]}")
        chosen = pick(results, facts["company"], r.lim["pages"])
        for res in results:
            r.snippets.setdefault(_key(res.url), res)
        prints: set[str] = set()
        material: list[str] = []
        for i, (res, kind) in enumerate(chosen):
            if r.cancelled() or r.late():
                break
            r.step("reading", f"{i + 1}/{len(chosen)} {_site(res.url)}")
            page = r.read(res.url)
            page.extra = {**page.extra, "kind": kind, "title": res.title, "url": res.url}
            fp = fingerprint(page.text)
            if page.read == "ok" and fp not in prints:
                prints.add(fp)
                allowed.update((res.url, page.final_url or res.url))
                material.append(f"=== PAGE (read by the program) {page.final_url or res.url}\nTitle: {page.title or res.title}\n{page.text[:8000]}")
            elif page.read != "ok":
                allowed.add(res.url)
                material.append(f"=== SEARCH RESULT (the page could not be read: {page.why}) {res.url}\nTitle: {res.title}\nSnippet: {res.snippet}")
    if r.late():
        r.step("time_limit")
    for res in [result for key, result in r.snippets.items() if key not in r.pages][:12]:
        allowed.add(res.url)
        material.append(f"=== SEARCH RESULT (not opened) {res.url}\nTitle: {res.title}\nSnippet: {res.snippet}")
    if not material or r.cancelled():
        if not results:
            r.unknown.append("The searches found nothing about this round.")
        return []
    return _extract(r, facts, known, material, allowed_urls=allowed)


def _extract(r: _Run, facts: dict[str, Any], known: str, material: list[str], *, strict: bool = False, allowed_urls: set[str] | None = None) -> list[dict[str, Any]]:
    """The claims in what the program read, taken out by the configured model (any service)."""
    from .. import llm

    r.step("extracting", len(material))
    schema = llm.obj({"claims": {"type": "array", "items": llm.obj({"topic": {"type": "string"}, "statement": {"type": "string"},
                                                                    "status": {"type": "string", "enum": list(CLAIM_STATUSES)}, "url": {"type": "string"},
                                                                    "quote": {"type": "string"}, "source_kind": {"type": "string",
                                                                                                                 "enum": [*SOURCE_KINDS, "search_snippet"]},
                                                                    "date": {"type": "string"}, "scope": {"type": "string"}})},
                      "unknown": {"type": "array", "items": {"type": "string"}}})
    try:
        data = llm.json(EXTRACT_PROMPT.format(round=facts["round"], known=known, shape=SHAPE, rules=rules(), material="\n\n".join(material)[:60000]), schema,
                        max_tokens=8000)
    except llm.LLMError as e:
        if strict:
            raise
        r.step("model_failed", str(e)[:200])
        r.unknown.append("Pages were found, but the AI service could not be reached to read them; the pages are listed as sources.")
        return []
    data = data if isinstance(data, dict) else {}
    r.unknown += _strings(data.get("unknown"), 60, 500)
    return [claim for claim in _claims_of(data) if allowed_urls is None or claim["url"] in allowed_urls]


# --- storing and checking -----------------------------------------------------------------------------------------------

def _n(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def _excerpt(page: search.Page | None, quotes: list[str]) -> str:
    if page is None or page.read != "ok":
        return ""
    text = page.text
    t = norm(text)
    for q in quotes:
        i = t.find(norm(q)[:60]) if q else -1
        if i > EXCERPT - 800:       # (the quote is further down: the excerpt shows the part around it)
            j = max(0, int(i * len(text) / max(1, len(t))) - 1500)
            return ("… " + text[j:j + EXCERPT - 2]).strip()
    return text[:EXCERPT]


def _store(sid: int, inv_source: dict[str, Any] | None, inv_claims: list[dict[str, Any]], found: list[dict[str, Any]], r: _Run, *, store_web: bool = True) -> None:
    """Reuse sources and claims so previous research, citations and user corrections keep their identifiers."""
    with db.session() as s:
        row = s.get(PrepSession, sid)
        if row is None:
            return
        application = s.get(Application, row.application_id) if row.application_id else None
        application_url = application.job.apply_url if application is not None and application.job is not None else ""
        if application_url and employers.detect(application_url)["kind"] not in ("page", "builtin"):
            application_url = ""
        before = s.query(PrepClaim).filter_by(session_id=sid).all()
        by_claim = {(c.source_id, _n(c.topic), _n(c.statement), c.evidence_kind or ""): c for c in before}
        with_verified_source = {(_n(c.topic), _n(c.statement)) for c in before if c.verified}
        sources = s.query(PrepSource).filter_by(session_id=sid).all()
        if inv_source is not None:
            reuse = next((x for x in sources if not x.url), None)
            src = reuse or PrepSource(session_id=sid, url="", final_url="", kind="employer", read="ok")
            src.title, src.excerpt, src.published, src.fetched_at = inv_source["title"], inv_source["excerpt"], inv_source["published"], inv_source["fetched_at"]
            src.fingerprint = fingerprint(inv_source["excerpt"])
            s.add(src)
            s.flush()
            for c in inv_claims:
                if (src.id, _n(c["topic"]), _n(c["statement"]), "") in by_claim:
                    continue
                # (the program read the invitation itself: a quote taken from it is verified)
                s.add(PrepClaim(session_id=sid, topic=c["topic"], statement=c["statement"], status="confirmed", source_id=src.id, quote=c["quote"],
                                verified=bool(c["quote"]), scope="", said_on=c.get("said_on") or ""))
        if not store_web:
            return
        by_key = {_key(url): x for x in sources if x.url for url in (x.url, x.final_url) if url}
        by_page: dict[int, PrepSource] = {}

        def source_for(url: str, kind: str) -> PrepSource:
            k = _key(url)
            page = r.pages.get(k)
            x = by_key.get(k) or (by_page.get(id(page)) if page is not None else None)
            res = r.snippets.get(k)
            if x is not None:
                by_key[k] = x
                if res is not None and res.snippet:
                    x.access = {**(x.access or {}), "snippet": res.snippet[:EXCERPT]}
                return x
            title = (page.title or page.extra.get("title") or "") if page is not None else (res.title if res is not None else "")
            detected = kind_of(page.final_url if page and page.read == "ok" else url, row.company, title, application_url=application_url)
            kind = kind if detected == "other" and kind in ("candidate", "guide") else detected
            snippet = res.snippet[:EXCERPT] if res is not None else ""
            x = PrepSource(session_id=sid, url=url[:2000], title=title[:300], kind=kind, read="search_only", excerpt=snippet, access={"snippet": snippet})
            s.add(x)
            s.flush()
            by_key[k] = x
            if page is not None:
                by_page[id(page)] = x
            return x

        # every page the program read is a source, with a claim from it or not (what was looked at is shown)
        for page in {id(p): p for p in r.pages.values()}.values():
            if page.extra.get("url"):
                source_for(page.extra["url"], str(page.extra.get("kind") or ""))
        added, checks, confirmable = [], [], []
        for c in found:
            if not c["quote"] and (_n(c["topic"]), _n(c["statement"])) in with_verified_source:
                continue
            src = source_for(c["url"], c["source_kind"]) if c["url"].startswith(("http://", "https://")) and _key(c["url"]) else None
            page = r.pages.get(_key(c["url"]))
            snippet = (c["source_kind"] == "search_snippet" or
                       (_key(c["url"]) in r.snippets and (page is None or page.read != "ok")))
            evidence_kind = "search_snippet" if snippet else ""
            key = (src.id if src is not None else None, _n(c["topic"]), _n(c["statement"]), evidence_kind)
            if key not in by_claim:
                row_c = _claim(sid, src, c, evidence_kind)
                s.add(row_c)
                added.append(row_c)
                by_claim[key] = row_c
            row_c = by_claim[key]
            if row_c.verified or row_c.correction is not None or evidence_kind or src is None:
                continue
            if not row_c.quote and c["quote"]:
                row_c.quote = c["quote"]
            checks.append(row_c)
            if c["status"] == "confirmed" and c["source_kind"] != "candidate" and src.kind in ("employer", "platform"):
                confirmable.append(row_c)
        s.flush()
        r.check_ids = {c.id for c in checks}
        r.confirmable = {c.id for c in confirmable}
    r.step("stored", f"{len(added)} claims")


def _claim(sid: int, src: PrepSource | None, c: dict[str, Any], evidence_kind: str) -> PrepClaim:
    status = "reported" if c["status"] == "confirmed" else c["status"]
    return PrepClaim(session_id=sid, source_id=src.id if src is not None else None, topic=c["topic"], statement=c["statement"],
                     status=status, evidence_kind=evidence_kind, quote=c["quote"], scope=c["scope"], said_on=c["said_on"])


def _check(r: _Run, provider: str) -> None:
    """The program's own check: for each claim with a quote, the page it says it comes from is read (when it was not
    yet - at most LIMITS[mode]["checks"] pages, within the time) and the quote looked for in it. A source the program
    read gets its read state and an excerpt; one it did not get to stays "search_only" and says nothing it did not see."""
    with db.session() as s:
        claims = s.query(PrepClaim).filter(PrepClaim.session_id == r.sid, PrepClaim.source_id.isnot(None)).all()
        sources = {x.id: x for x in s.query(PrepSource).filter(PrepSource.session_id == r.sid, PrepSource.url != "")}
        todo = []
        for c in claims:
            x = sources.get(c.source_id)
            if x is not None and c.correction is None and c.id in r.check_ids and not c.evidence_kind:
                todo.append((c.id, x.id, x.url, c.quote or ""))
    # (the pages of quotes first: those are what the check is for; the others are read to say what they are, when time is left)
    wanted = list(dict.fromkeys([url for _, _, url, q in todo if q and _key(url) not in r.pages] + [url for _, _, url, q in todo if _key(url) not in r.pages]))
    if wanted and provider != "none":
        r.step("checking", min(len(wanted), r.lim["checks"]))
    for url in wanted[:r.lim["checks"]]:
        if r.cancelled() or r.late():
            break
        r.read(url)
    attention: list[tuple[int, str, search.Page]] = []
    with db.session() as s:
        quotes: dict[int, list[str]] = {}
        for cid, xid, url, q in todo:
            page = r.pages.get(_key(url))
            c = s.get(PrepClaim, cid)
            if c is None or c.correction is not None:
                continue
            c.verified = bool(q) and page is not None and page.read == "ok" and quote_in(q, page.text)
            if c.verified:
                quotes.setdefault(xid, []).append(q)
                if cid in r.confirmable and page is not None and _domain(url) == _domain(page.final_url):
                    c.status = "confirmed"
        for xid, x in ((x.id, x) for x in s.query(PrepSource).filter(PrepSource.session_id == r.sid, PrepSource.url != "")):
            page = r.pages.get(_key(x.url))
            if page is None:
                continue
            if page.handoff and page.handoff.todo_id is not None:
                continue
            access = dict(x.access or {})
            if access.get("state") == "skipped":
                continue
            needs_user = page.read == "blocked" and page.why in ("check_page", "login_wall", "http_401", "http_403")
            state = ("retrieved" if page.read == "ok" else "awaiting_human" if needs_user else "restricted" if page.read == "blocked"
                     else "timed_out" if page.why == "timeout" else "failed")
            x.access = {**access, "state": state, "reason": page.why, "attempted_at": _iso()}
            if page.read == "ok" or (x.read not in ("ok", "user_provided") and (page.read != "error" or not access.get("snippet"))):
                x.read = page.read
                x.final_url = (page.final_url if page.read == "ok" else "")[:2000]
                x.fetched_at = now() if page.read == "ok" else x.fetched_at
            x.title = x.title or page.title[:300]
            if page.read == "ok":
                x.excerpt = _excerpt(page, quotes.get(xid, []))
                x.fingerprint = fingerprint(page.text)
                for card in s.query(Todo).filter_by(kind="research_access", ref=_source_ref(r.sid, xid), status="open"):
                    card.status, card.done_at = "done", now()
            if needs_user and x.read not in ("ok", "user_provided"):
                attention.append((xid, x.url, page))
        verified = sum(1 for cid, *_ in todo if (c := s.get(PrepClaim, cid)) is not None and c.verified)
    r.step("checked", f"{verified} verified")
    if not r.cancelled():
        for source_id, url, page in attention:
            todo_id = _ask_about_source(r.sid, source_id, url, page.why)
            if todo_id and page.handoff:
                page.handoff.bind(todo_id)


def _source_ref(session_id: int, source_id: int) -> str:
    return f"prep:{session_id}:source:{source_id}"


def _park_source(r: _Run, url: str, page: search.Page) -> None:
    """Publish the intervention before proceeding to the next source."""
    visit = page.handoff
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        row = s.get(PrepSession, r.sid)
        if row is None or sessions.research_of(row)["state"] == "cancelled":
            visit.stop.set()
            return
        existing = s.query(PrepSource).filter_by(session_id=r.sid).all()
        source = next((x for x in existing if any(_key(value) == _key(url) for value in (x.url, x.final_url) if value)), None)
        if source is not None and (source.read in ("ok", "user_provided") or (source.access or {}).get("state") == "skipped"):
            visit.stop.set()
            return
        if source is None:
            result = r.snippets.get(_key(url))
            title = (result.title if result and result.title else page.title)[:300]
            application = s.get(Application, row.application_id) if row.application_id else None
            application_url = application.job.apply_url if application and application.job else ""
            if application_url and employers.detect(application_url)["kind"] not in ("page", "builtin"):
                application_url = ""
            source = PrepSource(session_id=r.sid, url=url[:2000], title=title,
                                kind=kind_of(url, row.company, title, application_url=application_url), read="blocked")
            s.add(source)
        snippet = r.snippets.get(_key(url))
        access = dict(source.access or {})
        if snippet and snippet.snippet:
            source.excerpt = snippet.snippet[:EXCERPT]
            access["snippet"] = source.excerpt
        source.read = "blocked"
        source.access = {**access, "state": "awaiting_human", "reason": page.why, "attempted_at": _iso()}
        s.flush()
        source_id = source.id
    todo_id = _ask_about_source(r.sid, source_id, url, page.why)
    if todo_id:
        visit.bind(todo_id)
    else:
        visit.stop.set()


def _ask_about_source(session_id: int, source_id: int, url: str, reason: str) -> int | None:
    from .. import notify
    from ..say import say as T

    with db.session() as s:
        row = s.get(PrepSession, session_id)
        if row is None or sessions.research_of(row)["state"] == "cancelled":
            return None
        company, role = row.company, row.role
    return notify.add_todo("research_access", T("server.research.accessTitle", site=_site(url)),
                    body=T("server.research.accessBody", company=company, role=role), ref=_source_ref(session_id, source_id),
                    payload={"session_id": session_id, "source_id": source_id, "url": url, "reason": reason})


def intervene(todo_id: int, action: str, excerpt: str = "") -> dict[str, Any]:
    """Skip a blocked source or queue analysis of public text the applicant chooses to share."""
    from .. import tasks
    from ..say import say as T
    from . import source_browser

    excerpt = (excerpt or "").strip()
    if action not in ("skip", "provide", "open", "resume") or (action == "provide" and not 0 < len(excerpt) <= EXCERPT):
        raise ValueError(T("server.research.invalidExcerpt", limit=EXCERPT))
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        card = s.get(Todo, todo_id)
        if card is None or card.kind != "research_access":
            raise KeyError(todo_id)
        if card.status != "open":
            return {"state": card.status}
        sid, xid = card.payload["session_id"], card.payload["source_id"]
        source = s.get(PrepSource, xid)
        if source is None or source.session_id != sid:
            raise KeyError(xid)
        if action == "resume":
            return {"state": "checking" if source_browser.resume(todo_id) else "unavailable"}
        if action == "open":
            if card.payload.get("reason") != "check_page":
                return {"state": "unavailable"}
            if not source_browser.open_for(todo_id, source.url):
                return {"state": "unavailable"}
            source.access = {**(source.access or {}), "state": "awaiting_human", "reason": "check_page"}
            return {"state": "opening"}
        if action == "skip":
            source.access = {**(source.access or {}), "state": "skipped", "reason": "user_skipped"}
            card.status, card.done_at = "dismissed", now()
            source_browser.close(todo_id)
            return {"state": "skipped"}
        ref = card.ref
    source_browser.close(todo_id)
    task_id = tasks.enqueue("prep_research", ref=ref, payload={"session_id": sid, "source_id": xid, "todo_id": todo_id, "excerpt": excerpt}, priority=80)
    return {"state": "queued", "task_id": task_id}


def browser_source_ended(todo_id: int, reason: str) -> None:
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        card = s.get(Todo, todo_id)
        if card is not None and card.status == "open":
            source = s.get(PrepSource, card.payload["source_id"])
            if source is not None and (source.access or {}).get("state") == "awaiting_human":
                source.access = {**source.access, "state": "timed_out" if reason == "timeout" else "restricted", "reason": reason}


def queue_browser_source(todo_id: int, page: search.Page) -> None:
    from .. import tasks

    with db.session() as s:
        card = s.get(Todo, todo_id)
        if card is None or card.status != "open":
            return
        ref, sid, xid = card.ref, card.payload["session_id"], card.payload["source_id"]
    tasks.enqueue("prep_research", ref=ref, payload={"session_id": sid, "source_id": xid, "todo_id": todo_id,
                  "excerpt": page.text[:8000], "browser_source": {"url": page.final_url, "title": page.title[:300]}}, priority=80)


def analyze_excerpt(todo_id: int, excerpt: str, browser_source: dict[str, str] | None = None) -> dict[str, Any]:
    """Analyze only the submitted evidence for this source."""
    with db.session() as s:
        card = s.get(Todo, todo_id)
        if card is None or card.kind != "research_access" or card.status != "open":
            return {"state": "cancelled"}
        sid, xid = card.payload["session_id"], card.payload["source_id"]
        source, row = s.get(PrepSource, xid), s.get(PrepSession, sid)
        if row is None or source is None or source.session_id != sid:
            return {"state": "cancelled"}
        url, title = source.url, source.title
        facts = {"round": _round_text(row)}
        _, invitation, summary = _invitation(s, row)
    r = _Run(sid, "quick")
    provenance = "PAGE (read in the resumed browser)" if browser_source else "USER-PROVIDED EXCERPT (page not independently read)"
    material = [f"=== {provenance} {url}\nTitle: {title}\n{excerpt}"]
    found = _extract(r, facts, _known_text(invitation, summary), material, strict=True, allowed_urls={url})
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        card, source = s.get(Todo, todo_id), s.get(PrepSource, xid)
        if card is None or card.status != "open" or source is None:
            return {"state": "cancelled"}
        if browser_source:
            source.access = {**(source.access or {}), "state": "retrieved", "reason": ""}
            source.read, source.final_url, source.fetched_at = "ok", browser_source["url"][:2000], now()
            source.excerpt, source.fingerprint = excerpt[:EXCERPT], fingerprint(excerpt)
            source.title = source.title or browser_source["title"]
        else:
            source.access = {**(source.access or {}), "state": "provided", "reason": "", "provided_excerpt": excerpt, "provided_at": _iso()}
        if not browser_source and source.read != "ok":
            source.read, source.excerpt, source.fingerprint = "user_provided", excerpt, fingerprint(excerpt)
        evidence_kind = "" if browser_source else "user_provided"
        prior = {(_n(c.topic), _n(c.statement)): c for c in s.query(PrepClaim).filter_by(session_id=sid, source_id=xid, evidence_kind=evidence_kind)}
        for c in found:
            key = (_n(c["topic"]), _n(c["statement"]))
            if c["quote"] and not quote_in(c["quote"], excerpt):
                c["quote"] = ""
            old = prior.get(key)
            claim = old or _claim(sid, source, c, evidence_kind)
            if browser_source and c["quote"] and not claim.correction and not claim.verified:
                claim.quote, claim.verified = c["quote"], True
                if c["status"] == "confirmed" and c["source_kind"] not in ("candidate", "search_snippet") and source.kind in ("employer", "platform"):
                    claim.status = "confirmed"
            if old is None:
                s.add(claim)
                prior[key] = claim
        card.status, card.done_at = "done", now()
    try:
        synthesize(sid)
    except Exception:  # noqa: BLE001 - stored evidence stays visible if summary generation fails
        log.exception("could not sum up the supplemented research of session %s", sid)
    return {"state": "done", "session_id": sid, "source_id": xid}


# --- cancelling -------------------------------------------------------------------------------------------------------------

def cancel(session_id: int) -> dict[str, Any]:
    """Stop the session's research: a queued task is cancelled (tasks.cancel); a running one is told through the
    session's research.state = "cancelled" and stops at its next step. Returns {"state": the research state after this
    ("cancelled", or what it was when nothing was queued or running), "task_cancelled": bool}. KeyError: no such
    session."""
    from .. import tasks
    from . import source_browser

    sid = int(session_id)
    state = sessions.research_state(sid)
    with db.session() as s:
        row = s.get(PrepSession, sid)
        tid = sessions.research_of(row).get("task_id") if row is not None else None
        ids = [tid] if tid and state in ("queued", "running") else []
        prefix = f"prep:{sid}:source:"
        ids += [t.id for t in s.query(Task).filter(Task.kind == "prep_research", (Task.ref == ref_research(sid)) | Task.ref.startswith(prefix), Task.status.in_(("queued", "held", "waiting_human")))
                if t.id not in ids]
        for card in s.query(Todo).filter(Todo.kind == "research_access", Todo.ref.startswith(prefix), Todo.status == "open"):
            source_browser.close(card.id)
            card.status, card.done_at = "dismissed", now()
            source = s.get(PrepSource, (card.payload or {}).get("source_id"))
            if source is not None:
                source.access = {**(source.access or {}), "state": "cancelled", "reason": "cancelled"}
    # (a running research sees this at its next step, ends there and writes when it ended)
    if state in ("queued", "running"):
        sessions.note_research(sid, state="cancelled", finished_at=_iso() if state == "queued" else None, step="cancel_asked")
        state = "cancelled"
    done = False
    for t in ids:
        try:
            tasks.cancel(int(t))
            done = True
        except (KeyError, ValueError):      # (tasks.NotNow is a ValueError: it is running already, or it has ended)
            pass
    return {"state": state, "task_cancelled": done}


# --- what the claims add up to -----------------------------------------------------------------------------------------------

FIELDS = ("format", "platform", "structure", "count", "duration", "scoring", "areas", "language", "other")


def _synth_schema() -> dict[str, Any]:
    from .. import llm
    from .content import STATUSES

    ids = {"type": "array", "items": {"type": "integer"}}
    status = {"type": "string", "enum": list(STATUSES)}
    return llm.obj({
        "overview": {"type": "array", "items": llm.obj({"field": {"type": "string", "enum": list(FIELDS)}, "label": {"type": "string"}, "value": {"type": "string"},
                                                         "status": status, "claim_ids": ids})},
        "components": {"type": "array", "items": llm.obj({"key": {"type": "string"}, "name": {"type": "string"}, "summary": {"type": "string"}, "format": {"type": "string"},
                                                           "minutes": {"type": ["integer", "null"]}, "areas": {"type": "array", "items": {"type": "string"}},
                                                           "status": status, "claim_ids": ids})},
        "unknown": {"type": "array", "items": {"type": "string"}}})


def assessment_of(got: Any, claim_ids: set[int]) -> dict[str, Any]:
    """The model's summary, checked: every value cites claims of the session (an id of none is dropped; a value left
    citing nothing is dropped, unless it says "unknown"); a part needs a name and a claim; keys are slugs, once each;
    sizes capped. ValueError: not a summary at all. Returns {overview, components, unknown} (made_at and from_claims are
    the caller's)."""
    from .content import STATUSES, _slug

    if not isinstance(got, dict) or not ({"overview", "components"} & set(got)):
        raise ValueError("the model's answer is not a summary of the claims")

    def cites(v: Any) -> list[int]:
        return [c for c in dict.fromkeys(int(x) for x in (v if isinstance(v, list) else []) if str(x).lstrip("-").isdigit()) if c in claim_ids]

    def line(v: Any, n: int = 500) -> str:
        return " ".join(str(v if v is not None else "").split())[:n]

    overview = []
    for o in (got.get("overview") if isinstance(got.get("overview"), list) else [])[:20]:
        if not isinstance(o, dict) or not line(o.get("value")):
            continue
        status, ids = (o.get("status") if o.get("status") in STATUSES else "unknown"), cites(o.get("claim_ids"))
        if not ids and status != "unknown":
            continue
        overview.append({"field": o.get("field") if o.get("field") in FIELDS else "other", "label": line(o.get("label"), 80) or str(o.get("field") or "other"),
                         "value": line(o.get("value")), "status": status, "claim_ids": ids})
    components, keys = [], set()
    for p in (got.get("components") if isinstance(got.get("components"), list) else [])[:12]:
        if not isinstance(p, dict) or not line(p.get("name"), 120):
            continue
        ids = cites(p.get("claim_ids"))
        if not ids:
            continue        # (a part no claim shows is not a part of this round)
        key = _slug(p.get("key")) or _slug(p.get("name")) or f"part-{len(components) + 1}"
        while key in keys:
            key += "-2"
        keys.add(key)
        try:
            minutes = int(p["minutes"]) if p.get("minutes") not in (None, "") else None
        except (TypeError, ValueError):
            minutes = None
        components.append({"key": key, "name": line(p.get("name"), 120), "summary": line(p.get("summary")), "format": line(p.get("format"), 200),
                           "minutes": minutes if minutes is not None and 0 < minutes <= 600 else None,
                           "areas": [x for x in (line(a, 120) for a in (p.get("areas") if isinstance(p.get("areas"), list) else [])[:10]) if x],
                           "status": p.get("status") if p.get("status") in STATUSES else "unknown", "claim_ids": ids})
    unknown = [x for x in (line(u, 300) for u in (got.get("unknown") if isinstance(got.get("unknown"), list) else [])[:20]) if x]
    return {"overview": overview, "components": components, "unknown": unknown}


def synthesize(session_id: int) -> dict[str, Any]:
    """Sum up what the session's claims say about the round (a task body; also the end of every research that
    finished): PrepSession.assessment = {made_at, from_claims: [the claim ids given], overview, components, unknown}
    (assessment_of). The model gets the round's kind, every claim (an applicant's correction over the original, the
    claim's status, scope, date and kind of source) and what was not found - nothing else. Without claims nothing is
    asked: the summary says what is unknown. Returns {"session_id", "assessment"}. KeyError: no such session;
    ValueError: an answer that is not a summary; llm.LLMError: the model could not be reached."""
    from .. import llm
    from ..say import language_name
    from . import prompts

    sid = int(session_id)
    with db.session() as s:
        row = s.get(PrepSession, sid)
        if row is None:
            raise KeyError(session_id)
        rounds = _round_text(row)
        unknown = _strings(sessions.research_of(row).get("unknown"), 60, 500)
        sources = {x.id: x for x in s.query(PrepSource).filter_by(session_id=sid)}
        claims = []
        for c in s.query(PrepClaim).filter_by(session_id=sid).order_by(PrepClaim.id):
            corr = c.correction or {}
            src = sources.get(c.source_id) if c.source_id else None
            claims.append((c.id, f"- [{c.id}] {corr.get('status') or c.status}{' (corrected by the applicant)' if corr else ''} - {c.topic}: "
                                 f"{' '.join(str(corr.get('statement') or c.statement or '').split())[:400]}"
                                 + (f" (applies to: {c.scope})" if c.scope else "") + (f" (said on: {c.said_on})" if c.said_on else "")
                                 + (f" (source: {src.kind})" if src is not None else "")
                                 + (f" (evidence: {c.evidence_kind})" if c.evidence_kind else "")))
    ids = {i for i, _ in claims}
    if not claims:
        got = {"overview": [], "components": [], "unknown": unknown[:20]}
    else:
        lang = language_name(str(db.get_setting("ui.lang") or "zh"))
        prompt = "\n".join(["# The round", rounds, "", "# The claims", *[t for _, t in claims], "", "# Looked for and not found", *([f"- {u}" for u in unknown] or ["(nothing listed)"]),
                            "", "# Language", f"Write labels, values, summaries and what is unknown in {lang}; keep names, technical terms and the platform's own words as they are."])
        got = assessment_of(llm.json(prompt, _synth_schema(), system=prompts.SYNTH_SYSTEM, max_tokens=6000), ids)
    out = {"made_at": _iso(), "from_claims": sorted(ids), **got}
    with db.session() as s:
        row = s.get(PrepSession, sid)
        if row is None:
            raise KeyError(session_id)      # (deleted while it was being written)
        row.assessment = out
        row.updated_at = now()
    return {"session_id": sid, "assessment": out}
