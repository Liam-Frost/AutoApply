"""The application agent in the program: a task of the queue, and what its run leaves in the database.

``run.py`` is one run of the agent on a page. This is what is around it in the program: which posting, in which
mode (the applicant's submit policy and whether they have approved a record), and what the run's outcome becomes -
a record to look at, questions for the applicant, a card that asks them to sign in, an application marked as sent
with its evidence, one whose outcome is not known.

The record is kept in the drafts table, in the shape the review page already shows: one row per question of the form
with what was entered and where it comes from. A draft made by the agent has no form structure behind it; its
``schema`` says only that (``extra.agent``).

    ready        -> a pending draft; the application waits for the applicant's approval ("draft_ready")
    questions    -> the same draft with the questions open ("needs_input") and one card
    sign-in      -> a card that opens the sign-in window; the task waits for it
    submitted    -> the application is sent, with the confirmation as evidence
    cannot       -> a card that says why
    no report    -> see ``_without_report``: the allowance of the model, this application's budget, the same place
                    again, or - when the run had said it was about to send - an outcome that is not known
"""
from __future__ import annotations

from ..say import say as T

import json
import logging
import re
from contextvars import ContextVar
from sqlalchemy import text
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .. import config, db, lifecycle, messages, notify, verification_recovery as recovery
from ..models import SENT, UNKNOWN, Application, Draft, Job, Task, now
from . import brief, run

log = logging.getLogger("autoapply.agent")

SURE = {"yes": "high", "fairly": "medium", "no": "low"}
MODE_OF_POLICY = {"hand_over": "hand_over", "approve": "prepare", "auto": "auto"}



def folder_of(application_id: int) -> Path:
    return config.DATA / "agent" / f"app_{int(application_id)}"      # (a number, whatever was passed: never a piece of a path)


def journal(application_id: int, limit: int = 200) -> list[dict[str, Any]]:
    """What the agent did on this application, for the applicant to read: each run, the lines it wrote down itself,
    what it asked, how it ended - and how many actions each run took (the actions themselves stay in the file)."""
    p = folder_of(application_id) / "journal.jsonl"
    if not p.exists():
        return []
    out: list[dict[str, Any]] = []
    calls = heard = 0
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        kind = e.get("kind")
        if kind == "tool":
            calls += 1
            continue
        if kind == "run":
            calls = 0
            out.append({"at": e.get("at"), "kind": "run", "text": str(e.get("mode") or "")})
        elif kind == "log":
            out.append({"at": e.get("at"), "kind": "log", "text": str(e.get("text") or "")})
        elif kind == "ask":
            out.append({"at": e.get("at"), "kind": "ask", "text": str(e.get("question") or "")})
        elif kind == "said":
            heard += 1
            out.append({"at": e.get("at"), "kind": "said", "text": str(e.get("text") or "")})
        elif kind == "note":
            out.append({"at": e.get("at"), "kind": "note", "text": str(e.get("text") or "")})
        elif kind == "sending":
            out.append({"at": e.get("at"), "kind": "sending", "text": str(e.get("button") or "")})
        elif kind == "needs_applicant":
            out.append({"at": e.get("at"), "kind": "waits", "text": str(e.get("why") or "")})
        elif kind == "report":
            out.append({"at": e.get("at"), "kind": "report", "text": str(e.get("summary") or ""), "outcome": e.get("outcome"), "calls": calls})
        elif kind == "ended":
            out.append({"at": e.get("at"), "kind": "ended", "text": str(e.get("why") or ""), "calls": calls})
    try:      # what the applicant has said and the run has not come to yet (it hears it with its next action)
        said = [json.loads(ln) for ln in (folder_of(application_id) / run.SAID).read_text(encoding="utf-8").splitlines() if ln.strip()]
    except (OSError, ValueError):
        said = []
    out += [{"at": w.get("at"), "kind": "said_waiting", "text": str(w.get("text") or "")} for w in said[heard:]]
    return out[-limit:]


def stop(application_id: int) -> None:
    """The applicant says: stop. The run that is working this application ends before its next action; nothing is
    started again for it until they say so."""
    folder = folder_of(application_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / run.STOP).write_text("stop", encoding="utf-8")


def say(application_id: int, text: str) -> None:
    """The applicant says something to the agent that is working this application. The run hears it with the answer to
    its next action; it is kept with what they said when they asked for the application, for every run after."""
    folder = folder_of(application_id)
    _instructions(folder, text)
    run.say(folder, text)


def being_worked(job_id: int) -> int:
    """The task of the run that is working this posting's application this moment (0: none is)."""

    with db.session() as s:
        t = s.query(Task).filter_by(kind="apply", ref=f"job:{job_id}", status="running").first()
        return t.id if t is not None else 0


def expected(job_id: int) -> bool:
    """Is a run for this posting's application waiting in the queue (so that one may begin any moment)?"""
    with db.session() as s:
        return s.query(Task).filter_by(kind="apply", ref=f"job:{job_id}", status="queued").count() > 0


def spent(application_id: int) -> dict[str, Any]:
    """What this application has used of its budget, over all its runs."""
    used = _spent_so_far(folder_of(application_id))
    total = _limits(used)
    return {"steps": int(used["steps"]), "minutes": round(used["seconds"] / 60, 1), "runs": int(used.get("runs") or 0),
            "of_steps": int(total["steps"]), "of_minutes": round(total["seconds"] / 60)}


# --- what a run is given ---------------------------------------------------------------------------------------------
def policy(company: str = "") -> str:
    """How applications are sent, as the applicant has set it: auto | approve | hand_over. An employer they named as
    one whose applications they send themselves is theirs whatever the general setting says."""
    from .. import consents
    p = consents.current("web")["choice"]
    if any(c.strip().casefold() in (company or "").casefold() for c in (db.get_setting("policy.manual_companies") or []) if c and c.strip()):
        return "hand_over"
    return p if p in MODE_OF_POLICY else "approve"


def policy_from_before() -> str | None:
    """For an installation from before there was one setting: what its settings came to. None for a new one.
    (Sending without being asked is not something an update switches on: an installation that asked for an approval
    of every draft still does.)"""
    from ..models import Setting

    with db.session() as s:
        if s.get(Setting, "submit.policy") is not None:
            return None
        old = {k: (json.loads(r.value) if (r := s.get(Setting, k)) is not None else None) for k in ("policy.default", "auto_approve.enabled", "onboarding.done")}
        used = old["onboarding.done"] or s.query(Application).count() > 0
    if old["policy.default"] == "manual":
        return "hand_over"
    if old["auto_approve.enabled"]:
        return "auto"
    return "approve" if (used or old["policy.default"]) else None


def mode_for(app_status: str, draft: Draft | None, company: str = "") -> str:
    from . import approval
    if app_status == UNKNOWN or (draft is not None and approval.pressed(draft)):
        return "verify"
    if draft is not None and draft.review_status == "approved":
        # their approval is of the record; who presses the last button stays as they set it
        return "hand_over" if policy(company) == "hand_over" else "send"
    # (a record that waits for an approval is prepared again only when the applicant approves records: in "auto" the
    # agent finishes it and sends it - an earlier draft having been reviewed does not make every later one wait)
    return MODE_OF_POLICY[policy(company)]


def record_of(draft: Draft | None) -> dict[str, Any] | None:
    """A draft as the record the agent reads: what each question holds, and where that comes from."""
    if draft is None:
        return None
    rows = [a for a in draft.answers or [] if a.get("value") not in ("", None, [])]
    return {"answers": [{"question": a.get("label", ""), "entered": a.get("value"), "from": a.get("basis", "")} for a in rows if a.get("type") != "file"],
            "files": [{"field": m.get("slot") or m.get("label") or "", "file": m.get("name") or ""} for m in draft.materials or []],
            "notes": list(draft.notes or [])[:12], "approved_by_the_applicant": draft.review_status == "approved"}


CLEARED = "(the applicant emptied this: leave it empty on the form, and clear it if the site still holds something)"


def answers_of(draft: Draft | None) -> dict[str, str]:
    """What the applicant themselves said in the record: the questions they answered, the values they changed, the
    questions they said are not to be answered."""
    from ..drafts import NOT_TO_ANSWER

    if draft is None:
        return {}
    open_ = {u.get("id") for u in draft.unresolved or []}
    said = {}
    for a in draft.answers or []:
        if a.get("dropped"):
            said[str(a.get("label", ""))] = NOT_TO_ANSWER
        elif a.get("basis") == "edited by user" and a.get("value") not in ("", None, []):
            said[str(a.get("label", ""))] = _shown(a.get("value"))
        elif a.get("basis") == "edited by user" and a.get("id") not in open_:      # they emptied an entry: that is their answer, not a question left open
            said[str(a.get("label", ""))] = CLEARED
    for n, c in enumerate(draft.comments or [], 1):      # what they wrote about the record as a whole
        if str(c.comment or "").strip():
            said[f"(the applicant's note {n} on this application)"] = str(c.comment)[:1500]
    return said


def _shown(v: Any) -> str:
    return "; ".join(map(str, v)) if isinstance(v, list) else str(v)


# --- one application, once ---------------------------------------------------------------------------------------------
_initial_draft = ContextVar("initial_draft", default=None)


class DraftChanged(Exception):
    """A running task no longer owns the record it read."""


def submission_question(question):
    """Is this the agent asking whether it may send now? That alone is the program's to answer (the approval). A
    question that only mentions approving, authorizing, a résumé or an application is the form's own - "Do you
    authorize us to keep your résumé on file?" is a consent the applicant gives, and a wider pattern used to drop it."""
    question = " ".join(str(question).split())
    return re.fullmatch(r"(?:[\w .&-]{1,60}[：:]\s*)?(?:申请表(?:和遮盖版成绩单)?都?已准备好[，,]\s*)?"
                        r"(?:现在可以提交吗|现在是否可以提交|是否同意现在提交|(?:can|may|should) I submit (?:the application )?now)[?？]?",
                        question.strip(), re.I) is not None


def _draft_token(app):
    latest = app.drafts[-1] if app.drafts else None
    return (app.id, latest.id, latest.review_status) if latest else (app.id, None, None)


def work(job_id: int, *, task_id: int | None = None, instructions: str = "", page: Any = None) -> dict[str, Any]:
    token = _initial_draft.set(None)
    ctx = {}
    previous = recovery.current.set(ctx)
    failed = False
    try:
        return _work(job_id, task_id=task_id, instructions=instructions, page=page)
    except DraftChanged:
        return {"skipped": "the applicant changed the draft while the task was running"}
    except Exception:
        failed = True
        raise
    finally:
        try:
            if ctx.get("phase") in ("running", "handoff"):
                # A recovery run that failed on its way (a browser that would not start, a model that did not answer)
                # is tried again after a while, as a network failure is - not left paused for the applicant.
                recovery.remember("unknown" if ctx.get("intent") or ctx.get("exposed") else "network" if failed else "paused")
        finally:
            _initial_draft.reset(token)
            recovery.current.reset(previous)
            recovery.notify_result(ctx)


