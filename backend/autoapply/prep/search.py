"""Searching the web and reading a page, for the research of a round (research.py) - one interface over the ways the
program can do it.

STUB: the research agent implements this module. The signatures and the shapes below are the specification; keep them.

The ways (the setting ``prep.search.provider``: auto | model | browser | brave | searxng, default auto):
- model: the model's own web search, when the configured AI is the Claude subscription (the bundled CLI with ONLY
  WebSearch and WebFetch allowed - a separate entry point in llm_sdk for research; the existing one stays tools=[]).
  With this provider research.run lets the model search and fetch itself; ``search()`` / ``read()`` below are the
  program's own and are still used for the program's check of quotes;
- browser: the program's browser on Bing (``prep.search.engine`` = google for Google), a throw-away context with no
  saved sign-ins, paced like a person;
- brave: the Brave Search API with the secret ``prep_brave_key``;
- searxng: a SearXNG instance at ``prep.search.searxng_url``.
``auto`` picks model -> browser -> brave / searxng (when configured). With nothing usable there is no web search; the
session still works from the invitation, the posting and the applicant's material, and says so.

Never: the applicant's name, mail, résumé or the invitation's text in a query; a spoofed user agent; working around a
CAPTCHA, a bot check or a login wall (that page is "blocked", and the engine that showed one is not used again in the
same run).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Result:
    """One search result: the address (unwrapped from the engine's redirect), its title and the snippet the engine
    showed."""

    url: str
    title: str = ""
    snippet: str = ""


@dataclass
class Page:
    """A page as the program read it.

    ``read``: "ok" (text is the page's readable text), "blocked" (a bot check, a login wall, a refusal - text empty),
    "error" (it could not be fetched: timeout, not HTML, too big, a private address - text empty). ``why``: a short
    plain-English reason when read is not "ok"."""

    final_url: str
    title: str = ""
    text: str = ""
    read: str = "ok"
    why: str = ""
    extra: dict = field(default_factory=dict)      # anything else worth keeping (the engine, the HTTP status)


class Blocked(Exception):
    """The search engine showed a check page: it is not used again in this run."""


def state() -> dict:
    """How the web can be searched now, for the session page and the research.

    Returns {"provider": "model" | "browser" | "brave" | "searxng" | "none" (the one ``auto`` or the setting picks
    now), "ready": bool (it can be used now), "setting": the value of prep.search.provider, "engine": "bing" | "google"
    (for the browser), "why": "" or a short plain-English reason when not ready (no Claude subscription, no browser,
    no Brave key ...)}. Reads settings only; quick; never searches."""
    raise NotImplementedError("the research agent implements this")


def search(query: str, *, limit: int = 8) -> list[Result]:
    """Search the web with the program's provider (the browser, Brave or SearXNG - as state() picks; with provider
    "model", the first of the others that is usable). ``query`` is made by the caller from company, role title, stage and
    topic words only. Returns at most ``limit`` results, in the engine's order, addresses unwrapped from the engine's
    redirects ([] when nothing usable is configured or nothing was found). Raises Blocked when the engine shows a check
    page."""
    raise NotImplementedError("the research agent implements this")


def read(url: str) -> Page:
    """Read one public page: an anonymous HTTP GET first (through net's proxy setting, a short timeout, HTML only, size
    limited, public http(s) addresses only - no private / loopback address, checked again on every redirect); when that
    is refused, the program's browser in a context with no saved sign-ins. Never raises for a page that cannot be read:
    returns a Page with read "blocked" or "error" and why."""
    raise NotImplementedError("the research agent implements this")
