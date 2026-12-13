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
_evidence = ContextVar("generation_facts", default=None)
profile_lock = threading.RLock()


def profile_revision(doc="profile") -> str:
    if doc not in knowledge.DOCS:
        raise HTTPException(400, "unknown_document")
    return hashlib.sha256(knowledge.read(doc).encode()).hexdigest()


def check_profile(body, doc="profile"):
    if not body.get("expected_revision"):
        raise HTTPException(428, "revision_required")
    if body["expected_revision"] != profile_revision(doc):
        raise HTTPException(409, "profile_changed")


def resume(s, job_id, *, instructions=None):
    """A budget extension, a note and a handoff resume the original operation."""
    from . import consents

    previous = s.query(Task).filter_by(kind="apply", ref=f"job:{job_id}").order_by(Task.id.desc()).first()
    values = (previous.payload or {}) if previous else {}
    keys = ("input_id", "consent_ids", "auto_prepare", "manifest_id", "expected_revision", "profile_revision",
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
                return result
    if kind == "apply" and not (result.get("input_id") or result.get("manifest_id")) and result.get("job_id"):
        from . import material_plans
        from .models import UNKNOWN, Document

        job = s.get(Job, result["job_id"])
        if job and not (job.application and job.application.status == UNKNOWN):
            result.setdefault("expected_revision", material_plans.job_revision(job))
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
    read_set = _evidence.set({})
    try:
        yield
    finally:
        _evidence.reset(read_set)
        _active.reset(token)


def remember_facts(job_id, application_id, requirements, refs):
    evidence = _evidence.get()
    if evidence is not None:
        evidence.setdefault(job_id, (application_id, requirements, refs))


def _verify_facts(s):
    from . import fact_review

    for application_id, requirements, refs in (_evidence.get() or {}).values():
        if not refs:
            continue
        current = [p["ref"] for p in fact_review.permitted(s, application_id, requirements)]
        if any(ref not in current for ref in refs):
            raise HTTPException(409, "facts_changed")


def active_input():
    return _active.get()[3].get("input_id") if _active.get() else None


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
    elif payload.get("profile_revision") and payload["profile_revision"] != profile_revision():
        raise HTTPException(409, "profile_changed")
    _verify_facts(s)
    if kind == "apply" and "read_manifest_id" in payload:
        from . import delivery_review
        job = s.get(Job, payload["job_id"])
        app = job.application if job else None
        current = delivery_review.latest(s, app.drafts[-1]) if app and app.drafts else None
        if payload["read_manifest_id"] != (current.id if current else 0):
            raise HTTPException(409, "version_changed")
    if kind == "apply" and payload.get("expected_revision") and not payload.get("manifest_id"):
        from . import material_plans
        job = s.get(Job, payload["job_id"])
        if not job or payload["expected_revision"] != material_plans.job_revision(job):
            raise HTTPException(409, "posting_changed")
    if payload.get("input_id"):
        from . import material_plans
        job = s.get(Job, payload["job_id"])
        material_plans.require_input(s, job, payload["input_id"])