def _unconfirmed_attempt(app_id: int, attempt_id: int, title: str) -> dict:
    """A missing or mismatched web receipt cannot disprove an independent confirmation."""
    from .. import delivery_review

    with db.session() as session:
        delivery_review.writer(session)
        app = session.get(Application, app_id)
        if app.status in SENT:
            delivery_review.finish(session, attempt_id, "sent", "already_confirmed")
            return {"already_applied": True}
        delivery_review.finish(session, attempt_id, "unknown")
        lifecycle.move(app, UNKNOWN, source="run")
    lifecycle.outcome_unknown(app_id, title, T("server.agent.work.theAgentWasAbout"))
    return {"status": UNKNOWN}


def _told_not_sent(result: run.Result) -> bool:
    """Did the agent report, after it said it was sending, what shows that nothing went out?"""
    return recovery.reported_unsent(result.outcome, result.record or {})


def _press_closed(app_id: int, attempt_id: int, why: str) -> None:
    """Close a web attempt whose press is accounted for: the approval stands for the next try."""
    from .. import delivery_review

    with db.session() as s:
        delivery_review.writer(s)
        attempt = s.get(delivery_review.DeliveryAttempt, attempt_id)
        if attempt is not None and attempt.state in ("sending", "unknown"):
            delivery_review.finish(s, attempt_id, "not_sent", why)


def _press_unanswered(app_id: int, job_id: int, title: str, attempt_id: int | None, folder: Path, rec: dict,
                      task_payload: dict | None, *, steps: int = 0) -> dict[str, Any]:
    """Return an unanswered form to the agent with backoff. Only mail needs duplicate protection."""
    from .. import delivery_review, tasks
    from . import approval

    if _by_mail(job_id):
        if attempt_id:
            return _unconfirmed_attempt(app_id, attempt_id, title)
        lifecycle.outcome_unknown(app_id, title, T("server.agent.work.theAgentWasAbout"))
        if not (task_payload or {}).get("single_run"):
            tasks.enqueue_later("apply", ref=f"job:{job_id}", payload={**(task_payload or {}), "job_id": job_id}, minutes=3, priority=30)
        return {"status": UNKNOWN, "steps": steps}
    ctx = recovery.current.get()
    if ctx and ctx.get("phase") in ("running", "handoff"):
        if not recovery.remember("idle", intent=False):
            return {"skipped": "recovery superseded"}
    single = bool((task_payload or {}).get("single_run"))
    delay = min(60, 3 * _unanswered(folder, add=1))
    server_delay = max(recovery.evidence(ctx.get("diagnostic", {}))[2], ctx.get("retry_after", 0)) if ctx else 0
    with db.session() as s:
        delivery_review.writer(s)
        app = s.get(Application, app_id)
        if app.status in SENT:
            if attempt_id:
                delivery_review.finish(s, attempt_id, "sent", "already_confirmed")
            return {"already_applied": True}
        if attempt_id:
            delivery_review.finish(s, attempt_id, "not_sent", "no_answer")
        latest = app.drafts[-1] if app.drafts else None
        # (the attempt is closed as not sent: the approval stands for the next try)
        # (a one-off run is tried once: it ends here, and the approval stays for when the applicant starts it again)
        lifecycle.move(app, "failed" if single else "approved" if latest is not None and latest.review_status == "approved" else "draft_ready",
                       source="run", not_sent=True, note=T("server.agent.work.thePressGotNo"))
        app.last_event = str(rec.get("summary") or T("server.agent.work.thePressGotNo"))[:500]
        if server_delay or recovery.site_blocked(ctx):
            recovery.wait_for_site(s, app, max(delay * 60, server_delay), server_delay)
            return {"status": "pressed_no_answer", "steps": steps}
    if single:
        notify.add_todo("failed", T("server.agent.work.couldNotBeDone", p0=title), body=T("server.agent.work.thePressGotNo"),
                        ref=f"application:{app_id}", payload={"application_id": app_id, "job_id": job_id})
        return {"status": "pressed_no_answer", "steps": steps}
    payload = {k: v for k, v in (task_payload or {}).items() if k != "_recovery"}
    tasks.enqueue_later("apply", ref=f"job:{job_id}", payload={**payload, "job_id": job_id, "after": "a press that got no answer"},
                        minutes=delay, priority=30)
    return {"status": "pressed_no_answer", "steps": steps}


def _open_application(stack, site, url, ctx, *, background, background_only):
    """The agent's browser choice survives the wait. Only a startup failure tries another engine."""
    from .. import browser, browser_policy

    first = ctx.get("next_browser") or ("nodriver" if ctx.get("pinned") else browser_policy.select(site, url).backend)
    backends = [first]
    if first == "nodriver":
        backends.append("playwright")
    elif db.get_setting("browser.nodriver_enabled"):
        backends.append("nodriver")
    for index, backend in enumerate(backends):
        try:
            with browser_policy.task_backend(backend):
                page = stack.enter_context(browser.open_page(
                    site, headless=background, url=url, native_profile_only=bool(ctx.get("pinned")),
                    **({"background_only": True} if background_only else {})))
        except Exception as exc:
            log.warning("Browser startup failed (%s, %s)", backend, type(exc).__name__)
            continue
        if index:
            ctx["pinned"] = False
        ctx["backend"] = browser.in_use()[0] or backend
        return page
    ctx["network"] = True
    return None


