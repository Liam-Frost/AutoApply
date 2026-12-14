"""The record of an application, as the applicant sees it and changes it.

One row per version (models.Draft): what the agent entered for each question of the form and where it has that from,
the files it gave, the questions that are open, its own summary. The applicant answers the open questions, corrects
an entry, writes a note about the whole, approves the record or sends it back. Each of these is on the record for the
agent's next run (agent/work.py: ``record_of``, ``answers_of``), and that run is what acts on it. Nothing here opens a
browser or asks a model.

An answer belongs to this application. It becomes something the program knows about the applicant from then on only
when they say so ("also from now on"): then it is written to their profile as a rule.
"""

from __future__ import annotations

from .say import say as T

from typing import Any

from . import db, delivery_review as review, knowledge, lifecycle, materials, notify
from .models import SENT, UNKNOWN, Application, ApplicationEvent, Draft, DraftComment, MailCaseEntry, MailEvent, MaterialInput, Task, now

NOT_TO_ANSWER = "(the applicant says this is not to be answered: leave it as the form has it)"


class Unanswered(ValueError):
    """Only the number of outstanding questions is public."""

    def __init__(self, count: int):
        self.count = count
        super().__init__(T("server.applications.questionsOpen", n=count))


class Locked(ValueError):
    """The record cannot be changed now; the message says why, for the applicant."""


def locked(d: Draft) -> str:
    """Why this record cannot be changed ('' when it can).

    The applicant can change anything in it for as long as the application has not gone out - before approving it and
    after. A change to reviewed answers requires a new approval. It is closed when changing it could no
    longer do what the applicant means: it is an old version, the application was sent (the record is then what was
    sent), or the agent is working from it this moment."""
    if d.review_status not in ("pending", "approved"):
        return T("server.drafts.thisIsAnOld")
    status = d.application.status
    if status in SENT or status == UNKNOWN or (d.schema or {}).get("submission_authorization", {}).get("pressed"):
        return T("server.drafts.thisApplicationHasBeen")
    if status == "executing" or _being_worked(d.application.job_id):
        # the run read the record when it began: a change made now would not reach it, and it may send what it read
        return T("server.drafts.theAgentIsWorking")
    return ""


def _being_worked(job_id: int) -> bool:
    """Is a run of the agent working this application this moment?"""
    from .models import Task

    with db.session() as s:
        return s.query(Task).filter_by(kind="apply", ref=f"job:{job_id}", status="running").count() > 0


