"""Task handlers: the glue between the queue and the modules."""

from __future__ import annotations

from .say import say as T

from typing import Any

from . import db, discover, knowledge, lifecycle, mail, messages, notify, profile_init, scoring, tasks
from .errors import NeedsHuman
from .models import Application, Task
from .tasks import asked_again, enqueue, handler


@handler("career_recheck")
def _recheck(t: Task) -> dict[str, Any]:
    from . import careers_review
    return careers_review.execute(t)


@handler("careers")
def _careers(t: Task) -> dict[str, Any]:
    from . import careers

    return careers.execute(t.id, attempt=t.attempts)


@handler("discover")
def _discover(t: Task) -> dict[str, Any]:
    from . import consents
    if t.ref == "schedule" and not consents.still_valid(t.payload, "schedule"):
        return {"skipped": "schedule_changed"}
    return discover.run()


@handler("profile_init")
def _profile_init(t: Task) -> dict[str, Any]:
    try:
        return profile_init.run(str(t.payload.get("notes") or ""))
    except Exception:
        profile_init.failed()
        raise


@handler("score")
def _score(t: Task) -> dict[str, Any]:
    if scoring.nobody_to_score_for():       # (said on a card; scoring is queued again when the profile is there)
        return {"waits_for_profile": True}
    if t.payload.get("job_id"):
        out = scoring.score_job(int(t.payload["job_id"]))
        return out or {"skipped": "no description"}
    out = scoring.score_pending()
    if out.get("remaining"):  # the per-run cap keeps one task short; the rest follows at once - or, after the model ran out, in a while
        tasks.enqueue_later("score", ref="unscored", minutes=30 if out.get("stopped") else 1, priority=150)
    return out


@handler("directions")
def _directions(t: Task) -> dict[str, Any]:
    """Postings labelled before the fixed list of fields (or by a table brought in): sorted into it by the model."""
    from . import directions

    out = directions.sort_unsorted()
    if out["left"] and out["sorted"]:      # (on to the rest; a round that sorted nothing is not repeated at once)
        tasks.enqueue_later("directions", ref="unsorted", minutes=1, priority=180)
    return out


@handler("notes")
def _notes(t: Task) -> dict[str, Any]:
    """A site's notes, many by now: written into one account of how it is worked (sites.distill)."""
    from . import sites

    return sites.distill(str((t.payload or {}).get("key") or t.ref))


@handler("apply")
def _apply(t: Task) -> dict[str, Any]:
    """One application, worked by the agent from the posting to the confirmation - or as far as this run gets
    (agent/work.py). Whatever started it - a posting that scored well, the applicant's "apply", their answer to a
    question, their approval, their note on the record - it is the same task: the agent reads where the application
    stands and goes on from there."""
    from .agent import work

    from . import consents
    if t.payload.get("auto_prepare") and not consents.still_valid(t.payload, "prepare"):
        from .models import Job
        with db.session() as s:
            j = s.get(Job, t.payload["job_id"])
            if j and not j.application and j.status == "queued":
                j.status = "scored"
        return {"skipped": "preparation_changed"}
    if knowledge.blank() or not t.payload.get("input_id"):
        # A reviewed finished résumé can be used directly, even before a profile exists.
        from . import material_plans
        from .models import Job, UNKNOWN

        files = None
        with db.session() as s:
            job = s.get(Job, t.payload["job_id"])
            verifying = job and job.application and job.application.status == UNKNOWN
            if job and not verifying and not t.payload.get("manifest_id") and not t.payload.get("restore_files"):
                channel = "mail" if job.channel == "email" else "portal" if job.channel == "PD Portal" or job.ats == "pdportal" else "web"
                files = material_plans.files_for_job(s, job, t.payload.get("input_id"), channel=channel)
        # Two résumés that fit equally are no reason to wait: the run uses the default, else the newest, and notes it
        # (material_selection.select, agent/work.py: _resume_choice). A "tie" from an older selection is not a stop either.
        if files and not files["document_ids"] and files["reason"] != "tie" and knowledge.blank():
            raise NeedsHuman(T("server.handlers.yourProfileIsStill"), kind="profile", waits_for=profile_init.wanted())
    return work.work(int(t.payload["job_id"]), task_id=t.id, instructions=str(t.payload.get("instructions") or ""))


@handler("mail_reply")
def _mail_reply(t: Task) -> dict[str, Any]:
    """Write the reply to an employer's mail that asks the applicant something (outbox.draft_reply)."""
    from . import outbox

    return outbox.draft_reply(int(t.payload["todo_id"]), task_payload=t.payload)