def _work(job_id: int, *, task_id: int | None, instructions: str, page: Any) -> dict[str, Any]:
    """Run the agent on the application for this posting, and settle what came of it. Returns the task's result.
    ``instructions``: what the applicant said when they asked for this application; kept for every run of it."""
    import contextlib

    from .. import browser, consents, delivery_review, material_inputs
    from . import site_wait

    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        job = s.get(Job, job_id)
        if job is None or not job.apply_url:
            return {"skipped": "the posting is gone or has no address to apply at"}
        app = job.application
        if app and app.status in SENT:
            return {"already_applied": True}
        if app is None:
            app = Application(job_id=job.id, status="recon", channel=job.channel)
            s.add(app)
            s.flush()
        from .. import tasks as _tasks

        if app.status == "withdrawn" and not _tasks.running_by_hand():
            # They decided not to apply. An application they ask for themselves takes it up again; the program does
            # not - not a task that was still in the queue when they decided.
            return {"skipped": "the applicant is not applying for this one"}
        draft = app.drafts[-1] if app.drafts else None
        task = s.get(Task, task_id) if task_id else None
        expected = (task.payload or {}).get("approved_draft") if task else None
        if expected and (not draft or draft.id != expected or draft.review_status != "approved"):
            return {"skipped": "the approved version is no longer current"}
        _initial_draft.set(_draft_token(app))
        task_payload = task.payload if task else {}
        mode = mode_for(app.status, draft, job.company)
        approved = None
        entry = (job.apply_url, job.channel)
        input_id = task_payload.get("input_id")
        restored_id = task_payload.get("restore_files") if not input_id else None
        if task_payload.get("verified_manifest_id") and mode != "verify":
            mode = "prepare"
        elif (task_payload.get("review_only") or task_payload.get("continuation")) and mode != "verify":
            prior = delivery_review.latest(s, draft) if draft else None
            if not prior or prior.id != task_payload.get("manifest_id") or draft.review_status != "pending":
                return {"skipped": "version_changed"}
            if task_payload.get("review_only"):
                mode = "prepare"
        elif task_payload.get("manifest_id") and mode not in ("verify", "send", "hand_over"):
            return {"skipped": "approval_required"}
        if mode in ("auto", "send") and (task_payload.get("consent_ids") or {}).get("web") == -1:
            mode = "hand_over"
        # (whether this run may send is the applicant's choice as it stands now - mode_for read it: a revision of the
        # setting that left the choice where it was takes nothing back)
        if mode == "send" or mode == "hand_over" and task_payload.get("manifest_id") and not task_payload.get("continuation"):
            if not draft:
                return {"skipped": "approval_required"}
            try:
                approved = delivery_review.require_approved(s, draft, task_payload.get("manifest_id"))
                allowed_files = delivery_review.files(s, approved)
                if job.career_pending == "target":
                    job.career_pending = None      # approved again for the address the source gives now
            except delivery_review.Conflict as exc:
                if task_payload.get("manifest_id"):
                    return {"skipped": exc.reason}
                approved, mode = None, "prepare"
        if mode != "verify":
            material_inputs.check_task(s)
            if input_id:
                from ..models import MaterialInput

                problems = delivery_review.plan_problems(s, job, s.get(MaterialInput, input_id))
                if problems:
                    return {"skipped": problems[0]}
        from .. import supplements
        # Documents the posting asks for never hold the run back: the agent uploads what the library has (one file of
        # the kind: that one; several: the best match, the newest when equal) and asks only for what is not there.
        try:
            selected = supplements.runtime(s, app, task_id, mode)
        except delivery_review.Conflict as exc:
            return {"skipped": exc.reason}
        asked_documents = supplements.posting_items(job) if mode != "verify" else []
        restored_files = None
        if restored_id and not approved and mode != "verify" and not selected:
            # (uploads an earlier run made for this application, verified again from their snapshots: added to what
            # the agent has, under their names - the run goes on as its mode says)
            from ..application_continuity import restored_attachments
            restored_files = restored_attachments(s, draft, restored_id)
        if not recovery.claim(s, app, task, mode):
            return {"skipped": "recovery is not due or has been superseded"}
        ctx = recovery.current.get()
        email_delivery = job.channel == "email" and mode != "verify"
        if email_delivery:
            instructions = ("This posting is applied to by e-mail: write the mail and hand it over with email_application (see the manual). " + instructions)
        record, answers = record_of(draft), {}
        for earlier in app.drafts:      # what the applicant said on any version of the record stands, the latest word last
            answers.update(answers_of(earlier))
        base = ((draft.schema or {}).get("extra") or {}).get("resume") == "base" if draft is not None else False
        if mode != "verify":
            lifecycle.move(app, "executing" if mode == "send" else "recon", source="run")
        app_id, title, channel = app.id, f"{job.company} · {job.title}", job.channel or ""
        about_job = {"id": job.id, "score": job.score, "portal": job.channel == "PD Portal" or job.ats == "pdportal"}
        from ..mail import _posting_number
        posting_number = _posting_number(job) or job.source_id
        posting = brief.Posting(company=job.company, title=job.title, url=job.apply_url, text=job.jd_text or job.summary or "", deadline=job.deadline or "",
                                extra=" · ".join(x for x in (f"Term: {job.term} {job.months}".strip() if (job.term or job.months) else "", f"Place: {job.location or job.work_type}" if (job.location or job.work_type) else "",
                                                             f"Documents asked for: {job.docs_required}" if job.docs_required else "",
                                                             f"Found on {job.source} as posting {posting_number}" if posting_number and (job.channel or job.ats) else "",
                                                             f"How it is applied for: {job.channel}" if job.channel else "") if x))
    folder, site = folder_of(app_id), brief.site_key(posting.url)
    # Clear the previous run's marker before starting any browser, not after
    # the probe or while the applicant is waiting for a browser to open.
    (folder / run.STOP).unlink(missing_ok=True)
    ctx["prior"] = mode == "verify" or recovery.history(folder, ctx.get("settled")) or bool(draft and draft.schema.get("prior_submission"))
    if mode in ("send", "auto") and not email_delivery and (ctx["prior"] or task_payload.get("after")):
        instructions += (" Check the site and mail for an earlier receipt for this exact job. If none, complete the web application. "
                         "A prior press or emailed code does not prove receipt. Continue through the form and confirm as needed.")
    from .. import tasks

    instructions_on_file = _instructions(folder, instructions)
    heard = run.said_so_far(folder)      # (counted before their words are read for the brief: one said in between is heard twice, never missed)
    for n, said in enumerate(instructions_on_file, 1):
        answers[f"(what the applicant said about this application, {n})"] = said

    if tasks.asked_now():      # the applicant asked for it: what counted "the same place again" starts anew
        (folder / "places.json").unlink(missing_ok=True)
        (folder / "unanswered.json").unlink(missing_ok=True)
    left = _left(folder)
    if (left["steps"] < 20 or left["seconds"] < 120) and tasks.asked_now():
        # The applicant pressed to go on: that is the word that grants another round. A press of "continue" on an
        # application whose budget was spent started a run that ended at once on the same budget - four seconds, and
        # the card was back.
        grant(app_id, f"by-hand:{tasks.request_task_id() or task_id}")
        left = _left(folder)
    if ctx.get("probe_url") and not email_delivery and page is None:
        # A user resume can grant a round once. The checks it schedules cannot
        # grant or spend a round, prepare materials or call the model.
        with contextlib.ExitStack() as stack:
            # Keep ordinary Chrome in its normal background mode. Forcing a
            # headless engine here would check a different browser from the run.
            probe = _open_application(stack, site, posting.url, ctx, background=True, background_only=False)
            ready = probe is not None and site_wait.check(probe, ctx["probe_url"])
        if (folder / run.STOP).exists():
            (folder / run.STOP).unlink(missing_ok=True)
            ctx["single_run"] = True
            if ready:
                recovery.remember("paused")
                return {"status": "paused"}
        if not ready:
            return recovery.finish()
        ctx.pop("probe_url")
    if left["steps"] < 20 or left["seconds"] < 120:
        # The site is available again. Only the actual budget needs attention.
        if ctx.get("claimed") is not None and not recovery.remember("idle", intent=False):
            return {"skipped": "recovery superseded"}
        return _budget_used(app_id, title, folder)
    # Every run that fills the form has the applicant's résumé and documents - an approved one and one whose files
    # were restored too. (An approved run that had none rewrote a list of 66 skills from memory as 25.)
    applicant = brief.applicant_on_file(channel, job_id=job_id,
                                        input_id=input_id if mode != "verify" else None,
                                        include_documents=mode != "verify")
    if mode == "verify":
        applicant.files, applicant.file_notes = {}, {}
    else:
        _resume_choice(job_id, channel, folder)
        _own_letter(applicant, job_id, input_id)
    if approved:
        for name, path in allowed_files.items():
            applicant.files[name] = path
            applicant.file_notes[name] = "Approved by the applicant for this application: upload it under this name."
    elif restored_files:
        for name, path in restored_files.items():
            applicant.files[name] = path
            applicant.file_notes[name] = "Uploaded by an earlier run of this application and verified again: use it where it fits."
    if input_id and mode != "verify":
        answers["(the résumé for this application)"] = "Use the selection made for this application."
    elif mode != "verify":
        # (a résumé rewritten for this posting is looked at first only in the run that writes it: run.tailor_resume)
        told = _resume(applicant, about_job, base)
        if told:
            answers["(the résumé for this application)"] = told
    if mode != "verify":
        told = _documents_asked(asked_documents, applicant, folder)
        if told:
            answers["(documents the posting asks for)"] = told
    if mode != "verify":
        from .pdf_redaction import restored

        for name, (path, scope) in restored(folder, applicant.files).items():
            applicant.files[name] = path
            applicant.file_notes[name] = f"Verified image PDF for this application. Removed: {scope}."
        if not input_id:
            for name, (path, note) in run.made_files(folder, applicant.files).items():
                applicant.files.setdefault(name, path)
                applicant.file_notes.setdefault(name, note)
    if selected:
        with db.session() as session:
            supplements.supply(session, session.get(Application, app_id), selected, applicant, answers)
    if record:
        record["files"] = [f for f in record["files"] if f["file"] in applicant.files]
    checkpoint = None
    if task_id is not None:
        with db.session() as session:
            generation = session.get(Task, task_id).attempts
        checkpoint = lambda tool: tasks.checkpoint(task_id, generation, {"tool": tool, "application_id": app_id,
                                                                          "job_id": job_id, "mode": mode,
                                                                          "draft_id": draft.id if draft else None})
    began = now()
    changed = bool(task_payload.get("_changed_browser") or ctx.get("next_browser"))

    def card(kind: str, why: str, more: dict[str, Any]) -> int:      # the agent waits for the applicant: a code, a confirmation
        head = {"code": T("server.agent.work.pleaseEnterTheCode", p0=title), "confirm": T("server.agent.work.waitingForYourConfirmation", p0=title)}[kind]
        return notify.add_todo(kind, head, body=why, ref=f"application:{app_id}:{kind}", payload={"application_id": app_id, "job_id": job_id, **more})

    def mail_out(to: str, cc: str, subject: str, body: str, files: dict[str, str]) -> dict[str, Any]:
        """The application's e-mail, on record - and sent, when the applicant has set that mails go by themselves and
        this run is one that may send."""
        from .. import mail as _mail
        from .. import consents, outbox

        oid = outbox.compose(app_id, kind="application", to=to, cc=cc, subject=subject, body=body, attachments=[{"name": n, "path": p} for n, p in files.items()],
                             title=T("server.agent.work.theEMailIs", p0=title))
        if mode not in ("auto", "send"):
            return {"id": oid, "sent": False, "why": "this run prepares and does not send"}
        if outbox.policy() != "auto" or policy(posting.company) == "hand_over":
            return {"id": oid, "sent": False, "why": "they have set that they look at a mail before it goes"}
        if not _mail.can_send():
            return {"id": oid, "sent": False, "why": "the program has not been allowed to send from their mailbox yet"}
        try:
            outbox.send(oid, by="auto")
        except Exception as e:  # noqa: BLE001 - the mail is on record: the applicant can send it
            return {"id": oid, "sent": False, "why": f"sending did not work: {type(e).__name__}"}
        return {"id": oid, "sent": True}

    def handed() -> None:       # the window is the applicant's: they are told, on a card and on their phone
        notify.add_todo("submit", T("server.agent.work.lookItOverAnd", p0=title), ref=f"application:{app_id}", payload={"application_id": app_id, "job_id": job_id},
                        body=T("server.agent.work.theAgentHasFilled"))

    # (the window: the applicant's when the last press is theirs; otherwise hidden, or shown while the agent works if they set so)
    # ... or because the last run stopped at something the applicant has to do in the window (a CAPTCHA)
    wanted = (folder / run.WINDOW).exists() and not ctx.get("pinned")
    kept = page is not None      # (the window of the run before this one, kept open for the approval: it goes on in it)
    attempt_id = None
    sending_desk = None

    def check_access():
        if mode == "verify":
            return
        if task_payload.get("auto_prepare") and not consents.still_valid(task_payload, "prepare"):
            raise delivery_review.Conflict("consent_changed")
        if mode == "auto" and policy(posting.company) != "auto":
            raise delivery_review.Conflict("consent_changed")
        with db.session() as session:
            active = session.get(Application, app_id)
            # (the posting's text being read again - its description, deadline, place - does not stop a run; the
            # address it is applied at changing, or the posting closing, does)
            if not active or lifecycle.closed_to_work(active) or (active.job.apply_url, active.job.channel) != entry:
                raise delivery_review.Conflict("posting_changed")
            material_inputs.check_task(session)
            if restored_files:
                restored_attachments(session, session.get(Draft, draft.id), restored_id)
            if attempt_id:
                delivery_review.verify_attempt(session, attempt_id)
            elif approved:
                delivery_review.require_approved(session, session.get(Draft, draft.id), approved.id)

    def before_send(desk):
        nonlocal attempt_id, sending_desk
        if attempt_id or mode not in ("auto", "send") or email_delivery:
            raise delivery_review.Conflict("approval_required")
        check_access()
        manifest = approved
        if not manifest:
            with db.session() as session:
                delivery_review.writer(session)
                material_inputs.check_task(session)
                manifest = delivery_review.auto_manifest(session, app_id, desk.reported, desk.hands.files)
        attempt_id = delivery_review.start_web(app_id, manifest.id, uploaded=desk.hands.uploaded,
                                               preflight=desk.hands.page, notes=getattr(desk, "send_notes", None))
        sending_desk = desk

    check_access()
    # A pinned check runs in a real background Chrome. A manual Playwright run still needs a window.
    pinned = bool(ctx.get("pinned"))
    background = (pinned and ctx.get("scheduled")) or (mode != "hand_over" and not wanted and not db.get_setting("agent.show_window"))
    # A one-run window preference was copied to recovery payloads by older workers.
    background_only = bool(task_payload.get("background_only") and not task_payload.get("_recovery"))
    background = background or background_only
    from ..errors import SiteDown
    with contextlib.ExitStack() as stack:
        if not kept:
            page = _open_application(stack, site, posting.url, ctx, background=background, background_only=background_only)
            if (folder / run.STOP).exists() and ctx.get("claimed") is not None:
                recovery.remember("paused")
                return {"status": "paused"}
            if page is None:
                return recovery.finish() or {"skipped": "browser unavailable"}
            (folder / run.WINDOW).unlink(missing_ok=True)
        if background_only:
            page.context._background_only = True
        used = browser.in_use()[0] or ctx.get("backend")
        ctx["backend"] = used
        try:
            with run.guards(manifest_id=approved.id if approved else None, before_send=before_send, check_access=check_access):
                result = run.apply(page, posting, applicant, folder, mode=mode, answers=answers or None, job_id=job_id, record=record, budget=left, on_hand=handed, heard=heard, on_checkpoint=checkpoint, email_delivery=email_delivery,
                                   card=card, changed_browser=changed, mail_out=mail_out)
        except Exception as exc:
            if not attempt_id:
                if isinstance(exc, SiteDown) and ctx.get("network") and mode != "verify":
                    return recovery.finish()
                raise
            # After a reservation the attempt owns the retry. Propagating the error as well
            # would let the generic queue retry compete with the site's recovery schedule.
            log.warning("Interrupted web attempt %s (%s)", attempt_id, type(exc).__name__)
            result = run.Result(stopped=type(exc).__name__)
            budget = getattr(sending_desk, "budget", None)
            if budget:
                result.usage = budget.summary()
                result.seconds = min(budget.seconds, max(0, result.usage["seconds"] - sending_desk.human_seconds))
        if (folder / run.STOP).exists() and result.outcome in ("", "needs_you"):
            # The applicant's stop, also when it came while the run was waiting for them (a code, a confirmation):
            # the wait ends, the agent is told the run is over and reports "needs you" or nothing - and that used
            # to be read as a run that goes on, so the application was put in the queue again.
            result.stopped, result.outcome = "stopped", ""
        # A model error can also return a partial result without the tool calls already made.
        if sending_desk and getattr(sending_desk, "budget", None):
            result.steps = max(result.steps, sending_desk.budget.used)
        # A reachable posting may still redirect to an unavailable form. Do
        # not spend the application budget rediscovering the same site wait.
        # A real delivery attempt always counts, including a rejected press.
        waiting = (recovery.site_blocked(ctx) and not attempt_id and mode != "verify" and not email_delivery
                   and result.outcome not in ("gone", "submitted") and result.stopped != "stopped"
                   and not (result.outcome == "needs_you" and _told_not_sent(result)))
        if not waiting:
            _spent(folder, result, attempted=bool(attempt_id))
        if attempt_id:
            conf = (result.record or {}).get("confirmation") or {}
            confirmed = result.outcome == "submitted" and all(str(conf.get(k) or "").strip() for k in ("url", "words", "ties_to_posting"))
            halted = result.stopped == "stopped" and not result.outcome
            if not confirmed and (halted or _told_not_sent(result)):
                # What the agent read after the press is its report like any other: the site refused the form (the
                # posting closed, a limit, a sign-in, one more required question), and it says what shows that nothing
                # went out. So is the applicant's stop. The attempt is closed and the report settled - it used to be
                # thrown away for "a press that got no answer", and the form pressed again until the budget ran out.
                _press_closed(app_id, attempt_id, "stopped" if halted else "agent_report")
                attempt_id = None
            elif not confirmed:
                interrupted = recovery.finish(attempt_id=attempt_id)
                if interrupted:
                    return interrupted
                return _press_unanswered(app_id, job_id, title, attempt_id, folder, result.record or {}, task_payload,
                                         steps=result.steps)
        if changed and not waiting and not ctx.get("pinned") and not recovery.evidence(ctx.get("diagnostic", {}))[0] and result.outcome not in ("other_browser", "cannot", "gone"):
            # The other browser was refused and this one was not: the site's work moves to this browser - before its
            # sign-in is saved, so that what was signed in to here is kept (and not held back as "the other browser's").
            # Whatever else this run came to: one that was cut off (the model's service failed, its time ran out)
            # after filling the form here used not to count, and the next run began in the refused browser again.
            from .. import browser_policy

            browser_policy.remember(site, used)
        try:      # what the agent signed in to, or registered, is there for the next run on this site
            if not pinned and not ctx.get("pinned"):
                browser.save_state(site, page.context)
        except Exception as e:  # noqa: BLE001 - the window is gone (the applicant closed it): the run's outcome stands
            log.info("the session of %s was not kept after the run (%s)", site, type(e).__name__)
        if result.outcome != "submitted" and not _was_sending(folder, began):
            with db.session() as session:
                if _draft_token(session.get(Application, app_id)) != _initial_draft.get():
                    raise DraftChanged
        settled = _after(app_id, job_id, title, site, mode, result, folder, began,
                         changed, used, attempt_id, task_payload)
        if _same_form(app_id):
            return {"status": "same_posting", "steps": result.steps}
        if not kept and not task_payload.get("single_run") and task_id is not None and mode == "prepare" and result.outcome == "ready" and settled.get("status") == "ready":
            # The record waits for the applicant's approval. The window stays open a while: approved in that time, the
            # record is sent from where it is - no new browser, no way back to the form, no second look at every field.
            resumed = _keep_for_approval(task_id, app_id, int(settled.get("draft_id") or 0), page, folder)
            if resumed:
                active, approval_task = resumed
                with tasks.request_context(approval_task), material_inputs.running(active):
                    return work(job_id, task_id=task_id, page=page)
        return settled


