"""What happens to an application whose run was cut short by the site: it is tried again at a time, or it needs the
applicant, or what became of a press is not known.

That is all the states there are (``phase``): ``retry`` (an apply task waits in the queue with its time - the queue is
the scheduler), ``needs_you`` (a card), ``unknown``, and ``running`` while a run has it. Why it is so is kept beside it
(``state["why"]``: network, cooldown, rejected, resume / ready, paused, blocked, unavailable, deadline) and only
chooses the sentence the applicant reads. There were thirteen phases with their own transitions here, a reminder
timer, and a pause whenever the approval or the policy had changed since; the approval is read by the run that takes
the application up (work.mode_for), as for every other run."""
import json
import re
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from math import ceil

from sqlalchemy import text

from . import db, lifecycle
from .models import Application, SENT, UNKNOWN, Task, Todo, VerificationRecovery as Recovery, now
from .say import say as T

current = ContextVar("verification_run", default=None)
RETRY = ("network", "cooldown", "rejected", "resume")                # why a retry waits in the queue
NEEDS = ("ready", "paused", "blocked", "unavailable", "deadline")     # why the applicant is needed


def place(reason):
    """(phase, why) of a reason - also of a row written before there were three states, whose phase was the reason."""
    if reason in RETRY:
        return "retry", reason
    if reason in NEEDS:
        return "needs_you", reason
    if reason == "handoff":
        return "running", "handoff"
    return reason, reason       # idle | running | unknown | retry | needs_you


def _reason(row):
    # A "remind me later" of before: the applicant asked to be reminded, not for a retry. It is the state it was put
    # off from, waiting for them (its timed task finds nothing to take up - claim).
    if row.phase == "reminder":
        previous = (row.state or {}).get("previous")
        return previous if previous in NEEDS else "paused"
    return row.phase


def phase_of(row):
    return place(_reason(row))[0]


def why_of(row):
    return (row.state or {}).get("why") or place(_reason(row))[1]


MESSAGES = {
    "network": T("server.recovery.network"),
    "cooldown": T("server.recovery.cooldown"),
    "rejected": T("server.recovery.rejected"),
    "resume": T("server.recovery.resume"),
    "ready": T("server.recovery.ready"),
    "paused": T("server.recovery.paused"),
    "blocked": T("server.recovery.blocked"),
    "unavailable": T("server.recovery.unavailable"),
    "unknown": T("server.recovery.unknown"),
    "deadline": T("server.recovery.deadline"),
    "running": T("server.recovery.running"),
    "handoff": T("server.recovery.handoff"),
}