def _files_as_they_are(mats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The record's files, for showing: one whose document no longer has the file it was made with is marked."""
    gone = materials.overwritten([m.get("document_id") for m in mats or []])
    return [{**m, "overwritten": True} if m.get("document_id") in gone else m for m in mats or []]


def get(draft_id: int) -> dict[str, Any]:
    from .agent import work

    with db.session() as s:
        d = s.get(Draft, draft_id)
        if d is None:
            raise KeyError(draft_id)
        from . import material_plans

        app, job = d.application, d.application.job
        info = review.describe(s, d)
        items = review.latest(s, d).items_json
        shown = _files_as_they_are(d.materials)
        if len(shown) == len(items):
            shown = [{**m, "document_id": item.get("document_id"), "version_id": item.get("version_id")}
                     for m, item in zip(shown, items)]
        return {
            "id": d.id, "version": d.version, "review_status": d.review_status, "created_at": d.created_at.isoformat(),
            **info,
            "locked": locked(d),            # why nothing in it can be changed now; "" when the applicant can change it
            "running_task": work.being_worked(job.id),      # the run that is on this application now (0: none): it can be spoken to, and stopped
            "run_expected": work.expected(job.id),          # one waits in the queue: the page keeps looking for it to begin
            "application": {"id": app.id, "status": app.status, "last_event": app.last_event},
            "job": {"id": job.id, "material_revision": material_plans.job_revision(job), "company": job.company, "title": job.title, "deadline": job.deadline, "score": job.score,
                    "score_reason": job.score_reason, "apply_url": job.apply_url, "ats": job.ats, "source_id": job.source_id},
            "answers": d.answers, "unresolved": d.unresolved, "materials": shown, "notes": d.notes,
            "policy": work.policy(job.company),      # how this application is sent, as the settings are now: auto | approve | hand_over
            "comments": [{"comment": c.comment, "result": c.result, "created_at": c.created_at.isoformat()} for c in d.comments],
        }


def _shown(value: Any) -> str:
    """An answer as words: a list joined, a tick box as what is done with it."""
    if isinstance(value, list):
        return "; ".join(map(str, value))
    if isinstance(value, bool):
        return "Yes (tick the box)" if value else "No (leave the box unticked)"
    return "" if value is None else str(value)


def _goes_on(d: Draft) -> bool:
    from .agent import work

    return (not d.unresolved and d.review_status == "pending"
            and work.mode_for(d.application.status, d, d.application.job.company) == "auto")


def _settled(s: Any, d: Draft, seen: dict | None, scope: str, *, saving_rule: bool = False) -> bool:
    """The last open question answered: in "auto" the agent goes on by itself and sends (as in 2.2.0) - whatever
    version of the record this is and whatever files it has. When the applicant approves records, it waits for theirs.
    A continuation and its final answer commit together."""
    from . import supplements
    if supplements.pending(s, d.application_id) or d.unresolved or d.application.status != "needs_input":
        return False
    lifecycle.move(d.application, "draft_ready", source="draft")
    if not _goes_on(d):
        return True
    _rerun(s, d, review.current(s, d), seen, scope)
    return True


def _rerun(s: Any, d: Draft, manifest: Any, seen: dict | None, scope: str, *, priority: int | None = None) -> int:
    """The application's task, queued after the applicant's own word on its record, in the mode they set: an approved
    record is sent; in "auto" the agent finishes it and sends it; otherwise it is prepared for their approval."""
    from . import tasks
    from .agent import work

    job = d.application.job
    priority = tasks.deadline_priority(job.deadline) if priority is None else priority
    if d.review_status == "approved":
        return _again(job.id, priority, manifest, seen, session=s, scope=scope)
    auto = work.policy(job.company) == "auto"
    return _again(job.id, priority, manifest, seen, review_only=not auto, continuation=auto, session=s, scope=scope)


def _again(job_id: int, priority: int, manifest: Any, seen: dict | None, *,
           review_only: bool = False, session: Any, scope: str, continuation: bool = False, recovery_task: Task | None = None) -> int:
    """Queue the application's task because its record has changed. A run that is in progress has read the record as
    it was and cannot be told anything any more: this is a task of its own after it (the request says when the record
    changed, so that the queue does not take it for the request that run is carrying out)."""
    from . import consents, material_plans, tasks
    from .models import Job

    payload = {"job_id": job_id, "record_changed": now().isoformat(),
               "manifest_id": manifest.id, "expected_revision": manifest.revision}
    plan = review.plan_id(session, manifest)
    if review_only and not continuation and seen and seen.get("input_id"):
        plan = seen["input_id"]
    if plan:
        payload["input_id"] = material_plans.require_input(session, session.get(Job, job_id), plan).id
    inputs = session.get(MaterialInput, manifest.input_id)
    grants = inputs.consent_ids_json[0] if inputs and inputs.consent_ids_json else {}
    if continuation:
        payload.update(continuation=True, consent_ids=grants)
    elif grants.get("web") == -1:
        payload = consents.bind(session, "apply", "", payload)
        payload["consent_ids"]["web"] = -1
    if seen:
        payload["request_id"] = seen["request_id"]
    if review_only:
        payload["review_only"] = True
    if not (review_only or continuation):
        payload.update(approved_draft=manifest.draft_id, _by_hand=True)
    if review_only:
        from . import verification_recovery
        draft = session.get(Draft, manifest.draft_id)
        if verification_recovery.reschedule_review(session, draft.application, draft, prepare_only=True):
            tid = verification_recovery.queued(session, draft.application)
            if not tid:
                return review.remember_task(session, scope, seen, 0)
            recovery_task = session.get(Task, tid)
    if recovery_task:
        from . import material_inputs
        bound = consents.bind(session, "apply", recovery_task.ref, payload)
        recovery_task.payload = {**recovery_task.payload, **material_inputs.bind(session, "apply", bound)}
        tasks._wake.set()
        return review.remember_task(session, scope, seen, recovery_task.id)
    session.flush()
    task_id = tasks.enqueue("apply", ref=f"job:{job_id}", payload=payload, priority=priority, session=session)
    return review.remember_task(session, scope, seen, task_id)


def _edit(s: Any, draft_id: int, seen: dict | None) -> Draft:
    d = s.get(Draft, draft_id)
    if d is None:
        raise KeyError(draft_id)
    review.check(review.current(s, d), seen)
    if seen is not None and (d.application.drafts[-1].id != d.id or d.review_status not in ("pending", "approved")):
        raise review.Conflict("version_changed")
    if why := locked(d):
        raise Locked(why)
    review.ensure_idle(s, d)
    return d


def _changed(s: Any, d: Draft, reason: str, affected: dict | None = None, *, requeue: bool = True,
             keep_approval: bool = True) -> Any:
    """The applicant changed their record (an answer, a dropped question, a note, a document): a new version of it.
    Their own word does not take their approval back - the new version is approved as the old one was, and a send that
    was waiting in the queue is queued again for it (``requeue``)."""
    from .agent import approval
    from . import verification_recovery

    verification_recovery.edited(s, d.application)
    waiting = False
    for task in s.query(Task).filter_by(kind="apply", ref=f"job:{d.application.job_id}", status="queued"):
        task.status = "cancelled"
        waiting = True
    m = review.record(s, d, reason=reason, affected=affected, by_owner=keep_approval)
    if d.review_status != "approved" and "submission_authorization" in (d.schema or {}):
        d.schema = {k: v for k, v in d.schema.items() if k != "submission_authorization"}
    if d.review_status == "approved":
        d.schema = {**(d.schema or {}), "submission_authorization": approval.authorization(d)}
        s.flush()
        try:      # a recovery that waited keeps its own time and goes on with the version they made
            rescheduled = verification_recovery.reschedule_review(s, d.application, d)
        except ValueError:
            rescheduled = False
        if rescheduled:
            if tid := verification_recovery.queued(s, d.application):
                _again(d.application.job_id, 10, m, None, session=s, scope="", recovery_task=s.get(Task, tid))
        elif requeue and waiting:
            _again(d.application.job_id, 10, m, None, session=s, scope="")
    return m


def edit_answer(draft_id: int, qid: str, value: Any, *, save_rule: str = "", remember: bool = False, seen: dict | None = None) -> dict | None:
    """The applicant answers a question or corrects an entry. Theirs from then on: the agent enters it as it stands.
    ``remember`` / ``save_rule``: also from now on - written to the profile as a rule.
    Return only the manifest reference created by this write, never a later edit or a replay."""
    with db.session() as s:
        review.writer(s)
        if review.request(s, f"draft:{draft_id}:edit", seen, [qid, value, save_rule, remember]):
            return
        d = _edit(s, draft_id, seen)
        row = next((a for a in d.answers if a["id"] == qid), {})
        if not row:
            raise review.Conflict("question_changed")
        label = row.get("label", "")
        pdf = row.get("pdf")
        if pdf is not None and value not in row.get("options", []):
            raise Locked("Choose one of the available attachment actions.")
        if d.review_status == "approved" and row.get("value") != value:
            before = next((a.get("value") for a in d.answers if a["id"] == qid), None)
            d.comments.append(DraftComment(comment=T("server.drafts.changedAfterTheApproval", p0=label.strip()[:120]), result=f"{_shown(before)} → {_shown(value)}"))
        written = None
        if row.get("value") != value or row.get("dropped"):
            d.answers = [{**a, "value": value, "basis": "edited by user", "confidence": "high", "source": "profile", "dropped": False} if a["id"] == qid else a for a in d.answers]
            d.unresolved = [u for u in d.unresolved if u["id"] != qid]
            if row.get("required") and value in ("", None, []):
                d.unresolved = [*d.unresolved, {**row, "value": value}]
                lifecycle.move(d.application, "needs_input", source="draft")
            affected = review.conflicts(s, review.latest(s, d))
            if qid in affected and value not in ("", None, []) and review.digest(value) != affected[qid]:
                affected.pop(qid)
            written = review.reference(_changed(s, d, "answer_changed", affected))
        resolved = _settled(s, d, seen, f"draft:{draft_id}:edit", saving_rule=pdf is None and bool(remember or save_rule.strip()))
    if resolved:
        notify.close_todos("answer", f"draft:{draft_id}")
    if pdf is not None:
        if remember and pdf.get("scope"):
            db.set_setting("pdf.choice." + pdf["scope"], value)
        return written
    shown, note = _shown(value), save_rule.strip()
    if remember or note:
        # a rule is only usable later if it says what was asked; a bare "No" means nothing on the next form
        rule = f'Form question "{label.strip()[:200]}": answer "{shown[:300]}".' + (f" Note: {note}" if note and note.lower() != shown.lower() else "")
        knowledge.append_rule(rule, source="user", section="Standard answers")
    return written


def drop_question(draft_id: int, qid: str, *, seen: dict | None = None) -> None:
    """The applicant says an open question should not be answered at all (a field that is not theirs to fill; an
    entry the site made by itself). It stops being open, and the agent is told to leave it as the form has it. The
    form is the judge of whether that holds: if it will not go on without the field, the agent says so."""
    with db.session() as s:
        review.writer(s)
        if review.request(s, f"draft:{draft_id}:drop", seen, qid):
            return
        d = _edit(s, draft_id, seen)
        row = next((a for a in d.answers if a["id"] == qid), None)
        if row is None or row.get("source") != "unresolved" or row.get("value") not in ("", None, []):
            raise Locked(T("server.drafts.onlyAQuestionThat"))
        d.answers = [{**a, "dropped": True, "basis": "edited by user", "source": "profile", "required": False} if a["id"] == qid else a for a in d.answers]
        d.unresolved = [u for u in d.unresolved if u["id"] != qid]
        d.notes = [*(d.notes or []), T("server.drafts.youTookAQuestion", p0=str(row.get('label') or '')[:120])]
        _changed(s, d, "question_removed")
        resolved = _settled(s, d, seen, f"draft:{draft_id}:drop")
    if resolved:
        notify.close_todos("answer", f"draft:{draft_id}")


def comment(draft_id: int, text: str, *, seen: dict | None = None) -> int:
    """What the applicant writes about the record as a whole ("say I can start in May", "use the other résumé"). It is
    kept with the record and the agent works the application again with it. Returns the task."""
    scope = f"draft:{draft_id}:comment"
    speak = None
    with db.session() as s:
        review.writer(s)
        d = s.get(Draft, draft_id)
        if d is None:
            raise KeyError(draft_id)
        if d.application.status not in SENT and d.application.status != UNKNOWN and _being_worked(d.application.job_id):
            # The agent is on this application this moment: it hears the note with the answer to its next action
            # (and it is kept for every run after), as in 2.2.0 - not refused because a run holds the record.
            if prior := review.request(s, scope, seen, text):
                return int(prior.result_ref or 0)
            speak = d.application_id
            d.comments.append(DraftComment(comment=str(text)[:4000], result=""))
            done = review.remember_task(s, scope, seen, 0)
    if speak is not None:
        from .agent import work

        work.say(speak, str(text)[:2000])
        return done
    with db.session() as s:
        review.writer(s)
        if prior := review.request(s, scope, seen, text):
            return int(prior.result_ref or 0)
        d = _edit(s, draft_id, seen)
        d.comments.append(DraftComment(comment=str(text)[:4000], result=""))
        from . import supplements
        if sheet := supplements.pending(s, d.application_id):
            _changed(s, d, "revision_requested", requeue=False)
            supplements.sync_card(s, d, sheet)
            return review.remember_task(s, scope, seen, 0)
        manifest = _changed(s, d, "revision_requested", requeue=False)
        if d.review_status != "approved":
            lifecycle.move(d.application, "revising", source="user")
        # The note is the applicant's word on the record: the agent works it in the mode they set - an approved
        # record is sent with it, in "auto" it is finished and sent, otherwise prepared for their approval.
        return _rerun(s, d, manifest, seen, scope, priority=10)


def use_resume(draft_id: int, which: str, *, seen: dict | None = None) -> None:
    """Which résumé this application is made with: "tailored" (the one written for this posting) or "base" (as uploaded)."""
    with db.session() as s:
        review.writer(s)
        if review.request(s, f"draft:{draft_id}:resume", seen, which):
            return
        d = _edit(s, draft_id, seen)
        sch = dict(d.schema or {})
        sch["extra"] = {**(sch.get("extra") or {}), "resume": "base" if which == "base" else "tailored"}
        if sch != d.schema:
            d.schema = sch
            manifest = _changed(s, d, "resume_changed", requeue=False)
            # The record is made again with the résumé they chose - queued here, not left waiting for an approval
            # that could not be given to the old files.
            _rerun(s, d, manifest, None, "")


class AlreadyApproved(ValueError):
    """This version already has an approval and a queued or completed intent."""


def approve(draft_id: int, *, seen: dict | None = None) -> int:
    """The applicant's word that this record is what is to be sent - this version of it. The agent then sends it."""
    from . import tasks

    scope = f"draft:{draft_id}:approve"
    with db.session() as s:
        review.writer(s)
        if prior := review.request(s, scope, seen):
            return int(prior.result_ref or 0)
        d = s.get(Draft, draft_id)
        if not d:
            raise KeyError(draft_id)
        from . import supplements
        if supplements.pending(s, d.application_id):
            raise review.Conflict("material_pending")
        m = review.current(s, d)
        review.check(m, seen)
        if seen is not None and d.review_status != "pending":
            raise review.Conflict("version_changed")
        if d.review_status == "approved":
            raise AlreadyApproved("This draft was already approved")
        if d.application.status in SENT or d.application.status in ("withdrawn", UNKNOWN):
            raise ValueError("This application is closed")
        if d.unresolved:
            raise Unanswered(len(d.unresolved))
        if d.review_status not in ("pending",):
            raise ValueError(f"draft is {d.review_status}")
        review.ensure_idle(s, d)
        review.validate(s, d, m)
        review.review(s, m, "approved")
        d.review_status, d.approved_at = "approved", now()
        app, job = d.application, d.application.job
        from .agent.approval import authorization
        from . import verification_recovery

        permit = authorization(d)
        for item in m.items_json:
            if item.get("recovered") and permit["files"].get(item["name"]) is None:
                permit["files"][item["name"]] = item["sha256"]
        d.schema = {**(d.schema or {}), "submission_authorization": permit}
        if verification_recovery.reschedule_review(s, app, d):
            # The recovery owns its deadline and generation. Bind that task to this approval.
            s.flush()
            tid = verification_recovery.queued(s, app)
            if not tid:
                return review.remember_task(s, scope, seen, 0)
            return _again(job.id, tasks.deadline_priority(job.deadline), m, seen, session=s, scope=scope,
                          recovery_task=s.get(Task, tid))
        lifecycle.move(app, "approved", source="user")
        return _again(job.id, tasks.deadline_priority(job.deadline), m, seen, session=s, scope=scope)


def reject(draft_id: int, *, withdraw: bool = False, seen: dict | None = None) -> None:
    with db.session() as s:
        review.writer(s)
        if review.request(s, f"draft:{draft_id}:reject", seen, withdraw):
            return
        d = _edit(s, draft_id, seen)
        review.review(s, review.current(s, d), "rejected")
        for task in s.query(Task).filter_by(kind="apply", ref=f"job:{d.application.job_id}", status="queued"):
            task.status = "cancelled"
        d.review_status = "rejected"
        app = d.application
        from . import supplements

        if sheet := s.get(supplements.SupplementSheet, app.id):
            supplements.update(sheet, sheet.items, "returned", "check")
            supplements.sync_card(s, d, sheet)
        left = [x for x in app.drafts if x.id != d.id and x.review_status in ("pending", "approved")]
        if withdraw:
            lifecycle.move(app, "withdrawn", source="user")
        elif left:
            lifecycle.move(app, "needs_input" if left[-1].unresolved else "draft_ready", source="user")
        elif lifecycle.move(app, "returned", source="user"):
            # No record is waiting any more: the posting reads "not applied" again, and says what was done and what there is to do.
            app.last_event = T("server.drafts.youSentTheDraft")


def reanswer(draft_id: int, *, seen: dict) -> int:
    from . import tasks

    scope = f"draft:{draft_id}:reanswer"
    with db.session() as s:
        review.writer(s)
        if prior := review.request(s, scope, seen):
            return int(prior.result_ref or 0)
        d = _edit(s, draft_id, seen)
        from . import supplements
        if supplements.pending(s, d.application_id):
            raise review.Conflict("material_pending")
        # (the applicant asks for the record to be made again: that one waits for their approval of the new one)
        m = _changed(s, d, "revision_requested", requeue=False, keep_approval=False)
        job = d.application.job
        return _again(job.id, tasks.deadline_priority(job.deadline), m, seen, review_only=True, session=s, scope=scope)


def execute(draft_id: int, *, seen: dict) -> int:
    from . import tasks

    scope = f"draft:{draft_id}:execute"
    with db.session() as s:
        review.writer(s)
        if prior := review.request(s, scope, seen):
            return int(prior.result_ref or 0)
        d = s.get(Draft, draft_id)
        if not d:
            raise KeyError(draft_id)
        review.check(review.latest(s, d), seen)
        app, job = d.application, d.application.job
        if d.review_status != "approved":
            raise review.Conflict("approval_required")
        if app.status in SENT:
            raise review.Conflict("already_sent")
        if app.status == "executing" or _being_worked(app.job_id):
            raise review.Conflict("sending")
        if app.status == UNKNOWN:
            if seen.get("not_submitted") is not True:
                raise review.Conflict("confirmation_required")
            review.resolve_unknown(s, app.id, seen={**(seen.get("resolution") or {}), "not_submitted": True,
                                                     "request_id": seen["request_id"]})
            lifecycle.move(app, "approved", source="user", not_sent=True, note=T("server.api.main.youConfirmedThatThe"))
        m = review.require_approved(s, d)
        lifecycle.move(app, "approved", source="user")
        return _again(job.id, tasks.deadline_priority(job.deadline), m, seen, session=s, scope=scope)


def batch_reason(error: Exception) -> str:
    if isinstance(error, Unanswered):
        return "unanswered"
    return error.reason if isinstance(error, review.Conflict) else "invalid_draft"


def batch(action: str, body: dict) -> dict:
    if action not in ("approve", "withdraw", "rebuild"):
        raise review.Conflict("invalid_request", 400)
    done, errors, results = [], {}, []
    for item in review.batch_items(body):
        did = item.get("draft_id") or item.get("id")
        try:
            if action == "approve":
                approve(int(did), seen=item)
            elif action == "withdraw":
                reject(int(did), withdraw=True, seen=item)
                for kind in ("answer", "submit", "failed"):
                    notify.close_todos(kind, f"draft:{did}")
            else:
                reanswer(int(did), seen=item)
            done.append(did)
            results.append({"id": did, "status": 200})
        except (KeyError, TypeError, ValueError, review.Conflict) as e:
            message = batch_reason(e)
            errors[str(did)] = message
            results.append({"id": did, "status": getattr(e, "status_code", 400), "reason": message})
    return {"approved" if action == "approve" else "done": done, "errors": errors, "results": results}


def undo(app_id: int) -> None:
    """An application for which nothing was recorded is taken away again, so that the posting reads "not applied". The
    record of its status changes goes with it (it only says "work began"), and mail that was linked to it is kept
    without the link. Its case file (mail_cases) goes too: what its mails taught it is about an application that is no
    more - not mail_cases.forget_mail, which records that the applicant said a mail was not that application's."""
    with db.session() as s:
        a = s.get(Application, app_id)
        if a is None or a.drafts:
            return
        s.query(ApplicationEvent).filter_by(application_id=app_id).delete()
        s.query(MailEvent).filter_by(application_id=app_id).update({"application_id": None})
        s.query(MailCaseEntry).filter_by(application_id=app_id).delete()
        s.delete(a)