@handler("cover_letter")
def _cover_letter(t: Task) -> dict[str, Any]:
    from . import materials
    from .models import Job

    job_id = int(t.payload["job_id"])
    doc = materials.existing_cover_letter(job_id)
    key = t.payload["request_key"]
    if not doc or doc.get("request_key") != key:
        with db.session() as session:
            job = session.get(Job, job_id)
            session.expunge(job)
        plan = {"input_id": t.payload["input_id"]} if t.payload.get("input_id") else {}
        doc = materials.make_cover_letter(job, instructions=t.payload.get("instructions", ""), request_key=key, **plan)
    return {"document_id": doc["id"]}


@handler("tailor")
def _tailor(t: Task) -> dict[str, Any]:
    """Write (or rewrite) the tailored résumé for one job."""
    from . import tailor
    from .models import Job

    job_id = int(t.payload["job_id"])
    with db.session() as s:
        job = s.get(Job, job_id)
        s.expunge(job)
    plan = {"input_id": t.payload["input_id"]} if t.payload.get("input_id") else {}
    doc = tailor.make(job, instructions=t.payload.get("instructions", ""), **plan)
    info = doc["tailor"]
    notify.send("task_result", messages.tailored(f"{job.company} · {job.title}", focus=info["focus"], problems=info["problems"]), ref=f"job:{job_id}")
    # (one that passed is among the files of the agent's next run on this application, and the run is told to use it: agent/work.py)
    return {"document_id": doc["id"], "changes": len(info["changes"]), "current": bool(doc["current"]), "problems": info["problems"]}


@handler("mail")
def _mail(t: Task) -> dict[str, Any]:
    if t.ref.startswith("confirm:") and t.ref[8:].isdigit():      # a look for one application's confirmation: only while it is waited for
        from .models import SENT, UNKNOWN, Application

        with db.session() as s:
            app = s.get(Application, int(t.ref[8:]))
            if app is None or app.status not in ("submitted", UNKNOWN):
                return {"skipped": "the application is confirmed already"}
    if t.payload.get("place"):      # an application went out: the mail waiting for it placed again (no mailbox read)
        return mail.place_again()
    try:
        if t.payload.get("history"):      # the mail from before the program read it (mail.read_back): once, or a span asked for
            from datetime import datetime as _dt, timezone as _tz

            day = lambda k: _dt.fromisoformat(str(t.payload[k])).replace(tzinfo=_tz.utc) if t.payload.get(k) else None  # noqa: E731
            return mail.read_back(day("since"), day("until"))
        out = mail.track(days=int(t.payload.get("days", 3)), quick=bool(t.payload.get("quick")))
        if mail.back_due() is not None:      # (older applications since the last look: their mail is read back too)
            tasks.enqueue("mail", ref="history", payload={"history": True}, priority=150)
        if out.get("skipped"):
            return out
        # The mail still on a "which application is this?" card placed again, mails placed wrong moved, and a
        # confirmation read while the application was taken for unsent counted (reconcile): every check.
        again = mail.place_again()
        fixed = again["settled"]
        out = {**out, **({"placed_again": again["placed_again"]} if again["placed_again"] else {}), **({"moved": again["moved"]} if again["moved"] else {})}
        return {**out, "status_updates": out["status_updates"] + fixed} if fixed else out
    except mail.MailNotConfigured as e:
        return {"skipped": str(e)}
    except Exception as e:
        from . import mailbox

        # (Gmail's only: an IMAP mailbox is reached directly, its server named by its own error)
        if mailbox.kind() != "gmail_api" or not mail.no_answer(e):
            raise
        from . import net

        how = net.describe()["in_effect"] or "a direct connection"
        raise mail.GmailUnreachable(f"cannot reach Gmail through {how}: {type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}") from e


@handler("site_status")
def _site_status(t: Task) -> dict[str, Any]:
    """An e-mail that names no posting: read the employer's own list of the applicant's applications to tell which it is."""
    from . import sitestatus

    return sitestatus.resolve(str(t.payload["message_id"]))


# --- preparation for a hiring round (prep/): its own lane of the queue (tasks.PREPARATION) ------------------------------

@handler("prep_research")
def _prep_research(t: Task) -> dict[str, Any]:
    """Research what is publicly known about a session's round (prep/research.py). When it fails, the session says so
    (its research would otherwise read "queued" or "running" for ever)."""
    from .prep import research, sessions

    sid = int(t.payload["session_id"])
    if t.payload.get("todo_id") and t.payload.get("source_id"):
        return research.analyze_excerpt(int(t.payload["todo_id"]), str(t.payload["excerpt"]), t.payload.get("browser_source"))
    focus = t.payload.get("focus")
    try:
        if focus:       # (a research of one part: the research must take it - else it would quietly research everything)
            import inspect

            if "focus" not in inspect.signature(research.run).parameters:
                raise RuntimeError("a research of one part is not there yet (prep.research.run(focus=...))")
            return research.run(sid, str(t.payload.get("mode") or "quick"), focus=focus)
        return research.run(sid, str(t.payload.get("mode") or "quick"))
    except Exception as e:
        try:
            if sessions.research_state(sid) in ("queued", "running"):
                from .models import now as _now

                sessions.note_research(sid, state="failed", error=f"{type(e).__name__}: {str(e)[:300]}", finished_at=_now().isoformat(timespec="seconds"))
        except KeyError:
            pass        # (the session was deleted meanwhile)
        raise