def _after(app_id: int, job_id: int, title: str, site: str, mode: str, result: run.Result, folder: Path, began: Any,
           changed: bool, used: str, attempt_id: int | None = None, task_payload: dict | None = None) -> dict[str, Any]:
    """What follows from a run, once its window has done its part."""
    from .. import tasks

    task_payload = task_payload or {}
    notify.close_todos("submit", f"application:{app_id}")      # the window is done with: the card that pointed at it has nothing left to point at
    ctx = recovery.current.get()
    if ctx and result.outcome != "submitted":
        if result.stopped == "stopped":
            if ctx.get("generation"):
                recovery.remember("idle", intent=False)
            return _without_report(app_id, job_id, title, result, folder, payload=task_payload)
        # What the agent read on the page is its report here as well: the posting is closed, or it says what shows
        # that nothing went out. A verification met on the way does not make that an unknown outcome.
        told = _told_not_sent(result)
        # ... and so is "the applicant is needed, and nothing went out": a sign-in, a question only they can answer.
        # A verification that timed out or a wait the site asked for earlier in the run does not turn that into a
        # timed retry, which would meet the same wall without them and never show them the question.
        asks = told and result.outcome == "needs_you"
        interrupted = None if result.outcome == "gone" or asks else recovery.finish(not_sent=told)
        if interrupted:
            return interrupted
        if ctx.get("generation"):
            if not told and ctx.get("pinned") and (ctx.get("intent") or ctx.get("exposed")):
                recovery.remember("unknown")
                return {"status": UNKNOWN}
            if not recovery.remember("idle", intent=False):
                return {"skipped": "recovery superseded"}
            # This generation has been consumed. A follow-up is an ordinary task again.
            task_payload = {k: v for k, v in task_payload.items() if k != "_recovery"}
    for kind in ("code", "confirm"):      # (a card the run was still waiting on when it ended has nothing left to answer)
        notify.close_todos(kind, f"application:{app_id}:{kind}")
    if result.outcome == "other_browser" and task_payload.get("single_run"):
        result.outcome = "cannot"
        result.record = {"summary": str(T("server.agent.work.thisSiteNeedsYou"))}
    if result.outcome == "other_browser" and not _handoff_risk(folder):
        # the agent found this browser refused: the application is taken up again in the other one, now
        to = str(result.record.get("browser") or "")
        tasks.enqueue("apply", ref=f"job:{job_id}", payload={**task_payload, "job_id": job_id, "browser_backend": to, "_changed_browser": True}, priority=20, dedupe=False)
        return {"status": "other_browser", "browser": to}
    settled = settle(app_id, job_id, title, site, mode, result, folder, began=began, used_files=result.used_files,
                     attempt_id=attempt_id, task_payload=task_payload)
    if result.unheard and settled.get("draft_id") and not task_payload.get("single_run"):
        # Words received after the last action refer to the draft just published, never to an earlier approval.
        from .. import delivery_review
        with db.session() as s:
            delivery_review.writer(s)
            draft = s.get(Draft, settled["draft_id"])
            if draft.review_status == "pending":
                manifest = delivery_review.current(s, draft)
                payload = {**task_payload, "job_id": job_id, "said": now().isoformat(), "review_only": True,
                           "manifest_id": manifest.id, "read_manifest_id": manifest.id, "expected_revision": manifest.revision}
                payload.pop("approved_draft", None)
                tasks.enqueue("apply", ref=f"job:{job_id}", payload=payload, priority=20, session=s)
    return settled


def _keep_for_approval(task_id: int, app_id: int, draft_id: int, page: Any, folder: Path) -> tuple[Task, Task] | None:
    """Reuse the window for its own approval only. The approval owns the input versions and grants."""
    import threading
    import time

    from .. import browser, delivery_review, tasks

    minutes = float(db.get_setting("agent.keep_window_minutes") or 0)
    if minutes <= 0 or not draft_id:
        return None
    most = max(1, int(db.get_setting("agent.keep_window_most") or 3))
    while len(tasks.KEPT) >= most:      # the oldest one gives its place up
        oldest = next(iter(tasks.KEPT))
        tasks.KEPT.pop(oldest).set()
    done = threading.Event()
    tasks.KEPT[task_id] = done
    with open(folder / "journal.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": __import__("datetime").datetime.now().isoformat(timespec="seconds"), "kind": "log",
                            "text": T("server.agent.work.theRecordIsReady", p0=int(minutes))}, ensure_ascii=False) + "\n")
    until = time.monotonic() + minutes * 60
    try:
        while time.monotonic() < until and not done.is_set():
            if (folder / run.STOP).exists() or tasks.retiring() or db.get_setting("runtime.upgrade_requested") or db.get_setting("schedule.draining"):
                return None
            with db.session() as s:
                delivery_review.writer(s)
                d = s.get(Draft, draft_id)
                if d is None or d.review_status in ("rejected", "superseded", "closed"):
                    return None
                if d.review_status == "approved":
                    approval = delivery_review.latest(s, d)
                    active = s.get(Task, task_id)
                    if not approval or active.status != "running":
                        return None
                    queued = s.query(Task).filter_by(kind="apply", ref=active.ref, status="queued").all()
                    if len(queued) != 1:
                        return None
                    t = queued[0]
                    if (t.due_at is not None or t.payload.get("_recovery")
                            or t.payload.get("manifest_id") != approval.id or t.payload.get("review_only")
                            or t.payload.get("input_id") != active.payload.get("input_id")
                            or (t.payload.get("consent_ids") or {}).get("web") == -1
                            or policy(d.application.job.company) == "hand_over"):
                        return None
                    # The approval is a new request even when preparation was automatic. Only its first
                    # run gets that grant. A restart resumes the original execution as a continuation.
                    active.payload = {**t.payload, tasks.GOES_ON: True}
                    t.status, t.finished_at, t.result = "cancelled", now(), {"skipped": "sent from the window that was kept for the approval"}
                    return active, t
            try:
                browser.idle(page, 2)
            except Exception:  # noqa: BLE001 - the window is gone (the applicant closed it)
                return None
        return None
    finally:
        tasks.KEPT.pop(task_id, None)


def _instructions(folder: Path, new: str = "") -> list[str]:
    p = folder / "instructions.json"
    try:
        said = list(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        said = []
    new = " ".join(str(new or "").split())[:2000]
    if new and new not in said:
        said.append(new)
        folder.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(said, ensure_ascii=False), encoding="utf-8")
    return said


