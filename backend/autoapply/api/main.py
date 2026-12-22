"""HTTP API + static frontend. Local, single-user: bind to 127.0.0.1 only."""

from __future__ import annotations

from ..say import say as T

import hashlib
import logging
import os
import mimetypes
import re

import shutil
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import joinedload

# Windows takes file types from the registry, which does not know .mjs (the PDF viewer's worker) and on some
# machines maps .js to text/plain; browsers refuse to run module scripts served that way.
from .. import access, quiet, careers, careers_review

quiet.install()      # no console window for anything this server starts
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/javascript", ".js")

from .. import consents, delivery_review, material_inputs, material_versions, material_plans, net, persona, prompts
from . import supplements as supplements_api
from . import onboarding_preview, material_plans as plans_api
from .. import auth, config, context, db, discover, drafts, handlers, humanize, knowledge, lifecycle, llm, mail, mail_cases, messages, notify, secrets, stages, tasks
from ..models import Contact
from ..models import SENT, UNKNOWN, Application, Document, Draft, Job, MailEvent, Notification, Run, Task, Todo, now


def _start_up() -> None:
    """What a copy does once when it becomes the primary: the one-time work of its version, settling what the last
    start or switch left, the last update's outcome."""
    onboarding_preview.cleanup()
    delivery_review.recover_attempts()
    persona.migrate()
    from .. import i18n as _i18n
    from ..sources import watch as _watch

    _i18n.first_run_lang()
    if not db.get_setting("migrated.said_keys"):
        # what the program wrote before its messages had keys (cards, latest events) becomes the message it is, once
        try:
            from .. import say as _say_kept

            logging.getLogger("autoapply").info("found %d kept texts that are messages", _say_kept.recognise_kept())
        except Exception:  # noqa: BLE001 - never a reason not to start; such a text is then shown as written
            logging.getLogger("autoapply").exception("could not find the messages among the kept texts")
        db.set_setting("migrated.said_keys", True)
    if not db.get_setting("migrated.page_ids"):
        _watch.migrate_ids()
        db.set_setting("migrated.page_ids", True)
    if not db.get_setting("migrated.llm_runs"):
        # per-task totals from before every model request was recorded: carried over once, marked as history
        from .. import metering as _metering

        _metering.import_legacy()
        db.set_setting("migrated.llm_runs", True)
    if not db.get_setting("migrated.own_mail"):
        # mail the applicant sent, read before as mail from an employer (a reply was taken for "the employer asks for more")
        try:
            mail.forget_own_mail()
            db.set_setting("migrated.own_mail", True)
        except Exception:  # noqa: BLE001 - never a reason not to start; tried again at the next start
            logging.getLogger("autoapply").exception("could not put the applicant's own mail down as theirs")
    try:      # postings labelled before the fixed list of fields: sorted into it, in the background
        from .. import directions as _directions

        if _directions.unsorted_ids(1):
            tasks.enqueue("directions", ref="unsorted", priority=180)
    except Exception:  # noqa: BLE001 - never a reason not to start; they are sorted at the next start
        logging.getLogger("autoapply").exception("could not queue the sorting of the postings' fields")
    try:      # the mail from before the program read it - back to before the first application - once, in the background
        if mail.back_due() is not None:
            tasks.enqueue("mail", ref="history", payload={"history": True}, priority=150)
    except Exception:  # noqa: BLE001 - never a reason not to start
        logging.getLogger("autoapply").exception("could not queue the reading back of the mail")
    try:      # sites with many notes from before they were distilled: distilled, in the background
        from .. import sites as _sites

        _sites.queue_due()
    except Exception:  # noqa: BLE001 - never a reason not to start
        logging.getLogger("autoapply").exception("could not queue the distilling of the sites' notes")
    try:      # the case files of the mails already placed (mail_cases.py): built once, before anything is placed again
        from .. import mail_cases as _mail_cases

        _mail_cases.backfill()
    except Exception:  # noqa: BLE001 - never a reason not to start; built at the next start
        logging.getLogger("autoapply").exception("could not build the mail case files")
    try:      # mails on a "which application is this?" card: placed again, by their posting's number or title; mails the
        mail.rematch_unplaced()      # program placed on another application than the one they name: moved (also after every mail check)
        mail.move_misplaced()
    except Exception:  # noqa: BLE001 - never a reason not to start
        logging.getLogger("autoapply").exception("could not place the unplaced mails again")
    try:      # every start: confirmations read while an application was taken for unsent; cards of applications that are sent
        from .. import lifecycle as _lifecycle

        mail.reconcile()
        _lifecycle.settle_all()
    except Exception:  # noqa: BLE001 - never a reason not to start
        logging.getLogger("autoapply").exception("could not settle sent applications")
    try:      # a newer price list came with the program: requests that had no price, or an older one, are estimated again
        import json as _json

        from .. import metering as _metering2

        ver = str(_json.loads((Path(_metering2.__file__).parent / "pricing.json").read_text(encoding="utf-8")).get("version") or "")
        if ver and db.get_setting("migrated.pricing_version") != ver:
            _metering2.reprice()
            db.set_setting("migrated.pricing_version", ver)
    except Exception:  # noqa: BLE001
        logging.getLogger("autoapply").exception("could not apply the new price list")
    if not db.get_setting("migrated.submit_policy"):
        from ..agent import work as _agent_work

        before = _agent_work.policy_from_before()
        if before and before != "auto" and consents.revision("web") == 0:
            db.set_setting("submit.policy", before)
        db.set_setting("migrated.submit_policy", True)
    if not db.get_setting("migrated.sites"):
        from .. import sites as _sites_

        _sites_.migrate()
        db.set_setting("migrated.sites", True)
    if not db.get_setting("migrated.programmes_rule"):
        # postings stored before "which programmes is it for" was looked at: those for other programmes that nothing was
        # done with yet are set aside now, the same way new ones are before they are scored
        try:
            from .. import scoring as _scoring
            from ..models import Job as _Job

            with db.session() as s:
                waiting = [j.id for j in s.query(_Job).filter(_Job.status.in_(("new", "scored")), _Job.online == 1) if j.application is None]
            _scoring.set_aside_by_rule(waiting)
        except Exception:  # noqa: BLE001
            logging.getLogger("autoapply").exception("could not apply the programmes rule to stored postings")
        db.set_setting("migrated.programmes_rule", True)
    if not db.get_setting("migrated.submit_unknown"):
        try:
            lifecycle.unknown_from_before()
        except Exception:  # noqa: BLE001
            logging.getLogger("autoapply").exception("could not re-file submissions whose outcome is not known")
        db.set_setting("migrated.submit_unknown", True)
    if not db.get_setting("migrated.jd_partial"):
        from .. import fulltext as _fulltext

        _fulltext.mark_stored_teasers()
        db.set_setting("migrated.jd_partial", True)
    if not db.get_setting("migrated.document_versions"):
        from .. import materials as _materials

        _materials.mark_overwritten()
        db.set_setting("migrated.document_versions", True)
    if not db.get_setting("migrated.site_rules_whole"):
        from .. import browser_policy as _policy

        _policy.store_rules_whole()
        db.set_setting("migrated.site_rules_whole", True)
    if not db.get_setting("migrated.one_agent"):
        # 2.0: one agent works an application. What waited in the queue under the older kinds of task is the one task now;
        # cards about drivers, learned code and changed forms have nobody left to act on them.
        from ..agent import work as _agent_work2
        from ..models import Todo as _Todo

        try:
            _agent_work2.tasks_from_before()
            with db.session() as s:
                for td in s.query(_Todo).filter(_Todo.kind.in_(("driver_patch", "driver", "learned", "share", "drift")), _Todo.status == "open"):
                    td.status, td.done_at = "done", now()
        except Exception:  # noqa: BLE001
            logging.getLogger("autoapply").exception("could not carry the queue over to the one task for an application")
        db.set_setting("migrated.one_agent", True)
    if not db.get_setting("migrated.material_reviews"):
        from ..agent.work import recover_material_reviews
        recover_material_reviews()
        db.set_setting("migrated.material_reviews", True)
    try:      # (before the chain is looked at: what an upgrade parked is work in the queue again)
        from .. import material_migration as _migration

        _migration.release_held()
    except Exception:  # noqa: BLE001
        logging.getLogger("autoapply").exception("what the upgrade parked could not be put back in the queue")
    try:      # every unfinished application has work in the queue or a card with the applicant - also what was left standing before this was checked
        from .. import chain

        chain.mend()
    except Exception:  # noqa: BLE001
        logging.getLogger("autoapply").exception("the chain could not be checked at start-up")
    if not db.get_setting("migrated.idle_time"):
        from ..agent.work import give_back_idle_time
        give_back_idle_time()
        db.set_setting("migrated.idle_time", True)
    if not db.get_setting("migrated.one_record"):
        from ..agent.work import one_record_stands
        one_record_stands()
        db.set_setting("migrated.one_record", True)
    if not db.get_setting("migrated.gmail_waits"):
        mail.migrate_reconnect_waits()
        db.set_setting("migrated.gmail_waits", True)
    if not db.get_setting("migrated.email_delivery_review"):
        from ..agent.work import recover_email_delivery_cards
        recover_email_delivery_cards()
        db.set_setting("migrated.email_delivery_review", True)
    if not db.get_setting("migrated.alarms"):
        # the dated cards already open get the reminders of their kind (the fixed "day before and on the day" is gone)
        try:
            from .. import alarms as _alarms

            _alarms.migrate()
        except Exception:  # noqa: BLE001
            logging.getLogger("autoapply").exception("the reminders of the dated cards could not be set")
        db.set_setting("migrated.alarms", True)
    try:      # a switch to a new version asked for: it happened, or the old version goes on (said either way)
        from .. import updates as _updates

        _updates.after_start()
    except Exception:  # noqa: BLE001
        logging.getLogger("autoapply").exception("could not settle the last update")


_primary = {"started": False, "bots": False}
_primary_lock = threading.Lock()


def become_primary(*, start_tasks: bool = False) -> bool:
    """The start of the primary copy, once per process: the start-up work, the network settings, the Telegram and Discord
    bots. At a plain start; and when the tray's rolling restart makes a joining worker the primary
    (/api/runtime/activate-scheduler) - before, a switch of version left all of it for the next cold start: the last
    switch stayed "switching", a new version's one-time work waited, the bots did not run. True when it ran now."""
    with _primary_lock:
        if _primary["started"]:
            return False
        _primary["started"] = True
    try:
        _start_up()
    except Exception:  # noqa: BLE001 - never a reason not to serve: each part says what failed
        logging.getLogger("autoapply").exception("the start-up work did not finish")
    net.apply()
    if start_tasks:
        tasks.start()
    from .. import bots as _bots

    _bots.start()       # the Telegram and Discord bots: presses, replies and commands from the applicant's phone
    _primary["bots"] = True
    return True


def _stop_bots() -> None:
    if _primary["bots"]:
        from .. import bots as _bots

        _bots.stop()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    if os.environ.get("AUTOAPPLY_JOIN_WORKERS") == "1":
        # A worker that joins a running copy (the tray's rolling restart: a bridge, then the new primary) works the queue
        # at once, reaching the network the way the settings say; the primary's start comes when the tray makes it the
        # primary (become_primary, from /api/runtime/activate-scheduler).
        net.apply()
        tasks.start()
        try:
            yield
        finally:
            _stop_bots()
            tasks.stop()
        return
    become_primary(start_tasks=True)
    yield
    _stop_bots()
    tasks.stop()


log = logging.getLogger("autoapply.api")

class _Said(JSONResponse):
    """An answer of the API: every message in it (say.py) in the language of the page that asked."""

    def render(self, content: Any) -> bytes:
        from .. import say as _say

        return super().render(_say.render(content))


app = FastAPI(title="AutoApply", lifespan=lifespan, default_response_class=_Said)


app.include_router(onboarding_preview.router)
app.include_router(plans_api.router)
app.include_router(supplements_api.router)


@app.exception_handler(delivery_review.Conflict)
async def review_conflict(request: Request, exc: delivery_review.Conflict):
    return _Said({"detail": exc.reason, "reason": exc.reason}, status_code=exc.status_code)


@app.get("/api/consents")
def get_consents():
    with db.session() as s:
        return consents.view(s)


@app.put("/api/consents/{action}")
def put_consent(action: str, body: dict[str, Any] = Body(...)):
    return consents.choose(action, body)


def _render_first() -> None:
    """An answer whose function says what it returns ("-> dict[str, Any]") is turned into plain values by FastAPI before
    it reaches _Said: its messages are rendered first, in the page's language (still in the request)."""
    import fastapi.routing as _routing

    if getattr(_routing.serialize_response, "_said", False):
        return
    plain = _routing.serialize_response

    async def serialize_response(*args: Any, **kw: Any) -> Any:
        from .. import say as _say

        if "response_content" in kw:
            kw["response_content"] = _say.render(kw["response_content"])
        return await plain(*args, **kw)

    serialize_response._said = True  # type: ignore[attr-defined]
    _routing.serialize_response = serialize_response


_render_first()