def _prep_part(module: str, name: str) -> Any:
    """A function of a part of the preparation that may not be written yet: a task that needs it fails saying so (and
    can be run again once it is there) instead of failing on an import."""
    import importlib

    try:
        mod = importlib.import_module(f".prep.{module}", __package__)
    except ModuleNotFoundError as e:
        if e.name != f"{__package__}.prep.{module}":
            raise
        mod = None
    fn = getattr(mod, name, None) if mod is not None else None
    if fn is None:
        raise RuntimeError(f"this part of the preparation is not there yet (prep.{module}.{name})")
    return fn


@handler("prep_generate")
def _prep_generate(t: Task) -> dict[str, Any]:
    """Preparation material (prep/materials.py): payload["what"] is "plan" {session_id}, "artifact" {session_id, kind,
    objective} or "regenerate" {artifact_id}; "synthesize" {session_id} (research.synthesize: what the claims add up
    to), "convert" {artifact_id} (convert.run: a Markdown piece made typed), "assist" {action, question_id |
    artifact_id | attempt_id, session_id} (assist.run)."""
    from .prep import materials

    p, what = t.payload or {}, str((t.payload or {}).get("what") or "")
    if what == "plan":
        return materials.plan(int(p["session_id"]))
    if what == "artifact":
        args = (int(p["session_id"]), str(p["kind"]), str(p.get("objective") or ""))
        return materials.generate(*args, plan_item_id=str(p["plan_item_id"])) if p.get("plan_item_id") else materials.generate(*args)
    if what == "stories":
        return _prep_part("stories", "generate")(int(p["session_id"]))
    if what == "regenerate":
        return materials.regenerate(int(p["artifact_id"]))
    if what == "synthesize":
        return _prep_part("research", "synthesize")(int(p["session_id"]))
    if what == "convert":
        return _prep_part("convert", "run")(int(p["artifact_id"]))
    if what == "assist":
        return _prep_part("assist", "run")({k: v for k, v in p.items() if k != "what"})
    raise ValueError(f"prep_generate: unknown what {what!r}")


@handler("prep_evaluate")
def _prep_evaluate(t: Task) -> dict[str, Any]:
    """The model's feedback on a practice answer (prep/practice.py)."""
    from .prep import practice

    return practice.evaluate(int(t.payload["attempt_id"]))


@handler("prep_reflect")
def _prep_reflect(t: Task) -> dict[str, Any]:
    """The model's draft of a debrief after a round (prep/experience.py)."""
    from .prep import experience

    return experience.write_draft(int(t.payload["experience_id"]))


def resume_waiting(*handled: str) -> int:
    """The applicant has dealt with something: put the tasks that waited for it back in the queue.

    ``handled``: what was dealt with, as the cards are filed ("account:idp:google", "job:718"). A task is resumed when
    that is what it waited for - or when it is not known what it waited for (tasks from before this was recorded).
    Signing in to Google no longer sends the tasks that wait for the university portal off to fail again.
    Without ``handled``, every waiting task is resumed (the applicant says: try them all again)."""
    from .models import Job

    n = 0
    with db.session() as s:
        again: set[int] = set()
        every = not handled
        for t in s.query(Task).filter_by(status="waiting_human"):
            waits = str((t.payload or {}).get("waits_for") or "")
            if not every and waits and waits not in handled:
                continue
            t.status, t.error = "queued", ""
            asked_again(t)      # (the applicant dealt with what it waited for: it is theirs from here)
            if t.kind == "profile_init" and not (t.payload or {}).get("expected_revision"):
                # A task from the version before names no revision of the profile. Taken up now, on the applicant's
                # word, it is about the profile as it is now. (It ended "428 revision_required".)
                from . import material_inputs

                t.payload = {**(t.payload or {}), "expected_revision": material_inputs.profile_revision()}
            n += 1
            kind, _, num = t.ref.partition(":")
            if kind == "application" and num.split(":")[0].isdigit():
                again.add(int(num.split(":")[0]))
            elif kind == "job" and num.isdigit():
                j = s.get(Job, int(num))
                if j is not None and j.application is not None:
                    again.add(j.application.id)
        for a in s.query(Application).filter_by(status="needs_human"):
            if every or a.id in again:
                lifecycle.move(a, "approved" if any(d.review_status == "approved" for d in a.drafts) else "recon", source="resume")
    if n:
        from . import tasks

        tasks._wake.set()
    return n


__all__ = ["enqueue", "resume_waiting"]


@handler("supplement")
def _supplement(t: Task) -> dict[str, Any]:
    from . import supplement_build

    return supplement_build.generate(t)
