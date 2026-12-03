"""Ask whether a recently elapsed interview or assessment took place.

The date alone supplies no completion evidence. The applicant's answer is stored with the occurrence and shown
on the application timeline. For a linked recruitment round, only current, attributable answers can update
execution. Older standalone calendar cards retain their application-stage behavior.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import clock, db, lifecycle, notify, recruitment, reminders
from .models import EVENT_FOLLOWUPS, RANK, Application, RecruitmentRound, Todo, now

KIND = "checkin"
AFTER = {"interview": timedelta(hours=1), "assessment": timedelta(0)}      # how long after its time the card comes
RECENT = timedelta(days=7)        # an item over longer ago than this is not asked about any more
FEELINGS = ("good", "ok", "bad")


def ask_due(at: datetime | None = None) -> int:
    """Cards for the interviews and assessments whose time just passed, not answered and not asked yet."""
    here = at or clock.now()
    made = 0
    with db.session() as s:
        items = [(t.id, t.title, dict(t.payload or {}), t.due_at, t.round_id) for t in s.query(Todo).filter(Todo.kind == "followup", Todo.status != "dismissed", Todo.due_at.isnot(None))]
    for tid, title, p, due, round_id in items:
        wait = AFTER.get(str(p.get("category") or ""))
        when = due.isoformat(timespec="minutes")      # (this occurrence: a new date is asked about again)
        if (wait is None or p.get("cancelled") or p.get("recruitment_inactive") or p.get("tracking_only") or p.get("assessment_expired")
                or p.get("deadline", {}).get("status", "confirmed") != "confirmed"
                or p.get("recruitment_event_status") == "completed" or p.get("checkin_asked") == when
                or (p.get("checkin") or {}).get("for") == when):
            continue
        # a whole day (the mail gave a date, no time): once that day is over; else an hour after an interview began,
        # at an assessment's deadline
        end_at = p.get("end_at")
        end = (due + timedelta(days=1) if p.get("date_only") or p.get("all_day")
               else datetime.fromisoformat(end_at) if end_at else due + wait)
        if not (end <= here <= end + RECENT):
            continue
        with db.session() as s:
            hiring_round = s.get(RecruitmentRound, round_id) if round_id is not None else None
            a = s.get(Application, hiring_round.application_id) if hiring_round is not None else None
            if (hiring_round is not None and recruitment.round_stopped(hiring_round)
                    or a is not None and recruitment.lifecycle_of(a, has_rounds=True) in recruitment.TERMINAL):
                continue
        card_id = notify.add_todo(KIND, title, body="", ref=f"{KIND}:{tid}", payload={"item_id": tid, "category": p["category"], "application_id": p.get("application_id"), "for": when})
        with db.session() as s:
            t = s.get(Todo, tid)
            if (card := s.get(Todo, card_id)) is not None:
                card.round_id = round_id
            t.payload = {**(t.payload or {}), "checkin_asked": when}
        made += 1
    return made


def answer(card_id: int, *, done: bool, feeling: str = "", note: str = "") -> dict[str, Any]:
    """The applicant's answer: kept with the calendar item; a done one is marked done there and moves its application
    on to that stage; the card closes. Returns {done, moved} - and, when the round took place, session_id (its
    preparation session, null when it has none) and todo_id (the calendar item: "write a debrief" makes the session
    from it when there is none)."""
    feeling = feeling if done and feeling in FEELINGS else ""      # (how it went: of what took place)
    with db.session() as s:
        card = s.get(Todo, card_id)
        if card is None or card.kind != KIND:
            raise KeyError(card_id)
        p = dict(card.payload or {})
        item = s.get(Todo, int(p.get("item_id") or 0))
        if item is None:
            raise KeyError(card_id)
        cat = str((item.payload or {}).get("category") or p.get("category") or "")
        # (the occurrence the card asked about - the item may have been moved since: the answer is about that one)
        current = item.due_at.isoformat(timespec="minutes") if item.due_at else ""
        asked = str(p.get("for") or current)
        said = {"done": bool(done), "feeling": feeling, "note": str(note or "").strip()[:500], "at": now().isoformat(), "for": asked}
        # (the latest answer, and every answer of the item - one for each time it was to take place)
        item.payload = {**(item.payload or {}), "checkin": said, "checkins": [*((item.payload or {}).get("checkins") or []), said]}
        if done and item.status == "open" and asked == current:      # (moved since: the new date is still ahead)
            item.status, item.done_at = "done", now()
        moved = False
        app_id = (item.payload or {}).get("application_id") or p.get("application_id")
        if item.round_id and asked == current and reminders.reminders_active(item):
            hiring_round = s.get(RecruitmentRound, item.round_id)
            a = s.get(Application, hiring_round.application_id) if hiring_round is not None else None
            if (hiring_round is not None and a is not None and recruitment.lifecycle_of(a, has_rounds=True) not in recruitment.TERMINAL
                    and not recruitment.round_stopped(hiring_round)):
                item.payload = {**(item.payload or {}), "recruitment_event_status": "completed" if done else "missed"}
                if not done and item.status == "open":
                    item.status, item.done_at = "done", now()
                siblings = [t for t in s.query(Todo).filter(Todo.round_id == item.round_id, Todo.id != item.id, Todo.kind == "followup")
                            if t.due_at is not None and not (t.payload or {}).get("tracking_only") and not (t.payload or {}).get("cancelled")]
                if done and all((t.payload or {}).get("recruitment_event_status") == "completed" for t in siblings):
                    recruitment.update(s, hiring_round, source="user", execution_status="completed")
                    moved = True
                elif not done and not siblings:
                    recruitment.update(s, hiring_round, source="user", execution_status="missed")
                    moved = True
        if done and app_id and item.round_id is None:
            a = s.get(Application, int(app_id))
            if a is not None and cat in RANK and RANK.get(a.status, 0) < RANK[cat]:
                moved = lifecycle.move(a, cat, source="user")
        card.status, card.done_at = "done", now()
        out: dict[str, Any] = {"done": bool(done), "moved": moved}
        if done and cat in EVENT_FOLLOWUPS:
            # (the round took place: the interface offers its debrief - in the round's preparation when there is one,
            # else made on demand from the calendar item; nothing is made here)
            from .models import PrepSession

            query = s.query(PrepSession.id)
            if item.round_id:
                query = query.filter(PrepSession.round_id == item.round_id)
            else:
                query = query.filter((PrepSession.todo_id == item.id) | (PrepSession.key == f"todo:{item.id}"))
            prep = query.order_by(PrepSession.id).first()
            out["session_id"] = prep[0] if prep is not None else None
            out["todo_id"] = item.id
    return out