def _resume(applicant: brief.Applicant, job: dict[str, Any], base: bool) -> str:
    """What the run is told about a résumé rewritten for this posting. One that exists is among the files. Whether one
    is written is the agent's to decide (its tool ``tailor_resume``): what the applicant's settings say about it is
    said here, for it to weigh. ``base``: the applicant chose the résumé as uploaded for this application."""
    from .. import tailor

    if base:
        return "The applicant chose the résumé as uploaded for this application, not one rewritten for the posting: do not have one written."
    doc = tailor.existing(job["id"])
    if doc is not None:
        if doc["name"] not in applicant.files:      # (an approved copy under this name stays the one that goes)
            applicant.files[doc["name"]], applicant.file_notes[doc["name"]] = doc["path"], "résumé rewritten for this posting"
        return (f"A résumé was rewritten for this posting: the file {doc['name']!r}. Upload it wherever the form takes a résumé, in place of the general one "
                "(also where an earlier run uploaded the general one).")
    cfg = tailor.settings()
    mode = str(cfg.get("mode") or "off")
    if mode == "off" or tailor.base_doc() is None:
        return ""
    score = "not scored" if job.get("score") is None else f"{job['score']:g}"
    wish = (f"they have one written for postings scored {float(cfg.get('min_score') or 0):g} or more (this one: {score})" if cfg.get("auto", True)
            else "they have one written when they ask for it themselves")
    return ("No résumé has been rewritten for this posting. `tailor_resume` has one written from the applicant's own résumé (" + ("reordered and reworded" if mode == "rephrase" else "reordered, nothing reworded")
            + ", checked against the original). The applicant's setting: " + wish + "."
            + (" This application is made inside a portal, which sends the documents stored there: one is of use only if you upload it there." if job.get("portal") else ""))


def _own_letter(applicant: brief.Applicant, job_id: int, input_id=None) -> None:
    """A letter already written for this posting is among the files."""
    from .. import materials

    got = materials.existing_cover_letter(job_id)
    if got is not None:
        from .. import material_versions
        from ..models import Document

        with db.session() as s:
            d = s.get(Document, got["id"])
            if not d or (d.meta or {}).get("input_id") != input_id:
                return
            v = material_versions.current(s, d.id)
            if material_versions.sendable(s, v.id) and d.name not in applicant.files:
                applicant.files[d.name], applicant.file_notes[d.name] = v.storage_key, "cover letter written for this posting"


def _resume_choice(job_id: int, channel: str, folder: Path) -> None:
    """Several résumés fit this posting equally: the selection takes the applicant's default, else the newest
    (material_selection.select). The run goes on with it; the journal says which one, and that there were others."""
    from .. import material_plans, material_selection

    with db.session() as s:
        job = s.get(Job, job_id)
        if job is None:
            return
        scope = "mail" if channel == "email" else "portal" if channel == "PD Portal" or job.ats == "pdportal" else "web"
        req = {**material_plans._requirements(job, {"method": "direct", "channel": scope,
                                                    "direction": material_plans._direction(s, job)}),
               "description": f"{job.title}\n{job.jd_text or job.summary}"}
        result = material_selection.select(list(material_plans.candidates(s, job, "direct")), req)
    eligible = [a for a in result["alternatives"] if a.get("hits") is not None]
    if not result["selected"] or len(eligible) < 2 or result["reasons"] not in (["newest"], ["default"]):
        return
    chosen = next(a["name"] for a in eligible if a["version_id"] == result["selected"])
    others = [a["name"] for a in eligible if a["version_id"] != result["selected"]]
    line = (f"Résumés fit this posting equally ({', '.join([chosen, *others])[:300]}): used {chosen!r}, "
            + ("the default." if result["reasons"] == ["default"] else "the newest."))
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "journal.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": __import__("datetime").datetime.now().isoformat(timespec="seconds"), "kind": "note", "text": line},
                           ensure_ascii=False) + "\n")


DOCUMENT_WORDS = {"transcript": r"transcript|relev[ée] de notes|成绩单", "reference": r"reference|recommendation|推荐信",
                  "certificate": r"certificate|certificat|proof|confirmation of enrol|enrol\w* (?:proof|letter)|证明|证书",
                  "portfolio": r"portfolio|作品集", "writing sample": r"writing sample", "summary sheet": r"summary sheet",
                  "research statement": r"research statement", "teaching statement": r"teaching statement",
                  "diversity statement": r"diversity statement", "publications": r"publications?"}


def _documents_asked(items: list[dict], applicant: brief.Applicant, folder: Path) -> str:
    """What the run is told about the documents the posting asks for, with the file of the library it is to use for
    each: the only one of that kind, or - several - the newest (the files are given newest first). Nothing in the
    library: the agent asks for it at the form (request_document), and only if the form wants it."""
    lines, notes = [], []
    for item in items:
        label = item["label"]
        kinds = [k for k, pattern in DOCUMENT_WORDS.items() if re.search(pattern, label, re.I)]
        fits = [n for n, note in applicant.file_notes.items() if any(str(note).startswith(k) for k in kinds)]
        if len(fits) == 1:
            lines.append(f"{label}: upload {fits[0]!r} (the only one in the library).")
            notes.append(f"The posting asks for {label}: {fits[0]!r} is used, the only one in the library.")
        elif fits:
            lines.append(f"{label}: upload {fits[0]!r} (the newest of {', '.join(repr(f) for f in fits)}; choose another only if it fits clearly better).")
            notes.append(f"The posting asks for {label}: {fits[0]!r} is used, the newest of {len(fits)}.")
        elif item["kind"] in ("official", "proof"):
            lines.append(f"{label}: none in the library, and only its issuer can produce it. If the form requires it, call request_document "
                         "for its field and finish the rest; if the form does not ask for it, go on without it.")
        else:
            lines.append(f"{label}: none in the library. If the form requires it, call request_document for its field; otherwise go on.")
    if notes:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "journal.jsonl", "a", encoding="utf-8") as f:
            for line in notes:
                f.write(json.dumps({"at": __import__("datetime").datetime.now().isoformat(timespec="seconds"), "kind": "note", "text": line},
                                   ensure_ascii=False) + "\n")
    return "\n".join(lines)


# --- the budget of one application, over all its runs ----------------------------------------------------------------------
def _budget() -> dict[str, float]:
    from .. import agentbudget

    b = agentbudget.for_kind("apply")
    return {"steps": float(b.steps), "seconds": float(b.seconds)}


def _spent_so_far(folder: Path) -> dict[str, float]:
    with db.session() as session:
        return dict(_ledger(session, folder).ledger)


def _ledger(session, folder: Path):
    from sqlalchemy import text
    from ..models import ApplicationBudget

    session.execute(text("BEGIN IMMEDIATE"))
    app_id = int(folder.name.removeprefix("app_"))
    row = session.get(ApplicationBudget, app_id)
    if row is None:
        path = folder / "spent.json"
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"steps": 0, "seconds": 0, "runs": 0, "granted": 1}
        # Earlier releases added grants below the amount already spent. Honour the
        # last unused authorization once, while keeping the original usage intact.
        total = _budget()
        if old.get("granted", 1) > 1 and any(old[k] >= total[k] * old["granted"] for k in total):
            old["limits"] = {k: old[k] + total[k] for k in total}
        row = ApplicationBudget(application_id=app_id, ledger=old)
        session.add(row)
    return row


def _limits(used):
    return used.get("limits") or {key: value * max(1, used.get("granted", 1)) for key, value in _budget().items()}


def _left(folder: Path) -> dict[str, float]:
    used = _spent_so_far(folder)
    return {key: value - used[key] for key, value in _limits(used).items()}


def _idle_run(result: run.Result) -> bool:
    # A model can finish normally after its tool requests all timed out in transit.
    return (not result.steps and not result.outcome
            and (result.stopped in ("end_turn", "timeout") or result.stopped.startswith(("LLMUnavailable", "LLMError"))))


def _spent(folder: Path, result: run.Result, *, attempted: bool = False) -> None:
    with db.session() as session:
        row = _ledger(session, folder)
        used = row.ledger
        charged = 0.0 if not attempted and _idle_run(result) else result.seconds
        history = [*used.get("history", []), {"at": now().isoformat(), "seconds": result.seconds, "steps": result.steps,
                                              "stopped": result.stopped, "usage": result.usage, "charged_seconds": charged}]
        row.ledger = {**used, "history": history, "steps": used["steps"] + result.steps, "seconds": used["seconds"] + charged, "runs": used["runs"] + 1}


def give_back_idle_time() -> int:
    """Ledgers from before runs without any work stopped being charged: their time is taken off again. Returns how
    many applications got time back."""
    from ..models import ApplicationBudget

    def owed(h):
        # Legacy rows have no outcome or delivery evidence. Only the original
        # provider errors are eligible for this migration.
        return ("charged_seconds" not in h and not h.get("given_back") and not int(h.get("steps") or 0)
                and str(h.get("stopped") or "").startswith(("LLMUnavailable", "LLMError")))

    n = 0
    with db.session() as session:
        for row in session.query(ApplicationBudget):
            used = dict(row.ledger or {})
            idle = sum(float(h.get("seconds") or 0) for h in used.get("history", []) if owed(h))
            if idle > 0:
                history = [{**h, "given_back": True} if owed(h) else h for h in used.get("history", [])]
                row.ledger = {**used, "history": history, "seconds": max(0.0, float(used.get("seconds") or 0) - idle)}
                n += 1
    return n


def grant(application_id: int, request_id: str = "") -> bool:
    with db.session() as session:
        row = _ledger(session, folder_of(application_id))
        used = row.ledger
        grants = dict(used.get("authorizations", {}))
        if request_id and request_id in grants:
            return False
        limits = _limits(used)
        amount = _budget()
        limits = {key: max(limits[key], used[key]) + value for key, value in amount.items()}
        grants[request_id or now().isoformat()] = {"at": now().isoformat(), "amount": amount}
        row.ledger = {**used, "granted": used.get("granted", 1) + 1, "limits": limits, "authorizations": grants}
    notify.close_todos("failed", f"application:{application_id}")
    return True


