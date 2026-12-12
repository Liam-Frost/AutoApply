"""Read public recruitment entry points without following ambient page requests."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

import httpx

from .. import employers
from . import public


_ACTION = re.compile(
    r"^(?:(?:view|browse|search|see|explore|find) (?:for )?(?:all |our )?(?:open |current |available )?"
    r"(?:jobs|openings|positions|roles|opportunities)|job search|open positions|"
    r"(?:(?:staff|faculty|student|academic|current|available|external|internal|all|job|open) ){1,3}"
    r"(?:jobs|positions|postings|opportunities|vacancies|openings))"
    r"(?: for .+| directly on (?:Ashby|Greenhouse|Lever))?[.!]?$", re.I)
_ACCOUNT = re.compile(
    r"/(?:login|sign[-_]?in|register|join|my-profile|userhome|introduceyourself|tc-join|talent[-_]communit(?:y|ies))(?:/|$)", re.I)


@dataclass(frozen=True)
class Candidate:
    url: str
    reason: str
    info: dict | None = None


class _Links(HTMLParser):
    """Extract navigation evidence only. A script or footer cannot authorize navigation."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.stack: list[tuple[str, str]] = []
        self.owners: set[str] = set()
        self.og_title = ""
        self.description = ""
        self.title = ""
        self.anchor = None
        self.label = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        role = self.stack[-1][1] if self.stack else "link"
        if role != "indirect":
            if tag in {"footer", "template", "noscript"} or a.get("role") == "contentinfo":
                role = "indirect"
            elif tag == "nav":
                role = "link"
            elif re.search(r"\b(jobs?|careers?|openings|vacancies|positions)\b",
                           " ".join(a.get(k) or "" for k in ("id", "class", "aria-label")), re.I):
                role = "listing"
        if tag == "meta" and a.get("property") == "og:site_name" and a.get("content"):
            self.owners.add(a["content"].strip().casefold())
        if tag == "meta" and a.get("property") == "og:title":
            self.og_title = " ".join((a.get("content") or "").split())
        if tag == "meta" and a.get("property") == "og:description":
            self.description = " ".join((a.get("content") or "").split())
        if tag == "a" and a.get("href"):
            self.anchor = len(self.links)
            self.label = ""
            self.links.append((a["href"], role))
        if tag == "iframe" and a.get("src"):
            self.links.append((a["src"], "indirect" if role == "indirect" else "embed"))
        if tag == "script" and a.get("src"):
            self.links.append((a["src"], "indirect"))
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
                        "meta", "param", "source", "track", "wbr"}:
            self.stack.append((tag, role))

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] == "title":
            self.title += data
        if self.anchor is not None and self.stack and self.stack[-1][0] not in ("script", "style"):
            self.label += data

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            href, role = self.links[self.anchor]
            if role == "link" and _ACTION.fullmatch(" ".join(self.label.split())):
                self.links[self.anchor] = (href, "listing")
            self.anchor = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def verified(self, kind, name, board, html):
        owners = self.owners.copy()
        title = " ".join(self.title.split())
        if kind in {"eightfold", "oracle"}:
            owners = {s.removeprefix("careers at ").removesuffix(" careers") for s in owners}
            if title.casefold().startswith("careers at "):
                owners.add(title[11:].strip().casefold())
            elif re.fullmatch(r"[^|]+ Careers \| .+ \| [^|]+", title):
                owners.add(title.split(" | ")[0].removesuffix(" Careers").casefold())
                owners.add(title.rsplit(" | ", 1)[1].casefold())
        if kind in {"lever", "ashby"}:
            owners = {s.removesuffix(" jobs") for s in owners}
        if kind == "workday":
            tenant = board[1].split(".")[0]
            # The public board declares its tenant, site and employer introduction independently.
            if (re.search(r"""\btenant:\s*["']""" + re.escape(tenant) + r"""["']""", html)
                    and re.search(r"""\bsiteId:\s*["']""" + re.escape(board[2]) + r"""["']""", html)
                    and re.match(r"^(?:The )?" + re.escape(name.strip()) + r" (?:is|has|offers|provides)\b",
                                 self.description, re.I)):
                owners.add(name.strip().casefold())
        if kind == "lever" and self.og_title.casefold().endswith(" jobs"):
            owners.add(self.og_title[:-5].strip().casefold())
            if title and " - " not in title:
                owners.add(title.casefold().removesuffix(" jobs"))
        if kind == "lever" and title.endswith(" Jobs"):
            owners.add(title.removesuffix(" Jobs").casefold())
        if kind == "ashby" and " @ " in title:
            owners.add(title.rsplit(" @ ", 1)[1].casefold())
        elif kind == "ashby" and title.endswith(" Jobs"):
            owners.add(title.removesuffix(" Jobs").casefold())
        if kind == "greenhouse":
            match = re.fullmatch(r"(?:Job Application for .+ at |Jobs at |Current openings at )(.+)", title, re.I)
            if match:
                owners.add(match[1].casefold())
        return bool(name.strip()) and owners == {name.strip().casefold()}


