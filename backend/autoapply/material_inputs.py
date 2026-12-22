"""Pin the read set at enqueue and check that the same worker still owns publication."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import threading

from fastapi import HTTPException
from sqlalchemy import select

from . import db, knowledge
from .models import Job, Task

_active = ContextVar("generation", default=None)
profile_lock = threading.RLock()


def profile_revision(doc="profile") -> str:
    if doc not in knowledge.DOCS:
        raise HTTPException(400, "unknown_document")
    return hashlib.sha256(knowledge.read(doc).encode()).hexdigest()


def check_profile(body, doc="profile"):
    # (the version a caller read guards its save; a caller that names none is served - see material_versions.check)
    if not body.get("expected_revision"):
        return
    if body["expected_revision"] != profile_revision(doc):
        raise HTTPException(409, "profile_changed")


def resume(s, job_id, *, instructions=None):
    """A budget extension, a note and a handoff resume the original operation."""
    from . import consents

    previous = s.query(Task).filter_by(kind="apply", ref=f"job:{job_id}").order_by(Task.id.desc()).first()
    values = (previous.payload or {}) if previous else {}
    keys = ("input_id", "consent_ids", "auto_prepare", "manifest_id", "expected_revision", "apply_entry", "profile_revision",
            "review_only", "continuation", "verified_manifest_id", "instructions", "browser_backend")
    result = {"job_id": job_id, **{k: values[k] for k in keys if k in values}}
    if instructions is not None:
        result["instructions"] = instructions
    current = consents.bind(s, "apply", "", {"job_id": job_id})["consent_ids"]
    grants = dict(result.get("consent_ids") or {})
    if current.get("web") == -1:
        grants["web"] = -1
    result["consent_ids"] = grants
    return result


def bind(s, kind, payload):
    result = dict(payload)
    if kind == "profile_init":
        result.setdefault("expected_revision", profile_revision())
    elif kind in ("apply", "mail_reply") or kind in ("cover_letter", "tailor") and not result.get("input_id"):
        if not result.get("manifest_id") or result.get("review_only") or result.get("continuation"):
            result.setdefault("profile_revision", profile_revision())
    if kind == "apply" and result.get("job_id"):
        from . import delivery_review
        job = s.get(Job, result["job_id"])
        if job:
            app = job.application
            prior = delivery_review.latest(s, app.drafts[-1]) if app and app.drafts else None
            result.setdefault("read_manifest_id", prior.id if prior else 0)
            if prior and prior.items_json and all(i.get("recovered") for i in prior.items_json) and not result.get("input_id"):
                result["restore_files"] = prior.id
                from . import material_plans
                if not result.get("manifest_id"):
                    result.setdefault("expected_revision", material_plans.job_revision(job))
                    result.setdefault("apply_entry", [job.apply_url, job.channel])
                return result
    if kind == "apply" and not (result.get("input_id") or result.get("manifest_id")) and result.get("job_id"):
        from . import material_plans
        from .models import UNKNOWN, Document

        job = s.get(Job, result["job_id"])
        if job and not (job.application and job.application.status == UNKNOWN):
            result.setdefault("expected_revision", material_plans.job_revision(job))
            result.setdefault("apply_entry", [job.apply_url, job.channel])
            if s.query(Document.id).filter_by(active=1, job_id=None).first():
                channel = "mail" if job.channel == "email" else "portal" if job.channel == "PD Portal" or job.ats == "pdportal" else "web"
                selection = material_plans.files_for_job(s, job, channel=channel)
                if selection["version_ids"]:
                    plan = material_plans.create(s, job, {"method": "direct", "expected_revision": result["expected_revision"],
                                                          "version_id": selection["version_ids"][0], "channel": channel})
                    result["input_id"] = plan.id
    return result


@contextmanager
def running(task):
    token = _active.set((task.id, task.attempts, task.kind, task.payload or {}))
    try:
        yield
    finally:
        _active.reset(token)


def active_input():
    return _active.get()[3].get("input_id") if _active.get() else None


def tailoring_locked():
    """Does this run's plan fix the résumé file? Only a plan that adjusts or composes one does; the plan every
    application gets by default ("direct": a library file as it is) leaves the agent free to tailor."""
    input_id = active_input()
    if not input_id:
        return False
    from .models import MaterialInput

    with db.session() as s:
        record = s.get(MaterialInput, input_id)
        return bool(record and (record.constraints_json or {}).get("method") in ("adjust", "compose"))


def active_grants():
    return _active.get()[3].get("consent_ids", {}) if _active.get() else {}


def check_task(s):
    active = _active.get()
    if not active:
        return
    tid, attempts, kind, payload = active
    state = s.execute(select(Task.status, Task.attempts).where(Task.id == tid)).first()
    if not state or state != ("running", attempts):
        raise HTTPException(409, "task_superseded")
    if kind == "profile_init":
        check_profile(payload)
    # A profile saved while something was written does not discard it: the file is published, and its record says
    # which profile revision it was written from (the payload's "profile_revision").
    if kind == "apply" and "read_manifest_id" in payload:
        from . import delivery_review
        job = s.get(Job, payload["job_id"])
        app = job.application if job else None
        current = delivery_review.latest(s, app.drafts[-1]) if app and app.drafts else None
        if payload["read_manifest_id"] != (current.id if current else 0):
            raise HTTPException(409, "version_changed")
    # The posting's text being read again (its description, deadline, place) does not fail an application: the
    # address it is applied at or the way it is applied changing does (as agent/work.py check_access).
    if kind == "apply" and payload.get("job_id") and not payload.get("manifest_id"):
        job = s.get(Job, payload["job_id"])
        if not job or ("apply_entry" in payload and list(payload["apply_entry"]) != [job.apply_url, job.channel]):
            raise HTTPException(409, "posting_changed")
    if payload.get("input_id"):
        from . import delivery_review
        from .models import MaterialInput
        job = s.get(Job, payload["job_id"])
        if kind == "apply":
            problems = delivery_review.plan_problems(s, job, s.get(MaterialInput, payload["input_id"]))
            if problems:
                raise HTTPException(409, problems[0])
        else:
            from . import material_plans
            material_plans.require_input(s, job, payload["input_id"])