def retry_seconds(headers):
    value = next((str(v).strip() for k, v in (headers or {}).items() if k.lower() == "retry-after"), "")
    if not value:
        return 0
    try:
        return int(value) if value.isdecimal() else max(0, ceil((parsedate_to_datetime(value) - now()).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return 0


def temporary(status):
    return status in (408, 429) or 500 <= status < 600


def navigation(ctx, response, page):
    """Observe the initial posting and later navigations through the same path."""
    from .agent import verification

    status = getattr(response, "status", None) or 0
    state = verification.probe(page)
    restricted = state == verification.RESTRICTED
    maintenance = not restricted and verification.maintenance_page(page)
    delay = retry_seconds(getattr(response, "headers", {}))
    failed = restricted or maintenance or temporary(status) or bool(delay)
    if failed:
        if restricted:
            ctx["handoff"] = "restricted"
        ctx.update(network=not restricted, maintenance=maintenance, transient_http=not maintenance and not restricted,
                   retry_after=max(ctx.get("retry_after", 0), delay))
        if url := getattr(page, "url", ""):
            ctx["blocked_url"] = url
    elif ctx.get("blocked_url") or ctx.get("network") or ctx.get("handoff") == "restricted":
        if 200 <= status < 400:
            ctx.pop("transient_http", None)
        verification.clear_wait_if_ready(ctx, page, state)
    return failed


def deadline(job):
    try:
        date = datetime.fromisoformat(job.deadline)
    except (ValueError, TypeError):
        return None
    if date.tzinfo is None:
        if job.source != "pdportal" or len(job.deadline) < 16:
            return None
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            date = date.replace(tzinfo=ZoneInfo("America/Vancouver"))
        except ZoneInfoNotFoundError:
            return None
    return date.astimezone(timezone.utc)


def unsafe(job, at):
    end = deadline(job)
    return not job.online or job.status == "closed" or job.archived_at or (end and end <= at)


def signature(app):
    from .agent import approval, work
    draft = app.drafts[-1] if app.drafts else None
    return dict(draft=draft.id if draft else None, policy=work.policy(app.job.company),
                review=draft.review_status if draft else None,
                digest=approval.reviewed(draft) if draft else None)


def reported_unsent(outcome, record):
    return outcome == "gone" or bool(outcome and outcome != "submitted" and str(record.get("not_sent") or "").strip())


def _handoff(event):
    return event.get("kind") == "verification_handoff" and (event.get("pressed") or event.get("state") == "check_result")


def pending_press(folder, *, handoff_only=False, through_checks=False, recovering=False):
    """Replay the latest run backwards up to the last decision about a press, whoever pressed it."""
    path = folder / "journal.jsonl"
    if not path.exists():
        return False
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("kind")
        if kind == "run":
            if through_checks and event.get("mode") in ("verify", "status"):
                continue
            break
        if kind == "report" and (reported_unsent(event.get("outcome"), event)
                                 or (event.get("outcome") == "submitted" and not recovering)):
            return False
        if _handoff(event) or (kind == "sending" and not handoff_only):
            return True
    return False


def history(folder, settled=None):
    """A clean current failure cannot settle an earlier click."""
    path = folder / "journal.jsonl"
    if not path.exists():
        return bool(settled and settled["size"])
    try:
        import hashlib
        raw = path.read_bytes()
        if settled:
            end = settled["size"]
            if hashlib.sha256(raw[:end]).hexdigest() != settled["hash"]:
                return True
            raw = raw[end:]
        pending = False
        for line in raw.decode("utf-8").splitlines():
            e = json.loads(line)
            if e.get("kind") == "run" and pending:
                return True
            if e.get("kind") in ("sending", "handed") or _handoff(e):
                pending = True
            elif e.get("kind") == "report" and reported_unsent(e.get("outcome"), e):
                pending = False
        return pending
    except (OSError, ValueError, AttributeError):
        return True


def evidence(event):
    writes = event.get("writes", [])
    relevant = [w for w in writes if w.get("role") not in ("auxiliary", "verification", "session")]
    blocked = any(w.get("reason") == "verification" for w in relevant)
    rejected = bool(blocked and event.get("click_seen") is True and not event.get("dropped")
                    and event.get("handoff_decision") != "receipt_signal" and not event.get("receipt_seen")
                    and event.get("page_reason") not in ("duplicate", "closed")
                    and all(w.get("role") == "possible_submission" and w.get("state") == "finished"
                            and w.get("status") in (400, 401, 403, 422) and w.get("reason") == "verification"
                            and w.get("error_code") in {"INVALID_CAPTCHA", "CAPTCHA_REQUIRED", "CAPTCHA_FAILED",
                                "CAPTCHA_VALIDATION_FAILED", "VERIFICATION_FAILED", "INVALID_TURNSTILE_TOKEN"}
                            for w in relevant))
    return blocked, rejected, max((w.get("retry_after", 0) for w in writes), default=0)


# Classify a reference by its label before comparing IDs. Both a transaction
# and a vacancy can have a "reference number", even with the same prefix.
_REFERENCE = re.compile(
    r"\b(?:(?P<job>job|posting|position|requisition|req)(?:\s+(?:req(?:uisition)?|posting))?"
    r"|application(?:\s+confirmation)?|confirmation|receipt|submission|reference)"
    r"(?:\s+ref(?:erence)?)?(?:\s+(?:id|number|no\.?|code))?(?:\s+is)?"
    r"[\s:#-]+\(?(?P<value>[a-z]{0,6}[-_]?\d+(?:[-_/]\d+)*)\b\)?"
)


def _receipt_ids(tie, numbers):
    # Some boards print only the requisition next to the title, e.g. "Engineer (R-12345)".
    # Match the board's prefix, never a guessed digit count.
    prefixes = {k.rstrip("0123456789") for k in numbers}
    keys = []
    for prefix in prefixes:
        if prefix:
            keys.extend(re.findall(r"(?<![\w-])" + re.escape(prefix) + r"\d{4,}(?![\w-])", tie))
        else:
            keys.extend(re.findall(r"\(\s*(\d{5,})\s*\)", tie))
    return keys


def _written_alike(number):
    """How a board writes a posting number: the letters before its digits ("R-" - any number so written is one of
    the board's). Bare digits have no such mark, and only as many digits read as one: a year or a date does not."""
    m = re.fullmatch(r"(.*?)(\d+)", number)
    return (m[1], None if m[1] else len(m[2])) if m else None


def _names_another(named, numbers):
    """Does the receipt name another posting of this board? Only a number written as this posting's own is one: a
    site often shows a requisition the program never stored ("R-2291" beside a board's "4012345"), a date, a phone
    number. Those say nothing against the receipt, and what the agent saw decides."""
    own = {_written_alike(k) for k in numbers} - {None}
    return any(k not in numbers and _written_alike(k) in own for k in named)


def matches(confirmation, page_url, job_id):
    """Use the agent's account of the link to the posting, with the same evidence in every run."""
    from urllib.parse import urlsplit
    from .mail import _numbers
    from .models import Job

    if not all(str(confirmation.get(k) or "").strip() for k in ("words", "url", "ties_to_posting")):
        return False
    with db.session() as s:
        job = s.get(Job, job_id)
        target = urlsplit(job.apply_url)
        receipt = urlsplit(confirmation["url"])
        if receipt.scheme not in ("https", "http") or not receipt.hostname:
            return False
        numbers = {k.casefold() for k in _numbers(job)}
        source_id = (job.source_id or "").casefold()
        title = " ".join(str(job.title or "").split()).casefold()

    tie = " ".join(str(confirmation["ties_to_posting"]).split()).casefold()
    given = str(confirmation.get("posting_id") or "").strip().casefold()
    references = [m["value"] for m in _REFERENCE.finditer(tie) if m["job"]]
    tie = _REFERENCE.sub(lambda m: m[0] if m["job"] else " ", tie)
    if numbers:
        named = [given] if given else references or _receipt_ids(tie.replace(title, " ") if title else tie, numbers)
        if not numbers.isdisjoint(named):
            return True
        if _names_another(named, numbers):
            return False
    # An SPA may store its job route after '#'. A later redirect can also
    # change the current tab after the agent read the receipt.
    if (receipt.netloc == target.netloc and target.path.rstrip("/") == receipt.path.rstrip("/")
            and target.query == receipt.query and target.fragment == receipt.fragment):
        return True
    if confirmation.get("same_form") is True:
        # The agent observed the submitted form turn into its receipt. A hosted thank-you
        # page can have neither a title nor a requisition, and can be on another host.
        return True
    if title and re.search(r"(?<!\w)" + re.escape(title) + r"(?!\w)", tie):
        return True
    return any(re.search(r"(?<![\w-])" + re.escape(k) + r"(?![\w-])", tie)
               for k in numbers | {source_id} if len(k) >= 5)


def clear(s, app):
    row = s.get(Recovery, app.id)
    if row:
        s.delete(row)


def message(row):
    why = why_of(row)
    if why == "network" and row.state.get("maintenance"):
        return T("server.recovery.maintenance")
    if why == "cooldown" and row.state.get("restricted"):
        return T("server.recovery.restricted")
    return MESSAGES[why]


def transition(s, app, row, reason, delay=0, *, approved_draft=None, requested=False, **fields):
    """Put the application in one of the states, for ``reason``. A retry is an apply task with its time; needing the
    applicant is a card; an unknown outcome is looked for in the mailbox."""
    phase, why = place(reason)
    due = None
    if phase == "retry":
        try:
            due = now() + timedelta(seconds=delay)
        except OverflowError:
            phase, why = "needs_you", "blocked"
        end = deadline(app.job)
        if due and end and due >= end and not unsafe(app.job, now()):
            # Shorten our own backoff near closing, never the employer's requested wait.
            server_due = fields.get("server_due", (row.state or {}).get("server_due"))
            earliest = datetime.fromisoformat(server_due) if server_due else now()
            if earliest < end and why in ("network", "cooldown"):
                due = max(earliest, now() + (end - now()) / 2)
                fields["earliest"] = due.isoformat()
        if due and unsafe(app.job, due):
            phase, why, due = "needs_you", "deadline", None
    row.phase = phase
    row.generation = (row.generation or 0) + 1
    row.state = dict(row.state or {}, **fields, why=why, due=due.isoformat() if due else None)
    ref = f"job:{app.job_id}"
    for task in s.query(Task).filter(Task.kind == "apply", Task.ref == ref, Task.status.in_(("queued", "held"))):
        task.status = "cancelled"
    for card in s.query(Todo).filter_by(ref=f"recovery:{app.id}", status="open"):
        card.status, card.done_at = "done", now()
    if due:
        payload = {"job_id": app.job_id, "_recovery": row.generation}
        # Keep the interrupted task's inputs, including its manual-only restriction. A newer
        # queued request for the same job cannot donate a selection or a grant to this one.
        owner = s.get(Task, row.state["owner"]) if row.state.get("owner") and not approved_draft else None
        if owner and owner.kind == "apply" and owner.ref == ref:
            for key in ("consent_ids", "input_id", "auto_prepare", "manifest_id", "expected_revision", "apply_entry",
                        "profile_revision", "read_manifest_id", "review_only", "continuation",
                        "verified_manifest_id", "approved_draft", "instructions", "restore_files"):
                if key in owner.payload:
                    payload[key] = owner.payload[key]
        # An automatic retry after a rejection also resumes, without a fresh user grant.
        if requested:
            payload["_by_hand"] = True
        if approved_draft is not None:
            payload["approved_draft"] = approved_draft
        s.add(Task(kind="apply", ref=ref, payload=payload, due_at=due, priority=30))
    if why == "network" or (why == "cooldown" and row.state.get("restricted")):
        # No user action is needed. The application detail shows the scheduled check.
        lifecycle.move(app, "recon", source="resume")
        return
    if phase in ("running", "idle") or (why == "resume" and app.status in ("approved", "draft_ready")):
        return
    if phase == "unknown":
        lifecycle.move(app, UNKNOWN, source="recover")
        s.add(Task(kind="mail", ref=f"confirm:{app.id}", payload={}, priority=10))
    elif app.status != UNKNOWN:
        lifecycle.move(app, "needs_human", source="run")
    if why != "resume":
        s.add(Todo(kind="failed", ref=f"recovery:{app.id}", title=T("server.recovery.title", p0=app.job.company),
                   body=message(row), payload=dict(application_id=app.id, job_id=app.job_id,
                       recovery=why, due=row.state["due"], generation=row.generation)))


def site_blocked(ctx):
    return bool(ctx and (ctx.get("handoff") == "restricted" or ctx.get("network")))


def _site_delay(ctx, row, delay, fields, restricted):
    """Preserve the form and browser across a site wait, including after an unanswered press."""
    from .agent import site_wait

    address = ctx.get("blocked_url") or ctx.get("probe_url")
    if address or restricted or ctx.get("maintenance"):
        fields["probe_url"] = site_wait.target(address)
    count = row.state.get("net", 0)
    fields.update(net=count + 1, maintenance=bool(ctx.get("maintenance")),
                  restricted=restricted, next_browser=ctx.get("next_browser"))
    if restricted:
        ctx["pinned"] = False
        backoff = 3600 * 2 ** min(count, 2)
    elif ctx.get("transient_http") and not ctx.get("maintenance"):
        backoff = min(3600, 60 * 2 ** min(count, 6))
    else:
        backoff = 900 if not count else 3600
    return max(delay, backoff)


def wait_for_site(s, app, delay, server_delay):
    """A press was not answered. Keep its receipt check and the site's schedule together."""
    ctx = current.get()
    row = s.get(Recovery, app.id)
    if not row:
        row = Recovery(application_id=app.id, phase="idle", state={})
        s.add(row)
    fields = {}
    reason = "resume"
    if site_blocked(ctx):
        restricted = ctx.get("handoff") == "restricted"
        reason = "cooldown" if restricted else "network"
        delay = _site_delay(ctx, row, delay, fields, restricted)
        fields.update(backend=ctx.get("backend"), pinned=False, checked=True)
    if ctx.get("single_run"):
        reason = "paused"
    try:
        server_due = (now() + timedelta(seconds=server_delay)).isoformat() if server_delay else None
        earliest = (now() + timedelta(seconds=delay)).isoformat()
    except OverflowError:
        reason, earliest, server_due = "blocked", None, None
    transition(s, app, row, reason, delay, owner=ctx["task"], snapshot=signature(app),
               intent=False, earliest=earliest, server_due=server_due, **fields)


def _reviewable(row):
    return (phase_of(row) in ("retry", "needs_you") and why_of(row) not in ("rejected", "deadline")
            and not row.state.get("intent") and not row.state.get("all_rejected"))


def edited(s, app):
    """The applicant changed the record of an application that waits here. Nothing is paused for it: the run that
    takes the application up reads the record and its approval as they are then."""
    return None


def reschedule_review(s, app, draft, *, prepare_only=False):
    """A correction or approval keeps the original cooldown and gets its own bound task."""
    row = s.get(Recovery, app.id)
    if not row or phase_of(row) == "idle":
        return False
    if not _reviewable(row):
        raise ValueError(str(message(row)))
    earliest = row.state.get("earliest")
    delay = max(0, ceil((datetime.fromisoformat(earliest) - now()).total_seconds())) if earliest else 0
    transition(s, app, row, "resume", delay, owner=None, requested=True,
               approved_draft=None if prepare_only else draft.id, snapshot=signature(app))
    s.flush()
    task_id = queued(s, app)
    if task_id:
        row.state = dict(row.state, owner=task_id)
    return True


def _choice(data):
    selected = data.get("next_browser") or ("nodriver" if data.get("pinned") else None)
    if selected == "nodriver" and not db.get_setting("browser.nodriver_enabled"):
        return None
    return selected


def view(s, app):
    row = s.get(Recovery, app.id)
    if not row or phase_of(row) == "idle" or app.status in SENT or app.status == "withdrawn":
        return None
    data = row.state
    snapshot = signature(app)
    # An explicit retry may proceed when Retry-After expires, even if our own backoff was longer.
    resume_at = data.get("server_due") or data.get("earliest")
    return dict(phase=phase_of(row), why=why_of(row), generation=row.generation, due=data.get("due"),
                message=message(row),
                can_continue=phase_of(row) == "needs_you" and why_of(row) != "deadline" and app.status != UNKNOWN
                and snapshot["review"] != "pending"      # (a record that waits for their approval is approved, not continued)
                and not unsafe(app.job, now())
                and (not resume_at or datetime.fromisoformat(resume_at) <= now()),
                backend=data.get("backend"), next_backend=_choice(data),
                approved=snapshot["review"] == "approved", deadline_known=deadline(app.job) is not None)


def continue_recovery(s, app, state):
    """Continue the recovery shown by view() in this write transaction, from the web or a message."""
    if not state["can_continue"]:
        return False
    row = s.get(Recovery, app.id)
    if row.state.get("all_rejected"):
        from .agent.work import folder_of
        if history(folder_of(app.id), row.state.get("settled")):
            return False
        draft = app.drafts[-1] if app.drafts else None
        if draft and draft.review_status == "approved":
            from .agent import approval
            if not approval.unchanged(draft):
                return False
    transition(s, app, row, "resume", requested=True, all_rejected=False, intent=False)
    return phase_of(row) == "retry"


def action(app_id, generation, command):
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        app = s.get(Application, app_id)
        row = s.get(Recovery, app_id)
        state = view(s, app) if app and row else None
        if not state or row.generation != generation or app.status == UNKNOWN:
            return False
        if command == "pause" and phase_of(row) == "retry":
            transition(s, app, row, "paused")
        elif command == "continue":
            return continue_recovery(s, app, state)
        else:
            return False
    return True


def now_due(s, app, generation):
    """The applicant said "do it now" for a scheduled recovery: its waiting time is over."""
    row = s.get(Recovery, app.id) if app else None
    if row and row.generation == generation and phase_of(row) == "retry":
        server_due = row.state.get("server_due")
        earliest = datetime.fromisoformat(server_due) if server_due else None
        if earliest and earliest > now():
            row.state = dict(row.state, due=server_due, earliest=server_due)
            return earliest
        row.state = dict(row.state or {}, due=now().isoformat(), earliest=None)


def claim(s, app, task, mode):
    ctx = current.get()
    row = s.get(Recovery, app.id)
    generation = (task.payload or {}).get("_recovery") if task else None
    ctx.update(app_id=app.id, snapshot=signature(app), task=task.id if task else None, mode=mode,
               single_run=bool(task and task.payload.get("single_run")))
    if task and task.payload.get("_changed_browser"):
        ctx["next_browser"] = _choice({"next_browser": task.payload.get("browser_backend")})
    if not row:
        return generation is None
    data = row.state
    phase, why = phase_of(row), why_of(row)
    ctx["pinned"] = data.get("pinned") and phase != "idle"
    ctx["prior_handoff"] = data.get("handed")
    ctx["settled"] = data.get("settled")
    if phase == "idle":
        if generation is not None:
            return False
    elif phase != "retry" or generation != row.generation or now() < datetime.fromisoformat(data["due"]):
        return False
    elif why == "rejected":
        # The site refused the human verification. After the cool-down the application is tried again by itself
        # (a fresh verification is handed to the applicant if the site asks again) - unless something was pressed
        # since the refusal, which the applicant is told. A look for a confirmation mail goes alongside. The try is a
        # task of its own: this one was started as a look at a pressed approval, and the approval stands again only now.
        s.add(Task(kind="mail", ref=f"confirm:{app.id}", payload={}, priority=10))
        from .agent.work import folder_of
        draft = app.drafts[-1] if app.drafts else None
        if history(folder_of(app.id), data.get("settled")) or app.status == UNKNOWN:
            transition(s, app, row, "ready")
            ctx["alert"] = "rejected"
            return False
        from . import delivery_review
        out = delivery_review._pending(s, app.id)
        if out is not None and out.channel == "web" and out.state == "sending":
            delivery_review.finish(s, out.id, "not_sent", "verification_rejected")      # (the approval stands again)
        transition(s, app, row, "resume", all_rejected=False, intent=False, snapshot=signature(app))
        return False
    if app.status == UNKNOWN or mode == "verify":
        transition(s, app, row, "unknown")
        return False
    if unsafe(app.job, now()):
        transition(s, app, row, "deadline")
        ctx["alert"] = "deadline"
        return False
    # An older restricted task has no saved address. Check the posting once to
    # rediscover its application route. A manual pause still requires a resume.
    if data.get("restricted") or data.get("probe_url") is not None:
        ctx["probe_url"] = data.get("probe_url") or app.job.apply_url
        ctx["pinned"] = False
    ctx["next_browser"] = _choice(data) or ctx.get("next_browser")
    if ctx.get("pinned") and not db.get_setting("browser.nodriver_enabled"):
        transition(s, app, row, "unavailable")
        ctx["alert"] = "unavailable"
        return False
    ctx["scheduled"] = why in ("network", "cooldown")
    ctx["check"] = why == "cooldown" or (why in ("resume", "rejected") and data.get("checked"))
    ctx["claimed"] = generation
    transition(s, app, row, "running", owner=ctx["task"], snapshot=ctx["snapshot"])
    ctx["phase"] = "running"
    ctx.pop("intent", None)
    ctx["generation"] = row.generation
    return True


def remember(phase, delay=0, *, attempt_id=None, **fields):
    ctx = current.get()
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        app = s.get(Application, ctx["app_id"])
        if not app or app.status in SENT or app.status == "withdrawn":
            return False
        row = s.get(Recovery, app.id)
        if row is None:
            if ctx.get("generation"):
                return False
            row = Recovery(application_id=app.id, phase=phase, state={})
            s.add(row)
        elif row.generation != ctx.get("generation"):
            return False
        if phase == "rejected":
            import hashlib
            from .agent.work import folder_of
            path = folder_of(app.id) / "journal.jsonl"
            raw = path.read_bytes() if path.exists() else b""
            fields["settled"] = dict(size=len(raw), hash=hashlib.sha256(raw).hexdigest())
        restricted = phase == "cooldown" and ctx.get("handoff") == "restricted"
        if restricted or phase == "network":
            delay = _site_delay(ctx, row, delay, fields, restricted)
        elif phase in ("idle", "handoff", "rejected", "cooldown"):
            fields.update(probe_url=None, restricted=False, next_browser=None, net=0)
        if phase == "cooldown":
            fields["checked"] = True
        if phase in ("network", "cooldown", "rejected"):
            try:
                fields["earliest"] = (now() + timedelta(seconds=delay)).isoformat()
            except OverflowError:
                phase = "blocked"
        if attempt_id:
            from . import delivery_review

            # Only a complete, unambiguous rejection is evidence of non-delivery.
            # All other post-click interruptions keep both records awaiting verification.
            if phase == "rejected":
                delivery_review.finish(s, attempt_id, "not_sent", "verification_rejected")
            else:
                phase = "unknown"
                delivery_review.finish(s, attempt_id, "unknown")
        if phase == "idle" and ctx.get("claimed") is not None:
            # A checkpoint or waiting task can reuse the same database row on its next run.
            owner = s.get(Task, ctx["task"])
            if owner and owner.status == "running" and owner.payload.get("_recovery") == ctx["claimed"]:
                owner.payload = {key: val for key, val in owner.payload.items() if key != "_recovery"}
        if ctx.get("single_run") and phase in ("network", "cooldown", "rejected"):
            phase = "paused"
        transition(s, app, row, phase, delay, snapshot=ctx["snapshot"], owner=ctx["task"],
                   pinned=ctx.get("pinned", False), backend=ctx.get("backend"), **fields)
        ctx["generation"] = row.generation
        ctx["phase"] = why_of(row)      # (the reason, as the run's result names it: "rejected", "cooldown", "unknown" ...)
        if ctx["phase"] not in ("idle", "running", "handoff", "network") and not (
                ctx["phase"] == "cooldown" and restricted):
            ctx["alert"] = ctx["phase"]
            ctx["alert_message"] = message(row)
    return True


def handoff(pressed, stalled):
    ctx = current.get()
    if not ctx:
        return True
    ctx["pinned"] = True
    if ctx.get("handoff") == "waiting":
        ctx["handoff"] = "repeat"
        return False
    ctx["handoff"] = "waiting"
    return remember("handoff", intent=pressed or ctx.get("intent", False), handed=True)


def guard(s, app, clicking):
    ctx = current.get()
    row = s.get(Recovery, app.id)
    if not row:
        # Ordinary submissions keep their existing approval and bounded retry policy.
        if ctx and not clicking:
            ctx["intent"] = True
        return
    if ctx and (ctx["app_id"] != app.id or unsafe(app.job, now())):
        raise ValueError("The posting closed, or its deadline passed.")
    if not ctx or ctx.get("generation") != row.generation or phase_of(row) != "running":
        raise ValueError("Another run has taken this application up.")
    if ctx and not clicking:
        if ctx.get("intent"):
            raise ValueError("A previous send needs verification.")
        ctx["intent"] = True
        row.state = dict(row.state, intent=True)


def _interruption(ctx, *, attempt_id, not_sent, blocked, rejected, delay):
    """A report settles the press. Site availability and requested waits survive that settlement."""
    handoff = ctx.get("handoff")
    waiting = handoff in ("timeout", "restricted", "repeat", "unresolved", "closed")
    if not_sent:
        if rejected:
            return "rejected"
        if waiting:
            return "cooldown"
        if ctx.get("network") or delay:
            return "network"
        return None

    # An unanswered web press goes back to the agent, respecting any server delay.
    if attempt_id and not rejected:
        return None
    if ctx.get("diagnostic", {}).get("handoff_decision") == "awaiting_receipt":
        return "unknown"
    intent = ctx.get("intent")
    if not (blocked or handoff or ctx.get("network") or ctx.get("unavailable") or (intent and ctx.get("pinned"))):
        return None
    if waiting and not intent:
        return "cooldown"
    if ctx.get("network") and not intent and not blocked:
        return "network"
    if rejected and attempt_id:
        return "rejected"
    if ctx.get("missing") or ctx.get("exposed"):
        return "unknown"
    if rejected and intent:
        return "rejected"
    if intent or blocked:
        return "unknown"
    if ctx.get("unavailable"):
        return "unavailable"
    return None if handoff == "recheck" else "blocked"


def finish(*, attempt_id=None, not_sent=False):
    ctx = current.get()
    if not ctx or ctx["mode"] == "verify":
        return None
    blocked, rejected, delay = evidence(ctx.get("diagnostic", {}))
    server_delay = max(ctx.get("retry_after", 0), delay)
    phase = _interruption(ctx, attempt_id=attempt_id, not_sent=not_sent, blocked=blocked,
                          rejected=rejected, delay=server_delay)
    if not phase:
        return None
    if blocked:
        ctx["pinned"] = True
    fields = {}
    if not_sent:
        fields["intent"] = False
    delay = max(3600, server_delay) if phase in ("rejected", "cooldown") else server_delay
    if phase in RETRY:
        try:
            fields["server_due"] = (now() + timedelta(seconds=server_delay)).isoformat() if server_delay else None
        except OverflowError:
            phase = "blocked"
    if remember(phase, delay, attempt_id=attempt_id, all_rejected=phase == "rejected", **fields):
        return {"status": ctx["phase"]}
    return {"skipped": "recovery superseded"}


def notify_result(ctx):
    from . import notify
    if ctx.get("alert") and ctx["alert"] != "idle":
        notify.send("todo", ctx.get("alert_message") or MESSAGES[ctx["alert"]], ref=f"application:{ctx['app_id']}",
                    path="/applications/" + str(ctx["app_id"]))


def interrupted(s, app, task):
    row = s.get(Recovery, app.id)
    if not row or phase_of(row) != "running" or row.state["owner"] != task.id:
        return False
    if row.state.get("intent"):
        transition(s, app, row, "unknown")
    else:
        # cut off by a restart before anything was pressed: taken up again after a while by itself
        transition(s, app, row, "network", 900)
    task.status = "failed"
    return True


def queued(s, app):
    row = s.get(Recovery, app.id)
    if row and phase_of(row) == "retry":
        for t in s.query(Task).filter_by(kind="apply", ref=f"job:{app.job_id}", status="queued"):
            if t.payload.get("_recovery") == row.generation:
                return t.id
    return None