def _budget_used(app_id: int, title: str, folder: Path) -> dict[str, Any]:
    spent = _spent_so_far(folder)
    with db.session() as s:
        app = s.get(Application, app_id)
        lifecycle.move(app, "failed", source="run")
        app.last_event = T("server.agent.work.thisApplicationsBudgetIs")
    said = [e["text"] for e in journal(app_id) if e["kind"] == "log"][-1:] or [T("server.agent.work.nothing")]      # the agent's own last line
    notify.add_todo("failed", T("server.agent.work.thisApplicationsBudgetIs2", p0=title), ref=f"application:{app_id}", payload={"application_id": app_id, "budget": True},
                    body=T("server.agent.work.stepsAndAboutMinutes", p0=int(spent['steps']), p1=int(spent['seconds'] // 60), p2=int(spent.get('runs') or 0), p3=said[0][:300]))
    return {"status": "budget_used", **spent}


# --- what a run's outcome becomes ----------------------------------------------------------------------------------------
def rows_of(record: dict[str, Any], files: dict[str, str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """(answers, unresolved, materials) in the shape the review page shows."""
    def row(n: int, label: str, value: Any, basis: str, confidence: str, source: str, **more: Any) -> dict[str, Any]:
        return {"id": f"{'q' if source == 'unresolved' else 'a'}{n}", "label": label, "type": more.pop("type", "text"), "options": more.pop("options", []), "required": source == "unresolved",
                "page": 0, "value": value, "basis": basis, "confidence": confidence, "source": source, "sensitive": "", "sensitive_confirmed": False, **more}

    asked = {" ".join(str(q.get("question", "")).split()).lower() for q in record.get("asked") or []}
    # (a question that was asked is on the page once, as the question: the same line among the answers, with nothing entered, is left out)
    answers = [row(n, str(a.get("question", ""))[:400], a.get("entered", ""), str(a.get("from", ""))[:400], SURE.get(str(a.get("sure") or "yes"), "high"), "agent",
                   **{key: True for key in ("complete_history", "full_context") if a.get(key)})
               for n, a in enumerate(record.get("answers") or [], 1) if str(a.get("question", "")).strip()
               and not (a.get("entered") in ("", None, []) and " ".join(str(a.get("question", "")).split()).lower() in asked)]
    open_ = [row(n, q["question"][:400], "", q.get("why", "")[:400], "low", "unresolved", options=list(q.get("options") or []), type="select" if q.get("options") else "text",
                 about=q.get("about", "applicant"), suggested=str(q.get("suggest") or ""),
                 **({"pdf": q["pdf"]} if q.get("pdf") else {})) for n, q in enumerate(record.get("asked") or [], 1)]
    mats = [{"slot": str(f.get("field", ""))[:200], "label": str(f.get("field", ""))[:200], "name": str(f.get("file", "")), "path": files.get(str(f.get("file", "")), ""), "kind": "file"}
            for f in record.get("files") or []]
    return answers + open_, open_, mats


def keep_record(app_id: int, record: dict[str, Any], files: dict[str, str], url: str, *, status: str = "", reason: str = "") -> int:
    """The agent's record as a new pending draft of this application. Every version before it is superseded - the
    approved ones too: an application has one record that stands, the latest. (Only the pending ones were, so an
    application approved three times over stood in the list of records three times, each "approved, queued".)"""
    originals = files
    files = dict(files)
    snapshots = folder_of(app_id) / run.UPLOADS
    for item in record.get("material_snapshots") or []:
        relative = item.get("upload")
        if relative:
            local = (snapshots / relative).resolve()
            if local.is_relative_to(snapshots.resolve()) and local.is_file():
                files[item["name"]] = str(local)
    answers, open_, mats = rows_of(record, files)
    notes = ([str(record.get("summary", ""))[:3000]] + [str(x)[:600] for x in record.get("open") or []]      # the agent's own words: how it ended, and what it left open
             + [str(x)[:600] for x in record.get("send_notes") or []])      # ... and where the form differed from the approved record
    with db.session() as s:
        from .. import delivery_review, material_inputs
        from ..models import Document

        delivery_review.writer(s)
        material_inputs.check_task(s)
        app = s.get(Application, app_id)
        if _initial_draft.get() is not None and _draft_token(app) != _initial_draft.get():
            raise DraftChanged
        for m in mats:      # the file as a document of the library, where it is one: the record's page links to it
            source = originals.get(m["name"])
            if source and source != m["path"]:
                delivery_review.bind_upload(s, m, source)
            elif source:
                doc = s.query(Document).filter_by(path=source).order_by(Document.id.desc()).first()
                if doc is not None:
                    m["document_id"] = doc.id
        version, kept = 1, {}
        for old in app.drafts:
            version = max(version, old.version + 1)
            if ((old.schema or {}).get("extra") or {}).get("resume"):      # which résumé the applicant chose stays chosen
                kept = {"resume": old.schema["extra"]["resume"]}
            if old.review_status in ("pending", "approved"):
                old.review_status = "superseded"
        d = Draft(application_id=app_id, version=version, review_status="pending", answers=answers, unresolved=open_, materials=mats, notes=[n for n in notes if n.strip()], plan=[],
                  schema={"ats": "agent", "tenant": urlparse(url).netloc.lower(), "url": url, "source": "agent", "pages": [], "questions": [], "extra": {"agent": True, **kept}})
        if policy(app.job.company) == "approve":
            # (the applicant approves records before they go: this one waits for theirs. Not carried to the drafts
            # after it - an application once prepared is not "approve first" for ever)
            d.schema = {**d.schema, "review_required": True}
        s.add(d)
        if status:
            from .. import supplements
            status = supplements.outcome(s, app, record, status, mats)
            lifecycle.move(app, status, source="run")
            app.last_event = reason
        s.flush()
        delivery_review.record(s, d)
        return d.id


def settle(app_id: int, job_id: int, title: str, site: str, mode: str, result: run.Result, folder: Path, *,
           began: Any = None, used_files: dict[str, str] | None = None, attempt_id: int | None = None,
           task_payload: dict | None = None) -> dict[str, Any]:
    from ..errors import NeedsHuman

    # Only this run can say which version was used. Looking up the filename again could select a newer file.
    rec, files = result.record or {}, dict(used_files or {})
    payload = {**(task_payload or {}), "job_id": job_id}
    if result.outcome == "submitted":
        from .. import delivery_review

        conf = rec.get("confirmation") or {}
        ctx = recovery.current.get()
        if not recovery.matches(conf, rec.get("url"), job_id):
            if ctx and ctx.get("generation") and recovery.remember("unknown", attempt_id=attempt_id):
                return {"status": UNKNOWN}
            if attempt_id:
                return _unconfirmed_attempt(app_id, attempt_id, title)
            if mode != "verify":
                lifecycle.outcome_unknown(app_id, title, T("server.agent.work.theAgentWasAbout"))
            return {"status": UNKNOWN}
        with db.session() as s:
            delivery_review.writer(s)
            app = s.get(Application, app_id)
            evidence = {"url": conf.get("url", ""), "text": str(conf.get("words", ""))[:600],
                        "ties_to_posting": str(conf.get("ties_to_posting", ""))[:300], "read_by": "agent",
                        "folder": str(folder)}
            if "material_snapshots" in rec:
                evidence["material_snapshots"] = rec["material_snapshots"]
            if rec.get("send_notes"):      # where the form differed from the approved record, kept for the applicant
                evidence["notes"] = [str(x)[:600] for x in rec["send_notes"]][:40]
            if rec.get("shot") and (not rec.get("url") or rec["url"] == conf.get("url")):
                evidence["screenshot"] = _in_data(rec["shot"])
            if attempt_id:
                # Even when mail confirmed receipt first, finish this very attempt and retain both proofs.
                delivery_review.finish(s, attempt_id, "sent", delivery_review.digest(conf))
            if app.status in SENT:
                if attempt_id:
                    lifecycle.add_evidence(app, evidence)
                return {"already_applied": True}
            if mode == "verify" and not delivery_review.site_outcome(s, app, rec, sent=True, began=began):
                return {"status": app.status, "steps": result.steps}
            lifecycle.move(app, "submitted", source="run", at=now(), evidence=evidence)
            app.last_event = ""
            was_auto = mode == "auto"
            app.auto_approved = int(was_auto)
        _sent(app_id, title, conf, was_auto)
        _sign_in_not_needed(site)
        return {"status": "submitted", "steps": result.steps, "seconds": result.seconds}
    if result.stopped == "stopped" and not result.outcome and mode != "verify":
        # The applicant's stop holds after a press too: nothing is started again for it until they say so.
        return _without_report(app_id, job_id, title, result, folder, payload=payload)
    if mode != "verify" and not _told_not_sent(result) and _was_sending(folder, began):
        # Resume web work even when the previous browser lost its response.
        return _press_unanswered(app_id, job_id, title, attempt_id, folder, rec, payload, steps=result.steps)
    if payload.get("single_run") and (result.outcome in ("upgrade_checkpoint", "material_pending")
                                      or (not result.outcome and result.stopped != "stopped")):
        result.outcome = "cannot"
        rec = {"summary": str(T("server.agent.work.theAgentStoppedBefore"))}
    if result.outcome == "upgrade_checkpoint":
        return {"status": "upgrade_checkpoint"}
    if mode == "verify":
        return _verified(app_id, job_id, title, result, began=began, payload=payload)
    with db.session() as s:
        if s.get(Application, app_id).status == UNKNOWN:
            return {"status": UNKNOWN, "steps": result.steps}
    if result.outcome == "mail_reconnect":
        why = T("server.agent.work.theGmailAuthorizationHas")
        with db.session() as session:
            app = session.get(Application, app_id)
            lifecycle.move(app, "needs_human", source="run")
            app.last_event = why
        notify.add_todo("config", T("server.agent.work.authorizeGmailAgain"), body=why, ref="config:gmail")
        raise NeedsHuman(why, kind="mailbox", waits_for="config:gmail")
    if result.outcome == "material_pending":
        return {"status": "waiting_material", "material_task": int(rec["material_task"])}
    if mode == "send" and result.outcome in ("ready", "needs_you") and not rec.get("asked") and not rec.get("supplements") and not result.need:
        # A model stopping for permission cannot mint a new draft from an already approved one.
        with db.session() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            app = session.get(Application, app_id)
            if _initial_draft.get() and _draft_token(app) != _initial_draft.get():
                raise DraftChanged
            if app.drafts and app.drafts[-1].review_status == "approved":
                latest = app.drafts[-1]
                # An approved application without queued work is rescheduled by itself; a one-off run (single_run)
                # keeps the draft's approval and ends here.
                lifecycle.move(app, "failed" if payload.get("single_run") else "approved", source="run")
                app.last_event = str(rec.get("summary") or "")[:500]
                return {"status": app.status, "draft_id": latest.id}
    if result.outcome == "needs_you" and result.need.get("kind") == "window":
        (folder / run.WINDOW).write_text("1", encoding="utf-8")      # the next run of this application opens where the applicant can see it
    if result.outcome == "needs_you" and result.need and not rec.get("asked"):
        # The run waited for the applicant - a code, a confirmation, something to do in the window - and they were not
        # there. Nothing of that keeps: the card says what is wanted, and pressing it takes the application up again
        # at once, with them present this time.
        need, why = result.need["kind"], str(result.need.get("why") or rec.get("summary") or "")[:600]
        with db.session() as s:
            app = s.get(Application, app_id)
            lifecycle.move(app, "needs_human", source="run")
            app.last_event = why[:300]
        ref = f"application:{app_id}:resume"
        notify.add_todo("resume", title, body=why, ref=ref, payload={"application_id": app_id, "job_id": job_id, "need": need})
        raise NeedsHuman(why, kind="applicant", url=_last_url(folder), waits_for=ref)
    with db.session() as session:
        email_delivery = session.get(Job, job_id).channel == "email"
    if result.outcome == "needs_you" and not rec.get("asked") and (not _last_url(folder) or
            (email_delivery and urlparse(_last_url(folder)).hostname in ("mail.google.com", "accounts.google.com"))):
        why = (T("server.agent.work.thisPostingIsApplied") if email_delivery
               else str(rec.get("summary") or T("server.agent.work.pleaseCheckTheCurrent")))
        draft_id = keep_record(app_id, rec, files, rec.get("url") or "", status="needs_input", reason=why)
        notify.add_todo("answer", title, body=why, ref=f"draft:{draft_id}", payload={"draft_id": draft_id, "review": True})
        return {"status": "needs_input", "draft_id": draft_id}
    if result.outcome == "ready" or (result.outcome == "needs_you" and rec.get("asked")):
        open_n = len(rec.get("asked") or [])
        draft_id = keep_record(app_id, rec, files, rec.get("url") or "", status="needs_input" if open_n else "draft_ready")
        notify.close_todos("answer", f"draft:{draft_id}")
        from .. import supplements
        with db.session() as s:
            sheet = supplements.pending(s, app_id)
            names = ", ".join(i["label"] for i in sheet.items) if sheet else ""
        if names:
            notify.add_todo("answer", title, body=T("server.supplements.required", names=names), ref=f"draft:{draft_id}",
                            payload={"draft_id": draft_id, "application_id": app_id, "supplements": True, "questions": open_n})
            return {"status": "needs_input", "draft_id": draft_id}
        if open_n:
            qs = "\n".join("· " + str(q["question"])[:120] for q in (rec.get("asked") or [])[:6])
            notify.add_todo("answer", title, body=T("server.agent.work.questionSNeedYour", p0=open_n, p1=qs), ref=f"draft:{draft_id}", payload={"draft_id": draft_id})
        else:
            n_ans = sum(1 for a in rec.get("answers") or [] if a.get("entered") not in ("", None, []))
            notify.send("todo", messages.draft_ready(title, draft_id, answers=n_ans, files=[str(f.get("file", "")) for f in rec.get("files") or []]), ref=f"draft:{draft_id}")
        return {"draft_id": draft_id, "status": "needs_input" if open_n else "ready", "steps": result.steps, "seconds": result.seconds}
    if result.outcome == "needs_you":
        why = str(rec.get("summary") or T("server.agent.work.thisSiteNeedsYou"))[:600]
        url = _last_url(folder)
        with db.session() as s:
            lifecycle.move(s.get(Application, app_id), "needs_human", source="run")
        from .. import auth

        # (the card names whose sign-in is missing: the site's, or - when the run stopped on a sign-in provider's own page - the provider's)
        waits = auth.ask_to_sign_in(site, title, why, url=url, job_url=url)
        raise NeedsHuman(why, kind="login", url=url, waits_for=waits)
    if result.outcome == "mailed":
        # The application is an e-mail, and it is on record (outbox.py). Sent already: the application is out, with the
        # mailbox's id of the mail as its evidence (outbox.send did that). Not sent: it waits for the applicant, who
        # looks at it and sends it - their card is the mail's own.
        sent = bool((rec.get("mail") or {}).get("sent"))
        if not sent:
            with db.session() as s:
                app = s.get(Application, app_id)
                lifecycle.move(app, "needs_human", source="run")
                app.last_event = T("server.agent.work.theApplicationEMail")
            for kind in ("failed", "answer"):
                notify.close_todos(kind, f"application:{app_id}")
        return {"status": "submitted" if sent else "mail_ready", "outgoing_id": (rec.get("mail") or {}).get("id"), "steps": result.steps}
    if result.outcome == "gone":
        # The employer has taken the posting down. That is not a failure to try again: the posting goes off the list
        # (as when its own listing stops showing it), and the application is put away - taken up again only if the
        # applicant says the posting is still there.
        why = str(rec.get("summary") or "")[:800]
        with db.session() as s:
            app = s.get(Application, app_id)
            job = s.get(Job, job_id)
            lifecycle.move(app, "withdrawn", source="run")
            app.last_event = (T("server.agent.work.thePostingIsNo") + why)[:300]
            job.online, job.status = 0, "offline"
            job.note = (f"gone at the employer's site {now().date().isoformat()}: {why[:300]}; " + (job.note or ""))[:2000]
        notify.close_todos("failed", f"application:{app_id}")
        notify.add_todo("gone", T("server.agent.work.thePostingHasBeen", p0=title), body=why, ref=f"application:{app_id}:gone", payload={"application_id": app_id, "job_id": job_id})
        return {"status": "gone", "steps": result.steps}
    if result.outcome == "cannot":
        why = str(rec.get("summary") or "")[:800]
        with db.session() as s:
            app = s.get(Application, app_id)
            lifecycle.move(app, "failed", source="run")
            app.last_event = why[:300]
        notify.add_todo("failed", T("server.agent.work.couldNotBeDone", p0=title), body=why, ref=f"application:{app_id}", payload={"application_id": app_id, "job_id": job_id})
        return {"status": "cannot", "steps": result.steps}
    return _without_report(app_id, job_id, title, result, folder, payload=payload)


def _in_data(path: str) -> str:
    """A file of the program's own, by where it is in its data folder (a backup restored somewhere else finds it again)."""
    try:
        return Path(path).resolve().relative_to(config.DATA.resolve()).as_posix()
    except ValueError:
        return str(path)


def _sent(app_id: int, title: str, conf: dict[str, Any], was_auto: bool) -> None:
    from .. import tasks

    for kind in ("failed", "submit", "answer"):
        notify.close_todos(kind, f"application:{app_id}")
    from .. import mail as _mail

    _mail.watch_for_confirmation(app_id)      # (the confirmation e-mail turns "submitted" into "confirmed")
    notify.send("task_result", messages.submitted(title, evidence=str(conf.get("words") or ""), auto=was_auto, note=""), ref=f"application:{app_id}")


def _sign_in_not_needed(site: str) -> None:
    """The application went out. A card that asks the applicant to sign in on this site, put up by a run that could
    not, is closed when no task waits for that sign-in any more: it went on asking after both applications it was
    for had been sent."""
    from .. import sites
    ref = f"account:{sites.account(site)}"
    with db.session() as s:
        if any(str((t.payload or {}).get("waits_for") or "") == ref for t in s.query(Task).filter(Task.status.in_(("queued", "running", "waiting_human", "held")))):
            return
    for kind in ("takeover", "login"):
        notify.close_todos(kind, ref)


def _forms(a: Application) -> set[str]:
    """The addresses this application's form has been found at, over all its records (not a site's front page). A run
    that never opened the form reports the posting's own page: that is one of them too, and does no harm - two
    applications are taken for one only where they name the same address, and a posting's page is another posting's
    form only when it really is its form (a board whose posting address is the application form itself)."""
    from .. import discover

    urls = [str((d.schema or {}).get("url") or "") for d in a.drafts]
    if a.job.source not in ("manual", "pdportal"):
        # Application forms may encode the selected posting in either the query or a client-side route.
        from urllib.parse import parse_qsl, urlencode

        found = set()
        for url in urls:
            try:
                parsed = urlparse(url)
            except ValueError:
                continue
            if parsed.scheme not in ("https", "http") or not parsed.netloc or not parsed.path.strip("/"):
                continue
            query = urlencode([(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                               if not k.casefold().startswith("utm_") and k.casefold() not in ("gclid", "fbclid")])
            found.add(parsed._replace(netloc=parsed.netloc.lower(), query=query).geturl())
        return found
    found = {discover.norm_url(url) for url in urls}
    return {u for u in found if u and "/" in u}


def same_forms(only: int | None = None) -> list[int]:
    """An identical public form is a reason to review both applications. Only pairs of school or manual
    postings retain the legacy rule of setting aside one record. Return just those set aside."""
    from sqlalchemy import text
    from .. import discover
    from ..models import RANK

    aside: list[int] = []
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        apps = [a for a in s.query(Application).filter(Application.status != "withdrawn").order_by(Application.id) if a.job is not None and a.drafts]
        forms = {a.id: _forms(a) for a in apps}
        rank = lambda a: (a.status in SENT or a.status == UNKNOWN, any(d.review_status == "approved" for d in a.drafts), RANK.get(a.status, 0) > 0, -a.id)  # noqa: E731
        gone: set[int] = set()
        for i, one in enumerate(apps):
            for two in apps[i + 1:]:
                if one.id in gone or two.id in gone or (only is not None and only not in (one.id, two.id)):
                    continue
                if not (forms[one.id] & forms[two.id]):
                    continue
                if (discover.norm_company(one.job.company), discover.norm_title(one.job.title)) != (discover.norm_company(two.job.company), discover.norm_title(two.job.title)):
                    continue      # (one form for every opening of an employer: other titles are other applications)
                a, b = one.job, two.job
                if a.source not in ("manual", "pdportal") or b.source not in ("manual", "pdportal"):
                    if a.source in ("manual", "pdportal") or b.source in ("manual", "pdportal"):
                        continue
                    if a.duplicate_of or b.duplicate_of or (a.term and b.term and a.term != b.term):
                        continue
                    if (a.career_pairs or {}).get(str(b.id)) in ("same", "different") or (b.career_pairs or {}).get(str(a.id)) in ("same", "different"):
                        continue
                    for left, right in ((a, b), (b, a)):
                        left.career_pairs = {**(left.career_pairs or {}), str(right.id): "possible"}
                    continue
                keep, drop = (one, two) if rank(one) > rank(two) else (two, one)
                if drop.status in SENT or drop.status == UNKNOWN:
                    continue                                   # both are out: nothing to set aside
                lifecycle.move(drop, "withdrawn", source="run")
                drop.last_event = T("server.agent.work.sameFormAs", p0=f"{keep.job.company} · {keep.job.title}", p1=str(keep.job.source_id or keep.job.id))[:500]
                drop.job.duplicate_of = keep.job_id
                gone.add(drop.id)
                aside.append(drop.id)
    for app_id in aside:
        lifecycle.withdraw(app_id)      # (what waited for it - cards, queued work, a record to approve - is closed)
    return aside


def _same_form(app_id: int) -> bool:
    """Is this application another listing of one that is kept (same_forms)? It is set aside if so."""
    return app_id in same_forms(only=app_id)


def _by_mail(job_id: int) -> bool:
    with db.session() as s:
        job = s.get(Job, job_id)
        return job is not None and job.channel == "email"


def _unanswered(folder: Path, add: int = 0) -> int:
    """How many runs of this application pressed the sending button and got no answer (since the applicant last took
    it up themselves)."""
    p = folder / "unanswered.json"
    try:
        n = int(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        n = 0
    if add:
        n += add
        p.write_text(json.dumps(n), encoding="utf-8")
    return n


def _handoff_risk(folder: Path, *, through_checks: bool = False) -> bool:
    return recovery.pending_press(folder, handoff_only=True, through_checks=through_checks)


def _was_sending(folder: Path, began: Any, *, recovering: bool = False) -> bool:
    """A reported submission still needs its receipt persisted if the process was interrupted."""
    return recovery.pending_press(folder, recovering=recovering)


def _last_url(folder: Path) -> str:
    try:
        for ln in reversed((folder / "journal.jsonl").read_text(encoding="utf-8").splitlines()):
            e = json.loads(ln)
            if e.get("kind") == "run":
                break
            if e.get("kind") == "needs_applicant" and e.get("url"):
                return str(e["url"])
    except (OSError, ValueError):
        pass
    return ""


def resume_verified(s: Any, app: Application, manifest_id: int | None, priority: int, *, payload: dict | None = None) -> int:
    """Resume the exact web selection. Verifying an e-mail never starts a second application on the web."""
    from .. import delivery_review, tasks
    from ..models import ApplicationManifest, MaterialInput

    follow = {**(payload or {}), "job_id": app.job_id, "after": "it was found not to be sent"}
    if manifest_id:
        m = s.get(ApplicationManifest, manifest_id)
        if not m or m.application_id != app.id or m.outgoing_id or not m.input_id:
            return 0
        inputs = s.get(MaterialInput, m.input_id)
        if not inputs or not inputs.consent_ids_json:
            return 0
        follow = {"job_id": app.job_id, "after": follow["after"], "consent_ids": inputs.consent_ids_json[0]}
        if plan := delivery_review.plan_id(s, m):
            follow["input_id"] = plan
        if m.draft_id:
            follow.update(manifest_id=m.id, expected_revision=m.revision)
        else:
            # An automatic attempt has no prior human approval to replay.
            follow["verified_manifest_id"] = m.id
    return tasks.enqueue("apply", ref=f"job:{app.job_id}", payload=follow, priority=priority, session=s)


def _verified(app_id: int, job_id: int, title: str, result: run.Result, *, began: Any = None, payload: dict) -> dict[str, Any]:
    """A run that only looked whether the application had gone out."""
    if result.outcome == "ready":      # it is not out: the site shows it as not sent. It may be worked again.
        from .. import delivery_review

        with db.session() as s:
            delivery_review.writer(s)
            app = s.get(Application, app_id)
            manifest_id = delivery_review.resolution(s, app).get("manifest_id")
            out = delivery_review._pending(s, app_id)
            if app.status == UNKNOWN:
                if not delivery_review.site_outcome(s, app, result.record or {}, sent=False, began=began):
                    return {"status": app.status, "steps": result.steps}
            elif not out or out.channel != "web" or out.state not in ("sending", "unknown"):
                return {"status": app.status, "steps": result.steps}
            out = delivery_review._pending(s, app_id)
            if out is not None and out.channel == "web" and out.state in ("sending", "unknown"):
                # The site shows nothing was sent: the press did not go through. Its attempt is closed, and the
                # approval stands for the next try (resubmitting a web application costs nothing).
                delivery_review.finish(s, out.id, "not_sent", "site_shows_unsent")
            note = T("server.agent.work.theSiteShowsThis")
            if payload.get("single_run"):
                # The attempt is settled. An approved application would be queued again by chain.mend.
                lifecycle.move(app, "failed", source="run", not_sent=True, note=note)
                app.last_event = note
            else:
                resume = "approved" if any(d.review_status == "approved" for d in app.drafts) else "draft_ready"
                lifecycle.move(app, resume, source="run", not_sent=True, note=note)
                resume_verified(s, app, manifest_id, 30, payload=payload)
        notify.close_todos("failed", f"application:{app_id}")
        if payload.get("single_run"):
            notify.add_todo("failed", T("server.agent.work.couldNotBeDone", p0=title), body=note,
                            ref=f"application:{app_id}", payload={"application_id": app_id, "job_id": job_id})
        return {"status": "not_sent", "steps": result.steps}
    return {"status": UNKNOWN, "note": str((result.record or {}).get("summary") or result.stopped)[:400]}


def _without_report(app_id: int, job_id: int, title: str, result: run.Result, folder: Path, *, payload: dict) -> dict[str, Any]:
    """Preserve a user stop. A repeated URL alone cannot show whether a form progressed."""
    from .. import llm, tasks

    if result.stopped.startswith("LLMUnavailable"):
        raise llm.LLMUnavailable(result.stopped.split(": ", 1)[-1])
    if result.stopped == "stopped":      # the applicant's word: it is not taken up again by itself
        with db.session() as s:
            app = s.get(Application, app_id)
            lifecycle.move(app, "failed", source="user")
            app.last_event = T("server.agent.work.youStoppedTheAgent")
        notify.add_todo("failed", T("server.agent.work.stoppedAsYouAsked", p0=title), ref=f"application:{app_id}", payload={"application_id": app_id, "job_id": job_id}, push=False,
                        body=T("server.agent.work.theAgentStoppedBefore"))
        return {"status": "stopped", "steps": result.steps}
    # No tool means no new URL. Count consecutive idle runs separately from
    # progress on the last page, including when there has never been a page.
    same = _same_place(folder, "no-tool-call" if _idle_run(result) else _place(folder))
    delay = min(60, 2 ** max(0, same - 1))
    tasks.enqueue_later("apply", ref=f"job:{job_id}", payload=payload, minutes=delay, priority=60)
    return {"status": "goes_on", "stopped": result.stopped, "steps": result.steps}


def _place(folder: Path) -> str:
    """Where the last run was when it ended: the address its last tool call saw."""
    try:
        for ln in reversed((folder / "journal.jsonl").read_text(encoding="utf-8").splitlines()):
            e = json.loads(ln)
            out = str(e.get("output") or "")
            if e.get("kind") == "tool" and " at http" in out:
                return out.split(" at ", 1)[1].split()[0].rstrip(".")
    except (OSError, ValueError):
        pass
    return ""


def _same_place(folder: Path, place: str) -> int:
    """How many runs in a row have now ended at ``place`` without a report."""
    p = folder / "places.json"
    try:
        seen = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = []
    if place:
        import hashlib
        place = hashlib.sha256(place.encode()).hexdigest()
    seen = [*seen, place][-8:]
    p.write_text(json.dumps(seen), encoding="utf-8")
    n = 0
    for x in reversed(seen):
        if x != place or not place:
            break
        n += 1
    return n


# --- an installation from before there was one task for an application ------------------------------------------------------
def tasks_from_before() -> int:
    """Tasks that wait in the queue under the kinds the older pipeline had (read the form, fill it, revise the draft,
    ask again, read the later steps) become the one task there is now, for the same posting. A note the applicant
    wrote on a draft and that was still waiting to be applied is kept with the draft. Returns how many were changed."""
    from ..models import DraftComment

    n = 0
    with db.session() as s:
        seen: set[int] = set()
        for t in s.query(Task).filter(Task.kind.in_(("recon", "execute", "revise", "reanswer", "scout")), Task.status.in_(("queued", "waiting_human", "held"))).order_by(Task.id):
            payload = dict(t.payload or {})
            job_id = payload.get("job_id")
            draft = s.get(Draft, int(payload["draft_id"])) if payload.get("draft_id") else None
            if job_id is None and draft is not None:
                job_id = draft.application.job_id
            if job_id is None and t.ref.startswith("application:") and t.ref.split(":")[1].isdigit():
                app = s.get(Application, int(t.ref.split(":")[1]))
                job_id = app.job_id if app is not None else None
            if t.kind == "revise" and draft is not None and str(payload.get("comment") or "").strip():
                s.add(DraftComment(draft_id=draft.id, comment=str(payload["comment"])[:4000], result=""))
            if job_id is None or (int(job_id) in seen and t.status == "queued"):
                t.status, t.error = "cancelled", T("server.agent.work.thisTaskBelongedTo")
            else:
                seen.add(int(job_id))
                keep = {k: v for k, v in payload.items() if k in ("instructions", "waits_for", "by_hand", "browser_backend") or k.startswith("_")}
                t.kind, t.ref, t.payload = "apply", f"job:{int(job_id)}", {**keep, "job_id": int(job_id)}
            n += 1
    return n


def one_record_stands() -> int:
    """Records from before every earlier version was superseded: an approved version with a later one after it is
    superseded. Returns how many were."""
    n = 0
    with db.session() as s:
        for app in s.query(Application):
            for d in app.drafts[:-1]:
                if d.review_status in ("pending", "approved"):
                    d.review_status = "superseded"
                    n += 1
    return n


def recover_material_reviews() -> None:
    """Recover old stopped forms where a letter arrived after the agent reported.
    Recreate a review only; an applicant decides when the form continues.
    """
    from .. import materials, tailor
    from ..models import Todo

    with db.session() as session:
        candidates = [(app.id, app.job_id, app.channel) for app in session.query(Application)
                      .filter(Application.status.in_(("failed", "needs_human")))]
    for app_id, job_id, channel in candidates:
        folder = folder_of(app_id)
        path = folder / "record.json"
        if not path.is_file() or _last_url(folder):
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        letter = materials.existing_cover_letter(job_id)
        if not letter or record.get("sent") or record.get("outcome") not in ("needs_you", "cannot"):
            continue
        # A legacy report has no typed blocker. Require affirmative evidence the
        # missing attachment was the obstacle before changing an existing card.
        summary = str(record.get("summary", ""))
        if "求职信" not in summary or not any(word in summary for word in (T("server.agent.work.notUploaded"), T("server.agent.work.notUploadedYet"), T("server.agent.work.notObtained"))):
            continue
        with db.session() as session:
            waiting = session.query(Task).filter_by(kind="apply", ref=f"job:{job_id}", status="waiting_human").all()
            refs = [f"application:{app_id}", *((t.payload or {}).get("waits_for", "") for t in waiting)]
            cards = session.query(Todo).filter(Todo.ref.in_(refs), Todo.status=="open", Todo.body==summary).all()
            if not cards:
                continue
            title = session.get(Job, job_id).company
            card_ids = [card.id for card in cards]
        files = dict(brief.applicant_on_file(channel).files)
        resume = tailor.existing(job_id)
        if resume:
            files[resume["name"]] = resume["path"]
        files[letter["name"]] = letter["path"]
        record["files"] = [*record.get("files", []), {"field": T("server.agent.work.coverLetterWrittenUpload"), "file": letter["name"]}]
        draft_id = keep_record(app_id, record, files, record.get("url", ""))
        with db.session() as session:
            app = session.get(Application, app_id)
            lifecycle.move(app, "needs_input", source="recover")
            app.last_event = T("server.agent.work.theCoverLetterIs")
            for card_id in card_ids:
                card = session.get(Todo, card_id)
                card.kind, card.ref, card.title = "answer", f"draft:{draft_id}", title
                card.payload = {"draft_id": draft_id, "review": True}
                card.body = app.last_event
            for task in session.query(Task).filter_by(kind="apply", ref=f"job:{job_id}", status="waiting_human"):
                task.status, task.finished_at = "done", now()
                task.result = {"draft_id": draft_id, "status": "needs_input"}


def recover_email_delivery_cards() -> None:
    """Replace browser sign-in requests generated for email-only delivery."""
    from ..models import Todo

    with db.session() as session:
        for task in session.query(Task).filter_by(kind="apply", status="waiting_human"):
            if task.payload.get("waits_for") != "account:idp:google":
                continue
            job = session.get(Job, task.payload.get("job_id"))
            if job is None or job.channel != "email" or job.application is None:
                continue
            app = job.application
            url = _last_url(folder_of(app.id))
            if urlparse(url).hostname not in ("mail.google.com", "accounts.google.com"):
                continue
            task.status, task.error = "queued", ""
            lifecycle.move(app, "recon", source="recover")
            app.last_event = T("server.agent.work.theMaterialsForApplying")
        session.flush()
        still_waiting = any((task.payload or {}).get("waits_for") == "account:idp:google"
                            for task in session.query(Task).filter_by(status="waiting_human"))
        if not still_waiting:
            for card in session.query(Todo).filter_by(ref="account:idp:google", status="open"):
                if "Gmail" in card.body:
                    card.status, card.done_at = "done", now()
