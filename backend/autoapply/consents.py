"""Action grants. A preference, a queue item and a grant have different lifetimes."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text

from . import db
from .models import ActionConsent, RequestReceipt, Setting, Task, now

CHOICES = {"scan": ("off", "once"), "schedule": ("off", "on"), "prepare": ("off", "on"),
           "web": ("approve", "auto", "hand_over"), "mail": ("review", "auto")}
KEYS = {"submit.policy": "web", "mail.send": "mail", "schedule.discover_minutes": "schedule",
        "queue.min_score_for_draft": "prepare"}


def _latest(s, action: str) -> ActionConsent | None:
    return s.query(ActionConsent).filter_by(action=action).order_by(ActionConsent.revision.desc()).first()


def _read(row: ActionConsent | None, action: str) -> dict:
    choice = row.choice if row and not row.revoked_at else CHOICES[action][0]
    if choice not in CHOICES[action]:
        choice = CHOICES[action][0]
    paused = bool(row and row.origin == "legacy" and not row.confirmed_at and choice in ("auto", "on", "once"))
    return {"choice": CHOICES[action][0] if paused else choice, "revision": row.revision if row else 0,
            "origin": row.origin if row else "default", "paused": paused}


def view(s) -> dict:
    return {"actions": {a: _read(_latest(s, a), a) for a in CHOICES}}


def current(action: str) -> dict:
    with db.session() as s:
        return _read(_latest(s, action), action)


def enabled(action: str) -> bool:
    return current(action)["choice"] in ("on", "once", "auto")


def revision(action: str) -> int:
    return current(action)["revision"]


def _record(s, action, choice, origin, *, confirmed=True):
    old = _latest(s, action)
    if old and not old.revoked_at:
        old.revoked_at = now()
    row = ActionConsent(action=action, choice=choice, revision=1 + (old.revision if old else 0),
                        origin=origin, confirmed_at=now() if confirmed else None)
    s.add(row)
    s.flush()
    return row


def programmatic_choice(s, key, value):
    """The local programmatic setting entry point. Profile, imports and general settings are preferences only."""
    action = KEYS[key]
    if action == "prepare":
        value = "on" if float(value) <= 10 else "off"
    if action == "schedule":
        value = "on" if int(value) > 0 else "off"
    if value not in CHOICES[action]:
        raise ValueError("invalid consent choice")
    _record(s, action, value, "local")


def migrate():
    """An old wizard could set auto without asking. Keep that value as evidence, not a fresh grant."""
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        if s.get(Setting, "migrated.action_consents.v1"):
            return
        for key, action in KEYS.items():
            stored = s.get(Setting, key)
            if not stored or _latest(s, action):
                continue
            value = db._loads(stored.value)
            if action == "schedule":
                value = "on" if value else "off"
            if action == "prepare":
                value = "on" if isinstance(value, (int, float)) and value <= 10 else "off"
            if value not in CHOICES[action]:
                value = CHOICES[action][0]
            _record(s, action, value, "legacy", confirmed=False)
            if action in ("web", "mail") and value == "auto":
                stored.value = db._dumps(CHOICES[action][0])
        s.add(Setting(key="migrated.action_consents.v1", value="true"))


def _receipt(s, scope: str, body: dict):
    rid = body.get("request_id")
    if not isinstance(rid, str) or not rid.strip() or len(rid) > 128:
        raise HTTPException(428, "request_id_required")
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    existing = s.query(RequestReceipt).filter_by(scope=scope, request_id=rid).first()
    if existing and existing.payload_digest != digest:
        raise HTTPException(409, "request_id_reused")
    return existing or RequestReceipt(scope=scope, request_id=rid, payload_digest=digest, status="done")


def choose(action: str, body: dict) -> dict:
    if action not in CHOICES or body.get("choice") not in CHOICES[action]:
        raise HTTPException(422, "invalid_choice")
    if "expected_revision" not in body:
        raise HTTPException(428, "revision_required")
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        receipt = _receipt(s, f"consent:{action}", body)
        if receipt.id:
            return json.loads(receipt.result_ref)
        old = _latest(s, action)
        rev = body["expected_revision"]
        if type(rev) is not int or rev != (old.revision if old else 0):
            raise HTTPException(409, "consent_changed")
        choice = body["choice"]
        _record(s, action, choice, "user")
        if action in ("web", "mail"):
            key = "submit.policy" if action == "web" else "mail.send"
            s.merge(Setting(key=key, value=db._dumps(choice)))
        result = view(s)
        receipt.result_ref = json.dumps(result)
        s.add(receipt)
    if action == "schedule":
        from . import tasks
        tasks.reschedule()
    return result


def scan_once(body: dict) -> int:
    """Consume the one-shot choice and queue the work in one transaction, including retry evidence."""
    from . import tasks
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        receipt = _receipt(s, "scan_once", {k: body.get(k) for k in ("request_id", "scan_revision")})
        if receipt.id:
            return int(receipt.result_ref)
        row = _latest(s, "scan")
        rev = body.get("scan_revision")
        if type(rev) is not int or not row or row.revision != rev or not row.confirmed_at or row.revoked_at or row.choice != "once":
            raise HTTPException(409, "scan_not_confirmed")
        task = Task(kind="discover", ref="manual", payload={"_by_hand": True, "scan_revision": rev}, priority=20)
        s.add(task)
        _record(s, "scan", "off", "used")
        receipt.result_ref = str(task.id)
        s.add(receipt)
    tasks._wake.set()
    return task.id


def company_revision(names):
    return hashlib.sha256(json.dumps(names, ensure_ascii=False).encode()).hexdigest()


def save_companies(names, body):
    """The requester must have seen the exact exception list that is being replaced."""
    if not isinstance(names, list) or any(not isinstance(n, str) or not n.strip() for n in names):
        raise HTTPException(422, "invalid_company_list")
    if not body.get("expected_revision"):
        raise HTTPException(428, "revision_required")
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        receipt = _receipt(s, "manual_companies", {"request_id": body.get("request_id"),
                           "names": names, "expected_revision": body["expected_revision"]})
        if receipt.id:
            return
        key = "policy.manual_companies"
        stored = s.get(Setting, key)
        previous = db._loads(stored.value) if stored else []
        if body["expected_revision"] != company_revision(previous):
            raise HTTPException(409, "consent_changed")
        if names != previous:
            s.merge(Setting(key=key, value=db._dumps(names)))
        s.add(receipt)


def bind(s, kind: str, ref: str, payload: dict) -> dict:
    """Never grant a queued operation permissions first chosen after it was queued."""
    actions = (["mail"] if kind == "mail_reply" else
               ["schedule"] if kind == "discover" and ref == "schedule" else
               ["web", "mail"] + (["prepare"] if payload.get("auto_prepare") else []) if kind == "apply" else [])
    if actions and "consent_ids" not in payload:
        grants = {a: row.revision if (row := _latest(s, a)) else 0 for a in actions}
        if kind == "apply" and payload.get("job_id"):
            from .models import Job
            job = s.get(Job, payload["job_id"])
            stored = s.get(Setting, "policy.manual_companies")
            names = db._loads(stored.value) if stored else []
            if job and any(name.strip().casefold() in (job.company or "").casefold() for name in names if name.strip()):
                grants["web"] = -1
        return {**payload, "consent_ids": grants}
    return payload


def still_valid(payload: dict, action: str) -> bool:
    state = current(action)
    return state["choice"] in ("on", "auto") and (payload.get("consent_ids") or {}).get(action) == state["revision"]