@app.exception_handler(StarletteHTTPException)
async def _said_error(request: Any, exc: StarletteHTTPException) -> Any:  # noqa: ARG001
    """A refusal says why in the page's language too."""
    return _Said({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


# PD Portal import runs in the user's own browser on the portal's page and posts to this local server.
# Only that origin may call these two endpoints from another site.
PORTAL_ORIGIN = "https://pdportal.apsc.ubc.ca"


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


def _own_hosts() -> set[str]:
    """Host names under which this server is the user's own: this computer, and the address the user set for links."""
    from urllib.parse import urlparse

    hosts = set(LOCAL_HOSTS)
    c = access.conf()
    hosts.update(c["allowed_hosts"])
    if access.exposed(c):      # it listens for other computers: they call it by one of this computer's addresses
        hosts.update(_own_addresses(c["host"]))
    try:
        h = urlparse(str(db.get_setting("app.base_url") or "")).hostname
        if h:
            hosts.add(h.lower())
    except Exception:  # noqa: BLE001
        pass
    return hosts


_addresses: dict[str, Any] = {"at": 0.0, "of": set()}


def _own_addresses(host: str) -> set[str]:
    """The addresses and the name of this computer (looked up once a minute), or the one address it listens on."""
    import socket
    import time as _time

    if host not in ("0.0.0.0", "::"):  # noqa: S104 - compared, not bound
        return {host.lower()}
    if _time.time() - _addresses["at"] > 60:
        found = set()
        try:
            name = socket.gethostname()
            found.add(name.lower())
            found.update(a.lower() for a in socket.gethostbyname_ex(name)[2])
        except OSError:
            pass
        _addresses.update(at=_time.time(), of=found)
    return set(_addresses["of"])


def _host_of(value: str) -> str:
    """'127.0.0.1:8000' -> '127.0.0.1'; '[::1]:8000' -> '::1'."""
    v = (value or "").strip().lower()
    if v.startswith("["):
        return v[1:].split("]", 1)[0]
    return v.rsplit(":", 1)[0] if ":" in v else v


def _foreign(request) -> str:  # noqa: ANN001
    return _foreign_at(request, request.scope["path"])


def _foreign_at(request, path: str) -> str:  # noqa: ANN001
    """Why this request does not come from the user's own pages ('' when it does).

    The server has no login: it listens on 127.0.0.1 and trusts whoever can reach it. A web page the user happens to
    have open can reach it too - the browser will send a request to 127.0.0.1 for any site - so two things are checked:
    the Host header is this computer's (a page cannot get around the browser's same-origin rule by pointing its own
    domain name at 127.0.0.1), and a request that changes something, or any API call the browser itself marks as
    cross-site, comes from one of this program's own pages. Programs on this computer (the tray launcher, the AI
    tool bridge, curl) send no Origin and are not affected."""
    from urllib.parse import urlparse

    own = _own_hosts()
    host = request.headers.get("host", "")
    if _host_of(host) not in own:
        return "host"
    if not (path.startswith("/api/") or path.startswith("/mcp/")):
        return ""
    origin = request.headers.get("origin")
    if path.startswith("/api/import/pdportal") and origin == PORTAL_ORIGIN:
        return ""          # the one deliberate exception: the importer the user runs on the portal's page
    if origin is not None:
        # The whole origin has to be ours - scheme, host and port. Another program on this computer can serve a page
        # at 127.0.0.1 on its own port; the same host name does not make that page this program's.
        mine = {f"{s}://{host}".lower().rstrip("/") for s in ("http", "https")} if access.conf()["https_by_proxy"] else {f"{request.url.scheme}://{host}".lower().rstrip("/")}
        base = str(db.get_setting("app.base_url") or "").strip().lower().rstrip("/")
        if base:
            u = urlparse(base)
            mine.add(f"{u.scheme}://{u.netloc}")
        mine.update(o.strip().lower().rstrip("/") for o in os.environ.get("AUTOAPPLY_DEV_ORIGINS", "").split(",") if o.strip())   # the interface's dev server, when developing
        if origin.lower().rstrip("/") not in mine:
            return "origin"
    elif request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return "cross-site"     # same-site covers another port of this computer
    return ""


class _SocketPrefix:
    """A WebSocket called with the path prefix the program is served under (a proxy that does not strip it): the
    prefix is taken off, as the HTTP middleware below does for requests - which does not see WebSockets."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "websocket":
            root = access.conf()["root_path"]
            if root and (scope["path"] == root or scope["path"].startswith(root + "/")):
                path = scope["path"][len(root):] or "/"
                scope = {**scope, "path": path, "raw_path": path.encode()}
        await self.inner(scope, receive, send)


app.add_middleware(_SocketPrefix)


@app.middleware("http")
async def _portal_cors(request, call_next):  # noqa: ANN001, ANN202
    from fastapi.responses import JSONResponse, Response

    root = access.conf()["root_path"]
    if root and (request.scope["path"] == root or request.scope["path"].startswith(root + "/")):
        # called with the prefix it is served under (a proxy that does not strip it, or the page opened directly)
        request.scope["path"] = request.scope["path"][len(root):] or "/"
        request.scope["raw_path"] = request.scope["path"].encode()
    from .. import say as _say

    _say.set_page_lang(request.headers.get("x-lang", ""))      # (the page's language: what the program says is said in it)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        # the applicant is doing something on the page: a task queued while this request is answered is one they asked for
        tasks.by_hand.set(True)
    why = _foreign(request)
    if not why:
        who = access.caller(request.client.host if request.client else "", request.headers)
        path = request.scope["path"]
        portal = path.startswith("/api/import/pdportal") and request.headers.get("origin") == PORTAL_ORIGIN and who["local"]
        if request.method != "OPTIONS" and not portal and not access.allowed(path, request.cookies.get(access.COOKIE), who, request.headers.get(access.LOCAL_HEADER)):
            return JSONResponse({"detail": T("server.api.main.pleaseSignInFirst"), "login": True}, status_code=401)
    if why:
        log.warning("refused a request that did not come from this program's own pages (%s): %s %s", why, request.method, request.url.path)
        return JSONResponse({"detail": "This request did not come from AutoApply's own page and was refused."}, status_code=403)
    if request.scope["path"].startswith("/api/import/pdportal") and request.headers.get("origin") == PORTAL_ORIGIN:
        hdr = {"Access-Control-Allow-Origin": PORTAL_ORIGIN, "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Allow-Headers": "content-type",
               "Access-Control-Allow-Private-Network": "true", "Access-Control-Max-Age": "600", "Vary": "Origin"}
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=hdr)
        resp = await call_next(request)
        for k, v in hdr.items():
            resp.headers[k] = v
        return resp
    resp = await call_next(request)
    if request.scope["path"].startswith("/api/") and (build := interface_build()):
        resp.headers["X-Build"] = build      # (which interface this program serves - see interface_build)
    return resp


_BUILD: dict[str, Any] = {"at": None, "id": ""}


def interface_build() -> str:
    """Which build of the interface this program serves: a short digest of its index.html, which names every file of
    the build by a hash of its content - another build, another digest. The page is told it when it is served (a
    <meta>), and every answer of the API says it (X-Build). A page left open while the program was updated and started
    again still ran the interface it was loaded with - what the update brought was not there until the page was loaded
    again by hand (2026-11-24); now the page sees that the two differ and loads itself again (frontend/src/fresh.js).
    Empty where there is no built interface (the development server serves its own)."""
    f = config.FRONTEND_DIST / "index.html"
    try:
        st = f.stat()
        if _BUILD["at"] != (st.st_mtime_ns, st.st_size):
            _BUILD.update(at=(st.st_mtime_ns, st.st_size), id=hashlib.sha256(f.read_bytes()).hexdigest()[:12])
    except OSError:
        return ""
    return str(_BUILD["id"])


def _404(x: Any, what: str = "not found") -> Any:
    if x is None:
        raise HTTPException(404, what)
    return x


# --- jobs ------------------------------------------------------------------------------


SOURCE_LABEL = {"eightfold": "Eightfold", "oracle": "Oracle Cloud HCM", "manual": T("server.api.main.addedByYou"), "feed": T("server.api.main.jobBoardFeed"), "greenhouse": T("server.api.main.greenhouseBoard"), "ashby": T("server.api.main.ashbyBoard"), "lever": T("server.api.main.leverBoard"), "workday": "Workday",
                "amazon": T("server.api.main.amazonWebsite"), "apple": T("server.api.main.appleCareersSite"), "google": T("server.api.main.googleWebsite"), "microsoft": T("server.api.main.microsoftWebsite"), "meta": T("server.api.main.metaWebsite"), "nvidia": T("server.api.main.nvidiaWebsite"),
                "amd": T("server.api.main.amdWebsite"), "intel": T("server.api.main.intelCareersSite"), "smartrecruiters": "SmartRecruiters", "page": T("server.api.main.employerCareersPage")}


def _source_label(source):
    return humanize.ats_name(source) if source == "pdportal" else SOURCE_LABEL.get(source, source)


def _job_row(j: Job, a: Application | None) -> dict[str, Any]:
    reason = j.review_reason
    return {
        "availability": "open" if j.online else "closed", "pending": bool(reason),
        "reason": reason, "checked_at": (j.career_evidence or {}).get("verified"),
        "possible_duplicate_count": list((j.career_pairs or {}).values()).count("possible"),
        "id": j.id, "source": j.source, "source_id": j.source_id, "company": discover.company_name(j.company), "title": j.title, "direction": j.direction,
        "score": j.score, "term": j.term, "months": j.months, "salary": j.salary, "work_type": j.work_type or j.location,
        "deadline": j.deadline, "channel": j.channel, "status": j.status, "online": bool(j.online), "exclusion": j.exclusion,
        "location": j.location, "has_brief": bool(j.brief), "has_jd": len(j.jd_text or "") >= 200, "source": j.source, "source_label": _source_label(j.source),
        "posted": j.posted, "first_seen": j.first_seen.date().isoformat() if j.first_seen else "",
        "summary": j.summary, "note": j.note, "apply_url": j.apply_url, "ats": j.ats, "ats_label": humanize.ats_name(j.ats),
        "channel_label": humanize.ats_name("pdportal") if (j.ats == "pdportal" or j.channel == "PD Portal") else (humanize.ats_name(j.ats) if j.ats and j.ats != "generic" else T("server.api.main.employerWebsite")),
        "app_id": a.id if a else None, "app_status": a.status if a else None, "app_detail": (humanize.explain(a.last_event)["message"] if a.last_event else "") if a else "", "auto_approved": bool(a.auto_approved) if a else False,
        "submitted_at": a.submitted_at.isoformat() if a and a.submitted_at else None,
        **stages.describe(stages.stage(j.status, bool(j.online), j.deadline or "", a.status if a else None)),
    }


def _job_app(j: Job, a: Application | None, ctx: dict[str, Any]) -> dict[str, Any]:
    """The posting's place on the postings page, and the application it leads to (its stage, as the applications page says it)."""
    from .. import applications

    out: dict[str, Any] = {"group": applications.job_group(j, a), "app": None}
    if a is not None:
        cards = ctx.get("cards", {}).get(a.id, set())
        out["app"] = {"id": a.id, **applications.stage_of(a, j, waiting=bool(cards), budget="budget" in cards, work=ctx.get("work", {}).get(j.id, ""))}
    return out


@app.get("/api/jobs")
def list_jobs() -> dict[str, Any]:
    from .. import applications

    with db.session() as s:
        ctx = applications.context(s, dates=False)
        rows = [{**_job_row(j, j.application), **_job_app(j, j.application, ctx), "directions": persona.directions(j, s), "material_revision": material_plans.job_revision(j), "archived": j.archived_at is not None}
                for j in s.query(Job).filter(Job.duplicate_of.is_(None)).all()]
        dup: dict[int, int] = {}
        for (main_id,) in s.query(Job.duplicate_of).filter(Job.duplicate_of.isnot(None)):
            dup[main_id] = dup.get(main_id, 0) + 1
        for r in rows:
            r["also_listed"] = dup.get(r["id"], 0)
    counts: dict[str, int] = {}
    from .. import employers as _emp

    _prio = _emp.priority_names()
    pending = 0
    for r in rows:
        r["priority"] = _emp.is_priority(r["company"], r["source"], _prio)
        if not r["archived"]:
            counts[r["stage"]] = counts.get(r["stage"], 0) + 1
            pending += r["pending"]
    return {"jobs": rows, "counts": counts, "pending": pending, "groups": [{"key": k, "label": lab} for k, lab in stages.GROUPS],
            "stages": [{"key": k, "label": v[0], "group": v[1], "tone": v[2]} for k, v in stages.STAGES.items()]}


@app.post("/api/jobs/{job_id}/recheck", status_code=202)
def recheck_posting(job_id: int, body: dict[str, Any] = Body(...)):
    _career_body(body, {"request_id", "revision"})
    return careers_review.enqueue(job_id, body["revision"], body["request_id"])


@app.post("/api/jobs/{job_id}/clear-pending")
def clear_pending(job_id: int, body: dict[str, Any] = Body(...)):
    _career_body(body, {"revision"})
    return careers_review.clear(job_id, body["revision"])


@app.post("/api/jobs/{job_id}/duplicate-review")
def duplicate_review(job_id: int, body: dict[str, Any] = Body(...)):
    if (set(body) != {"other_job_id", "decision", "pair_revision"} or type(body["other_job_id"]) is not int
            or body["decision"] not in ("same", "different") or not isinstance(body["pair_revision"], str)):
        raise careers.Conflict(422)
    return careers_review.decide(job_id, body["other_job_id"], body["pair_revision"], body["decision"])


@app.get("/api/jobs/{job_id}")
def get_job(job_id: int) -> dict[str, Any]:
    with db.session() as s:
        j = _404(s.get(Job, job_id))
        a = j.application
        out = _job_row(j, a)
        out.update(careers_review.describe(s, j))
        out.update(directions=persona.directions(j, s), material_revision=material_plans.job_revision(j))
        out["duplicates"] = [{"id": x.id, "source_label": _source_label(x.source), "title": x.title, "apply_url": x.apply_url, "online": bool(x.online)}
                             for x in s.query(Job).filter(Job.duplicate_of == j.id)]
        out["source_label"] = _source_label(j.source)
        from .. import employers as _emp2

        out["priority"] = _emp2.is_priority(j.company, j.source)
        out["followed"] = _emp2.follows(j)
        out["contacts"] = _contacts_for(j.company)
        out["archived"] = j.archived_at is not None
        from .. import applications as _apps

        out.update(_job_app(j, a, _apps.context(s, dates=False)))
        # what the applicant corrected, and what the source says now when that is different (theirs is kept)
        out["edited"] = {k: (v if v != getattr(j, k, None) else None) for k, v in (j.edited or {}).items() if k in EDITABLE}
        out["deletable"] = j.source == "manual" and a is None
        out["history"] = discover.history(j.id)
        out["posted"] = j.posted
        out.update(jd_text=j.jd_text, jd_partial=j.jd_partial if j.jd_partial in ("summary", "cut") else "", brief=j.brief, location=j.location, score_reason=j.score_reason, docs_required=j.docs_required,
                   first_seen=j.first_seen.isoformat() if j.first_seen else None, app_explained=_apps.explained(a.last_event if a else ""),
                   evidence=a.evidence if a else None,
                   drafts=[{"id": d.id, "version": d.version, "review_status": d.review_status} for d in (a.drafts if a else [])])
        return out


@app.post("/api/jobs/bulk")
def bulk_jobs(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """One action on many jobs: skip | restore | draft | score | archive | unarchive | mark_submitted."""
    action, ids = body.get("action"), [int(i) for i in body.get("ids", [])][:500]
    if action == "draft":
        done, errors = 0, {}
        for item in delivery_review.batch_items(body):
            jid = item.get("id")
            if type(jid) is not int:
                raise HTTPException(422, "invalid_job")
            try:
                _start_draft(jid, item)
                done += 1
            except (HTTPException, delivery_review.Conflict) as error:
                errors[str(jid)] = getattr(error, "detail", str(error))
        return {"done": done, "skipped": len(errors), "errors": errors}
    if action == "mark_submitted":      # the applicant applied to these themselves
        n = skipped = 0
        for jid in ids:
            try:
                mark_job_submitted(jid)
                n += 1
            except HTTPException:
                skipped += 1
        return {"done": n, "skipped": skipped}
    if action in ("archive", "unarchive"):
        with db.session() as s:
            n = 0
            for jid in ids:
                j = s.get(Job, jid)
                if j is not None:
                    j.archived_at = now() if action == "archive" else None
                    n += 1
        return {"done": n, "skipped": 0}
    if action not in ("skip", "restore", "draft", "score"):
        raise HTTPException(400, "unsupported action")
    done, skipped = 0, 0
    todo: list[tuple[int, str]] = []
    with db.session() as s:
        for jid in ids:
            j = s.get(Job, jid)
            if j is None:
                continue
            a = j.application
            sent = a is not None and a.status in ("submitted", "confirmed", "assessment", "interview", "offer", "rejected")
            if action == "skip":
                # (lifecycle.not_applying: what was under way for the posting - an approved draft, its filling in the
                # queue - is withdrawn with it; a posting whose application went out is left as it is)
                if sent or not lifecycle.not_applying(j):
                    skipped += 1
                else:
                    done += 1
            elif action == "restore":
                if j.status == "skipped":
                    j.status = "scored" if j.score is not None else "new"
                    lifecycle.put_away_files(j, back=True)      # (its files come back from the archive they were put in with it)
                    done += 1
                else:
                    skipped += 1
            elif action == "score":
                if len((j.jd_text or "").strip()) < 200 and j.jd_partial != "summary":      # (a summary's page is read before it is scored)
                    skipped += 1
                else:
                    todo.append((jid, ""))
    for jid, deadline in todo:  # enqueue after the session closes (single SQLite writer)
        tasks.enqueue("score", ref=f"job:{jid}", payload={"job_id": jid})
        done += 1
    return {"done": done, "skipped": skipped}


EDITABLE = ("company", "title", "deadline", "apply_url", "jd_text")      # what the applicant may correct on a posting


@app.patch("/api/jobs/{job_id}")
def patch_job(job_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Change a posting. A field the applicant corrects (EDITABLE) is theirs from then on: a scan does not write over it
    and keeps what the source says instead, to show them (discover.upsert). ``use_source``: fields to take back from
    the source."""
    allowed = {"status", "score", "note", *EDITABLE}
    with db.session() as s:
        j = _404(s.get(Job, job_id))
        if j.application and j.application.status == UNKNOWN and j.source not in ("manual", "pdportal"):
            careers_review.protect_target(j, j.apply_url)      # an unknown outcome is looked for where it was sent
        edited = dict(j.edited or {})
        for k in body.get("use_source") or []:
            if k in edited:
                if edited[k] not in (None, ""):
                    setattr(j, k, edited[k])
                edited.pop(k)
        for k, v in body.items():
            if k not in allowed:
                continue
            if k == "status" and v == "skipped":
                if not lifecycle.not_applying(j):
                    raise HTTPException(409, T("server.api.main.theApplicationForThis"))
                continue
            if k in EDITABLE:
                v = str(v or "").strip() if k != "jd_text" else str(v or "")
                if v == (getattr(j, k) or ""):
                    continue
                edited.setdefault(k, getattr(j, k) or "")      # (what the source said when the applicant first changed it)
            setattr(j, k, v)
        if edited != (j.edited or {}):
            j.edited = edited
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int) -> dict[str, Any]:
    """Delete a posting the applicant added by hand and has not begun an application for. A posting a scan found is
    not deleted - the next scan would bring it back: it is marked "not applying" instead."""
    with db.session() as s:
        j = _404(s.get(Job, job_id))
        if j.source != "manual" or j.application is not None:
            raise HTTPException(409, T("server.api.main.onlyManualDeletable"))
        for other in s.query(Job).filter(Job.duplicate_of == j.id):
            other.duplicate_of = None
        for task in s.query(Task).filter(Task.ref == f"job:{job_id}", Task.status.in_(("queued", "waiting_human"))):
            task.status = "cancelled"
        s.delete(j)
    return {"ok": True}


@app.post("/api/jobs")
def add_job(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    jid = discover.add_manual(body["url"], company=body.get("company", ""), title=body.get("title", ""), jd_text=body.get("jd_text", ""))
    tasks.enqueue("score", ref=f"job:{jid}", payload={"job_id": jid})
    return {"id": jid}


@app.post("/api/jobs/{job_id}/draft")
def make_draft(job_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    return _start_draft(job_id, body)


def draft_now(job_id: int, instructions: str = "") -> dict[str, Any]:
    """The same request from where there is no page that read the posting first: the chat's "apply" and "retry", a
    card's "try again" on the phone. The word is given now, about the posting as it is now - so the request is made
    with the posting's present revision and a number of its own. (These called the route with nothing, as before the
    revision was asked for, and every one of them was refused: "version_required".)"""
    from uuid import uuid4

    # It is the applicant asking, as a press on the page is: taken while automatic work is paused, at any hour. (Asked
    # from the chat or the phone while paused, it was answered "started" and waited in the queue.)
    asked = tasks.by_hand.set(True)
    try:
        return _start_draft(job_id, {"request_id": uuid4().hex, "instructions": instructions}, from_chat=True)
    finally:
        tasks.by_hand.reset(asked)


def _start_draft(job_id: int, body: dict[str, Any], *, from_chat: bool = False) -> dict[str, Any]:
    from .. import browser_policy

    backend = body.get("browser_backend")
    payload = {"job_id": job_id, "instructions": body.get("instructions", "")}
    with db.session() as s:
        delivery_review.writer(s)
        if from_chat:
            from .. import verification_recovery as recovery

            job = _404(s.get(Job, job_id))
            a = job.application
            if a and (state := recovery.view(s, a)):
                if recovery.continue_recovery(s, a, state):
                    s.flush()
                    return {"task_id": recovery.queued(s, a)}
                # Keep the original task's inputs and approval. Enqueue alone would return its
                # id without advancing either clock or letting the worker take it while paused.
                tid = recovery.queued(s, a)
                if not tid or state["phase"] not in ("network", "cooldown", "resume"):
                    return {"waiting": state["message"]}
                if recovery.unsafe(job, now()):
                    return {"waiting": T("server.recovery.deadline")}
                task = s.get(Task, tid)
                task.due_at = recovery.now_due(s, a, state["generation"])
                tasks.asked_again(task)
                if task.due_at:
                    return {"task_id": tid, "waiting": state["message"]}
                return {"task_id": tid}
        scope = f"draft_job:{job_id}"
        if old := delivery_review.request(s, scope, body):
            return {"task_id": int(old.result_ref)}
        j = _404(s.get(Job, job_id))
        # (the posting as it is now is what is applied to: a rescan since the page was opened - a description, a
        # deadline, a place that changed - used to refuse the press with "posting_changed")
        if s.query(Task.id).filter_by(kind="apply", ref=f"job:{job_id}", status="running").first():
            raise HTTPException(409, "application_in_progress")
        if j.application and j.application.status in SENT:
            raise HTTPException(409, "posting_unavailable")
        if not j.online and not tasks.by_hand.get():
            raise HTTPException(409, "posting_unavailable")
        if not j.apply_url:
            raise HTTPException(400, "job has no application URL")
        if backend:
            try:
                browser_policy.select(None, override=backend)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            a = j.application
            if not a or a.status != "failed":
                raise HTTPException(409, "Browser retry requires a failed application before submission")
            payload = material_inputs.resume(s, job_id)
            payload["browser_backend"] = backend
        if body.get("input_id") is not None:
            payload["input_id"] = material_plans.require_input(s, j, body["input_id"]).id
        prio = tasks.deadline_priority(j.deadline)
        return _queue_material(s, scope, "apply", job_id, body.get("request_id"), payload, prio)


def _queue_material(s, scope, kind, job_id, request_id, payload, priority):
    from ..models import RequestReceipt

    request_id = str(request_id or "").strip()
    if request_id:
        payload["request_id"] = request_id
    tid = tasks.enqueue(kind, ref=f"job:{job_id}", payload=payload, priority=priority, session=s)
    if request_id:
        receipt = s.query(RequestReceipt).filter_by(scope=scope, request_id=request_id).one()
        receipt.result_ref = str(tid)
    return {"task_id": tid}


@app.post("/api/jobs/{job_id}/tailor")
def tailor_job(job_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Write a tailored résumé for this job now (also used to redo one with instructions)."""
    from .. import tailor

    with db.session() as s:
        delivery_review.writer(s)
        scope = f"tailor_job:{job_id}"
        if old := delivery_review.request(s, scope, body):
            return {"task_id": int(old.result_ref)}
        j = _404(s.get(Job, job_id))
        if len(j.jd_text or "") < 200:
            raise HTTPException(400, T("server.api.main.thisPostingHasNo"))
        payload = {"job_id": job_id, "instructions": body.get("instructions", "")}
        if body.get("input_id") is not None:
            payload["input_id"] = material_plans.require_input(s, j, body["input_id"]).id
        if not payload.get("input_id") and tailor.base_doc() is None:
            raise HTTPException(400, T("server.api.main.noWordRSum"))
        return _queue_material(s, scope, "tailor", job_id, body["request_id"], payload, 30)


def _already_sent(a: Application) -> HTTPException:
    """Someone asks to send, or to mark as sent, an application that is past that. The card they clicked is out of date:
    it is closed with everything else that waited on the application, and the answer says what the state is."""
    from .. import lifecycle

    label = lifecycle.LABEL.get(a.status, a.status)
    lifecycle.settle(a.id)      # its own session; the caller has only read so far
    return HTTPException(409, T("server.api.main.thisApplicationIsAlready", p0=label))


@app.post("/api/jobs/{job_id}/mark-submitted")
def mark_job_submitted(job_id: int) -> dict[str, Any]:
    """The user applied on the employer's site themselves (the program could not operate it). Recorded as the user's word."""
    with db.session() as s:
        j = _404(s.get(Job, job_id))
        a = j.application
        if a is None:
            a = Application(job_id=j.id, channel=j.channel)
            s.add(a)
            s.flush()       # it exists before it is moved: the move is kept in its history like any other
        elif a.status in SENT and a.status != "submitted":
            raise _already_sent(a)
        lifecycle.move(a, "submitted", source="user", at=now())
        a.last_event = T("server.api.main.youConfirmedYouSubmitted")
        a.detail = f"submitted {now().date().isoformat()} (by the user on the employer's site)"
        j.status = "applied"
        s.flush()
        aid = a.id
        for t in s.query(Task).filter(Task.kind == "apply", Task.ref == f"job:{job_id}", Task.status.in_(("waiting_human", "queued"))):
            t.status = "cancelled"
    for kind in ("blocked", "login"):
        notify.close_todos(kind, f"job:{job_id}")
    with db.session() as s:  # older cards for the same posting are filed under the site, not the job
        url = s.get(Job, job_id).apply_url
        for td in s.query(Todo).filter_by(status="open"):
            if url and (td.payload or {}).get("job_url") == url:
                td.status, td.done_at = "done", now()
    mail.watch_for_confirmation(aid)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/brief")
def job_brief(job_id: int) -> dict[str, Any]:
    """Write the long overview of a posting that has none (it is written by itself only for postings that scored well)."""
    from .. import scoring

    with db.session() as s:
        _404(s.get(Job, job_id))
    try:
        return {"brief": scoring.brief_job(job_id)}
    except llm.LLMError as e:
        raise HTTPException(503, T("server.api.main.theAiIsNot", p0=str(e)[:200])) from e


@app.post("/api/jobs/{job_id}/score")
def score_job(job_id: int) -> dict[str, Any]:
    return {"task_id": tasks.enqueue("score", ref=f"job:{job_id}", payload={"job_id": job_id})}


# --- drafts ----------------------------------------------------------------------------


@app.get("/api/drafts")
def list_drafts(all: bool = False) -> list[dict[str, Any]]:  # noqa: A002
    with db.session() as s:
        q = s.query(Draft).join(Application).join(Job)
        if not all:  # to review, plus approved ones that still have not been submitted
            from sqlalchemy import and_, or_

            q = q.filter(or_(Draft.review_status == "pending",
                             and_(Draft.review_status == "approved", Application.status.in_(("approved", "executing", "ready_to_submit", UNKNOWN, "failed", "needs_human")))))
        from ..models import SupplementSheet
        phases = dict(s.query(SupplementSheet.application_id, SupplementSheet.phase).all())
        out = []
        for d in q.order_by(Job.deadline, Job.score.desc()).all():
            j = d.application.job
            out.append({"id": d.id, "version": d.version, "review_status": d.review_status, "app_status": d.application.status,
                        "company": j.company, "title": j.title, "score": j.score, "deadline": j.deadline, "ats": j.ats, "ats_label": humanize.ats_name(j.ats),
                        "unresolved": len(d.unresolved), "supplements": phases.get(d.application_id, "")})
        return out


@app.get("/api/drafts/{draft_id}")
def get_draft(draft_id: int) -> dict[str, Any]:
    try:
        d = drafts.get(draft_id)
    except KeyError:
        raise HTTPException(404, "draft not found") from None
    # display fields: the stored record keeps the agent's wording
    d["notes_display"] = [humanize.note(n) for n in d["notes"]]
    from .. import tailor as _tailor
    from ..agent import work as _work

    with db.session() as s:
        dr = s.get(Draft, draft_id)
        chosen = ((dr.schema or {}).get("extra") or {}).get("resume") or ""
    written = _tailor.existing(d["job"]["id"])
    # the résumé of this application: whether one can be rewritten for the posting, whether one was, and which the applicant chose
    d["tailor"] = {"available": _tailor.base_doc() is not None, "mode": db.get_setting("tailor.mode"), "has_jd": True,
                   "written": {"name": written["name"], **(written.get("tailor") or {})} if written else None, "use": chosen or ("tailored" if written else "base")}
    # what the agent wrote down while it worked this application, and what it has used
    d["journal"], d["spent"] = _work.journal(d["application"]["id"]), _work.spent(d["application"]["id"])
    d["review_label"] = humanize.REVIEW.get(d["review_status"], d["review_status"])
    d["application"]["status_label"] = humanize.APP_STATUS.get(d["application"]["status"], d["application"]["status"])
    d["application"]["explained"] = humanize.explain(d["application"]["last_event"])
    d["job"]["ats_label"] = humanize.ats_name(d["job"]["ats"])
    if not d["job"]["ats_label"]:      # no recruiting system is named for it: where it is made is the site
        from urllib.parse import urlparse as _urlparse

        d["job"]["ats_label"] = _urlparse(d["job"]["apply_url"] or "").netloc
    for a in d["answers"]:
        a["basis_display"] = humanize.basis(a.get("basis", ""))
    for u in d["unresolved"]:
        u["basis_display"] = humanize.basis(u.get("basis", ""))
    return d


@app.patch("/api/drafts/{draft_id}/answers/{qid:path}")
def edit_answer(draft_id: int, qid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    with db.session() as s:
        _404(s.get(Draft, draft_id))
    try:
        drafts.edit_answer(draft_id, qid, body.get("value"), save_rule=body.get("save_rule", ""), remember=bool(body.get("remember")), seen=body)
    except drafts.Locked as e:
        raise HTTPException(409, str(e)) from e
    return get_draft(draft_id)


@app.delete("/api/drafts/{draft_id}/answers/{qid:path}")
def drop_question(draft_id: int, qid: str, request: Request) -> dict[str, Any]:
    """Take a question the filling ran into out of the draft: the applicant says it is not one to answer."""
    with db.session() as s:
        _404(s.get(Draft, draft_id))
    try:
        drafts.drop_question(draft_id, qid, seen=dict(request.query_params))
    except drafts.Locked as e:
        raise HTTPException(409, str(e)) from e
    return get_draft(draft_id)


@app.post("/api/drafts/{draft_id}/reanswer")
def reanswer_draft(draft_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    return {"task_id": drafts.reanswer(draft_id, seen=body)}


@app.post("/api/drafts/{draft_id}/comment")
def comment_draft(draft_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """What the applicant writes about the record as a whole: kept with it, and the agent works the application again."""
    try:
        return {"task_id": drafts.comment(draft_id, str(body["comment"]), seen=body)}
    except KeyError:
        raise HTTPException(404, "draft not found") from None
    except drafts.Locked as e:
        raise HTTPException(409, str(e)) from e


@app.post("/api/drafts/{draft_id}/approve")
def approve_draft(draft_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    try:
        drafts.approve(draft_id, seen=body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.post("/api/drafts/{draft_id}/execute")
def execute_again(draft_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Have the agent send an approved record after a run that ended without sending (window closed, timeout, failure).

    When Submit was pressed and the outcome is not known, that is a second application if the first went through: it is
    done only on the applicant's word that it did not (``not_submitted``)."""
    with db.session() as s:
        d = _404(s.get(Draft, draft_id))
        app = d.application
        if app.status in SENT and not body.get("request_id"):
            raise _already_sent(app)
    return {"task_id": drafts.execute(draft_id, seen=body)}


@app.get("/api/applications")
def list_applications() -> dict[str, Any]:
    """Every application, from the moment it was begun: where it stands, whose move it is, what to press."""
    from .. import applications

    return {"applications": applications.listing()}


@app.get("/api/applications.csv")
def applications_csv(ids: str = "") -> Response:
    from datetime import date

    from .. import applications

    picked = {int(x) for x in ids.split(",") if x.strip().isdigit()} or None
    # (named by the applicant's own day: now() is UTC, a day ahead in the evening west of Greenwich)
    return Response(content=applications.as_csv(picked), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="applications-{date.today().isoformat()}.csv"', "Cache-Control": "no-store"})


@app.get("/api/applications/review")
def review_applications(ids: str = "") -> list[dict[str, Any]]:
    """What has to be seen before these records are approved together (the answers the agent was not sure of, what
    changed since the version before, questions still open)."""
    from .. import applications

    return applications.review([int(x) for x in ids.split(",") if x.strip().isdigit()][:100])


@app.post("/api/applications/bulk")
def bulk_applications(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import applications

    try:
        return applications.bulk(str(body.get("action") or ""), [int(i) for i in body.get("ids", [])], seen=body)
    except applications.NotAllowed as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/applications/{application_id}/withdraw")
def withdraw_application(application_id: int) -> dict[str, Any]:
    """Not applying after all: the application is withdrawn and the posting marked "not applying"."""
    from .. import applications

    try:
        applications.withdraw(application_id)
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except applications.NotAllowed as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True}


@app.put("/api/applications/{application_id}/note")
def application_note(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The applicant's own note on an application (for them; nothing reads it)."""
    from .. import applications

    try:
        applications.set_note(application_id, str(body.get("note") or ""))
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    return {"ok": True}


@app.post("/api/applications/{application_id}/outcome")
def application_outcome(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """What came back, recorded by the applicant: rejected, an assessment or interview arranged, an offer - with a date
    and a line. An assessment or interview with a date goes on the calendar."""
    from .. import applications

    try:
        out = applications.outcome(application_id, status=str(body.get("status") or ""), day=str(body.get("date") or ""), at=str(body.get("time") or ""),
                                   note=str(body.get("note") or ""))
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except applications.NotAllowed as e:
        raise HTTPException(400, str(e)) from e
    out["contacts"] = _contacts_for(out.get("company", ""))
    return out


@app.get("/api/applications/{application_id}")
def get_application(application_id: int) -> dict[str, Any]:
    from .. import applications

    out = _404(applications.detail(application_id))
    from .. import verification_recovery
    with db.session() as s:
        out["recovery"] = verification_recovery.view(s, s.get(Application, application_id))
    out["contacts"] = _contacts_for(out["company"])
    from .. import employers

    with db.session() as s:
        out["employer_followed"] = employers.follows(s.get(Application, application_id).job)
    return out


@app.post("/api/applications/{application_id}/recovery")
def recovery_action(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import verification_recovery
    if not verification_recovery.action(application_id, body.get("generation"), body.get("command")):
        raise HTTPException(409, T("server.recovery.stale"))
    return {"ok": True}


@app.post("/api/applications/{application_id}/rounds")
@app.patch("/api/applications/{application_id}/rounds/{round_id}")
def save_recruitment_round(application_id: int, body: dict[str, Any] = Body(...), round_id: int | None = None) -> dict[str, Any]:
    from sqlalchemy import text
    from sqlalchemy.orm.exc import StaleDataError

    from .. import recruitment, reminders
    from ..models import RecruitmentRound

    event_id = None
    try:
        with db.session() as s:
            s.execute(text("BEGIN IMMEDIATE"))
            application = _404(s.get(Application, application_id))
            fields = {k: body[k] for k in recruitment.EDITABLE if k in body}
            event = body.get("event")
            if event is not None and not isinstance(event, dict):
                raise ValueError("invalid event")
            scheduling = event and any(event.get(k) for k in ("start_at", "due_at"))
            if round_id is None:
                if scheduling and "execution_status" not in fields:
                    fields["execution_status"] = "pending" if event.get("due_at") else "scheduled"
                if "type" not in fields:
                    raise ValueError("missing type")
                row = recruitment.create(s, application, **fields)
            else:
                row = _404(s.get(RecruitmentRound, round_id))
                if row.application_id != application_id:
                    raise HTTPException(404, "not found")
                revision = body.get("revision")
                if type(revision) is not int:
                    raise ValueError("missing revision")
                if (row.assessment_availability == "expired" and fields.get("assessment_availability") == "available"
                        and not (event and event.get("due_at"))):
                    raise ValueError("confirm the renewed deadline")
                if scheduling and not event.get("id") and "execution_status" not in fields and row.execution_status in {
                    "unknown", "invited", "awaiting_scheduling", "scheduled", "pending", "cancelled",
                }:
                    fields["execution_status"] = "pending" if event.get("due_at") else "scheduled"
                recruitment.update(s, row, revision=revision, **fields)
            if event:
                existing = s.get(Todo, event["id"]) if type(event.get("id")) is int else None
                before = recruitment.event_json(existing) if existing else None
                try:
                    item = reminders.schedule_round(s, row, start=event.get("start_at"), end=event.get("end_at"),
                                                    deadline=event.get("due_at"), original_timezone=event.get("timezone") or "",
                                                    todo_id=event.get("id"), status=event.get("status"))
                except ValueError as e:
                    raise HTTPException(422, T("server.recruitment.invalidEvent")) from e
                after = recruitment.event_json(item)
                if row.execution_status in recruitment.INACTIVE | {"completed"} or row.outcome in {"passed", "failed"}:
                    reminders.suspend_round(s, row.id)
                event_id = item.id if item.status == "open" else None
                if event.get("status") == "cancelled" and row.execution_status == "scheduled":
                    others = s.query(Todo).filter_by(round_id=row.id, kind="followup", status="open").all()
                    if not any(t.due_at and not (t.payload or {}).get("tracking_only") for t in others):
                        recruitment.update(s, row, execution_status="awaiting_scheduling")
                if before != after:
                    row.user_edited_at = row.updated_at = recruitment._utc(recruitment.now())
                    change = "event_cancelled" if event.get("status") == "cancelled" else "rescheduled" if before else "scheduled"
                    recruitment.audit(s, row, change, source="user", before=before, after=after)
            mail_ids = body.get("mail_ids", [])
            event_ids = body.get("move_event_ids", [])
            preparation_id = body.get("preparation_id")
            if not isinstance(mail_ids, list) or not all(isinstance(mid, str) for mid in mail_ids):
                raise ValueError("invalid mail references")
            if not isinstance(event_ids, list) or not all(type(event_id) is int for event_id in event_ids):
                raise ValueError("invalid calendar references")
            if preparation_id is not None and type(preparation_id) is not int:
                raise ValueError("invalid preparation reference")
            if mail_ids or event_ids or preparation_id is not None:
                recruitment.reassign(s, row, mail_ids=mail_ids, event_ids=event_ids, preparation_id=preparation_id)
            rid = row.id
    except (recruitment.RevisionConflict, StaleDataError) as e:
        raise HTTPException(409, T("server.recruitment.roundChanged")) from e
    except (TypeError, ValueError) as e:
        raise HTTPException(422, T("server.recruitment.invalidChange")) from e
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    if event_id is not None:
        reminders.schedule_defaults(event_id)
    return {**get_application(application_id), "round_id": rid}


@app.post("/api/applications/{application_id}/rounds/{round_id}/preparation")
def prepare_recruitment_round(application_id: int, round_id: int) -> dict[str, Any]:
    from ..models import RecruitmentRound
    from ..prep import sessions

    with db.session() as s:
        row = _404(s.get(RecruitmentRound, round_id))
        if row.application_id != application_id:
            raise HTTPException(404, "not found")
    return _prep(sessions.create, round_id=round_id)


@app.post("/api/applications/{application_id}/recruitment-end")
def end_recruitment(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from sqlalchemy import text

    from .. import lifecycle

    status = body.get("status")
    reason = body.get("reason") or ""
    if status not in ("accepted", "closed") or not isinstance(reason, str) or len(reason) > 4000:
        raise HTTPException(422, T("server.recruitment.invalidClosure"))
    with db.session() as s:
        # Serialize with task claims so a queued application cannot start during closure.
        s.execute(text("BEGIN IMMEDIATE"))
        application = _404(s.get(Application, application_id))
        if status == "accepted" and application.status != "offer":
            raise HTTPException(422, T("server.recruitment.invalidClosure"))
        if status == "closed" and not reason.strip():
            raise HTTPException(422, T("server.recruitment.invalidClosure"))
        application.recruitment_end = status
        application.recruitment_end_reason = reason.strip()
        try:
            lifecycle.end_recruitment(s, application)
        except lifecycle.RecruitmentRunActive as exc:
            raise HTTPException(409, T("server.recruitment.activeRun")) from exc
    return get_application(application_id)


@app.get("/api/applications/{application_id}/recruitment-signals")
def application_recruitment_signals(application_id: int) -> list[dict[str, Any]]:
    from .. import mail

    try:
        return mail.pending_recruitment_signals(application_id)
    except LookupError as e:
        raise HTTPException(404, "not found") from e


@app.post("/api/applications/{application_id}/recruitment-signals/{mail_id}/resolve")
def resolve_application_recruitment_signal(application_id: int, mail_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import mail

    try:
        return mail.resolve_recruitment_signal(application_id, mail_id, body)
    except LookupError as e:
        raise HTTPException(404, "not found") from e
    except ValueError as e:
        if body.get("decision") in {"reject", "undo_rejection"} or body.get("revision"):
            raise HTTPException(409, T("server.recruitment.reviewChanged")) from e
        raise HTTPException(422, T("server.recruitment.invalidSignal")) from e


@app.post("/api/applications/{application_id}/say")
def say_to_the_agent(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """A word from the applicant about this application. A run that is working it hears it with the answer to its next
    action; with no run on it, the agent works the application again with it."""
    from ..agent import work as _work

    text = " ".join(str(body.get("text") or "").split())[:2000]
    if not text:
        raise HTTPException(400, "nothing was said")
    with db.session() as s:
        a = _404(s.get(Application, application_id))
        if a.status in SENT:
            raise _already_sent(a)
        job_id, deadline = a.job_id, a.job.deadline
        current = [d.id for d in a.drafts if d.review_status in ("pending", "approved")]
    if _work.being_worked(job_id):
        _work.say(application_id, text)
        return {"heard": "now"}
    if current:
        try:
            return {"task_id": drafts.comment(current[-1], text)}
        except drafts.Locked as e:
            raise HTTPException(409, str(e)) from e
    return {"task_id": _resume_application(job_id, tasks.deadline_priority(deadline), instructions=text)}


@app.get("/api/applications/{application_id}/confirmation.png")
def confirmation_picture(application_id: int) -> FileResponse:
    """The page as it stood when the agent reported this application as sent (kept with its evidence)."""
    from .. import applications

    with db.session() as s:
        p = applications.picture(_404(s.get(Application, application_id)).evidence)
    if p is None:      # (none, or not one the program itself kept)
        raise HTTPException(404, "no picture was kept")
    return FileResponse(p, media_type="image/png", content_disposition_type="inline")


@app.get("/api/applications/{application_id}/materials/{index}/file")
def application_material_file(application_id: int, index: int) -> FileResponse:
    from .. import applications

    with db.session() as s:
        path = applications.submitted_material(_404(s.get(Application, application_id)), index)
    if path is None:
        raise HTTPException(404)
    return FileResponse(path, filename=path.name)


@app.post("/api/applications/{application_id}/budget")
def more_budget(application_id: int, request_id: str = "") -> dict[str, Any]:
    """The applicant gives an application whose budget is used up another one, and the agent goes on."""
    from ..agent import work as _work

    with db.session() as s:
        a = _404(s.get(Application, application_id))
        if a.status in SENT:
            raise _already_sent(a)
        job_id, deadline = a.job_id, a.job.deadline
    if not _work.grant(application_id, request_id):
        return {"already_granted": True}
    return {"task_id": _resume_application(job_id, tasks.deadline_priority(deadline))}


@app.post("/api/applications/{application_id}/not-submitted")
def not_submitted(application_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Submit was pressed and the outcome is not known; the applicant says it did not go through. On their word the
    agent works the application again (it would be a second application if the first did go through)."""
    with db.session() as s:
        delivery_review.writer(s)
        a = _404(s.get(Application, application_id))
        from .. import verification_recovery
        shown = verification_recovery.view(s, a)
        # While a run has the application (it is working, or the window is with the applicant) its outcome is that
        # run's to report. In every other state of a recovery - looking for a receipt, waiting, paused, put off - the
        # applicant's word settles it. (Only "looking for a receipt" took it; an application left "paused" with the
        # outcome not known could not be said to be unsent.)
        if shown and shown["phase"] in ("running", "handoff"):
            raise HTTPException(409, T("server.recovery.stale"))
        if a.status != UNKNOWN:
            raise _already_sent(a) if a.status in SENT else HTTPException(409, T("server.api.main.thisApplicationIsNot"))
        deadline = a.job.deadline
        if shown:      # (a recovery that only looked for a receipt: the applicant's word settles what it was looking for -
            verification_recovery.clear(s, a)      # before, it refused it, and "it was not sent" could not be said)
            s.flush()
        delivery_review.resolve_unknown(s, application_id, seen=body or {})
        lifecycle.move(a, "approved" if any(d.review_status == "approved" for d in a.drafts) else "recon", source="user", not_sent=True, note=T("server.api.main.youConfirmedThatThe"))
        from ..agent import work
        task_id = work.resume_verified(s, a, body.get("manifest_id"), tasks.deadline_priority(deadline))
    notify.close_todos("failed", f"application:{application_id}")
    return {"task_id": task_id}


@app.post("/api/applications/{application_id}/correct")
def correct_application(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The applicant puts the record right: a step that happened elsewhere, the date it was sent."""
    from datetime import datetime as _dt

    from .. import applications

    when = None
    if body.get("submitted_at"):
        try:
            when = _dt.fromisoformat(str(body["submitted_at"])[:19])
        except ValueError as e:
            raise HTTPException(400, T("server.api.main.theDateIsNot")) from e
    try:
        out = applications.correct(application_id, status=str(body.get("status") or ""), submitted_at=when, note=str(body.get("note") or ""))
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except applications.NotAllowed as e:
        raise HTTPException(400, str(e)) from e
    out["contacts"] = _contacts_for(out.get("company", ""))
    return out


@app.post("/api/applications/{application_id}/mails/link")
def link_application_mail(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """This mail is about this application (the applicant says)."""
    with db.session() as s:
        _404(s.get(Application, application_id))
    return {"updated": mail.link(str(body["message_id"]), [application_id], by="user")}


@app.post("/api/applications/{application_id}/mails/unlink")
def unlink_application_mail(application_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import applications

    try:
        if not applications.unlink_mail(application_id, str(body["message_id"]), revision=body.get("revision")):
            raise HTTPException(404, T("server.api.main.thisEMailIs"))
    except applications.NotAllowed as e:
        raise HTTPException(409, T("server.recruitment.reviewChanged")) from e
    return {"ok": True}


@app.get("/api/applications/{application_id}/mail-candidates")
def application_mail_candidates(application_id: int) -> list[dict[str, Any]]:
    """Mails the program could not put on any application: one of them may be about this one."""
    from .. import mail_outcomes

    with db.session() as s:
        _404(s.get(Application, application_id))
        return [{"message_id": m.message_id, "received_at": m.received_at.isoformat() if m.received_at else None, "sender": m.sender, "subject": m.subject,
                 "label": mail_outcomes.result_label(m) or messages.mail_label(m.category, m.event or "new")[1], "summary": m.summary}
                for m in s.query(MailEvent).filter(MailEvent.application_id.is_(None),
                    (MailEvent.category != "other") | (MailEvent.recruitment_signal["kind"].as_string() == "outcome")
                ).order_by(MailEvent.id.desc()).limit(40)]


@app.post("/api/applications/{application_id}/check-mail")
def check_mail_now(application_id: int) -> dict[str, Any]:
    """Look in the mailbox now for what settles an application whose submission is not confirmed."""
    with db.session() as s:
        _404(s.get(Application, application_id))
    return {"task_id": tasks.enqueue("mail", ref=f"confirm:{application_id}", payload={}, priority=10, dedupe=False)}


@app.post("/api/applications/{application_id}/mark-submitted")
def mark_submitted(application_id: int) -> dict[str, Any]:
    """The user submitted by hand and the confirmation page was not captured. Recorded as the user's word, not as evidence."""
    with db.session() as s:
        a = _404(s.get(Application, application_id))
        if a.status in SENT and a.status != "submitted":
            raise _already_sent(a)
        lifecycle.move(a, "submitted", source="user", at=now())
        a.last_event = T("server.api.main.youConfirmedYouSubmitted2")
        a.detail = f"submitted {now().date().isoformat()} (confirmed by the user, no confirmation page captured)"
    for kind in ("failed", "submit"):
        notify.close_todos(kind, f"application:{application_id}")
    mail.watch_for_confirmation(application_id)
    return {"ok": True}


@app.post("/api/drafts/{draft_id}/resume")
def draft_resume(draft_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """which = "base": this application is made with the résumé as uploaded; "tailored": with the one rewritten for
    the posting. The agent's next run on the application uses it."""
    from .. import tailor

    with db.session() as s:
        d = _404(s.get(Draft, draft_id))
        job_id = d.application.job_id
    which = "tailored" if body.get("which") == "tailored" else "base"
    if which == "tailored" and tailor.existing(job_id) is None:
        raise HTTPException(400, T("server.api.main.noTailoredRSum"))
    try:
        drafts.use_resume(draft_id, which, seen=body)
    except drafts.Locked as e:
        raise HTTPException(409, str(e)) from e
    return {"changed": 1}


@app.post("/api/drafts/approve")
def approve_many(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return drafts.batch("approve", body)


@app.post("/api/drafts/batch")
def drafts_batch(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if body.get("action") not in ("withdraw", "rebuild"):
        raise HTTPException(400, "unsupported action")
    return drafts.batch(body["action"], body)


@app.post("/api/drafts/{draft_id}/reject")
def reject_draft(draft_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    drafts.reject(draft_id, withdraw=bool(body.get("withdraw")), seen=body)
    return {"ok": True}


# --- to-dos, tasks, runs, notifications ---------------------------------------------------


def _visible_task():
    if persona.get().get("portal") == "ubc":
        return Todo.a_task()
    return Todo.a_task() & Todo.ref.notin_(("config:pdportal-blocked", "account:pdportal:ubc"))


@app.get("/api/todos")
def list_todos(status: str = "open") -> list[dict[str, Any]]:
    from ..agent import native_handoff

    native_handoff.windows()
    with db.session() as s:
        from .. import reminders as _reminders

        # Existing login records still expose their original window capability to API clients.
        # Give visible tasks priority so hidden history cannot crowd them out of the page.
        visible = _visible_task()
        history = (Todo.ref == "account:pdportal:ubc") & Todo.kind.in_(("takeover", "login"))
        tasks = s.query(Todo).filter(Todo.status == status, visible | history)
        rows = [{"id": t.id, "kind": t.kind, "round_id": t.round_id, "ref": t.ref, "title": t.title, "body": t.body, "payload": t.payload, "status": t.status,
                 "created_at": t.created_at.isoformat(), "due_at": t.due_at.isoformat() if t.due_at else None,
                 "date_only": bool((t.payload or {}).get("date_only")), "snoozed_until": t.snoozed_until.isoformat() if _reminders.snoozed(t) else None}
                for t in tasks.order_by(visible.desc(), Todo.id.desc()).limit(200)]
    from datetime import datetime
    from ..models import Draft

    from .. import browser_policy
    enabled = bool(db.get_setting("browser.nodriver_enabled"))

    CAT = {"facts_changed": "answer", "mail_out": "submit", "takeover": "login", "login": "login", "captcha": "login", "code": "login", "confirm": "login", "resume": "login", "answer": "answer", "submit": "submit", "failed": "problem", "blocked": "problem", "config": "problem",
           "mail_unmatched": "answer", "followup": "dated", "note": "dated",
           "checkin": "answer", "research_access": "login"}      # (questions and access requests are actionable)
    with db.session() as s:
        by_url = {j.apply_url: j for j in s.query(Job).filter(Job.apply_url != "")}
        own: dict[str, int] | None = None      # (the mails already on the applicant's own calendar, read once)
        for r in rows:
            p, j = r["payload"] or {}, None
            if r["kind"] == "research_access":
                from ..prep import source_browser

                task = s.query(Task).filter_by(kind="prep_research", ref=r["ref"]).order_by(Task.id.desc()).first()
                r["research_status"] = task.status if task is not None else ""
                view = source_browser.view(r["id"])
                r["research_window"] = view.get("id")
                r["research_opening"] = bool(view and not view.get("id"))
            if p.get("job_id") or r["ref"].startswith("job:"):
                j = s.get(Job, int(p.get("job_id") or r["ref"][4:]))
            elif p.get("draft_id") and (d := s.get(Draft, int(p["draft_id"]))) is not None:
                j = d.application.job
                if r["kind"] == "answer" and d.review_status == "pending" and not p.get("supplements"):
                    from .. import supplements
                    # Offer a conversion without changing any saved answer on read.
                    candidates = [u for u in d.unresolved if not u.get("pdf") and supplements.classify(u["label"]) != "other"]
                    if candidates:
                        r["payload"] = {**p, "document_question": candidates[0]["id"]}
            elif p.get("application_id") and (a := s.get(Application, int(p["application_id"]))) is not None:
                j = a.job
            elif p.get("job_url"):
                j = by_url.get(p["job_url"])
            # where the application the card is about stands: what the card offers follows from that, not from the card
            about = j.application if j is not None else None
            if about is not None and (p.get("draft_id") or p.get("application_id") or r["ref"].startswith("application:") or r["kind"] in ("failed", "submit")):
                # ("seen": what "it was not submitted" is said about - the card says it of the outcome it shows)
                r["application"] = {"id": about.id, "status": about.status, "seen": delivery_review.resolution(s, about)}
                if p.get("recovery") or r["kind"] == "captcha":
                    from .. import verification_recovery
                    r["recovery"] = verification_recovery.view(s, about)
                    r["posting"] = about.job.apply_url
                r["can_retry_nodriver"] = bool(enabled and r["kind"] == "failed" and about.status == "failed" and not p.get("budget"))
            if r["kind"] == "mail_unmatched":      # the applications the applicant can say it belongs to
                from ..models import MailEvent

                me = s.query(MailEvent).filter_by(message_id=str(p.get("message_id") or r["ref"][5:])).first()
                # what it gives a date for, to put on the applicant's own calendar (an application made elsewhere)
                when = _mail_when(me) if me is not None else None
                if when is not None:
                    r["mail_when"] = {k: when[k] for k in ("start", "all_day", "end", "said")}
                    own = _own_from_mail(s) if own is None else own
                    r["on_calendar"] = own.get(me.message_id)
                near_ids = mail.candidates(me.company_guess) if me is not None else []
                # What the case files said when the mail came (mail_cases.Association): the applications that fit, each
                # with why, and why none was taken by itself.
                placement = (me.placement or {}) if me is not None and isinstance(me.placement, dict) else {}
                filed = [(c.get("application_id"), [x for x in c.get("reasons") or [] if isinstance(x, str)])
                         for c in placement.get("candidates") or [] if isinstance(c, dict)]
                why = {i: rs for i, rs in filed if isinstance(i, int)}
                near = bool(near_ids) or any(x in mail_cases.FILE_REASONS for rs in why.values() for x in rs)
                # Keep every submitted application available. The files' candidates come first, then the rest as ranked.
                text = f"{me.subject or ''}\n{me.summary or ''}" if me is not None else ""
                mail_title = ((me.recruitment_signal or {}).get("job_title") or me.subject or "") if me is not None else ""
                thread_app = mail.of_thread(me.thread_id or "") if me is not None else None
                order = mail.ranked(me.company_guess or "", mail_title, text, thread_application=thread_app) if me is not None else []
                ranked_ids = [app_id for app_id, _ in order]
                ids = [i for i in why if i in ranked_ids] + [i for i in ranked_ids if i not in why]
                # Chosen for them: only what the old matcher says of the stored mail. A choice the case files held back
                # (placement.suggested: the model's, or the old matcher's where another file names the sender) is not
                # chosen for the applicant - it was held back because another application fits as well; it is listed
                # first (the files' candidates are in that order) with its reasons beside it.
                # (and not where the files held the old matcher back: another file names the sender, or a number says otherwise)
                held = placement.get("reason") in ("ambiguous", "conflict")
                suggested = mail.match_stored(me, thread_application=thread_app) if me is not None and order and not held else None
                model_hint = (me.asks or {}).get("match_hint") if me is not None and me.linked_by != "user" else None
                if suggested is None and model_hint in ids:
                    ids.remove(model_hint)
                    ids.insert(0, model_hint)
                jobs_by_app = {a.id: a for a in s.query(Application).options(joinedload(Application.job)).filter(Application.id.in_(ids))} if ids else {}
                r["candidates"] = [{"id": a.id, "label": f"{a.job.company} · {a.job.title}", "status": a.status,
                                    "site_status": ((a.evidence or {}).get("site_status") or {}).get("text", ""),
                                    "reasons": [x for x in why.get(a.id, []) if x in mail_cases.FILE_REASONS]}
                                   for a in (jobs_by_app[i] for i in ids if i in jobs_by_app)]
                r["candidates_near"] = near
                r["why"] = str(placement.get("reason") or "") if me is not None and me.application_id is None else ""
                r["suggested"] = suggested if suggested in jobs_by_app else None
            # cards made before "blocked" existed: a sign-in card whose reason is not about signing in
            m = re.match(r"^\w+: (\w+) required", r["body"] or "")
            if r["kind"] in ("takeover", "login") and m and m.group(1) not in ("login", "captcha", "mfa", "account", "verification", "register") and j is not None:
                r["kind"] = "blocked"
                r["title"] = j.company
                r["payload"] = {**p, "job_id": j.id, "url": p.get("job_url") or j.apply_url}
            r["category"] = CAT.get(r["kind"], "info")
            days = None
            if j is not None:
                r["job"] = {"id": j.id, "material_revision": material_plans.job_revision(j), "company": j.company, "title": j.title, "score": j.score, "deadline": j.deadline, "url": j.apply_url}
                try:
                    days = (datetime.fromisoformat(j.deadline.replace(" ", "T")) - datetime.now()).days if j.deadline else None
                except ValueError:
                    days = None
            if r["due_at"]:      # a card with a date of its own (an interview, an assessment's deadline) counts by that date, not by the posting's
                try:
                    days = (datetime.fromisoformat(r["due_at"]).date() - datetime.now().date()).days
                except ValueError:
                    pass
            r["days_left"] = days
            # 0 = now (a window is open and waiting), 1 = soon (deadline close), 2 = when you can, 3 = just so you know
            r["urgency"] = 3 if r["category"] == "info" else 0 if r["kind"] in ("submit", "code", "confirm") else 1 if days is not None and days <= 3 else 2
    for r in rows:  # what the page shows: the employer's name and one plain sentence; raw text stays available as detail
        key = (r["payload"] or {}).get("tenant_key") or (r["ref"][8:] if r["ref"].startswith("account:") else "")
        if r["kind"] in ("takeover", "login") and key:      # is "remember the password I type" something this card's window can do?
            r["remembers"] = auth.remembers_login(key, str((r["payload"] or {}).get("url") or ""))
        r["site"] = humanize.site(key) if key else None
        if r["kind"] in ("takeover", "login") and key and not key.startswith("idp:"):      # (the address a new account here would be made with)
            r["register_as"] = auth.fresh_address(key, (r["site"] or {}).get("name", "") if isinstance(r["site"], dict) else "")
            r["sign_in_with"] = auth.sign_in_options(key)      # (providers the program holds a sign-in with, that this site offers)
        r["explained"] = humanize.explain(r["body"])
        r["subject"] = humanize.subject(r["ref"])
    return rows


@app.post("/api/todos/bulk")
def todos_bulk(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Close several to-dos without resuming anything (used for the "just so you know" kind)."""
    with db.session() as s:
        n = 0
        for i in body.get("ids", [])[:500]:
            t = s.get(Todo, int(i))
            if t is not None and t.status == "open" and t.kind != "research_access":
                t.status, t.done_at = "dismissed", now()
                n += 1
    return {"done": n}


def _mail_when(me: Any) -> dict[str, Any] | None:
    """When what a mail asks is, on the applicant's clock (reminders.due_of: the time as the mail said it, converted from
    the zone it was said in), with what the calendar keeps beside it; None when the mail gives no date."""
    from .. import reminders

    due, facts = reminders.due_of(dict(me.asks or {}))
    if due is None:
        return None
    return {"due": due, "facts": facts, "start": due.isoformat(timespec="minutes"), "all_day": bool(facts.get("date_only")),
            "end": str(facts.get("end_at") or ""), "said": str((me.asks or {}).get("due_text") or "")[:200]}


def _own_from_mail(s: Any) -> dict[str, int]:
    """{message id: the applicant's own calendar item made from that mail} - a mail is put on the calendar once (again
    only after that item was removed; one ticked off stays on the calendar)."""
    out: dict[str, int] = {}
    for t in s.query(Todo).filter(Todo.kind == "note", Todo.status != "dismissed"):
        mid = (t.payload or {}).get("from_mail")
        if mid:
            out[str(mid)] = t.id
    return out


@app.post("/api/todos/{todo_id}/to-calendar")
def todo_to_calendar(todo_id: int) -> dict[str, Any]:
    """A mail about an application the program does not have - one the applicant made elsewhere: what it gives a date
    for, on the applicant's own calendar. Its time is converted as any mail's is, its words and its link are kept, and
    its reminders are those of the applicant's own items. Once per mail. The mail is dealt with then, and its card is
    closed: the calendar item is what is left (it has a card of its own). The card used to stay, and next to the item's
    own card it read as the same thing twice - the applicant closed the wrong one and the item was gone (2026-11-23)."""
    from .. import agenda, messages
    from ..models import MailEvent

    with db.session() as s:
        t = _404(s.get(Todo, todo_id))
        if t.kind != "mail_unmatched":
            raise HTTPException(400, "not a mail card")
        mid = str((t.payload or {}).get("message_id") or t.ref[5:])
        me = s.query(MailEvent).filter_by(message_id=mid).first()
        if me is None:
            raise HTTPException(404, "no such mail")
        made = _own_from_mail(s).get(mid)
        if made:
            if t.status == "open":
                t.status, t.done_at = "done", now()
            return {"id": made, "existing": True}
        when = _mail_when(me)
        if when is None:
            raise HTTPException(409, T("server.api.main.theMailGivesNoDate"))
        asks = dict(me.asks or {})
        # what it is, as the calendar names it ("Interview · Acme", as an interview recorded by hand is); else the mail's heading
        same = (me.event or "new") == "new" and me.category in ("interview", "assessment", "offer", "info_request")
        heading = messages.ITEM_KINDS[me.category] if same else messages.mail_label(me.category or "", me.event or "new")[1]
        company = (me.company_guess or "").strip()
        title = T("server.applications.onTheCalendar", what=heading, company=company) if company else (t.title or heading)
        links = [x for x in (asks.get("links") or []) if isinstance(x, dict) and str(x.get("url") or "").lower().startswith(("http://", "https://"))]
        note = "\n".join(x for x in (str(asks.get("action") or "").strip(), when["said"], (me.summary or "").strip()) if x)
        kept = {**when["facts"], "due_text": when["said"], "from_mail": mid}
    tid = agenda.add_own(title, when["due"], all_day=when["all_day"], link=str(links[0]["url"]) if links else "", note=note, kept=kept)
    with db.session() as s:
        card = s.get(Todo, todo_id)
        if card is not None and card.status == "open":
            card.status, card.done_at = "done", now()
    return {"id": tid, "start": when["start"], "all_day": when["all_day"], "existing": False}


@app.post("/api/todos/{todo_id}/checkin")
def todo_checkin(todo_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """After an interview or an assessment: {done, feeling: good|ok|bad|"", note} (checkin.py)."""
    from .. import checkin

    try:
        return checkin.answer(todo_id, done=bool(body.get("done")), feeling=str(body.get("feeling") or ""), note=str(body.get("note") or ""))
    except KeyError:
        raise HTTPException(404, "not-found") from None


@app.post("/api/todos/{todo_id}/reopen")
def todo_reopen(todo_id: int) -> dict[str, Any]:
    """Undo the closing of a card, right after it ("Undo" in the notice): open again with its date - an item of the
    calendar is back on it, and its reminders with it (they follow the items that are open)."""
    with db.session() as s:
        t = _404(s.get(Todo, todo_id))
        if t.status not in ("done", "dismissed"):
            return {"reopened": False}
        t.status, t.done_at = "open", None
    return {"reopened": True}


@app.post("/api/todos/{todo_id}/link")
def todo_link(todo_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The applicant says which application(s) an e-mail is about."""
    ids = [int(i) for i in (body.get("application_ids") or [body.get("application_id")]) if i]
    with db.session() as s:
        t = _404(s.get(Todo, todo_id))
        if t.kind != "mail_unmatched" or not ids:
            raise HTTPException(400, "choose the application this e-mail belongs to")
        if any(s.get(Application, i) is None for i in ids):
            raise HTTPException(404, "no such application")
        mid = str((t.payload or {}).get("message_id") or t.ref[5:])
    return {"updated": mail.link(mid, ids, by="user")}


def _when(text: Any) -> Any:
    from datetime import datetime as _dt

    if not text:
        return None
    try:
        d = _dt.fromisoformat(str(text)[:19])
    except ValueError as e:
        raise HTTPException(400, T("server.api.main.theDateIsNot")) from e
    return d.replace(tzinfo=None)


@app.get("/api/calendar")
def calendar_items(start: str, end: str, kinds: str = "", states: str = "", company: str = "", priority: bool = False, min_score: float = 0,
                   all_deadlines: bool = False) -> dict[str, Any]:
    """Everything with a time between two local days (``end`` exclusive), in one shape (agenda.py). ``kinds`` and
    ``states``: comma-separated; no kinds - the ones shown unless asked otherwise."""
    from datetime import date as _date

    from .. import agenda

    try:
        lo, hi = _date.fromisoformat(start), _date.fromisoformat(end)
    except ValueError as e:
        raise HTTPException(400, T("server.api.main.theDateIsNot")) from e
    if not lo < hi or (hi - lo).days > 120:
        raise HTTPException(400, T("server.api.main.atMostDaysAt"))
    ks = tuple(k for k in kinds.split(",") if k in agenda.KINDS) or agenda.SHOWN
    ss = tuple(x for x in states.split(",") if x in agenda.STATES)
    from .. import clock

    items = agenda.items(lo, hi, kinds=ks, states=ss, company=company, priority=priority, min_score=min_score, all_deadlines=all_deadlines)
    ids = {(item.get("about") or {}).get("job_id") for item in items} - {None}
    if ids:
        with db.session() as s:
            versions = {j.id: material_plans.job_revision(j) for j in s.query(Job).filter(Job.id.in_(ids))}
        for item in items:
            if (jid := (item.get("about") or {}).get("job_id")) in versions:
                item["about"]["material_revision"] = versions[jid]
    return {"items": items,
            "kinds": list(agenda.KINDS), "shown": list(agenda.SHOWN),
            # the times are on the applicant's clock (clock.py): a page open in another zone can say so
            "utc_offset": clock.offset_minutes(), "zone": clock.zone_name()}


@app.post("/api/calendar/items")
def calendar_add(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The applicant's own item on a day: {title, day: "2026-11-25", time?: "14:30", link?, application_id?, note?}."""
    from datetime import datetime as _dt

    from .. import agenda

    title = " ".join(str(body.get("title") or "").split())
    if not title:
        raise HTTPException(400, T("server.api.main.writeWhatItIs"))
    time_ = str(body.get("time") or "").strip()
    try:
        when = _dt.fromisoformat(f"{str(body.get('day') or '')[:10]}T{time_ or '00:00'}")
        link = str(body.get("link") or "").strip()
        if link and not link.lower().startswith(("http://", "https://")):
            raise ValueError
    except ValueError as e:
        raise HTTPException(400, T("server.api.main.theDateTimeOr")) from e
    try:
        tid = agenda.add_own(title, when, all_day=not time_, link=link, application_id=body.get("application_id") or None, note=str(body.get("note") or ""))
    except KeyError as e:
        raise HTTPException(404, T("server.api.main.noSuchApplication")) from e
    return {"id": tid}


@app.get("/api/calendar/export.ics")
def calendar_export(start: str, end: str, kinds: str = "", states: str = "", company: str = "", priority: bool = False, min_score: float = 0,
                    all_deadlines: bool = False) -> Any:
    """What the calendar page shows, as a calendar file to import (with each item's reminders)."""
    from fastapi.responses import Response

    from .. import ics

    got = calendar_items(start, end, kinds, states, company, priority, min_score, all_deadlines)["items"]
    return Response(ics.build(got), media_type="text/calendar; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="autoapply-{start}.ics"'})


@app.get("/api/calendar/feed")
def calendar_feed_address() -> dict[str, Any]:
    """The address a calendar program subscribes to, and whether it works only on this computer."""
    from .. import ics

    return ics.address()


@app.post("/api/calendar/feed/renew")
def calendar_feed_renew() -> dict[str, Any]:
    """A new address: the old one stops working (a calendar subscribed to it has to be given the new one)."""
    from .. import ics

    ics.token(new=True)
    return ics.address()


@app.get("/api/calendar/feed/{token}.ics")
def calendar_feed(token: str) -> Any:
    """The subscribed calendar. Outside the login (a calendar program cannot sign in): the token in the address is
    what lets it in, and it reads this and nothing else."""
    from fastapi.responses import Response

    from .. import ics

    if not ics.token_ok(token):
        raise HTTPException(404, "not found")
    return Response(ics.feed(), media_type="text/calendar; charset=utf-8")


@app.get("/api/calendar/alarms")
def calendar_alarms(item: str) -> dict[str, Any]:
    """The reminders of one item ("todo:12", "job:5"), and what the page offers to add."""
    from .. import alarms

    return {"alarms": alarms.of(item), "choices": list(alarms.CHOICES)}


@app.post("/api/calendar/alarms")
def calendar_alarm_add(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """A reminder of an item: {item: "todo:12", before: 30} (minutes; for a whole-day item, 1440 per day before)."""
    from .. import alarms

    item = str(body.get("item") or "")
    if not item.split(":")[0] in ("todo", "job") or not item.split(":")[-1].isdigit():
        raise HTTPException(400, T("server.api.main.thisItemCannotHave"))
    try:
        before = int(body.get("before"))
    except (TypeError, ValueError) as e:
        raise HTTPException(400, T("server.api.main.howLongBeforeHas")) from e
    return {"id": alarms.add(item, before), "alarms": alarms.of(item)}


@app.delete("/api/calendar/alarms/{alarm_id}")
def calendar_alarm_remove(alarm_id: int) -> dict[str, Any]:
    from .. import alarms

    alarms.remove(alarm_id)
    return {"ok": True}


@app.get("/api/calendar/alarms/recent")
def calendar_alarms_recent() -> list[dict[str, Any]]:
    """The reminders that went off and are not put away yet: shown at the top of the to-do page."""
    from .. import alarms

    return alarms.recent()


@app.post("/api/calendar/alarms/seen")
def calendar_alarm_seen(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """"Got it" on a reminder ({"item": "todo:12", "start": "2026-11-27T15:00"}): the notice goes. The item stays on the
    calendar as it is, with its other reminders."""
    from .. import alarms

    alarms.seen(str(body.get("item") or ""), str(body.get("start") or ""))
    return {"ok": True}


@app.post("/api/calendar/items/{todo_id}/link")
def calendar_link(todo_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Where an item leads (an interview's meeting, an assessment's start): {"link": "https://..."} or "" to remove it."""
    from .. import agenda

    try:
        agenda.set_link(todo_id, str(body.get("link") or ""))
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@app.post("/api/todos/{todo_id}/snooze")
def todo_snooze(todo_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Show this card again later ({"until": "2026-11-24T09:00"}), or now ({"until": null})."""
    from .. import reminders

    try:
        reminders.snooze(todo_id, _when(body.get("until")))
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    return {"ok": True}


@app.post("/api/todos/{todo_id}/due")
def todo_due(todo_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """The applicant sets, corrects or removes the date a card is for."""
    from .. import reminders

    try:
        value = body.get("due")
        date_only = len(value.strip()) == 10 if isinstance(value, str) and value.strip() else None
        reminders.set_due(todo_id, _when(value), date_only=date_only)
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    return {"ok": True}


def _resume_application(job_id: int, priority: int, *, instructions=None) -> int:
    with db.session() as s:
        delivery_review.writer(s)
        payload = material_inputs.resume(s, job_id, instructions=instructions)
        return tasks.enqueue("apply", ref=f"job:{job_id}", payload=payload, priority=priority, session=s)


def _take_up_now(job_id: int) -> int:
    """The applicant is here for this application: its run is the next thing done, ahead of what is queued."""
    tid = _resume_application(job_id, 20)
    try:
        tasks.first(tid)
    except (KeyError, tasks.NotNow):      # (it is running already)
        pass
    return tid


@app.get("/api/mail/out/{outgoing_id}")
def mail_out_get(outgoing_id: int) -> dict[str, Any]:
    from .. import outbox

    return _404(outbox.get(outgoing_id))


@app.patch("/api/mail/out/{outgoing_id}")
def mail_out_edit(outgoing_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import outbox

    try:
        fields = ("to", "cc", "subject", "body", "remove_attachment", "profile_reviewed", "profile_digest")
        outbox.edit(outgoing_id, {k: body[k] for k in fields if k in body}, seen=body)
    except KeyError:
        raise HTTPException(404, "not found") from None
    except outbox.NotNow as e:
        raise HTTPException(409, str(e)) from e
    return _404(outbox.get(outgoing_id))


@app.post("/api/mail/out/{outgoing_id}/send")
def mail_out_send(outgoing_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """The applicant sends a mail the program wrote for them, from their own mailbox."""
    from .. import outbox

    try:
        outbox.send(outgoing_id, by="user", seen=body)
    except delivery_review.Conflict:
        raise
    except KeyError:
        raise HTTPException(404, "not found") from None
    except outbox.NotNow as e:
        raise HTTPException(409, str(e)) from e
    except Exception as e:  # noqa: BLE001 - the mail is still there; what went wrong is on the mail itself (outbox.send) and in the log
        logging.getLogger("autoapply").exception("an e-mail could not be sent")
        raise HTTPException(502, T("server.api.main.theEMailWas")) from e
    return _404(outbox.get(outgoing_id))


@app.post("/api/mail/out/{outgoing_id}/discard")
def mail_out_discard(outgoing_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    from .. import outbox

    outbox.discard(outgoing_id, seen=body)
    return {"ok": True}


@app.get("/api/mail/out/{outgoing_id}/attachment/{name}")
def mail_out_attachment(outgoing_id: int, name: str, request: Request):
    from urllib.parse import quote
    from .. import outbox

    data = outbox.attachment(outgoing_id, name, seen=dict(request.query_params))
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"})


@app.post("/api/todos/{todo_id}/reply")
def todo_reply(todo_id: int) -> dict[str, Any]:
    """Have the reply to the mail this card is about written (again)."""
    with db.session() as s:
        t = _404(s.get(Todo, todo_id))
        if not (t.payload or {}).get("message_id"):
            raise HTTPException(409, T("server.api.main.thisCardIsNot"))
    return {"task_id": tasks.enqueue("mail_reply", ref=f"todo:{todo_id}", payload={"todo_id": todo_id}, priority=20)}


@app.get("/api/chain")
def chain_look() -> dict[str, Any]:
    """What has nothing to move it right now (chain.py). Empty when everything is as it should be."""
    from .. import chain

    return {"broken": chain.look()}


@app.post("/api/chain/mend")
def chain_mend() -> dict[str, Any]:
    from .. import chain

    return {"mended": chain.mend()}


@app.post("/api/facts/{todo_id}")
def facts_decide(todo_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The applicant's choice on the "profile changed" card: prepare again ("redo") or send as it is ("keep")."""
    from .. import facts

    try:
        return facts.decide(todo_id, str(body.get("action") or ""), [int(i) for i in body.get("application_ids") or []], seen=body)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@app.post("/api/todos/{todo_id}/code")
def todo_code(todo_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The code a site sent the applicant, for the run that is waiting for it. A run that is no longer waiting cannot
    use it (a code is for the session it was sent to): the application is taken up again and asks for a fresh one."""
    from ..agent import work as _work

    code = "".join(str(body.get("code") or "").split())[:40]
    if not code:
        raise HTTPException(400, T("server.api.main.pleaseEnterTheCode"))
    with db.session() as s:
        t = _404(s.get(Todo, todo_id))
        if t.kind != "code" or t.status != "open":
            raise HTTPException(409, T("server.api.main.thisCardHasAlready"))
        job_id = int((t.payload or {}).get("job_id") or 0)
        waiting = bool(job_id and _work.being_worked(job_id))
        t.status, t.done_at = ("done" if waiting else "dismissed"), now()
        if waiting:
            t.payload = {**(t.payload or {}), "code": code}
    if not waiting and job_id:
        _take_up_now(job_id)
    return {"given": waiting}


@app.post("/api/todos/{todo_id}/done")
def todo_done(todo_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    from ..agent import work as _work

    with db.session() as s:
        t = _404(s.get(Todo, todo_id))
        if t.kind == "research_access":
            raise HTTPException(400, "research-access-requires-source-action")
        if body.get("status") == "dismissed" and t.ref and any((x.payload or {}).get("waits_for") == t.ref for x in s.query(Task).filter_by(status="waiting_human")):
            # Work is waiting for this card. "Not now" puts the card off until tomorrow morning; closing it would leave
            # that work waiting for something nobody can see any more.
            from datetime import datetime, timedelta

            until = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
            t.snoozed_until = until
            return {"resumed": 0, "snoozed_until": until.isoformat(timespec="minutes")}
        t.status, t.done_at = body.get("status", "done"), now()
        handled, kind, job_id = t.ref, t.kind, int((t.payload or {}).get("job_id") or 0)
    resumed = handlers.resume_waiting(handled) if body.get("resume", True) and handled else 0
    if body.get("status", "done") == "done" and job_id and (kind == "resume" or (kind == "confirm" and not _work.being_worked(job_id))):
        # "I am ready" / "done" for an application whose run is not waiting any more: it is taken up again now, not in its turn
        _take_up_now(job_id)
    return {"resumed": resumed}


@app.post("/api/todos/{todo_id}/research-source")
def todo_research_source(todo_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from ..prep import research

    return _prep(research.intervene, todo_id, str(body.get("action") or ""), body.get("excerpt") if isinstance(body.get("excerpt"), str) else "")


@app.get("/api/todos/{todo_id}/research-source")
def todo_research_window(todo_id: int) -> dict[str, Any]:
    from ..prep import source_browser

    with db.session() as s:
        card = _404(s.get(Todo, todo_id))
        if card.kind != "research_access":
            raise HTTPException(404)
    return source_browser.view(todo_id)


@app.get("/api/tasks")
def list_tasks(limit: int = 100, task_id: int | None = None) -> list[dict[str, Any]]:
    with db.session() as s:
        work = s.query(Task)
        if task_id is not None:
            work = work.filter(Task.id == task_id)
        rows = [{"id": t.id, "kind": t.kind, "label": humanize.task_label(t.kind, t.payload), "status": t.status, "ref": t.ref, "error": t.error, "result": careers.task_result(t), "attempts": t.attempts,
                 "created_at": t.created_at.isoformat(), "started_at": t.started_at.isoformat() if t.started_at else None,
                 "finished_at": t.finished_at.isoformat() if t.finished_at else None,
                 "due_at": t.due_at.isoformat() if t.due_at and t.status == "queued" else None,      # waiting for its time, not for its turn
                 # which browser the task worked in, when that is not the usual one: said in words here, as it was
                 # written down in "browser_detail" (shown with the technical details)
                 "browser_stages": [w for w in (humanize.browser_stage(x.get("stage", "")) for x in (t.stages or [])) if w],
                 "browser_detail": [x["stage"] for x in (t.stages or []) if x.get("stage", "").startswith("browser:")]}
                for t in work.order_by(Task.id.desc()).limit(limit)]
    for r in rows:
        if r["kind"] == "profile_init" and (r["result"] or {}).get("draft"):     # a whole profile: the page that shows it asks for it (/api/profile/init)
            r["result"] = {k: v for k, v in r["result"].items() if k != "draft"}
        r["subject"] = humanize.subject(r["ref"])
        r["status_label"], r["tone"] = humanize.TASK_STATUS.get(r["status"], (r["status"], ""))
        r["explained"] = humanize.explain(r["error"])
        r["summary"] = humanize.result_summary(r["kind"], r["status"], r["result"])
    return rows


@app.get("/api/schedule")
def schedule() -> list[dict[str, Any]]:
    rows = tasks.schedule_status()
    for r in rows:
        r["label"] = humanize.TASK.get(r["kind"], r["kind"])
    return rows


@app.post("/api/tasks")
def run_task(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    kind = body["kind"]
    if kind not in ("discover", "score", "mail"):
        raise HTTPException(400, "unsupported task kind")
    return {"task_id": tasks.enqueue(kind, ref="manual", payload=body.get("payload", {}), priority=20, dedupe=False)}


@app.get("/api/queue")
def queue_plan() -> dict[str, Any]:
    """What is being done, what comes next, what waits for the applicant, what was set aside, what is for later."""
    from .. import scoring

    plan = tasks.plan()
    marker = config.DATA / "run" / "next-release"
    return {**plan, "drafts": scoring.draft_room(), "release": {
        "worker": tasks.worker_id(),
        "rolling_protocol": 1,

        "active": config.ROOT.name,
        "target": marker.read_text(encoding="utf-8").strip() if marker.is_file() else None,
        "draining": plan["draining"],
    }}


@app.post("/api/runtime/activate-scheduler")
def activate_scheduler(request: Request) -> dict[str, bool]:
    import secrets as compare

    if not compare.compare_digest(request.headers.get(access.LOCAL_HEADER, ""), access.local_token()):
        raise HTTPException(403, "Local launcher authorization required")
    tasks.activate_scheduler()
    # The joining worker the tray restarted into is the primary now: its start, in the background (the tray waits a few
    # seconds for this answer; a new version's one-time work can take longer).
    threading.Thread(target=context.carried(become_primary), name="autoapply-primary", daemon=True).start()
    return {"ok": True}


@app.post("/api/queue/drain")
def queue_drain(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Finish what is being done and start nothing new (to close or restart the program) - or go on again."""
    return tasks.set_draining(bool(body.get("on", True)))


@app.post("/api/tasks/{task_id}/retry")
def retry_task(task_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    backend = body.get("browser_backend")
    if backend:
        from .. import browser_policy
        try:
            browser_policy.select(None, override=backend)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        with db.session() as s:
            task = s.get(Task, task_id)
            if task is None:
                raise HTTPException(404, "Task not found")
            if task.status not in ("failed", "waiting_human") or task.kind not in ("apply", "discover"):
                raise HTTPException(400, "Backend retry is available for stopped discovery and application tasks")
            try:
                tasks.may_retry(s, task)
            except tasks.NothingToRetry as exc:
                raise HTTPException(409, str(exc)) from exc
            task.payload = {**task.payload, "browser_backend": backend}
            task.status, task.error = "queued", ""
        return {"ok": True}
    try:
        tasks.retry(task_id)
    except tasks.NothingToRetry as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ok": True}


@app.post("/api/tasks/{task_id}/stop")
def stop_task(task_id: int) -> dict[str, Any]:
    """Stop the agent that is working an application right now: it ends before its next action."""
    from ..agent import work as _work

    with db.session() as s:
        t = _404(s.get(Task, task_id))
        if t.status != "running" or t.kind != "apply":
            raise HTTPException(409, T("server.api.main.thisTaskIsNot"))
        a = tasks.application_of(s, t.ref)
        if a is None:
            raise HTTPException(409, T("server.api.main.thereIsNoRun"))
        app_id = a.id
    _work.stop(app_id)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/{what}")
def task_control(task_id: int, what: str) -> dict[str, Any]:
    do = {"cancel": tasks.cancel, "hold": tasks.hold, "take-up": tasks.take_up, "first": tasks.first}.get(what)
    if do is None:
        raise HTTPException(404, "not found")
    try:
        do(task_id)
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except tasks.NotNow as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True}


@app.get("/api/runs")
def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as s:
        rows = [{"id": r.id, "kind": r.kind, "ref": r.ref, "ats": r.ats, "ok": bool(r.ok), "steps": r.steps, "llm_calls": r.llm_calls,
                 "input_tokens": r.input_tokens, "output_tokens": r.output_tokens, "dir": r.dir, "created_at": r.created_at.isoformat(), "task_id": r.task_id}
                for r in s.query(Run).order_by(Run.id.desc()).limit(limit)]
    for r in rows:
        r["subject"] = humanize.subject(r["ref"])
        r["ats_label"] = humanize.ats_name(r["ats"])
    return rows


@app.get("/api/notifications")
def list_notifications(limit: int = 100) -> list[dict[str, Any]]:
    with db.session() as s:
        return [{"id": n.id, "category": n.category, "text": n.text, "sent": bool(n.sent), "error": n.error, "created_at": n.created_at.isoformat()}
                for n in s.query(Notification).order_by(Notification.id.desc()).limit(limit)]


@app.get("/api/overview")
def overview() -> dict[str, Any]:
    from datetime import datetime

    with db.session() as s:
        return {
            "pending_drafts": s.query(func.count(Draft.id)).filter(Draft.review_status == "pending").scalar(),
            # (what the applicant put off until later is not counted until then)
            "open_todos": s.query(func.count(Todo.id)).filter(Todo.status == "open", _visible_task(),
                                                             (Todo.snoozed_until.is_(None)) | (Todo.snoozed_until <= datetime.now())).scalar(),
            "queued_tasks": s.query(func.count(Task.id)).filter(Task.status.in_(("queued", "running"))).scalar(),
            "paused": bool(db.get_setting("schedule.paused")),
            "draining": bool(db.get_setting("schedule.draining")), "stopped": bool(db.get_setting("schedule.draining")) and bool(db.get_setting("schedule.drain_told")),
            "remote": _open_remote_windows(),
            "update": _newer_version(),
            "apps_need_me": _apps_need_me(),
            "mail_recent": [_mail_row(s, m) for m in s.query(MailEvent).filter(MailEvent.category != "other").order_by(MailEvent.id.desc()).limit(10)],
            "stage_counts": _stage_counts(s),
            "weekly": _weekly(s),
            "closing_soon": _closing_soon(s),
            "running": [{"label": humanize.task_label(t.kind, t.payload), "subject": humanize.subject(t.ref)} for t in s.query(Task).filter(Task.status == "running")],
            "recent_applications": [{"job_id": a.job_id, "company": a.job.company, "title": a.job.title, "submitted_at": a.submitted_at.isoformat(),
                                     **stages.describe(stages.stage(a.job.status, bool(a.job.online), a.job.deadline or "", a.status))}
                                    for a in s.query(Application).filter(Application.submitted_at.isnot(None)).order_by(Application.submitted_at.desc()).limit(8)],
        }


def _apps_need_me() -> int:
    """Applications that wait for the applicant: the number on "Applications" in the menu."""
    from .. import applications

    try:
        return applications.need_me()
    except Exception:  # noqa: BLE001 - the overview is read every few seconds; a count that fails is not shown
        log.exception("could not count the applications that wait")
        return 0


def _newer_version() -> str:
    """A newer release found by the daily look (a dot on "About" in the menu)."""
    from .. import updates

    latest = str(updates.state().get("latest") or "")
    return latest if db.get_setting("update.mode") != "off" and latest and updates._key(latest) > updates._key(updates.version()) else ""


def _open_remote_windows() -> list[dict[str, Any]]:
    from .. import remote

    return [{"id": w["id"], "title": w["title"], "purpose": w["purpose"]} for w in remote.windows()]


def _mail_row(s: Any, m: MailEvent) -> dict[str, Any]:
    from .. import mail_outcomes

    a = s.get(Application, m.application_id) if m.application_id else None
    label = mail_outcomes.result_label(m) or messages.mail_label(m.category, m.event or "new")[1]
    return {"subject": m.subject, "category": m.category, "summary": m.summary, "label": label, "event": m.event or "new",
            "received_at": m.received_at.isoformat() if m.received_at else None, "job": f"{a.job.company} · {a.job.title}" if a else ""}


def _weekly(s: Any, weeks: int = 12) -> list[dict[str, Any]]:
    """Applications sent per week (Monday-based), oldest first, for the last ``weeks`` weeks."""
    from datetime import timedelta

    today = now().date()
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)
    buckets = [0] * weeks
    for (ts,) in s.query(Application.submitted_at).filter(Application.submitted_at.isnot(None)):
        k = (ts.date() - start).days // 7
        if 0 <= k < weeks:
            buckets[k] += 1
    return [{"week": (start + timedelta(weeks=i)).isoformat(), "n": n} for i, n in enumerate(buckets)]


def _closing_soon(s: Any, limit: int = 6) -> list[dict[str, Any]]:
    """Jobs not applied to yet, soonest deadline first (with a link, so they can actually be applied to)."""
    rows = []
    for j in s.query(Job).filter(Job.online == 1, Job.deadline != "", Job.duplicate_of.is_(None)):
        if stages.stage(j.status, True, j.deadline or "", j.application.status if j.application else None) != "not_applied":
            continue
        rows.append({"id": j.id, "company": j.company, "title": j.title, "deadline": j.deadline, "score": j.score, "has_link": bool(j.apply_url),
                     "channel_label": humanize.ats_name("pdportal") if j.ats == "pdportal" else (humanize.ats_name(j.ats) if j.ats and j.ats != "generic" else T("server.api.main.employerWebsite"))})
    rows.sort(key=lambda r: (r["deadline"], -(r["score"] or 0)))
    return rows[:limit]


def _stage_counts(s: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for j in s.query(Job).filter(Job.duplicate_of.is_(None), Job.archived_at.is_(None)):
        k = stages.stage(j.status, bool(j.online), j.deadline or "", j.application.status if j.application else None)
        out[k] = out.get(k, 0) + 1
    return out


# --- accounts ----------------------------------------------------------------------------


# --- persona and the first-run guide ---------------------------------------------------------
@app.get("/api/persona")
def get_persona() -> dict[str, Any]:
    p = persona.get()
    with db.session() as s:
        has_profile = not knowledge.blank()
        docs = s.query(Document).filter(Document.active == 1, Document.kind.in_(("resume_site", "resume_docx", "source"))).count()
    return {"persona": p, "features": persona.features(p), "onboarding_done": bool(db.get_setting("onboarding.done")),
            "stages": [{"key": k, "name": v["name"]} for k, v in persona.STAGES.items()], "fields": [{"key": k, "name": v["name"]} for k, v in persona.FIELDS.items()],
            "has_profile": has_profile, "resume_uploaded": docs > 0, "ai": llm.provider(), **persona.editor(p)}


@app.post("/api/persona/suggest")
async def persona_suggest(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return await persona.suggest_groups(body)


@app.post("/api/persona/apply")
def persona_apply(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    saved = {"ok": True} if body.get("scan_only") and body.get("scan") else persona.save(body, finish=True)
    result = {**saved, "scan_started": False}
    if body.get("scan_revision") or body.get("scan"):
        try:
            result.update(task_id=consents.scan_once(body), scan_started=True)
        except HTTPException as exc:
            result["scan_error"] = exc.detail
    return result


@app.put("/api/persona")
def persona_edit(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return persona.save(body, finish=False)


@app.post("/api/persona/restart")
def persona_restart() -> dict[str, Any]:
    db.set_setting("onboarding.done", False)
    return {"ok": True}


@app.post("/api/persona/skip")
def persona_skip() -> dict[str, Any]:
    db.set_setting("onboarding.done", True)
    return {"ok": True}


# --- prompts ---------------------------------------------------------------------------------
@app.get("/api/prompts")
def list_prompts() -> list[dict[str, Any]]:
    return prompts.listing()


@app.put("/api/prompts/{key}")
def save_prompt(key: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if key not in prompts.SPECS:
        raise HTTPException(404, "unknown prompt")
    try:
        prompts.save(key, str(body.get("body", "")), note=str(body.get("note", ""))[:200])
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.post("/api/prompts/{key}/reset")
def reset_prompt(key: str) -> dict[str, Any]:
    if key not in prompts.SPECS:
        raise HTTPException(404, "unknown prompt")
    prompts.reset(key)
    return {"ok": True}


# --- network ---------------------------------------------------------------------------------
@app.get("/api/system")
def system_state() -> dict[str, Any]:
    """What this computer offers that the program depends on."""
    import platform

    from .. import convert

    from .. import backup

    return {"platform": platform.system(), "pdf": convert.available(), "version": backup.version(), "data_dir": str(config.DATA), "knowledge_dir": str(config.KNOWLEDGE),
            # for the backup section: when the data was last exported, and where passwords and keys are kept (they are in
            # no export, and whether they are found again after a restore depends on that)
            "last_export": backup.last(), "secrets": secrets.describe()["backend"]}


@app.post("/api/system/export")
def system_export(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Everything the user has put into the program, as one zip (kept in data/exports and offered as a download)."""
    from .. import backup

    return backup.export(sessions=bool(body.get("sessions")))


@app.get("/api/system/export/{name}")
def system_export_download(name: str) -> FileResponse:
    from .. import backup

    try:
        return FileResponse(backup.path_of(name), filename=name, media_type="application/zip")
    except FileNotFoundError as e:
        raise HTTPException(404, T("server.api.main.exportFileNotFound")) from e


@app.get("/api/system/update")
def system_update() -> dict[str, Any]:
    """Where updates stand: this version, the newest found, what is prepared, the mode (updates.py)."""
    from .. import updates

    return updates.status()


@app.post("/api/system/update/check")
def system_update_check() -> dict[str, Any]:
    from .. import updates

    updates.check()
    return updates.status()


@app.post("/api/system/update/prepare")
def system_update_prepare() -> dict[str, Any]:
    """Fetch, check and prepare the newest release, in the background (the page follows its progress)."""
    from .. import updates

    updates.prepare_later()
    return {**updates.status(), "status": "downloading"}


@app.post("/api/system/update/switch")
def system_update_switch(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Restart into the version prepared (the tray waits for what is in hand to be done), or go back to the one before."""
    from .. import updates

    try:
        return updates.rollback() if body.get("back") else updates.switch()
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@app.get("/api/about")
def about() -> dict[str, Any]:
    """What the about page says: this version and how it runs, where the data is, the components and their licences."""
    from .. import about as about_mod

    return about_mod.info()


@app.get("/api/about/changelog")
def about_changelog() -> dict[str, Any]:
    """Every release, from the release data the package carries (releases.json, generated from changes/), and what is
    not released yet: for the about page's timeline. Offline: nothing is fetched."""
    from .. import backup, changelog

    return {"current": backup.version(), "repo": str(db.get_setting("update.repo") or ""), "versions": changelog.versions()}


@app.get("/api/about/licenses")
def about_licenses() -> dict[str, Any]:
    """The components the program runs on, with their versions and licences."""
    from .. import licenses

    return {"components": licenses.components()}


@app.get("/api/about/licenses/{name}")
def about_license_text(name: str) -> dict[str, Any]:
    """One component's licence text, as its package carries it ("" when it carries none)."""
    from .. import licenses

    found = licenses.text(name)
    if found is None:
        raise HTTPException(404, "not-a-component")
    return found


@app.get("/api/time/zones")
def time_zones() -> dict[str, Any]:
    """Every time zone the program knows, with its offset from UTC now (from the program's own rules), the computer's,
    and the one the applicant chose (valid or not: a value that is not a zone is shown as such, never replaced)."""
    from .. import clock

    chosen = str(db.get_setting("time.zone") or "").strip()
    return {"system": clock.system_zone(), "chosen": chosen, "chosen_valid": not chosen or clock.valid(chosen),
            "zones": clock.zones()}


@app.get("/api/proxy")
def proxy_state() -> dict[str, Any]:
    return net.describe()


@app.post("/api/proxy/test")
def proxy_test() -> dict[str, Any]:
    """Try the saved setting against a few sites the program depends on."""
    return {**net.describe(), "results": net.test()}


# --- the login to this program, and where it listens ---------------------------------------------
# where this server was started (the settings may have been changed since: that takes a restart)
_LISTENING = {"host": os.environ.get("AUTOAPPLY_LISTENING_HOST") or access.conf()["host"], "port": int(os.environ.get("AUTOAPPLY_LISTENING_PORT") or access.conf()["port"])}


def _who(request) -> dict[str, Any]:  # noqa: ANN001
    return access.caller(request.client.host if request.client else "", request.headers)


def _signed_in(request) -> bool:  # noqa: ANN001
    return not access.enforced() or access.session_ok(request.cookies.get(access.COOKIE))


def _start_session(request, response) -> None:  # noqa: ANN001
    c = access.conf()
    response.set_cookie(access.COOKIE, access.new_session(), max_age=int(c["session_days"]) * 86400, httponly=True, samesite="lax",
                        secure=_who(request)["https"], path=(c["root_path"] or "") + "/")


@app.get("/api/health")
def health() -> dict[str, Any]:
    """That the server answers, and which worker it is: for the tray, which asks it while the server may be busy.
    Does no work (no database, no counting)."""
    return {"ok": True, "worker": tasks.worker_id()}


@app.get("/api/auth/state")
def auth_state(request: Request) -> dict[str, Any]:
    """What the page needs before anyone has signed in: is there an account yet, is this visitor signed in."""
    who = _who(request)
    return {"required": access.enforced(), "setup": not access.has_admin(), "can_setup": who["local"], "signed_in": _signed_in(request) and (access.has_admin() or not access.enforced()),
            "user": access.admin_name() if _signed_in(request) else "", "locked": access.locked_for(), "lang": db.get_setting("ui.lang") or "zh"}


@app.post("/api/auth/setup")
def auth_setup(request: Request, response: Response, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The first visit, on the computer itself: the user chooses the administrator's name and password."""
    if access.has_admin():
        raise HTTPException(409, T("server.api.main.theAdministratorAccountIs"))
    if not _who(request)["local"]:
        raise HTTPException(403, T("server.api.main.theAdministratorAccountIs2"))
    try:
        access.set_admin(str(body.get("user") or ""), str(body.get("password") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _start_session(request, response)
    return {"ok": True}


@app.post("/api/auth/login")
def auth_login(request: Request, response: Response, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    wait = access.locked_for()
    if wait:
        raise HTTPException(429, T("server.api.main.tooManyWrongAttempts", p0=wait // 60 + 1))
    ok = access.verify(str(body.get("user") or ""), str(body.get("password") or ""))
    access.note_login(ok)
    if not ok:
        log.warning("a login to this program was refused (from %s)", _who(request)["ip"])
        raise HTTPException(401, T("server.api.main.wrongUserNameOr"))
    _start_session(request, response)
    return {"ok": True}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    if body.get("everywhere") and _signed_in(request):
        access.end_all_sessions()
    else:
        access.end_session(request.cookies.get(access.COOKIE))
    response.delete_cookie(access.COOKIE, path=(access.conf()["root_path"] or "") + "/")
    return {"ok": True}


@app.post("/api/auth/password")
def auth_password(request: Request, response: Response, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """A new password (and, if wanted, a new name). Every other device is signed out; this one stays in."""
    if not _signed_in(request):
        raise HTTPException(401, T("server.api.main.pleaseSignInFirst"))
    if not access.verify(access.admin_name(), str(body.get("current") or "")):
        raise HTTPException(400, T("server.api.main.theCurrentPasswordIs"))
    try:
        access.set_admin(str(body.get("user") or access.admin_name()), str(body.get("password") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _start_session(request, response)
    return {"ok": True}


@app.get("/api/access")
def get_access(request: Request) -> dict[str, Any]:
    c = access.conf()
    running = _LISTENING
    return {"settings": c, "running": running, "restart_needed": (running["host"], running["port"]) != (c["host"], c["port"]),
            "exposed": access.exposed(c), "https": _who(request)["https"], "user": access.admin_name(), "addresses": sorted(_own_addresses("0.0.0.0"))}  # noqa: S104


@app.put("/api/access")
def put_access(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    try:
        return {"settings": access.save_conf(body.get("settings") or {})}
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e)) from e


# --- sign-in providers -----------------------------------------------------------------------
@app.get("/api/identities")
def list_identities() -> list[dict[str, Any]]:
    return auth.identities()


@app.post("/api/identities/{provider}/login")
def identity_login(provider: str) -> dict[str, Any]:
    from .. import browser

    if provider not in browser.identities():
        raise HTTPException(404, "unknown provider")

    def run() -> None:
        name = browser.identities()[provider]["name"]
        try:
            res = auth.identity_login(provider)
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "reason": type(e).__name__}
        _IDP_STATE[provider] = "" if res.get("ok") else res.get("reason", T("server.api.main.didntWork"))
        if res.get("ok"):
            handlers.resume_waiting(f"account:idp:{provider}")
            notify.send("task_result", messages.session_saved(T("server.api.main.account", p0=name), credentials=False), ref=f"account:idp:{provider}")

    _IDP_STATE[provider] = "trying"
    threading.Thread(target=context.carried(run), daemon=True, name="identity").start()
    return {"started": True}


@app.get("/api/identities/state")
def identity_state() -> dict[str, str]:
    return dict(_IDP_STATE)


@app.delete("/api/identities/{provider}")
def identity_forget(provider: str) -> dict[str, Any]:
    from .. import browser

    browser.clear_state(f"idp:{provider}")
    _IDP_STATE.pop(provider, None)
    return {"ok": True}


_IDP_STATE: dict[str, str] = {}


@app.get("/api/accounts")
def accounts() -> list[dict[str, Any]]:
    rows = auth.list_accounts()
    for r in rows:
        r["site"] = humanize.site(r["tenant_key"])
        r["explained"] = humanize.explain(r["last_error"])
    return rows


@app.put("/api/accounts/{tenant_key}")
def save_account(tenant_key: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    auth.upsert_account(tenant_key, email=body.get("login_email"), password=body.get("password") or None, host=body.get("host", ""), created_by="manual",
                        status="unknown" if body.get("password") else None)
    with db.session() as s:  # a new password clears the failure counter
        from ..models import Account

        a = s.get(Account, tenant_key)
        if a and body.get("password"):
            a.fail_count = 0
    return {"ok": True}


@app.delete("/api/accounts/{tenant_key}")
def remove_account(tenant_key: str) -> dict[str, Any]:
    auth.delete_account(tenant_key)
    return {"ok": True}


@app.delete("/api/accounts/{tenant_key}/session")
def clear_account_session(tenant_key: str) -> dict[str, Any]:
    """Forget one site's saved session; the account and its stored password stay."""
    if not auth.clear_session(tenant_key):
        raise HTTPException(404, T("server.api.main.noSuchAccount"))
    return {"ok": True}


@app.delete("/api/accounts/{tenant_key}/password")
def remove_account_password(tenant_key: str) -> dict[str, Any]:
    """Remove one site's stored password; the account and its saved session stay."""
    if not auth.forget_password(tenant_key):
        raise HTTPException(404, T("server.api.main.noSuchAccount"))
    return {"ok": True}


@app.post("/api/accounts/{tenant_key}/reveal")
def reveal(tenant_key: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if body.get("confirm") != tenant_key:
        raise HTTPException(400, "confirmation text must equal the tenant key")
    return {"password": secrets.get_password(tenant_key)}


@app.post("/api/accounts/import-chrome-csv")
async def import_csv(file: UploadFile = File(...)) -> dict[str, Any]:
    content = (await file.read()).decode("utf-8-sig", errors="ignore")
    return auth.import_chrome_csv(content)


@app.get("/api/accounts/sessions")
def carried_sessions() -> list[dict[str, Any]]:
    """The saved sign-ins that can be carried to another computer: site accounts and sign-in providers."""
    from .. import browser as _browser

    out = []
    school = persona.get().get("portal") == "ubc"
    for r in auth.list_accounts():
        if not school and r["tenant_key"] == "pdportal:ubc":
            continue
        if _browser.session_info(r["tenant_key"]):
            out.append({"tenant_key": r["tenant_key"], "name": humanize.site(r["tenant_key"])["name"]})
    for key, spec in _browser.identities().items():
        if _browser.session_info(f"idp:{key}"):
            out.append({"tenant_key": f"idp:{key}", "name": spec["name"]})
    return out


@app.post("/api/accounts/session/export")
def export_session(body: dict[str, Any] = Body(...)):
    """One site's saved sign-in as a file encrypted with the passphrase. Not written anywhere here: it is the download."""
    from .. import transfer

    tenant = str(body.get("tenant_key") or "")
    with db.session() as s:
        from ..models import Account

        a = s.get(Account, tenant)
        host = a.host if a else ""
    try:
        blob = transfer.export(tenant, str(body.get("passphrase") or ""), host=host or "")
    except transfer.Refused as e:
        raise HTTPException(400, str(e)) from e
    name = "".join(c if c.isalnum() or c in "-." else "-" for c in tenant) + ".aasession"
    return Response(content=blob, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@app.post("/api/accounts/session/import")
async def import_session(file: UploadFile = File(...), passphrase: str = Form("")) -> dict[str, Any]:
    from .. import transfer

    try:
        got = transfer.put(await file.read(), passphrase)
    except transfer.Refused as e:
        raise HTTPException(400, str(e)) from e
    return {**got, "name": humanize.site(got["tenant"])["name"] if not got["tenant"].startswith("idp:") else got["tenant"][4:], "resumed": handlers.resume_waiting(f"account:{got['tenant']}")}


@app.post("/api/accounts/sign-in-with")
def account_sign_in_with(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """"Sign in with Google" on a site's sign-in card: the applicant signs in to this site with a provider whose
    sign-in the program holds - the agent uses it (auth.sign_in_with). The site's sign-in cards close, and the work
    that waited for them goes on."""
    key, provider = str(body.get("tenant_key") or ""), str(body.get("provider") or "")
    if not key or key.startswith("idp:"):
        raise HTTPException(400, "not a site's own account")
    try:
        auth.sign_in_with(key, provider)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    for kind in ("takeover", "login"):
        notify.close_todos(kind, f"account:{key}")
    return {"resumed": handlers.resume_waiting(f"account:{key}")}


@app.post("/api/accounts/register-again")
def account_register_again(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """"Register again" on a sign-in card: the account on record is given up and a new one is made with
    {"email": ...} - the next time the program is on the site, the agent registers instead of signing in. The site's
    sign-in cards close, and the work that waited for them goes on."""
    key, email = str(body.get("tenant_key") or ""), str(body.get("email") or "").strip()
    if not key or key.startswith("idp:"):
        raise HTTPException(400, "not a site's own account")
    # (an address in its plain shape - one "@", no spaces, a dot inside the domain; checked by hand, not by a
    # pattern that could backtrack on what was typed)
    local, at, domain = email.partition("@")
    if not (local and at and "@" not in domain and not any(c.isspace() for c in email)
            and "." in domain.strip(".") and not domain.startswith(".") and not domain.endswith(".")):
        raise HTTPException(400, T("server.api.main.thatIsNotAnEmail"))
    auth.register_again(key, email)
    for kind in ("takeover", "login"):
        notify.close_todos(kind, f"account:{key}")
    return {"resumed": handlers.resume_waiting(f"account:{key}")}


@app.post("/api/accounts/takeover")
def takeover(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Open a visible browser window for the user to sign in. Runs in a thread; poll /api/accounts."""
    key, url = body["tenant_key"], body["url"]

    def run() -> None:
        try:
            res = auth.takeover(key, url, save_credentials=bool(body.get("save_credentials", True)))
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "reason": T("server.api.main.signInWindowError", p0=type(e).__name__)}
        with db.session() as s:  # tell the user on the card what happened to the window they opened
            for td in s.query(Todo).filter_by(ref=f"account:{key}", status="open"):
                td.payload = {**(td.payload or {}), "last_try": "" if res.get("ok") else res.get("reason", T("server.api.main.didntWork")), "trying": False}
        if res.get("ok"):
            handlers.resume_waiting(f"account:{key}", f"account:{auth.key_for(key)}")
            notify.send("task_result", messages.session_saved(key, credentials=bool(res.get("credentials_saved"))), ref=f"account:{key}")

    with db.session() as s:
        for td in s.query(Todo).filter_by(ref=f"account:{key}", status="open"):
            td.payload = {**(td.payload or {}), "trying": True, "last_try": ""}
    threading.Thread(target=context.carried(run), daemon=True, name="takeover").start()
    return {"started": True}


# --- profile & documents -----------------------------------------------------------------


@app.get("/api/profile")
def get_profile(doc: str = "profile") -> dict[str, Any]:
    md = knowledge.read(doc)
    from .. import fact_review
    return {"revision": material_inputs.profile_revision(doc), "facts": fact_review.snapshot() if doc == "profile" else {},
            "markdown": md, "sections": knowledge.split_sections(md), "versions": knowledge.versions(doc), "agent_added": knowledge.agent_added() if doc == "profile" else []}


@app.put("/api/profile")
def put_profile(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    doc = body.get("doc", "profile")
    md = body["markdown"] if "markdown" in body else knowledge.join_sections(body["sections"])
    with material_inputs.profile_lock:
        material_inputs.check_profile(body, doc)
        vid = knowledge.write(doc, md, source="user", note=body.get("note", ""))
    return {"version": vid}


@app.get("/api/portals")
def get_portals() -> dict[str, Any]:
    """School career portals and how far each one is supported (portals.json)."""
    import json as _json
    from pathlib import Path as _Path

    rows = _json.loads((_Path(__file__).parents[1] / "portals.json").read_text(encoding="utf-8"))["portals"]
    return {"portals": rows}


@app.get("/api/regions")
def get_regions() -> dict[str, Any]:
    """What forms in the user's countries ask on top of a résumé (region packs)."""
    from .. import persona, regions

    countries = persona.get().get("countries") or db.get_setting("intake.countries") or []
    from .. import say as _say_lang

    return {"countries": countries, "packs": regions.view(countries, _say_lang.page_lang()), "available": sorted(regions.packs())}      # (in the page's language)


@app.get("/api/profile/structured")
def get_profile_structured() -> dict[str, Any]:
    from .. import persona

    asks = " ".join(persona.profile_asks()).lower()
    return {"revision": material_inputs.profile_revision(), **knowledge.structured(), "suggested": {"compensation": "salary" in asks or "compensation" in asks or "notice" in asks, "referees": "referee" in asks}}


@app.put("/api/profile/structured")
def put_profile_structured(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    with material_inputs.profile_lock:
        material_inputs.check_profile(body)
        return {"version": knowledge.set_structured(body)}


@app.post("/api/profile/restore/{version_id}")
def restore_profile(version_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    from ..models import ProfileVersion

    with material_inputs.profile_lock:
        with db.session() as s:
            doc = _404(s.get(ProfileVersion, version_id)).doc
        material_inputs.check_profile(body, doc)
        return {"markdown": knowledge.restore(version_id)}


@app.post("/api/profile/rule")
def add_rule(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    with material_inputs.profile_lock:
        material_inputs.check_profile(body)
        return {"version": knowledge.append_rule(body["text"], source=body.get("source", "user"), section=body.get("section", "Rules"))}


@app.post("/api/profile/remove-line")
def remove_line(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    with material_inputs.profile_lock:
        material_inputs.check_profile(body)
        return {"removed": knowledge.remove_line(body["fragment"])}


@app.get("/api/profile/init")
def profile_init_state() -> dict[str, Any]:
    """Where the writing of the profile from the uploaded material stands: queued, being written, written (saved, or a
    proposal to look at), or not done and why. Whichever page asks, whenever it is opened."""
    from .. import profile_init

    return {**profile_init.state(), "current": knowledge.read("profile"), "revision": material_inputs.profile_revision()}


@app.post("/api/profile/init")
def init_profile(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Queue the writing of the profile. It is a task: the page that asked need not stay open, and may ask again later
    what came of it (GET)."""
    from .. import profile_init

    try:
        if "expected_revision" in body:
            material_inputs.check_profile(body)
        task_id = profile_init.start(str(body.get("notes") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"task_id": task_id, **profile_init.state(), "current": knowledge.read("profile"), "revision": material_inputs.profile_revision()}


@app.post("/api/profile/init/{task_id}/{how}")
def settle_profile_proposal(task_id: int, how: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Adopt a proposed profile (as edited, when ``markdown`` is given) or discard it."""
    from .. import profile_init

    try:
        with material_inputs.profile_lock:
            with db.session() as s:
                task = _404(s.get(Task, task_id))
                if how == "adopt" and task.kind == profile_init.KIND and (task.result or {}).get("draft"):
                    material_inputs.check_profile(body)
                    if task.payload.get("expected_revision") != body["expected_revision"]:
                        raise HTTPException(409, "proposal_stale")
            return profile_init.settle(task_id, how, body.get("markdown"))
    except KeyError:
        raise HTTPException(404, "not found") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


DOC_KINDS = {"resume_docx", "resume_site", "resume_portal", "transcript", "summary_sheet", "cl_template", "cl_example", "portfolio", "certificate", "reference", "source", "other",
             "research_statement", "teaching_statement", "publications", "writing_sample", "diversity_statement"}
SINGLETON = {"resume_docx", "resume_site", "resume_portal", "transcript", "summary_sheet", "cl_template"}


@app.get("/api/documents")
def list_documents() -> list[dict[str, Any]]:
    from .. import materials

    nth, held = materials.versions(), materials.held_by_drafts()
    by_id, by_path = materials.whereabouts()
    with db.session() as s:
        rows = []
        for d in s.query(Document).order_by(Document.id.desc()).limit(500):
            p = Path(d.path)
            job = s.get(Job, d.job_id) if d.job_id else None
            app = job.application if job else None
            # one line per application (and way it went): the fields it was given to, together
            went: dict[tuple[Any, str], dict[str, Any]] = {}
            for w in by_id.get(d.id, []) + by_path.get(materials._key(d.path), []):
                had = went.setdefault((w["application_id"], w["how"]), {**w, "field": ""})
                if w["field"] and w["field"] not in had["field"].split("、"):
                    had["field"] = "、".join(x for x in (had["field"], w["field"]) if x)
            went_all = list(went.values())
            went_l = went_all[:50]
            purpose = "made" if d.kind == "made" else "for_job" if d.kind in materials.GENERATED else "mine"
            in_use = any(not w["sent"] and w["status"] not in materials.ENDED for w in went_all)
            over = materials.ended(app)
            jstage = stages.describe(stages.stage(job.status, bool(job.online), job.deadline or "", job.application.status if job.application else None)) if job else {}
            rows.append({**material_versions.describe(s, d), "id": d.id, "kind": d.kind, "name": d.name, "active": bool(d.active), "job_id": d.job_id, "created_at": d.created_at.isoformat(),
                         "job_stage": jstage.get("stage_label", ""), "job_tone": jstage.get("stage_tone", ""), "job_archived": bool(job and job.archived_at),
                         "job_sent": bool(job and job.application and (job.application.submitted_at is not None or job.application.status in mail.RANK)),
                         # not being prepared any more and never sent: withdrawn, turned down, the posting skipped or gone
                         "job_over": bool(job and not (job.application and (job.application.submitted_at is not None or job.application.status in mail.RANK))
                                          and (over or job.status == "skipped" or not job.online)),
                         # (what the checks objected to: a letter keeps it with itself, a tailored résumé with its changes)
                         "problems": (d.meta or {}).get("problems") or ((d.meta or {}).get("tailor") or {}).get("problems") or [], "ext": p.suffix.lower().lstrip("."), "size": p.stat().st_size if p.exists() else 0,
                         "missing": not p.exists(), "pages": (d.meta or {}).get("pages"), "for_job": f"{job.company} · {job.title}" if job else "",
                         # (the parts of the posting's name, for a list that has room for one line of each: several
                         # postings of one employer differ in the title's end, the place or the term)
                         "job_company": job.company if job else "", "job_title": job.title if job else "",
                         "job_where": " · ".join(x for x in ((job.location or "").split(",")[0].strip(), job.term or "") if x) if job else "",
                         "has_docx": bool((d.meta or {}).get("docx")),
                         # which writing of this file for this posting it is; and, for the records from before each
                         # writing kept its own file, whether a later one was written over it
                         "version": nth.get(d.id), "overwritten": bool((d.meta or {}).get("overwritten_by")),
                         "in_draft": d.id in held,      # the latest draft of an application names it: not one to tidy away
                         # what it is for, whose it is, where it went (the library's three questions)
                         "purpose": purpose, "made_from": (d.meta or {}).get("made_from") or [],
                         "application": {"id": app.id, "status": app.status, "label": humanize.APP_STATUS.get(app.status, app.status), "ended": over} if app else None,
                         "went": went_l, "went_total": len(went_all), "sent": any(w["sent"] for w in went_all), "in_use": in_use, "archived": bool((d.meta or {}).get("archived")),
                         # a file made for an application that is over, that nothing still being prepared uses: one to put away
                         "cleanable": purpose != "mine" and not (d.meta or {}).get("archived") and (over or (not d.active and d.id not in held)) and not in_use})
        return rows


@app.post("/api/documents")
def upload_document(kind: str = Form(...), file: UploadFile = File(...), profile_init: str = Form("auto"),
                    replace_id: int | None = Form(None), expected_revision: str = Form(""), request_id: str = Form("")) -> dict[str, Any]:
    from uuid import uuid4
    from .. import latex_project, profile_init as initialize

    # Use the catalog entry as the directory. Reject path components and Windows device aliases on every OS.
    folder = next((key for key in DOC_KINDS if key == kind), None)
    if folder is None:
        raise HTTPException(400, "invalid_document_kind")
    name = file.filename or "upload"
    units = len(name.encode("utf-16-le")) // 2 if os.name == "nt" else len(os.fsencode(name))
    if (not name.strip() or "/" in name or latex_project.CONTROL.search(name)
            or name.rstrip(" .") != name or latex_project.is_device_name(name)
            or units > 255):
        raise HTTPException(422, "invalid_document_name")
    dest = config.FILES / folder / uuid4().hex / os.path.basename(name)
    dest.parent.mkdir(parents=True, exist_ok=False)
    try:
        with dest.open("xb") as f:
            shutil.copyfileobj(file.file, f)
        with db.session() as s:
            delivery_review.writer(s)
            receipt = None
            if request_id or replace_id is not None:
                from ..models import RequestReceipt
                with dest.open("rb") as stream:
                    signature = hashlib.file_digest(stream, "sha256").hexdigest()
                receipt = delivery_review.request(s, "upload", {"request_id": request_id},
                                                  [signature, kind, name, replace_id, expected_revision, profile_init])
                if receipt:
                    dest.unlink(missing_ok=True)
                    d = _404(s.get(Document, int(receipt.result_ref)))
                    return {"id": d.id, "name": d.name, "profile_task": None, **material_versions.describe(s, d)}
                s.flush()
                receipt = s.query(RequestReceipt).filter_by(scope="upload", request_id=request_id.strip()).one()
            if replace_id is not None:
                d = _404(s.get(Document, replace_id))
                material_versions.check(s, d, expected_revision)
                if d.job_id or d.kind != kind:
                    raise HTTPException(409, "document_kind_changed")
                d.name, d.path, d.active, d.meta = name, str(dest), 1, {k: v for k, v in (d.meta or {}).items() if k == "default_by"}
            else:
                d = Document(kind=kind, name=name, path=str(dest))
                s.add(d)
                s.flush()
            if receipt:
                receipt.result_ref = str(d.id)
            material_versions.ensure(s, d, replace=replace_id is not None)
            if replace_id is None and kind in SINGLETON and kind != "cl_template":
                # A new upload of a kind there is one of (the résumé, the transcript) is the one to use from now on:
                # it becomes the kind's default, and the one before stays in the library, no longer the default.
                # (It used to switch the old one off. With several kept, the choice went by the words a posting
                # shares with each - and an older résumé that shared more was sent in place of the new one.)
                # Not over a default the applicant chose themselves: that one stays until they choose another.
                # (Not a letter template: it is set up after it is uploaded - its editable part chosen - and the one
                # set up stays the one linked.)
                held = [o for o in s.query(Document).filter(Document.kind == kind, Document.id != d.id, Document.job_id.is_(None))
                        if material_versions.describe(s, o).get("default")]
                # Nor a scan over a file with its text: the default is also the file postings are scored by, and a
                # scan has nothing to score them by.
                reads = lambda doc: bool((material_versions.current(s, doc.id).capabilities_json or {}).get("can_read"))  # noqa: E731
                if all((o.meta or {}).get("default_by") == "upload" for o in held) and (reads(d) or not any(reads(o) for o in held)):
                    for other in held:
                        material_versions.update(s, other, {"default": False})
                    material_versions.update(s, d, {"default": True})
                    d.meta = {**(d.meta or {}), "default_by": "upload"}      # (after update: a default set there is a chosen one)
            out = {"id": d.id, "name": name, **material_versions.describe(s, d)}
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    out["profile_task"] = initialize.on_upload(kind) if profile_init != "off" and not out["capabilities"].get("project") and out["role"] not in ("template", "example") else None
    return out


@app.get("/api/documents/{doc_id}/versions")
def document_versions(doc_id: int):
    from ..models import MaterialVersion
    with db.session() as s:
        material_versions.ensure(s, _404(s.get(Document, doc_id)))
        return [{"version_id": v.id, "revision": v.revision, "format": v.format, "sha256": v.sha256,
                 "permission_revision": material_versions.permission(s, v.id).revision,
                 "size": v.size_bytes, "state": material_versions.permission(s, v.id).state, "evidence_state": v.evidence_state}
                for v in s.query(MaterialVersion).filter_by(document_id=doc_id).order_by(MaterialVersion.revision.desc())]


@app.get("/api/documents/{doc_id}/versions/{version}/file")
def document_version(doc_id: int, version: int, artifact: str = "file"):
    from ..models import MaterialVersion
    from urllib.parse import quote
    import hashlib

    with db.session() as s:
        v = _404(s.query(MaterialVersion).filter_by(id=version, document_id=doc_id).first())
        if not v.storage_key or not Path(v.storage_key).is_file():
            raise HTTPException(409, "document_missing")
        path, digest = Path(v.storage_key), v.sha256
        if artifact == "project":
            doc = _404(s.get(Document, doc_id))
            meta = doc.meta or {}
            if not doc.job_id or v.id != material_versions.current(s, doc_id).id or not meta.get("project_sha256"):
                raise HTTPException(404, "project_missing")
            path, digest = Path(meta.get("project", "")), meta["project_sha256"]
            if not path.is_file() or config.MATERIALS.resolve() not in path.resolve().parents:
                raise HTTPException(409, "project_missing")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise HTTPException(409, "document_changed")
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(path.name)}"})


@app.get("/api/documents/{doc_id}/file")
def document_file(doc_id: int):
    with db.session() as s:
        d = _404(s.get(Document, doc_id))
        v = material_versions.ensure(s, d)
        path, name = v.storage_key, d.name
        if not path or not material_versions.valid(s, v.id):
            raise HTTPException(409, "document_changed")
    if not Path(path).exists():
        raise HTTPException(404, "file missing on disk")
    return FileResponse(path, filename=name, content_disposition_type="inline")


@app.get("/api/documents/{doc_id}/preview")
def document_preview(doc_id: int, version_id: int | None = None):
    """Something the browser can show in a frame: the PDF itself, a PDF made from a Word file, or plain text."""
    with db.session() as s:
        d = _404(s.get(Document, doc_id))
        from ..models import MaterialVersion
        version = s.get(MaterialVersion, version_id) if version_id else material_versions.ensure(s, d)
        if not version or version.document_id != doc_id:
            raise HTTPException(404, "document_missing")
        if not material_versions.valid(s, version.id):
            raise HTTPException(409, "document_changed")
        if set(version.capabilities_json.get("reasons", [])) & {"unsafe_link", "unsafe_document", "too_large"}:
            raise HTTPException(415, "unsafe_document")
        path, name = Path(version.storage_key), d.name
    if not path.exists():
        raise HTTPException(404, "file missing on disk")
    ext = path.suffix.lower()
    if ext == ".pdf":
        return FileResponse(path, media_type="application/pdf", content_disposition_type="inline", filename=name)
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        return FileResponse(path, content_disposition_type="inline", filename=name)
    if ext in (".docx", ".doc"):
        import tempfile

        from .. import convert

        # Derive the key from the verified row. Concurrent requests must never convert or serve a partial PDF.
        out = config.DATA / "tmp" / "preview" / f"v{version.id}_{version.sha256}.pdf"
        if not out.exists():
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                with tempfile.TemporaryDirectory(dir=out.parent) as work:
                    tmp = Path(work) / ("source.docx" if ext == ".docx" else "source.doc")
                    shutil.copyfile(path, tmp)
                    converted = convert.docx_to_pdf(tmp, timeout=120)
                    converted.replace(out)
            except Exception:  # noqa: BLE001 - a failed conversion falls back to the text view below
                pass
        if out.exists():
            return FileResponse(out, media_type="application/pdf", content_disposition_type="inline", filename=Path(name).stem + ".pdf")
    from fastapi.responses import PlainTextResponse

    from ..materials import _doc_text

    try:
        return PlainTextResponse(_doc_text(str(path))[:200000] or T("server.api.main.thisFileHasNo"))
    except Exception:  # noqa: BLE001
        raise HTTPException(415, T("server.api.main.thisFileTypeCant")) from None


@app.get("/api/documents/{doc_id}/bytes")
def document_bytes(doc_id: int, version_id: int | None = None):
    """The previewable PDF as plain bytes for the in-page viewer. Served as a generic binary on purpose:
    download managers hook responses that look like a PDF file and pull them out of the page."""
    from fastapi.responses import Response

    resp = document_preview(doc_id, version_id)
    path = getattr(resp, "path", None)
    if path is None or not str(path).lower().endswith(".pdf"):
        raise HTTPException(415, "not a PDF")
    return Response(Path(path).read_bytes(), media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@app.post("/api/documents/bulk")
def bulk_documents(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """stop | delete | archive | unarchive several files at once. A file that went out with an application is not
    deleted - it is what was sent - only archived."""
    from .. import materials

    action = body.get("action")
    if action not in ("stop", "delete", "archive", "unarchive"):
        raise HTTPException(400, "unsupported action")
    items = delivery_review.batch_items(body)
    by_id, by_path = materials.whereabouts()
    done, kept, errors = 0, 0, {}
    for item in items:
        i = item.get("id")
        if type(i) is not int:
            raise HTTPException(422, "invalid_document")
        try:
            with db.session() as s:
                d = _404(s.get(Document, i))
                sent = any(w["sent"] for w in by_id.get(i, []) + by_path.get(materials._key(d.path), []))
            if action in ("archive", "unarchive") or action == "delete" and sent:
                state = "active" if action == "unarchive" else "archived"
                patch_document(i, {**item, "state": state})
                kept += action == "delete"
            else:
                delete_document(i, action == "delete", item.get("expected_revision", ""), item.get("request_id", ""))
            done += 1
        except (HTTPException, delivery_review.Conflict) as exc:
            errors[str(i)] = getattr(exc, "detail", str(exc))
    return {"done": done, "archived_instead": kept, **({"errors": errors} if errors else {})}


@app.post("/api/documents/{doc_id}/inspect")
def inspect_document(doc_id: int, body: dict[str, Any] = Body(...)):
    if not body.get("baseline"):
        return patch_document(doc_id, body)
    from .. import latex_project

    def source():
        with db.session() as s:
            d = _404(s.get(Document, doc_id))
            material_versions.check(s, d, body.get("expected_revision"))
            v = material_versions.current(s, doc_id)
            if not material_versions.valid(s, v.id) or body.get("entry") not in v.project_json.get("entries", []):
                raise HTTPException(409, "mapping")
            return Path(v.storage_key)
    try:
        pdf = latex_project.baseline(source(), body["entry"], body.get("engine", ""))
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    source()
    return Response(pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@app.patch("/api/documents/{doc_id}")
def patch_document(doc_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import materials

    with db.session() as s:
        delivery_review.writer(s)
        d = _404(s.get(Document, doc_id))
        if delivery_review.request(s, f"document:{doc_id}", body):
            return {"ok": True, **material_versions.describe(s, d)}
        material_versions.check(s, d, body.get("expected_revision"))
        if "version_id" in body and body["version_id"] != material_versions.current(s, d.id).id:
            if body.get("state") != "revoked" or type(body["version_id"]) is not int:
                raise HTTPException(409, "document_changed")
            material_versions.revoke_older(s, d, body["version_id"], body.get("permission_revision"))
            return {"ok": True, **material_versions.describe(s, d)}
        if "name" in body:
            name = Path(str(body["name"]).strip()).name
            if not name or name == ".." or ":" in name:
                raise HTTPException(400, "invalid_document_name")
            if Path(name).suffix.lower() != Path(d.name).suffix.lower():
                name += Path(d.name).suffix
            d.name = name
        if "kind" in body:
            if body["kind"] not in DOC_KINDS or d.kind == "cover_letter":
                raise HTTPException(400, "unsupported kind")
            d.kind = body["kind"]
        material_versions.update(s, d, body)
        if body.get("default"):
            for other in s.query(Document).filter(Document.kind == d.kind, Document.id != d.id, Document.job_id == d.job_id):
                if material_versions.describe(s, other).get("default"):
                    material_versions.update(s, other, {"default": False})
        if body.get("active") and d.job_id and d.kind in materials.GENERATED:
            for other in s.query(Document).filter_by(job_id=d.job_id, kind=d.kind):
                other.active = int(other.id == d.id)
            s.flush()
        result = material_versions.describe(s, d)
    return {"ok": True, **result}


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: int, permanent: bool = False, expected_revision: str = "", request_id: str = "") -> dict[str, Any]:
    paths = set()
    with db.session() as s:
        delivery_review.writer(s)
        seen = {"request_id": request_id or expected_revision, "expected_revision": expected_revision, "permanent": permanent}
        if delivery_review.request(s, f"delete_document:{doc_id}", seen):
            return {"ok": True}
        d = _404(s.get(Document, doc_id))
        material_versions.check(s, d, expected_revision)
        if permanent:
            paths = material_versions.remove(s, d)
        else:
            material_versions.update(s, d, {"state": "revoked"})
    for p in paths:
        p.unlink(missing_ok=True)
    return {"ok": True}


# --- settings ------------------------------------------------------------------------------

SECRET_FIELDS = {"anthropic_api_key": secrets.ANTHROPIC_KEY, "telegram_bot_token": secrets.TELEGRAM_TOKEN,
                 "discord_bot_token": "discord_bot_token", "discord_webhook": "discord_webhook",
                 "claude_oauth_token": secrets.CLAUDE_OAUTH_TOKEN, "proxy_password": net.PROXY_PASSWORD, "imap_password": "imap_password",
                 "prep_brave_key": "prep_brave_key"}


@app.get("/api/import/pdportal/known")
def pdportal_known() -> dict[str, Any]:
    """Posting ids whose details are already stored (the importer skips re-reading those)."""
    with db.session() as s:
        # "known" = has the full description; one-line rows from the old spreadsheet get re-read
        return {"ids": [j.source_id for j in s.query(Job).filter(Job.source == "pdportal") if len(j.jd_text or "") >= 200]}


@app.post("/api/import/pdportal")
def pdportal_import(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Postings read by the importer script in the user's browser. ``details`` are raw detail-page texts;
    the final call carries ``all_ids`` (everything listed on the portal) so missing ones go offline."""
    from ..sources import pdportal

    rows = [pdportal.parse_detail(str(d["id"]), str(d["text"])) for d in (body.get("details") or [])[:50] if d.get("text")]
    out = discover.upsert(rows, source="pdportal", complete=False) if rows else {"new": 0, "offline": 0}
    if body.get("done"):
        ids = [str(i) for i in body.get("all_ids") or []]
        if ids:
            fin = discover.upsert([{"source_id": i} for i in ids], source="pdportal", complete=True)
            out = {"new": fin["new"], "offline": fin["offline"], "listed": len(ids)}
        dups = discover.link_duplicates()
        tasks.enqueue("score", ref="unscored", priority=150)
        with db.session() as s:
            total_new = s.query(func.count(Job.id)).filter(Job.source == "pdportal", Job.status == "new").scalar()
        out.update(duplicates=dups, new=total_new)
        notify.send("task_result", messages.Card("📥", T("server.api.main.pdPortalPostingsImported"), fields=[(T("server.api.main.onThePortal"), T("server.api.main.text", p0=len(ids))), (T("server.api.main.newPostingsToScore"), T("server.api.main.text", p0=total_new)), (T("server.api.main.takenDown"), str(out.get("offline", 0)))],
                                                 path="/jobs", link=T("server.api.main.viewJob")), ref="discover")
    return out


BRIDGE_HTML = r"""<!doctype html><meta charset="utf-8"><title>%(title)s</title>
<body style="font:14px/1.6 system-ui,sans-serif;margin:24px;color:#14233b">
<b>%(head)s</b><p id="s">%(wait)s</p>
<script>
const PORTAL = "%(portal)s"; let n = 0; const SAID = %(said)s;
window.addEventListener("message", async (ev) => {
  if (ev.origin !== PORTAL || !ev.data || !ev.data.aa) return;
  const { id, path, body } = ev.data;
  const reply = (m) => ev.source.postMessage({ aa: 1, id, ...m }, PORTAL);
  if (path === "ping") return reply({ result: "pong" });
  if (!/^\/api\/import\/pdportal(\/known)?$/.test(path)) return reply({ error: "not allowed" });
  try {
    const r = await fetch(path, body == null ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(SAID.status.replace("{status}", r.status));
    if (body && body.details) { n += body.details.length; document.getElementById("s").textContent = SAID.got.replace("{n}", n); }
    reply({ result: await r.json() });
  } catch (e) { reply({ error: String(e && e.message || e) }); }
});
</script>"""


@app.get("/pdportal-bridge")
def pdportal_bridge():
    """A tiny same-origin window the importer can talk to with postMessage when the browser refuses
    direct requests from the portal's page to this computer."""
    from fastapi.responses import HTMLResponse

    import html as _html
    import json as _json

    from .. import i18n as _i18n

    lang = _i18n.lang()      # (the window is opened from the portal's page: it is in the program's language)
    say_it = lambda key: T(key).in_lang(lang)      # noqa: E731
    return HTMLResponse(BRIDGE_HTML % {"title": _html.escape(say_it("server.api.main.bridgeTitle")), "head": _html.escape(say_it("server.api.main.bridgeHead")),
                                       "wait": _html.escape(say_it("server.api.main.bridgeWait")), "portal": PORTAL_ORIGIN,
                                       "said": _json.dumps({"status": say_it("server.api.main.bridgeStatus"), "got": say_it("server.api.main.bridgeGot")}, ensure_ascii=False).replace("</", "<\\/")})


@app.get("/pdportal-import.js")
def pdportal_script():
    from fastapi.responses import Response

    code = (Path(__file__).resolve().parents[1] / "sources" / "pdportal_import.js").read_text(encoding="utf-8")
    return Response(code.replace("__APP__", str(db.get_setting("app.base_url")).rstrip("/")), media_type="text/javascript")


@app.get("/api/import/pdportal/bookmarklet")
def pdportal_bookmarklet() -> dict[str, Any]:
    """The importer as a bookmarklet (the whole script inline, so it does not depend on loading a script from another origin)."""
    from urllib.parse import quote

    code = (Path(__file__).resolve().parents[1] / "sources" / "pdportal_import.js").read_text(encoding="utf-8")
    code = code.replace("__APP__", str(db.get_setting("app.base_url")).rstrip("/"))
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = "\n".join(ln.strip() for ln in code.splitlines() if ln.strip())
    return {"href": "javascript:" + quote(code, safe="()[]{}=;:,.!*'~-_+/&|<>?$ "), "code": code}


@app.get("/api/analytics")
def analytics(days: int = 0, start: str = "", end: str = "", bucket: str = "") -> dict[str, Any]:
    """What came of the applications sent in the window: the last ``days`` days, or local dates ``start``..``end``
    (inclusive), or everything. The other two views of the analysis page are below."""
    from .. import analytics as an

    return an.applications(an.window(days, start, end), bucket=bucket)


@app.get("/api/analytics/automation")
def analytics_automation(days: int = 0, start: str = "", end: str = "", kind: str = "") -> dict[str, Any]:
    """What the program's tasks did: how they ended, how long they took, where they failed, what they cost in AI."""
    from .. import analytics as an

    return an.automation(an.window(days, start, end), kind=kind)


@app.post("/api/analytics/asked-again/remember")
def remember_answer(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """A question the applicant was asked in several applications, written into the profile with their answer: the
    agent answers it by itself from then on (the same rule as "always answer like this" on a record)."""
    question = " ".join(str(body.get("question") or "").split())[:200]
    answer = " ".join(str(body.get("answer") or "").split())[:300]
    if not question or not answer:
        raise HTTPException(400, T("server.api.main.aQuestionAndAn"))
    knowledge.append_rule(f'Form question "{question}": answer "{answer}".', source="user", section="Standard answers")
    return {"ok": True}


@app.get("/api/analytics/automation/runs")
def analytics_runs(days: int = 0, start: str = "", end: str = "", kind: str = "", outcome: str = "", offset: int = 0, limit: int = 15) -> dict[str, Any]:
    """The runs of the window, newest first, a page at a time."""
    from .. import analytics as an

    return an.runs(an.window(days, start, end), kind=kind, outcome=outcome, offset=offset, limit=limit)


@app.get("/api/sites")
def sites_list() -> list[dict[str, Any]]:
    """Every site the program knows something about: what agents wrote down about working it, how it signs in."""
    from .. import sites

    rows = sites.listing()
    for r in rows:
        system = r["key"].startswith("system:")      # notes about a recruiting system: its name, as the applicant knows it
        r["employer"] = humanize.ats_name(r["key"][7:]) if system else humanize.site(r["key"])["name"] if ":" in r["key"] and not r["key"].startswith("idp:") else ""
    return rows


@app.get("/api/sites/{key:path}")
def site_one(key: str) -> dict[str, Any]:
    """Everything the program knows about one site."""
    from .. import sites

    return sites.about(key)


@app.put("/api/sites/{key:path}/digest")
def site_digest(key: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The applicant's own wording of how a site is worked; empty: the account goes, the lines stay."""
    from .. import sites

    sites.set_digest(key, str(body.get("text") or ""))
    return sites.about(key)


@app.post("/api/sites/{key:path}/forget")
def site_forget(key: str) -> dict[str, Any]:
    """Drop what was written down about working one site. Its sign-in is kept."""
    from .. import sites

    return sites.forget(key)


@app.get("/api/analytics/ai")
def analytics_ai(days: int = 0, start: str = "", end: str = "", group: str = "model", bucket: str = "", provider: str = "", model: str = "", feature: str = "") -> dict[str, Any]:
    """What the model calls used and cost: by time, model, service and feature, per result, and what failures cost."""
    from .. import analytics as an

    return an.ai(an.window(days, start, end), group=group, bucket=bucket, provider=provider, model=model, feature=feature)


@app.get("/api/analytics/ai/requests")
def analytics_ai_requests(task_id: int) -> dict[str, Any]:
    """The model requests of one task: from a total down to what it is made of."""
    from .. import analytics as an

    return {"requests": an.requests_of(task_id=task_id)}


@app.put("/api/analytics/ai/prices")
def analytics_ai_prices(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The user's own prices (US dollars per million tokens) for models the built-in list does not cover. Saving them
    estimates again every request whose cost comes from a price list; a cost a service reported itself is left alone."""
    from .. import metering

    out = []
    for p in (body.get("prices") or [])[:100]:
        model = str((p or {}).get("model") or "").strip()
        try:
            row = {"model": model, "provider": str(p.get("provider") or ""), "input": float(p["input"]), "output": float(p["output"])}
            for k in ("cache_read", "cache_write"):
                if p.get(k) not in (None, ""):
                    row[k] = float(p[k])
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(400, T("server.api.main.thePriceForIs", p0=model or '?')) from e
        if not model or min(v for k, v in row.items() if k not in ("model", "provider")) < 0:
            raise HTTPException(400, T("server.api.main.aModelNameIs"))
        out.append(row)
    db.set_setting("llm.prices", out)
    return {"ok": True, "repriced": metering.reprice()}


@app.get("/api/analytics/sent")
def analytics_sent() -> dict[str, Any]:
    """Everything that has gone out, and how much of it came to something (analytics.sent_summary)."""
    from .. import analytics

    return analytics.sent_summary()


@app.get("/api/rules")
def get_rules() -> dict[str, Any]:
    """What the settings come to: what the applicant would apply to, and what the program may do by itself."""
    from .. import rules

    return rules.summary()


@app.get("/api/sources/report")
def sources_report() -> dict[str, Any]:
    """Every source that is read: when it last could be read, what it gave, why the rest was dropped, where its
    postings stand now (discover.report). The error of a source is said in the applicant's words."""
    out = discover.report()
    for r in out["sources"]:
        r["error_detail"], r["error"] = r["error"], (humanize.explain(r["error"])["message"] if r["error"] else "")
    return out


@app.post("/api/sources/try-rules")
def try_rules(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Apply intake rules (as typed in the form, not yet saved) to a list of example titles."""
    from .. import intake as intake_mod

    return intake_mod.try_rules(body)


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    # only what the settings page edits: the program's own bookkeeping (which one-time migrations have run) is not a setting
    from .. import agentbudget

    shown = {k: v for k, v in db.all_settings().items() if k in config.DEFAULT_SETTINGS and k not in config.STATE}
    shown["agent.budgets"] = agentbudget.table(shown.get("agent.budgets"))      # every kind of work, also the ones added since it was last saved
    from .. import clock

    from .. import material_letters
    return {"settings": shown, "company_revision": consents.company_revision(shown.get("policy.manual_companies", [])),
            "letter_preview": material_letters.preview(), "secrets": {k: secrets.has(v) for k, v in SECRET_FIELDS.items()}, "gmail": mail.status(),
            "playbooks": knowledge.list_playbooks(), "system_zone": clock.system_zone()}


@app.get("/api/browser/status")
def browser_status() -> dict[str, Any]:
    import importlib.util
    from .. import browser

    return {"installed": importlib.util.find_spec("nodriver") is not None,
            "executable": db.get_setting("browser.executable") or browser.find_chrome()}


@app.post("/api/browser/test")
def browser_test() -> dict[str, Any]:
    from .. import browser, nodriver_backend

    status = browser_status()
    if not status["installed"] or not status["executable"]:
        raise HTTPException(400, "Install nodriver and Chrome / Edge first")
    try:
        with nodriver_backend.open_page(None, headless=True, executable=status["executable"], args=net.chrome_args()) as page:
            page.goto("data:text/html,<title>AutoApply browser test</title><input id='test'>")
            page.locator("#test").fill("AutoApply")
            if page.locator("#test").input_value() != "AutoApply":
                raise RuntimeError("Browser input verification failed")
    except Exception as exc:
        raise HTTPException(400, f"Browser test failed: {type(exc).__name__}: {exc}") from exc
    return {"ok": True}


@app.put("/api/settings")
def put_settings(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import agentbudget, browser_policy, material_letters

    try:
        browser_policy.validate(body.get("settings") or {})
        if "browser.rules" in (body.get("settings") or {}):
            body["settings"]["browser.rules"] = browser_policy.as_saved(body["settings"]["browser.rules"], db.get_setting("browser.rules") or [])
        agentbudget.validate(body.get("settings") or {})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    settings = body.get("settings") or {}
    if "sources.pdportal" in settings and type(settings["sources.pdportal"]) is not bool:
        raise HTTPException(400, "invalid_portal")
    if "persona" in settings and settings["persona"] != db.get_setting("persona"):
        raise HTTPException(409, "rules_changed")
    if "recovery.reminder_minutes" in settings:
        minutes = settings["recovery.reminder_minutes"]
        if type(minutes) is not int or not 1 <= minutes <= 10080:
            raise HTTPException(400, T("server.recovery.reminderRange"))
    reminders = settings.get("calendar.reminders")
    if reminders is not None:
        # The reminders each kind of calendar item gets by itself (alarms.py): whole minutes before it, from 0 to the
        # sixty days alarms.add keeps, for the kinds there are - checked before anything is written, and kept as one
        # list per kind with each number once, the largest first (what the page shows them as).
        most = 60 * 24 * 60
        kinds = set(config.DEFAULT_SETTINGS["calendar.reminders"])
        bad = HTTPException(400, T("server.api.main.remindersRange", most=most))
        if not isinstance(reminders, dict):
            raise bad
        kept: dict[str, list[int]] = {}
        for kind, minutes in reminders.items():
            if kind not in kinds:
                raise HTTPException(400, f"unknown kind of calendar item {kind}")
            whole = [int(m) for m in minutes if isinstance(m, (int, float)) and not isinstance(m, bool) and float(m).is_integer()] if isinstance(minutes, list) else None
            if whole is None or len(whole) != len(minutes) or any(m < 0 or m > most for m in whole):
                raise bad
            kept[kind] = sorted(set(whole), reverse=True)
        body["settings"]["calendar.reminders"] = kept
    before = float(db.get_setting("queue.min_score_for_draft") or 0)
    for key in ("submit.policy", "mail.send"):
        if key in body.get("settings", {}) and body["settings"][key] != db.get_setting(key):
            raise HTTPException(409, "consent_required")
    if "policy.manual_companies" in body.get("settings", {}):
        names = body["settings"]["policy.manual_companies"]
        # Older pages echo all settings. A no-op never writes the list, even during a concurrent edit.
        if body.get("expected_revision") or names != db.get_setting("policy.manual_companies"):
            consents.save_companies(names, body)
    material_letters.save_settings(body.get("settings") or {})
    for k, v in (body.get("settings") or {}).items():
        if k.startswith("migrated.") or k in config.STATE or k in config.RETIRED:
            continue        # the program's own bookkeeping, or a setting that is gone: sent back by a page loaded earlier
        if k not in config.DEFAULT_SETTINGS:
            raise HTTPException(400, f"unknown setting {k}")
        if k == "time.zone":
            from .. import clock

            v = str(v or "").strip()
            if v and not clock.valid(v):
                raise HTTPException(400, T("server.api.main.notATimeZone", zone=v[:60]))
        if k.startswith("prep."):
            v = _prep_setting(k, v)
        if k == "sources.pdportal":
            from .. import onboarding_fields
            onboarding_fields.set_scan(v)
        elif k not in ("persona", "submit.policy", "mail.send", "policy.manual_companies"):
            db.set_setting(k, v, preference_only=True)
    for k, v in (body.get("secrets") or {}).items():
        if k not in SECRET_FIELDS:
            raise HTTPException(400, f"unknown secret {k}")
        if v:
            secrets.put(SECRET_FIELDS[k], v)
        else:
            secrets.delete(SECRET_FIELDS[k])
        if k == "anthropic_api_key":
            llm.reset_client()
    net.apply()
    llm.reset_client()
    tasks.reschedule()
    if float(db.get_setting("queue.min_score_for_draft") or 0) < before:
        # the score at which a draft is prepared was lowered: postings that are already scored and now qualify get theirs
        from .. import scoring

        scoring.queue_qualifying()
    return {"ok": True}


@app.get("/api/settings/claude-status")
def claude_status() -> dict[str, Any]:
    from .. import llm_sdk

    return llm_sdk.status(secrets.get(secrets.CLAUDE_OAUTH_TOKEN))


@app.post("/api/settings/llm-test")
def llm_test() -> dict[str, Any]:
    """One tiny call on the small model with the current backend."""
    try:
        reply = llm.text("Reply with the single word OK.", small=True, max_tokens=50)
    except llm.LLMError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True, "backend": llm.backend(), "reply": reply[:80]}


@app.post("/mcp/run/{token}")
def mcp_run(token: str, msg: dict[str, Any] = Body(...)):  # noqa: ANN201
    """Tools of one agent run, for the ChatGPT (Codex) runtime. Only reachable with the run's one-off token."""
    from fastapi.responses import JSONResponse, Response

    from .. import toolbridge

    try:
        out = toolbridge.handle(token, msg)
    except KeyError:
        raise HTTPException(404, "no such run") from None
    return Response(status_code=202) if out is None else JSONResponse(out)


@app.post("/api/llm/chatgpt/login")
def chatgpt_login() -> dict[str, Any]:
    from .. import llm_codex

    try:
        return llm_codex.login()
    except (llm_codex.Unavailable, llm_codex.Failed) as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/llm/chatgpt/logout")
def chatgpt_logout() -> dict[str, Any]:
    from .. import llm_codex

    try:
        llm_codex.logout()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"{type(e).__name__}: {str(e)[:200]}") from None
    return {"ok": True}


@app.get("/api/llm/providers")
def llm_providers() -> dict[str, Any]:
    """The AI services that can be chosen, and what is saved for each (never the key itself)."""
    from .. import llm_codex, llm_openai

    saved = db.get_setting("llm.providers") or {}
    rows = [{"key": "claude_subscription", "name": T("server.api.main.claudeSubscriptionProMax"), "kind": "login"},
            {"key": "anthropic", "name": "Claude API key", "kind": "anthropic", "has_key": secrets.has(secrets.ANTHROPIC_KEY), "keys": "https://console.anthropic.com/settings/keys"},
            {"key": "chatgpt", "name": T("server.api.main.chatgptSubscriptionPlusPro"), "kind": "codex", **llm_codex.status(), **{k: (saved.get("chatgpt") or {}).get(k, "") for k in ("model", "small_model", "effort")}}]
    for k, p in llm_openai.PRESETS.items():
        c = saved.get(k) or {}
        rows.append({"key": k, "name": p["name"], "kind": "openai", "default_base_url": p["base_url"], "keys": p["keys"], "base_url": c.get("base_url", ""),
                     "model": c.get("model", ""), "small_model": c.get("small_model", ""), "effort": c.get("effort", ""), "has_key": secrets.has(llm.key_name(k))})
    return {"current": llm.provider(), "providers": rows}


@app.get("/api/llm/failover")
def llm_failover() -> dict[str, Any]:
    """The service in use and its backups, in the order they are tried, with what each is doing right now."""
    return {"chain": llm.failover_status(), "saved": db.get_setting("llm.failover") or []}


@app.put("/api/llm/failover")
def llm_failover_save(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import llm_openai

    rows = []
    for e in body.get("entries") or []:
        p = str(e.get("provider") or "")
        if not (p in ("claude_subscription", "anthropic", "chatgpt") or p in llm_openai.PRESETS):
            raise HTTPException(400, T("server.api.main.unknownAiService", p0=p))
        rows.append({"provider": p, "model": str(e.get("model") or "").strip(), "small_model": str(e.get("small_model") or "").strip()})
    db.set_setting("llm.failover", rows)
    llm.reset_failover()
    return llm_failover()


@app.post("/api/llm/failover/reset")
def llm_failover_reset() -> dict[str, Any]:
    """Forget which services were set aside: every one is tried again from the next call."""
    llm.reset_failover()
    return llm_failover()


@app.post("/api/llm/failover/test")
def llm_failover_test(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """One short question to each of an entry's two models, so a backup is known to work before it is needed."""
    from .. import quota

    e = {"provider": str(body.get("provider") or ""), "model": str(body.get("model") or ""), "small_model": str(body.get("small_model") or "")}
    if not e["provider"]:
        raise HTTPException(400, T("server.api.main.noAiServiceSpecified"))
    out = llm.try_entry(e)
    for kind in ("main", "small"):   # what to show: one plain sentence; the service's own words go under "technical details"
        r = out[kind]
        if not r["ok"]:
            ex = humanize.explain(r["error"])
            r["message"], r["detail"] = ex["message"], ex["detail"] or r["error"]
    if not (out["main"]["ok"] and out["small"]["ok"]) and quota.supported(e["provider"]):
        q = quota.read(e["provider"], max_age=120)   # when it comes back, if the service says
        out["quota"] = {"level": q.get("level"), "lines": quota.describe(q)} if not q.get("error") else None
    return out


@app.get("/api/llm/quota")
def llm_quota(refresh: bool = False) -> dict[str, Any]:
    """The allowance of the service in use and of each backup, where the service reports one."""
    from .. import quota

    seen: list[str] = []
    for e in llm.chain():
        if e["provider"] not in seen:
            seen.append(e["provider"])
    rows = []
    for p in seen:
        q = quota.read(p, refresh=refresh)
        rows.append({**{k: v for k, v in q.items() if k != "stale"}, "lines": quota.describe(q) if q.get("supported") and not q.get("error") else []})
    return {"services": rows, "warn_percent": db.get_setting("llm.quota_warn_percent"), "warn_balance": db.get_setting("llm.quota_warn_balance"),
            "notify": bool(db.get_setting("llm.quota_notify")), "check_minutes": db.get_setting("llm.quota_check_minutes")}


@app.put("/api/llm/quota")
def llm_quota_save(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if "warn_percent" in body:
        db.set_setting("llm.quota_warn_percent", max(1.0, min(100.0, float(body["warn_percent"]))))
    if "warn_balance" in body:
        db.set_setting("llm.quota_warn_balance", max(0.0, float(body["warn_balance"])))
    if "notify" in body:
        db.set_setting("llm.quota_notify", bool(body["notify"]))
    return llm_quota()


@app.put("/api/llm/providers/{key}")
def llm_provider_save(key: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Save one service's settings (and its key, if one is given) and optionally make it the one in use."""
    from .. import llm_openai

    if key not in ("claude_subscription", "anthropic", "chatgpt") and key not in llm_openai.PRESETS:
        raise HTTPException(404, "unknown provider")
    if key in llm_openai.PRESETS or key == "chatgpt":
        base = str(body.get("base_url", "")).strip()
        if base and not re.match(r"^https?://", base):
            raise HTTPException(400, T("server.api.main.theEndpointUrlMust"))
        allp = dict(db.get_setting("llm.providers") or {})
        effort = str(body.get("effort", "")).strip()
        allp[key] = {"base_url": base, "model": str(body.get("model", "")).strip(), "small_model": str(body.get("small_model", "")).strip(),
                     "effort": effort if effort in ("minimal", "low", "medium", "high", "xhigh") else ""}
        db.set_setting("llm.providers", allp)
    if body.get("api_key"):
        secrets.put(secrets.ANTHROPIC_KEY if key == "anthropic" else llm.key_name(key), str(body["api_key"]).strip())
        llm.reset_client()
    if body.get("use"):
        db.set_setting("llm.provider", key)
        db.set_setting("llm.auth", "api_key" if key == "anthropic" else "subscription")
    return {"ok": True}


@app.post("/api/llm/providers/{key}/models")
def llm_provider_models(key: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Ask the service which models it has (with what is typed in the form, saved or not)."""
    from .. import llm_openai

    if key in ("claude_subscription", "anthropic"):
        known = ["claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
        api_key = str(body.get("api_key") or "") or (secrets.get(secrets.ANTHROPIC_KEY) or "")
        if key == "anthropic" and api_key:
            try:
                import httpx

                r = httpx.get("https://api.anthropic.com/v1/models", params={"limit": 100}, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"}, timeout=30)
                if r.status_code == 200:
                    return {"models": [m["id"] for m in r.json().get("data", [])] or known}
                if r.status_code in (401, 403):
                    raise HTTPException(400, T("server.api.main.anthropicRejectedThisApi"))
            except HTTPException:
                raise
            except Exception:  # noqa: BLE001 - unreachable: the built-in list still lets the user choose
                pass
        return {"models": known}
    if key == "chatgpt":
        from .. import llm_codex

        try:
            return {"models": llm_codex.models()}
        except (llm_codex.Unavailable, llm_codex.Failed) as e:
            raise HTTPException(400, str(e)) from None
    if key not in llm_openai.PRESETS:
        raise HTTPException(404, "unknown provider")
    saved = str(((db.get_setting("llm.providers") or {}).get(key) or {}).get("base_url") or "") or llm_openai.PRESETS[key]["base_url"]
    base = str(body.get("base_url") or "").strip() or saved      # (nothing typed: the address saved, else the service's own)
    try:
        # The saved key goes only to the address it was saved for (or the service's own): typed with another address,
        # the form sends the key too - a key is never handed to a host it was not given for.
        typed = str(body.get("api_key") or "")
        if not typed and base and saved and llm_openai.endpoint(base) != llm_openai.endpoint(saved):
            raise HTTPException(400, T("server.api.main.keyForThisAddress"))
        c = llm_openai.Client(base, typed or secrets.get(llm.key_name(key)))
        return {"models": c.models()}
    except (llm_openai.Unavailable, llm_openai.Failed) as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/settings/telegram-test")
def telegram_test() -> dict[str, Any]:
    try:
        notify.test_message("telegram")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.get("/api/settings/discord")
def discord_state() -> dict[str, Any]:
    """The Discord bot as far as the settings page needs it: is a token saved, which bot it is and the link that adds it
    to a server, who it is bound to, a binding code that is waiting."""
    from datetime import datetime as _dt

    from .. import discord

    out: dict[str, Any] = {"token": discord.configured(), "webhook": secrets.has(discord.WEBHOOK), "bound": bool(db.get_setting("notify.discord_user_id")),
                           "bot": None, "error": "", "code": ""}
    bind = db.get_setting("notify.discord_bind") or {}
    if bind.get("code") and _dt.now() < _dt.fromisoformat(bind["until"]):
        out["code"] = bind["code"]
    if out["token"]:
        try:
            out["bot"] = discord.about_bot()
        except Exception as e:  # noqa: BLE001 - a wrong token, no network: the page says which, in a word
            log.info("discord: %s", e)
            out["error"] = f"HTTP {e.status}" if isinstance(e, discord.Refused) else type(e).__name__
    return out


@app.post("/api/settings/discord/bind")
def discord_bind() -> dict[str, Any]:
    """A short code to send the bot in a direct message: whoever sends it is the applicant the bot listens to."""
    from .. import bots, discord

    if not discord.configured():
        raise HTTPException(400, T("server.api.main.saveTheDiscordBot"))
    return {"code": bots.bind_code()}


@app.post("/api/settings/discord/unbind")
def discord_unbind() -> dict[str, Any]:
    db.set_setting("notify.discord_user_id", "")
    db.set_setting("notify.discord_dm", {})
    return {"ok": True}


@app.post("/api/settings/discord-test")
def discord_test() -> dict[str, Any]:
    try:
        notify.test_message("discord")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


def _reading_back() -> bool:
    """Is mail being read back right now (or waiting to be)?"""
    from ..models import Task

    with db.session() as s:
        return s.query(Task).filter(Task.kind == "mail", Task.ref.like("history%"), Task.status.in_(("queued", "running"))).count() > 0


@app.post("/api/mailbox/read-back")
def mailbox_read_back(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Read the mail of a span as history: {since?, until?} (days, "2026-09-01"); without since, from the first
    application still in play. Queued: the mail is read in the background."""
    from datetime import date as _date, timedelta as _td

    from .. import mail as _mail

    try:
        since = _date.fromisoformat(str(body["since"])) if body.get("since") else None
        until = _date.fromisoformat(str(body["until"])) + _td(days=1) if body.get("until") else None      # (the last day included)
    except ValueError as e:
        raise HTTPException(400, T("server.api.main.theDateIsNot")) from e
    if since is None:
        first = _mail.read_back_from()
        if first is None:
            raise HTTPException(400, T("server.api.main.noOpenApplication"))
        since = first.date()
    if until is not None and until <= since:
        raise HTTPException(400, T("server.api.main.theDateIsNot"))
    tid = tasks.enqueue("mail", ref=f"history:{since}:{until or ''}", payload={"history": True, "since": since.isoformat(), **({"until": until.isoformat()} if until else {})},
                        priority=40, dedupe=True)
    return {"task_id": tid, "since": since.isoformat(), "until": (until - _td(days=1)).isoformat() if until else ""}


@app.get("/api/mailbox")
def mailbox_state() -> dict[str, Any]:
    from .. import mailbox

    from .. import mail as _mail

    first = _mail.read_back_from()
    back = {"read_to": str(db.get_setting(_mail.READ_BACK) or ""), "first_open": first.date().isoformat() if first else "",
            "reading": _reading_back()}
    return {**mailbox.status(), "read_back": back, "presets": [{"key": k, "name": v["name"], "host": v["host"], "port": v["port"], "how": v["how"], "oauth": bool(v.get("oauth"))} for k, v in mailbox.PRESETS.items()]}


@app.post("/api/mailbox/outlook/authorize")
def outlook_authorize(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Start Microsoft's device-code sign-in for reading mail. Returns the code to enter and the page to enter it on."""
    from .. import outlook

    if body.get("client_id"):
        db.set_setting("mail.outlook", {**(db.get_setting("mail.outlook") or {}), "client_id": str(body["client_id"]).strip()})
    try:
        return outlook.start()
    except outlook.NotReady as e:
        raise HTTPException(400, str(e)) from None


@app.delete("/api/mailbox/outlook")
def outlook_forget() -> dict[str, Any]:
    from .. import outlook

    outlook.forget()
    return {"ok": True}


@app.post("/api/mailbox/test")
def mailbox_test(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """Try to read the mailbox - with what is typed in the form if given, else with what is saved."""
    from .. import mailbox

    cfg = None
    if body.get("imap"):
        i = body["imap"]
        p = mailbox.PRESETS.get(i.get("preset") or "", {})
        cfg = {"preset": i.get("preset") or "", "host": (i.get("host") or p.get("host") or "").strip(), "port": int(i.get("port") or p.get("port") or 993), "user": (i.get("user") or "").strip()}
    try:
        return mailbox.test(cfg, body.get("password") or None)
    except (mailbox.NotConfigured, mail.MailNotConfigured) as e:
        raise HTTPException(400, str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, T("server.api.main.errorReadingTheMailbox", p0=type(e).__name__, p1=str(e)[:160])) from None


# --- people the user knows at employers -----------------------------------------------------
CONTACT_FIELDS = ("name", "company", "role", "relation", "how", "status", "follow_up", "note")


def _contact(c: Contact, open_jobs: int = 0) -> dict[str, Any]:
    return {"id": c.id, **{f: getattr(c, f) or "" for f in CONTACT_FIELDS}, "open_jobs": open_jobs}


def _contacts_for(company: str) -> list[dict[str, Any]]:
    key = discover.norm_company(company or "")
    if not key:
        return []
    with db.session() as s:
        return [_contact(c) for c in s.query(Contact) if (k := discover.norm_company(c.company)) and (k == key or k.startswith(key + " ") or key.startswith(k + " "))]


@app.get("/api/contacts")
def list_contacts() -> list[dict[str, Any]]:
    with db.session() as s:
        open_by: dict[str, int] = {}
        for (co,) in s.query(Job.company).filter(Job.online == 1, Job.duplicate_of.is_(None), Job.archived_at.is_(None)):
            k = discover.norm_company(co or "")
            open_by[k] = open_by.get(k, 0) + 1
        rows = [_contact(c, open_by.get(discover.norm_company(c.company), 0)) for c in s.query(Contact).order_by(Contact.company, Contact.name)]
    return sorted(rows, key=lambda r: (not (r["follow_up"] and r["follow_up"] <= now().date().isoformat()), r["company"].lower(), r["name"].lower()))


@app.post("/api/contacts")
def add_contact(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not str(body.get("name", "")).strip():
        raise HTTPException(400, T("server.api.main.pleaseEnterYourName"))
    with db.session() as s:
        c = Contact(**{f: str(body.get(f, "") or "").strip()[:2000] for f in CONTACT_FIELDS})
        s.add(c)
        s.flush()
        return _contact(c)


@app.put("/api/contacts/{contact_id}")
def edit_contact(contact_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    with db.session() as s:
        c = _404(s.get(Contact, contact_id))
        for f in CONTACT_FIELDS:
            if f in body:
                setattr(c, f, str(body[f] or "").strip()[:2000])
        return _contact(c)


@app.delete("/api/contacts/{contact_id}")
def delete_contact(contact_id: int) -> dict[str, Any]:
    with db.session() as s:
        s.delete(_404(s.get(Contact, contact_id)))
    return {"ok": True}


# --- employers the user wants watched -------------------------------------------------------
@app.exception_handler(careers.Conflict)
async def _careers_conflict(request: Request, exc: careers.Conflict):
    messages = {404: T("server.careers.error404"), 409: T("server.careers.error409"),
                422: T("server.careers.error422")}
    return _Said({"detail": messages[exc.code]}, status_code=exc.code)


def _career_body(body, fields):
    if set(body) != fields or not all(isinstance(body[k], str) and 0 < len(body[k]) <= 128
                                      for k in fields - {"enabled"}):
        raise careers.Conflict(422)


@app.patch("/api/employers/{emp_id}/sites/{site_id}")
def edit_employer_site(emp_id: str, site_id: str, body: dict[str, Any] = Body(...)):
    if "decision" in body:
        _career_body(body, {"revision", "decision"})
        if body["decision"] not in ("confirm", "reject"):
            raise careers.Conflict(422)
    else:
        _career_body(body, {"revision", "enabled"})
        if type(body["enabled"]) is not bool:
            raise careers.Conflict(422)
    return careers.site_change(emp_id, site_id, body)


@app.post("/api/employers/{emp_id}/rediscover", status_code=202)
def rediscover_employer(emp_id: str, body: dict[str, Any] = Body(...)):
    _career_body(body, {"revision", "request_id"})
    return careers.submit(emp_id, "rediscover", body)


@app.post("/api/employers/{emp_id}/previews", status_code=202)
def preview_employer(emp_id: str, body: dict[str, Any] = Body(...)):
    _career_body(body, {"revision", "request_id"} | ({"site_id"} if "site_id" in body else set()))
    return careers.submit(emp_id, "preview", body)


@app.get("/api/employers/{emp_id}/previews")
def employer_previews(emp_id: str, site_id: str | None = None, batch_id: int | None = None, cursor: int | None = None):
    return careers.history(emp_id, site_id, batch_id, cursor)


@app.get("/api/employers")
def list_employers() -> dict[str, Any]:
    from sqlalchemy.orm import load_only

    from .. import employers

    employers.migrate_legacy()
    watched = careers.listing()
    scopes = {}
    for entry in careers.entries():      # (a paused employer's postings are still counted)
        scopes.setdefault(employers.source_of(entry), []).append(entry)
    counts = {}
    with db.session() as s:
        jobs = s.query(Job).options(load_only(Job.source, Job.tenant, Job.apply_url, Job.career_evidence))
        for job in jobs.filter(Job.online == 1, Job.duplicate_of.is_(None)):
            entries = [*scopes.get((job.source, job.tenant or ""), []), *scopes.get((job.source, None), [])]
            for eid in {entry["id"] for entry in entries if discover._belongs(job, entry)}:
                counts[eid] = counts.get(eid, 0) + 1
    rows = []
    for e in watched:
        n = counts.get(e["id"], 0)
        rows.append({**e, "kind_label": employers.KIND_LABEL.get(e["kind"], e["kind"]), "open_jobs": n})
    return {"employers": rows, "priority_min_score": db.get_setting("employers.priority_min_score")}


@app.get("/api/employers/catalog")
def employer_catalog() -> dict[str, Any]:
    from .. import employers

    return employers.recommendations(persona.get())


@app.post("/api/employers")
def add_employer(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import employers

    try:
        row = employers.add(str(body.get("name", "")), str(body.get("url", "")), priority=bool(body.get("priority", True)))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {**row, "kind_label": employers.KIND_LABEL.get(row["kind"], row["kind"])}


@app.post("/api/jobs/{job_id}/follow-employer")
def follow_employer_of_posting(job_id: int) -> dict[str, Any]:
    """Follow the employer of this posting: its company, its board read off the addresses the posting is known by."""
    from .. import employers

    try:
        row = employers.follow_posting(job_id)
    except KeyError:
        raise HTTPException(404, "not found") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {**row, "kind_label": employers.KIND_LABEL.get(row["kind"], row["kind"])}


@app.post("/api/employers/detect")
def detect_employer(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import employers

    try:
        d = employers.detect(str(body.get("url", "")))
    except ValueError:
        raise careers.Conflict(422) from None
    return {**d, "kind_label": employers.KIND_LABEL.get(d["kind"], d["kind"])}


@app.patch("/api/employers/{emp_id}")
def edit_employer(emp_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .. import employers

    employers.update(emp_id, **body)
    return {"ok": True}


@app.delete("/api/employers/{emp_id}")
def delete_employer(emp_id: str, revision: str | None = None) -> dict[str, Any]:
    """Stop watching an employer. Postings already found stay."""
    from .. import employers

    employers.remove(emp_id, revision)
    return {"ok": True}


@app.post("/api/settings/gmail-client")
async def gmail_client(file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        mail.save_client_config((await file.read()).decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"not a valid OAuth client JSON: {e}") from None
    return mail.status()


@app.post("/api/settings/gmail-authorize")
def gmail_authorize() -> dict[str, Any]:
    def run() -> None:
        try:
            mail.authorize()
            notify.close_todos("config", "config:gmail")
            handlers.resume_waiting("config:gmail")
            notify.send("task_result", messages.gmail_authorized(), ref="config:gmail")
        except Exception as e:  # noqa: BLE001
            notify.add_todo("config", T("server.api.main.gmailAuthorizationFailed"), body=str(e)[:300], ref="config:gmail")

    threading.Thread(target=context.carried(run), daemon=True, name="gmail-oauth").start()
    return {"started": True}




# --- the remote window: a page that needs a person, shown here instead of on a screen the server does not have ---


def _remote(request: Request, window_id: str):
    """The window, for a caller who may have it. What is typed into it can be a password: another device gets it over
    HTTPS only."""
    from .. import remote

    who = access.caller(request.client.host if request.client else "", request.headers)
    if not who["local"] and not who["https"] and not who.get("near"):
        raise HTTPException(403, T("server.api.main.aRemoteWindowMay"))
    win = remote.get(window_id)
    if win is None or getattr(win, "native", False):
        raise HTTPException(404, T("server.api.main.thisWindowHasBeen"))
    return win


@app.get("/api/remote")
def remote_windows():
    from .. import remote
    from ..agent import native_handoff

    return remote.windows() + native_handoff.windows()


@app.get("/api/remote/{window_id}")
def remote_window(request: Request, window_id: str):
    from ..agent import native_handoff

    for info in native_handoff.windows():
        if info["id"] == window_id:
            if not access.caller(request.client.host if request.client else "", request.headers)["local"]:
                raise HTTPException(403, T("server.remote.localOnly"))
            from .. import verification_recovery
            with db.session() as s:
                a = s.get(Application, info["application_id"])
                if a:
                    info["recovery"] = verification_recovery.view(s, a)
            return info
    return _remote(request, window_id).describe()


@app.get("/api/remote/{window_id}/screen")
def remote_screen(request: Request, window_id: str):
    """For a window that is a real one on a virtual screen: the password of that screen's viewer, for the page that
    is about to connect to it. Given to a signed-in caller only (the login has been checked before this runs)."""
    win = _remote(request, window_id)
    if not win.vnc:
        raise HTTPException(409, T("server.api.main.thisWindowIsNot"))
    return {"password": win.vnc["password"]}


def _ws_refusal(ws: Any, path: str) -> str:
    """Why a WebSocket may not be opened ('' when it may). The HTTP middleware does not see WebSockets, so the same
    three questions are asked here: is it one of this program's own pages, is the caller signed in, and - what goes
    through can be a password - does it travel encrypted when it comes from another device."""
    from urllib.parse import urlparse

    host = ws.headers.get("host", "")
    if _host_of(host) not in _own_hosts():
        return "host"
    # A browser always says where a WebSocket is opened from. It has to be this program's own page - host and port:
    # a page served by another program on this computer, on its own port, is not ours although the host is the same.
    origin = ws.headers.get("origin")
    mine = {host.lower()}
    base = urlparse(str(db.get_setting("app.base_url") or ""))
    if base.netloc:
        mine.add(base.netloc.lower())
    if not origin or urlparse(origin).netloc.lower() not in mine:
        return "origin"
    who = access.caller(ws.client.host if ws.client else "", ws.headers)
    if not access.allowed(path, ws.cookies.get(access.COOKIE), who, ws.headers.get(access.LOCAL_HEADER)):
        return "login"
    if not who["local"] and not who["https"] and not who.get("near"):
        return "plain"
    return ""


async def _remote_vnc(ws: Any, window_id: str) -> None:
    """The page's VNC client talks WebSocket; the screen's VNC server talks TCP on this computer only. Bytes are passed
    both ways, unread and unlogged."""
    import asyncio

    from .. import remote

    why = _ws_refusal(ws, f"/api/remote/{window_id}/vnc")
    win = remote.get(window_id)
    if why or win is None or not win.vnc:
        log.warning("refused a remote screen connection (%s)", why or "no such window")
        await ws.close(code=1008)
        return
    asked = [p.strip() for p in (ws.headers.get("sec-websocket-protocol") or "").split(",") if p.strip()]
    await ws.accept(subprotocol="binary" if "binary" in asked else None)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", int(win.vnc["port"]))
    except OSError:
        await ws.close(code=1011)
        return

    async def up() -> None:
        while True:
            data = await ws.receive_bytes()
            writer.write(data)
            await writer.drain()

    async def down() -> None:
        while True:
            data = await reader.read(65536)
            if not data:
                return
            await ws.send_bytes(data)

    tasks = [asyncio.ensure_future(up()), asyncio.ensure_future(down())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        writer.close()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001 - the other side closed it first
            pass


@app.websocket("/api/remote/{window_id}/vnc")
async def remote_vnc(ws: WebSocket, window_id: str):
    await _remote_vnc(ws, window_id)


@app.get("/api/remote/{window_id}/frame")
def remote_frame(request: Request, window_id: str, after: int = 0):
    """The newest picture of the page once it is newer than `after` (waits a few seconds for one). Never stored."""
    import json

    from fastapi.responses import Response

    win = _remote(request, window_id)
    if win.vnc:
        raise HTTPException(409, T("server.api.main.thisWindowIsOn"))
    seq, frame = win.next_frame(after)
    headers = {"X-Seq": str(seq), "Cache-Control": "no-store", "X-State": json.dumps(win.state, ensure_ascii=True)}
    if frame is None:
        return Response(status_code=204, headers=headers)
    return Response(content=frame, media_type="image/jpeg", headers=headers)


@app.post("/api/remote/{window_id}/input")
def remote_input(request: Request, window_id: str, body: dict[str, Any] = Body(...)):
    """Clicks and keys for the page. Their content is never logged: it can be a password."""
    events = body.get("events")
    if not isinstance(events, list):
        raise HTTPException(400, "events")
    if len(events) == 1 and isinstance(events[0], dict) and events[0].get("t") == "native":
        from ..agent import native_handoff

        if not access.caller(request.client.host if request.client else "", request.headers)["local"]:
            raise HTTPException(403, T("server.remote.localOnly"))
        if not native_handoff.command(window_id, events[0].get("action")):
            raise HTTPException(404, T("server.api.main.thisWindowHasBeen"))
        return {"ok": True}
    _remote(request, window_id).send(events)
    return {"ok": True}


@app.get("/api/doctor")
def doctor_report(deep: bool = False):
    """What this computer lacks for the program to do its whole job, each with the command that fixes it."""
    from .. import doctor, i18n

    return [{**f, "title": i18n.tr(f["title"]), "detail": i18n.tr(f["detail"])} for f in doctor.run(deep=deep)]


# --- preparation for a hiring round (prep/) ---------------------------------------------------------------------------
# Every route of the preparation, thin: read what was sent, call the module, answer. KeyError -> 404, ValueError -> 400;
# a part not written yet (NotImplementedError) -> 501, so the page can be built against it. Work that takes a model or
# the web is queued (the preparation lane of the queue) and answered with its task id.

def _prep(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except NotImplementedError as e:
        raise HTTPException(501, f"not implemented yet: {e}") from None
    except KeyError:
        raise HTTPException(404, "not-found") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


def _prep_row(model: Any, row_id: int) -> None:
    """404 unless the row is there (for a route that only queues work for it)."""
    with db.session() as s:
        _404(s.get(model, row_id), "not-found")


def _prep_setting(key: str, value: Any) -> Any:
    """A setting of the preparation (config.DEFAULT_SETTINGS prep.*), checked before it is written."""
    from ..prep import SEARCH_ENGINES, SEARCH_PROVIDERS

    if key == "prep.search.provider" and value not in SEARCH_PROVIDERS:
        raise HTTPException(400, f"prep.search.provider is one of {', '.join(SEARCH_PROVIDERS)}")
    if key == "prep.search.engine" and value not in SEARCH_ENGINES:
        raise HTTPException(400, f"prep.search.engine is one of {', '.join(SEARCH_ENGINES)}")
    if key == "prep.search.searxng_url":
        value = str(value or "").strip()
        if value and not value.lower().startswith(("http://", "https://")):
            raise HTTPException(400, "prep.search.searxng_url is an http(s) address")
    if key == "prep.auto_research":
        value = bool(value)
    if key in ("prep.study_language", "prep.practice_language"):
        from ..prep import LANGUAGES

        value = str(value or "")
        if value not in LANGUAGES:
            raise HTTPException(400, f"{key} is one of {', '.join(repr(x) for x in LANGUAGES)}")
    return value


@app.get("/api/preparation/hub")
def prep_hub() -> dict[str, Any]:
    """{rows: [{session_id|null, key, company, role, stage, due_at, date_only, application_id, todo_id, category, status,
    prep_status, progress: {done, total}}], experiences: n} (prep/sessions.hub). Writes nothing."""
    from ..prep import sessions

    return _prep(sessions.hub)


@app.post("/api/preparation/sessions")
def prep_create(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{todo_id} | {application_id, stage} | {message_id} | {manual: {company, role, stage, due_at?}} -> the session
    (the same one for the same round)."""
    from ..prep import sessions

    def num(k: str) -> int | None:
        if body.get(k) in (None, ""):
            return None
        try:
            return int(body[k])
        except (TypeError, ValueError):
            raise HTTPException(400, f"{k} is a number") from None

    return _prep(sessions.create, round_id=num("round_id"), todo_id=num("todo_id"), application_id=num("application_id"), stage=body.get("stage") or None,
                 manual=body.get("manual") or None, message_id=str(body["message_id"]) if body.get("message_id") else None)


@app.get("/api/preparation/sessions/{session_id}")
def prep_session(session_id: int) -> dict[str, Any]:
    """{session, claims, sources, artifacts (without answers), attempts, experiences, search: {provider, ready}}."""
    from ..prep import sessions

    return _prep(sessions.get, session_id)


@app.patch("/api/preparation/sessions/{session_id}")
def prep_update(session_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """budget_minutes, notes, stage, components, role_family, level, status, plan (and company, role, due_at of a
    session without a calendar item) -> the session."""
    from ..prep import sessions

    return _prep(sessions.update, session_id, **{str(k): v for k, v in body.items()})


@app.patch("/api/preparation/sessions/{session_id}/plan/{item_id}")
def prep_set_manual_task(session_id: int, item_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from ..prep import sessions

    return _prep(sessions.set_manual_task, session_id, item_id, body.get("done"))


@app.delete("/api/preparation/sessions/{session_id}")
def prep_delete(session_id: int) -> dict[str, Any]:
    from ..prep import sessions

    return _prep(sessions.delete, session_id)


@app.get("/api/preparation/for-todo/{todo_id}")
def prep_for_todo(todo_id: int) -> dict[str, Any]:
    """The session of a calendar item, or null (the calendar's "Start / continue preparing")."""
    from ..prep import sessions

    return {"session": _prep(sessions.for_todo, todo_id)}


@app.get("/api/preparation/applications/{application_id}")
def prep_for_application(application_id: int) -> dict[str, Any]:
    """An application's sessions (the "Preparation" block of its page)."""
    from ..prep import sessions

    return {"sessions": _prep(sessions.for_application, application_id)}


@app.post("/api/preparation/sessions/{session_id}/research", status_code=202)
def prep_research(session_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{mode: quick|standard, focus?: {component?, claim_id?, text?}} -> 202 {task_id}: the research (of the whole
    round, or of the part named by focus) is queued."""
    from .. import prep
    from ..prep import sessions

    mode = str(body.get("mode") or "quick")
    if mode not in prep.RESEARCH_MODES:
        raise HTTPException(400, f"mode is one of {', '.join(prep.RESEARCH_MODES)}")
    _prep(sessions.require, session_id)
    return {"task_id": _prep(sessions.queue_research, session_id, mode, body.get("focus") or None)}


@app.post("/api/preparation/sessions/{session_id}/synthesize", status_code=202)
def prep_synthesize(session_id: int) -> dict[str, Any]:
    """-> 202 {task_id}: what the claims add up to (session.assessment) is written again in the background."""
    from .. import prep
    from ..prep import sessions

    _prep(sessions.require, session_id)
    return {"task_id": tasks.enqueue("prep_generate", ref=prep.ref_synthesize(session_id), payload={"what": "synthesize", "session_id": session_id}, priority=60)}


@app.post("/api/preparation/sessions/{session_id}/research/cancel")
def prep_research_cancel(session_id: int) -> dict[str, Any]:
    from ..prep import research, sessions

    _prep(sessions.require, session_id)
    return _prep(research.cancel, session_id)


@app.post("/api/preparation/claims/{claim_id}/correct")
def prep_correct_claim(claim_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{statement?, status?, reason} -> the claim with its correction (the original kept)."""
    from ..prep import sessions

    return _prep(sessions.correct_claim, claim_id, statement=body.get("statement"), status=body.get("status") or None, reason=str(body.get("reason") or ""))


@app.post("/api/preparation/sessions/{session_id}/plan")
def prep_plan(session_id: int) -> dict[str, Any]:
    """-> {task_id}: the plan (and the material it needs) is written in the background."""
    from .. import prep
    from ..prep import sessions

    _prep(sessions.require, session_id)
    return {"task_id": tasks.enqueue("prep_generate", ref=prep.ref_plan(session_id), payload={"what": "plan", "session_id": session_id}, priority=60)}


@app.get("/api/preparation/stories")
def prep_stories() -> list[dict[str, Any]]:
    from ..prep import stories

    return stories.all_stories()


@app.post("/api/preparation/stories")
def prep_story_create(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    from ..prep import stories

    return _prep(stories.create, body)


@app.patch("/api/preparation/stories/{story_id}")
def prep_story_edit(story_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    from ..prep import stories

    try:
        return stories.edit(story_id, body)
    except stories.StaleStory as e:
        raise HTTPException(409, str(e)) from None
    except KeyError:
        raise HTTPException(404, "not-found") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/preparation/sessions/{session_id}/stories/generate", status_code=202)
def prep_story_generate(session_id: int) -> dict[str, Any]:
    from ..prep import sessions

    _prep(sessions.require, session_id)
    return {"task_id": tasks.enqueue("prep_generate", ref=f"prep:{session_id}:stories", payload={"what": "stories", "session_id": session_id}, priority=50)}


@app.get("/api/preparation/sessions/{session_id}/story-questions")
def prep_story_questions(session_id: int) -> list[dict[str, Any]]:
    from ..prep import stories

    return _prep(stories.related_questions, session_id)


@app.post("/api/preparation/stories/{story_id}/answer-variants")
def prep_story_variants(story_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, str]:
    from ..prep import stories

    return _prep(stories.answer_variants, story_id, str((body or {}).get("question") or "")[:2000])


@app.post("/api/preparation/sessions/{session_id}/artifacts")
def prep_artifact_new(session_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{kind, objective?, plan_item_id?} -> {task_id}."""
    from .. import prep
    from ..prep import materials, sessions

    kind = str(body.get("kind") or "")
    if kind not in (*materials.REQUESTED, *prep.ARTIFACT_KINDS):
        raise HTTPException(400, f"kind is one of {', '.join(materials.REQUESTED)}")
    _prep(sessions.require, session_id)
    item_id = str(body.get("plan_item_id") or "")[:40]
    payload = {"what": "artifact", "session_id": session_id, "kind": kind, "objective": str(body.get("objective") or "")[:2000], "plan_item_id": item_id}
    return {"task_id": tasks.enqueue("prep_generate", ref=prep.ref_artifact(session_id, item_id or kind), payload=payload, priority=50)}


def _prep_sid(value: Any) -> int | None:
    """The planning session a shared piece of another session is worked through for (?session_id= or body session_id)."""
    if value in (None, ""):
        return None
    if not str(value).isdigit():
        raise HTTPException(400, "session_id is a number")
    return int(value)


@app.get("/api/preparation/artifacts/{artifact_id}")
def prep_artifact(artifact_id: int, session_id: str = "", exact: str = "") -> dict[str, Any]:
    """?session_id= (a shared piece another session's plan links to), ?exact=1 (that very version, not the current one
    of its family) -> {artifact (with content), questions: [public], progress, claims: [cited, numbered], session}
    (sessions.artifact_detail)."""
    from ..prep import sessions

    return _prep(sessions.artifact_detail, artifact_id, _prep_sid(session_id), exact=exact.lower() in ("1", "true", "yes"))


@app.patch("/api/preparation/artifacts/{artifact_id}")
def prep_artifact_edit(artifact_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """A typed piece: {title?, summary?, objectives?, content?}; a Markdown one: {title?, body?, answers?} -> the new
    version (by the applicant)."""
    from ..models import PrepArtifact
    from ..prep import materials, sessions

    with db.session() as s:
        row = _404(s.get(PrepArtifact, artifact_id), "not-found")
        typed = bool(row.ctype)
    fields = {str(k): v for k, v in body.items()}
    return _prep(sessions.edit_content if typed else materials.edit, artifact_id, **fields)


@app.post("/api/preparation/artifacts/{artifact_id}/progress")
def prep_artifact_progress(artifact_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{section_id?, section_done?, done?, session_id?} -> {root, progress: {sections, done, at}, plan}."""
    from ..prep import sessions

    return _prep(sessions.study_progress, artifact_id, section_id=body.get("section_id"), section_done=body.get("section_done"), done=body.get("done"),
                 session_id=_prep_sid(body.get("session_id")))


@app.post("/api/preparation/artifacts/{artifact_id}/checklist")
def prep_artifact_checklist(artifact_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{item_id, checked} | {add: text} | {remove: item_id}, and session_id? -> {root, progress: {checked, extra, done, history}, items, plan}."""
    from ..prep import sessions

    return _prep(sessions.checklist, artifact_id, item_id=body.get("item_id"), checked=body.get("checked"), add=body.get("add"), remove=body.get("remove"),
                 session_id=_prep_sid(body.get("session_id")))


@app.post("/api/preparation/artifacts/{artifact_id}/convert", status_code=202)
def prep_artifact_convert(artifact_id: int) -> dict[str, Any]:
    """-> 202 {task_id}: a Markdown piece is made typed (a new version) in the background."""
    from .. import prep
    from ..models import PrepArtifact

    with db.session() as s:
        if _404(s.get(PrepArtifact, artifact_id), "not-found").ctype:
            raise HTTPException(400, "this piece is typed already")
    return {"task_id": tasks.enqueue("prep_generate", ref=prep.ref_convert(artifact_id), payload={"what": "convert", "artifact_id": artifact_id}, priority=50)}


@app.post("/api/preparation/assist", status_code=202)
def prep_assist(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{action: hint|explain|similar|deepen|examples|more_practice|analyse, question_id | artifact_id | attempt_id} ->
    202 {task_id}: the help is written in the background (prep.assist)."""
    from .. import prep
    from ..models import PrepArtifact, PrepAttempt, PrepQuestion

    action = str(body.get("action") or "")
    if action not in prep.ASSIST_ACTIONS:
        raise HTTPException(400, f"action is one of {', '.join(prep.ASSIST_ACTIONS)}")
    given = [(k, m) for k, m in (("question_id", PrepQuestion), ("artifact_id", PrepArtifact), ("attempt_id", PrepAttempt)) if body.get(k) not in (None, "")]
    if len(given) != 1:
        raise HTTPException(400, "give one of question_id, artifact_id, attempt_id")
    key, model = given[0]
    try:
        target = int(body[key])
    except (TypeError, ValueError):
        raise HTTPException(400, f"{key} is a number") from None
    with db.session() as s:
        sid = _404(s.get(model, target), "not-found").session_id
    payload = {"what": "assist", "action": action, key: target, "session_id": sid}
    return {"task_id": tasks.enqueue("prep_generate", ref=prep.ref_assist(action, f"{key}:{target}"), payload=payload, priority=45)}


@app.post("/api/preparation/sets/{set_id}/practice")
def prep_practice_start(set_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{mode: learning|mock, question_ids?, minutes?, fresh?, session_id?} -> the practice (the one still going of this set and mode,
    unless fresh)."""
    from ..prep import practice

    ids = body.get("question_ids")
    if ids is not None and (not isinstance(ids, list) or not all(str(x).isdigit() for x in ids)):
        raise HTTPException(400, "question_ids is a list of question ids")
    return _prep(practice.start, set_id, str(body.get("mode") or "learning"), question_ids=[int(x) for x in ids or []] or None, minutes=body.get("minutes"),
                 fresh=bool(body.get("fresh")), session_id=_prep_sid(body.get("session_id")))


@app.get("/api/preparation/practice/{practice_id}")
def prep_practice_get(practice_id: int) -> dict[str, Any]:
    """{practice, set, questions (public), attempts, solutions (only what the practice may show), assist, history}."""
    from ..prep import practice

    return _prep(practice.get, practice_id)


@app.patch("/api/preparation/practice/{practice_id}")
def prep_practice_save(practice_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{position?, drafts?, flags?} -> the practice (autosave; a practice not going keeps what it had)."""
    from ..prep import practice

    return _prep(practice.autosave, practice_id, position=body.get("position"), drafts=body.get("drafts"), flags=body.get("flags"))


@app.post("/api/preparation/practice/{practice_id}/answer")
def prep_practice_answer(practice_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{question_id, response, seconds_used?} -> {attempt, solution? (learning), task_id}."""
    from ..prep import practice

    if not str(body.get("question_id") or "").isdigit():
        raise HTTPException(400, "question_id is a number")
    return _prep(practice.answer, practice_id, int(body["question_id"]), body.get("response"), body.get("seconds_used"))


@app.post("/api/preparation/practice/{practice_id}/finish")
def prep_practice_finish(practice_id: int) -> dict[str, Any]:
    """-> {practice, result, task_ids (the mock's open answers queued for feedback)}."""
    from ..prep import practice

    return _prep(practice.finish, practice_id)


@app.post("/api/preparation/practice/{practice_id}/abandon")
def prep_practice_abandon(practice_id: int) -> dict[str, Any]:
    from ..prep import practice

    return _prep(practice.abandon, practice_id)


@app.delete("/api/preparation/artifacts/{artifact_id}")
def prep_artifact_delete(artifact_id: int) -> dict[str, Any]:
    from ..prep import materials

    return _prep(materials.remove, artifact_id)


@app.post("/api/preparation/artifacts/{artifact_id}/regenerate")
def prep_artifact_regenerate(artifact_id: int) -> dict[str, Any]:
    """-> {task_id}: a new version is written in the background."""
    from .. import prep
    from ..models import PrepArtifact

    _prep_row(PrepArtifact, artifact_id)
    return {"task_id": tasks.enqueue("prep_generate", ref=prep.ref_regenerate(artifact_id), payload={"what": "regenerate", "artifact_id": artifact_id}, priority=50)}


@app.post("/api/preparation/artifacts/{artifact_id}/reveal")
def prep_artifact_reveal(artifact_id: int) -> dict[str, Any]:
    """-> {answers, revealed_at}."""
    from ..prep import materials

    return _prep(materials.reveal, artifact_id)


@app.post("/api/preparation/sessions/{session_id}/attempts")
def prep_attempt(session_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{artifact_id?, question, mode, seconds_allowed?, seconds_used?, answer} -> {attempt, task_id}: the answer is saved
    and its evaluation queued."""
    from .. import prep
    from ..prep import practice, sessions

    _prep(sessions.require, session_id)
    attempt = _prep(practice.submit, session_id, **{str(k): v for k, v in body.items()})
    tid = tasks.enqueue("prep_evaluate", ref=prep.ref_attempt(attempt["id"]), payload={"attempt_id": attempt["id"]}, priority=40)
    return {"attempt": attempt, "task_id": tid}


@app.post("/api/preparation/attempts/{attempt_id}/evaluate")
def prep_attempt_evaluate(attempt_id: int) -> dict[str, Any]:
    """-> {task_id}: evaluated (again) in the background; earlier evaluations are kept."""
    from .. import prep
    from ..models import PrepAttempt

    _prep_row(PrepAttempt, attempt_id)
    return {"task_id": tasks.enqueue("prep_evaluate", ref=prep.ref_attempt(attempt_id), payload={"attempt_id": attempt_id}, priority=40)}


@app.post("/api/preparation/attempts/{attempt_id}/self")
def prep_attempt_self(attempt_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{summary} -> the attempt with the applicant's own assessment."""
    from ..prep import practice

    return _prep(practice.self_assess, attempt_id, str(body.get("summary") or ""))


@app.post("/api/preparation/sessions/{session_id}/reflections")
def prep_reflection(session_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{text, mode: quick|deep, platform?, topics?, difficulty?, helped?, surprised?} -> {experience_id, task_id}: a
    draft, unconfirmed; the model's drafting is queued."""
    from .. import prep
    from ..prep import experience, sessions

    _prep(sessions.require, session_id)
    rest = {str(k): v for k, v in body.items() if k != "text"}
    e = _prep(experience.draft, session_id, str(body.get("text") or ""), **rest)
    tid = tasks.enqueue("prep_reflect", ref=prep.ref_experience(e["id"]), payload={"experience_id": e["id"]}, priority=50)
    return {"experience_id": e["id"], "task_id": tid}


@app.post("/api/preparation/experiences/{experience_id}/confirm")
def prep_experience_confirm(experience_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    """{facts, feelings, employer_said, advice, topics, reusable} -> the experience, confirmed."""
    from ..prep import experience

    return _prep(experience.confirm, experience_id, **{str(k): v for k, v in body.items()})


@app.get("/api/preparation/experiences")
def prep_experiences(company: str = "", stage: str = "", role_family: str = "", q: str = "") -> dict[str, Any]:
    """{experiences: [...]}, newest first ("My experiences")."""
    from ..prep import experience

    return {"experiences": _prep(experience.find, company=company, stage=stage, role_family=role_family, q=q)}


@app.patch("/api/preparation/experiences/{experience_id}")
def prep_experience_update(experience_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    from ..prep import experience

    return _prep(experience.update, experience_id, **{str(k): v for k, v in body.items()})


@app.delete("/api/preparation/experiences/{experience_id}")
def prep_experience_delete(experience_id: int) -> dict[str, Any]:
    from ..prep import experience

    return _prep(experience.delete, experience_id)


# --- frontend ------------------------------------------------------------------------------

if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    def _interface_files() -> dict[str, Path]:
        """The files of the built interface, by the address they are served at. A request is answered by looking its
        address up in this list - no path is ever put together from what a request says, so nothing outside the folder
        can be named, however the address is written. A link in the folder that leads out of it is not one of them."""
        root = config.FRONTEND_DIST.resolve()
        return {f.relative_to(root).as_posix(): f for f in root.rglob("*") if f.is_file() and f.resolve().is_relative_to(root)}

    _files = {"all": _interface_files()}

    @app.get("/{path:path}")
    def spa(path: str):
        if path == "api" or path.startswith("api/"):      # an API address that nothing answers is not a page of the interface
            raise HTTPException(404, "not-found")
        f = _files["all"].get(path)
        if f is None and path and "." in path.rsplit("/", 1)[-1]:      # a file that is not known: the interface may have been built again
            _files["all"] = _interface_files()
            f = _files["all"].get(path)
        if f is not None and f.is_file() and path != "index.html":
            return FileResponse(f)
        # The page itself. It is told the address it is served under, so that its files and its API calls are found
        # whatever path a proxy puts in front and however deep the address of the view that is open.
        from fastapi.responses import HTMLResponse

        index = _files["all"].get("index.html") or config.FRONTEND_DIST / "index.html"
        base = access.conf()["root_path"] + "/"
        # (and which build it is: interface_build)
        html = index.read_text(encoding="utf-8").replace('<base href="/" />', f'<base href="{base}" /><meta name="autoapply-build" content="{interface_build()}" />', 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