def _board(url: str) -> tuple[str, ...] | None:
    """Return the concrete board identity, excluding locale and search terms."""
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.hostname.startswith("www.") or _ACCOUNT.search(parsed.path) or any(
        part in {".", ".."}
        for part in parsed.path.split("/")
    ):
        return None
    info = employers.detect(url)
    kind, ref = info["kind"], info["ref"]
    if kind in {"lever", "greenhouse", "ashby", "smartrecruiters"}:
        ids = (ref.get("company") or ref["board"],)
        if ids[0].lower() in {"api", "embed", "jobs", "login", "search"}:
            return None
    elif kind == "oracle" and not re.match(r"^/hcmUI/CandidateExperience/[\w-]+/sites/[\w-]+(?:/|$)", parsed.path):
        return None
    elif kind in ("workday", "oracle"):
        ids = (ref["host"], ref["site"])
    elif kind == "eightfold":
        ids = (ref["host"],)
    else:
        return None
    if all(re.fullmatch(r"[a-zA-Z0-9_-]+", part) or
           (part == parsed.hostname and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", part)) for part in ids):
        return (kind, *ids)
    return None


def _public_host(host: str) -> bool:
    if len(host) > 253:
        return False
    labels = host.split(".")
    if len(labels) < 2 or labels[-1] in {"local", "localhost", "internal"}:
        return False
    return bool(re.fullmatch(r"[a-z]{2,63}", labels[-1])) and all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in labels[:-1]
    )


def _public_link(base: str, href: str) -> str | None:
    try:
        url = urljoin(base, href)
        u = urlsplit(url)
        host = u.hostname or ""
        if re.search(r"(?:^|[/;&])(?:j?session(?:id)?|sid|token|auth|secret|password|signature|api[_-]?key)[=/;]",
                     unquote(u.path), re.I):
            return None
        if any(re.search(r"(?:token|secret|password|session|signature|api[_-]?key|authorization|^auth$)", k, re.I)
               for k, _ in parse_qsl(u.query, keep_blank_values=True) + parse_qsl(u.fragment, keep_blank_values=True)):
            return None
        if (u.scheme == "https" and u.netloc.lower() == host and "\\" not in url
                and _public_host(host)):
            return url
    except ValueError:
        pass
    return None


def _listings(page, current):
    """Repeated, distinct platform job links are a list. Neither footers nor scripts count."""
    candidates = []
    jobs = {}
    for href, evidence in page.links:
        dest = _public_link(current, href)
        if not dest or _ACCOUNT.search(urlsplit(dest).path):
            continue
        target = _board(dest)
        path = urlsplit(dest).path
        if target and evidence == "link":
            if ((target[0] == "greenhouse" and re.fullmatch(r"/[\w-]+/jobs/\d+/?", path)) or
                    (target[0] in ("ashby", "lever") and re.fullmatch(r"/[\w-]+/[0-9a-f-]{36}/?", path, re.I))):
                jobs.setdefault(target, set()).add(path.rstrip("/"))
        candidates.append((dest, target, evidence))
    for dest, target, evidence in candidates:
        if evidence == "link" and len(jobs.get(target, ())) >= 2 and urlsplit(dest).path.rstrip("/") in jobs[target]:
            evidence = "listing"
        yield dest, target, evidence


def inspect_site(url: str, name: str, *, transport: httpx.BaseTransport | None = None,
                 excluded=(), rendered=None) -> list[Candidate]:
    """Inspect an already configured public URL. No login state or automatic redirects."""
    origin = _public_link("", url)
    if not origin:
        return [Candidate(url, "confirm")]
    visited: set[str] = set()
    scheduled = set()
    excluded_boards = {_board(link) for link in excluded} - {None}
    result: dict[str, str] = {}
    identified = {}
    queue = deque([(origin, _board(origin))])
    with httpx.Client(transport=transport, follow_redirects=False, timeout=15) as client:
        while queue:
            current, board = queue.popleft()
            if current in visited or current in excluded or board in excluded_boards:
                continue
            if len(visited) >= 24:
                result[current] = "limited"
                continue
            visited.add(current)
            client.cookies.clear()
            try:
                if board and board[0] == "workday" and transport is None:
                    response = public._send(client, "GET", current)
                else:
                    response = client.get(current)
                if response.has_redirect_location:
                    dest = _public_link(current, response.headers["location"])
                    if not dest or _ACCOUNT.search(urlsplit(dest).path):
                        result[current] = "confirm"
                        continue
                    target = _board(dest)
                    same_host = urlsplit(current).hostname == urlsplit(dest).hostname
                    # Greenhouse migrated the very same boards from boards.* to job-boards.*.
                    alias = (board and board[0] == "greenhouse" and
                             urlsplit(current).hostname.replace("boards.", "job-boards.", 1) == urlsplit(dest).hostname)
                    allowed = ((same_host or alias) and target == board) if board else (same_host or bool(target))
                    if dest in visited:
                        result[current] = "redirect_loop"
                    elif allowed:
                        queue.append((dest, target))
                    else:
                        result[dest] = "confirm"
                    continue
                response.raise_for_status()
            except (public.Resting, public.Refused):
                result[current] = "restricted"
                continue
            except httpx.TimeoutException:
                result[current] = "timeout"
                continue
            except httpx.HTTPStatusError as exc:
                result[current] = "restricted" if exc.response.status_code in {401, 403, 429} else "failed"
                continue
            except httpx.HTTPError:
                result[current] = "failed"
                continue
            page = _Links()
            page.feed(response.text)
            page.close()
            if not board and employers.detect(current)["kind"] == "page" and "pcsx" in response.text:
                from .careers_readers import eightfold_domains
                domains = eightfold_domains(response.text)
                if len(domains) == 1:
                    host = urlsplit(current).hostname
                    board = ("eightfold", host)
                    identified[current] = {"kind": "eightfold", "ref": {"host": host}}
            if rendered and not board and urlsplit(current).hostname == urlsplit(origin).hostname:
                page.links.extend(rendered(current))
            if board:
                verified = page.verified(board[0], name, board, response.text)
                result[current] = "verified" if verified else "confirm"
                continue
            confirmations = {}
            for dest, target, evidence in _listings(page, current):
                if target and evidence in {"listing", "embed"}:
                    if target not in scheduled:
                        scheduled.add(target)
                        if target[0] in {"ashby", "lever"} and re.fullmatch(
                                r"/[\w-]+/[0-9a-f-]{36}/?", urlsplit(dest).path, re.I):
                            # The board names the employer even when the first advertised vacancy just closed.
                            dest = urlsplit(dest)._replace(path="/" + target[1], query="", fragment="").geturl()
                        queue.append((dest, target))
                elif target:
                    confirmations.setdefault(target, dest)
                elif evidence in {"listing", "embed"} and urlsplit(dest).hostname != urlsplit(origin).hostname:
                    result.setdefault(dest, "confirm")
            for target, dest in confirmations.items():
                if target not in scheduled:
                    result.setdefault(dest, "confirm")
    return [Candidate(link, reason, identified.get(link)) for link, reason in result.items()]
