"""Notifications: the applicant's Telegram bot, their Discord bot (or a Discord webhook). A card goes out with the
buttons that can deal with it (actions.py); what comes back is bots.py's.

Four categories, each with its own switch in settings:
  task_started | todo | status_update | task_result

Messages never contain passwords, verification codes, or full profile data.
"""

from __future__ import annotations

from .say import say as T

import logging
from typing import Any, Protocol

import httpx

from . import db, messages, secrets
from .messages import Card
from .models import Notification, Todo

log = logging.getLogger("autoapply.notify")

CATEGORIES = ("task_started", "todo", "status_update", "task_result")
ALWAYS = {"interview", "assessment", "quota", "reminder", "summary", "update"}  # ("reminder": one the applicant set on the calendar)  # event tags that bypass the per-category switch (quota has its own switch: llm.quota_notify)


class Channel(Protocol):
    name: str

    def send(self, text: str) -> None: ...


class TelegramChannel:
    name = "telegram"

    def __init__(self, token: str, chat_id: str) -> None:
        self.token, self.chat_id = token, chat_id

    def _post(self, text: str, html: bool, buttons: list[dict[str, str]] | None = None) -> httpx.Response:
        from . import bots

        body: dict[str, Any] = {"chat_id": self.chat_id, "text": text[:4000], "disable_web_page_preview": True}
        if html:
            body["parse_mode"] = "HTML"
        if buttons:
            body["reply_markup"] = bots.tg_keyboard(buttons)
        return httpx.post(f"https://api.telegram.org/bot{self.token}/sendMessage", json=body, timeout=20)

    def send_card(self, card: Card, base_url: str, buttons: list[dict[str, str]] | None = None) -> str:
        r = self._post(card.html(base_url), True, buttons)
        if r.status_code == 400:  # markup rejected: the message still has to arrive
            r = self._post(card.plain(base_url), False, buttons)
        self._check(r)
        return str(((r.json() or {}).get("result") or {}).get("message_id") or "")

    def send(self, text: str) -> None:
        self._check(self._post(text, False))

    def _check(self, r: httpx.Response) -> None:
        if r.status_code != 200 or not r.json().get("ok"):
            raise RuntimeError(f"telegram {r.status_code}: {r.text[:200].replace(self.token, '•••')}")


class DiscordChannel:
    name = "discord"

    def send_card(self, card: Card, base_url: str, buttons: list[dict[str, str]] | None = None) -> str:
        from . import discord

        return discord.send(card, base_url, buttons)

    def send(self, text: str) -> None:
        from . import discord

        discord.send_text(text)


class DiscordWebhookChannel:
    name = "discord"

    def send_card(self, card: Card, base_url: str, buttons: list[dict[str, str]] | None = None) -> str:
        from . import discord

        discord.webhook_send(card, base_url)      # (a webhook carries no buttons: the card has its link)
        return ""

    def send(self, text: str) -> None:
        from . import discord

        discord.webhook_send(Card("🔔", text[:250], detail=text[250:]), str(db.get_setting("app.base_url")))


def _channels() -> list[Channel]:
    from . import discord

    out: list[Channel] = []
    token = secrets.get(secrets.TELEGRAM_TOKEN)
    chat = db.get_setting("notify.telegram_chat_id")
    if token and chat:
        out.append(TelegramChannel(token, str(chat)))
    if discord.configured() and db.get_setting("notify.discord_user_id"):
        out.append(DiscordChannel())
    elif secrets.get(discord.WEBHOOK):
        out.append(DiscordWebhookChannel())
    return out


def _wants(channel: Channel, category: str, tag: str) -> bool:
    """Does this channel take this kind of notification (``notify.channel_categories``: per channel, all when unset)?"""
    chosen = (db.get_setting("notify.channel_categories") or {}).get(getattr(channel, "name", ""))
    return chosen is None or category in chosen or tag in ALWAYS


def link(path: str) -> str:
    return f"{str(db.get_setting('app.base_url')).rstrip('/')}{path}"


def quiet_now(at: Any = None) -> bool:
    """Are these the quiet hours the applicant set (nothing is pushed to the phone)? On the applicant's clock (their time
    zone, which is the computer's unless they named another): the hours are their night, wherever the program runs."""
    from . import clock

    q = db.get_setting("notify.quiet") or {}
    if not q.get("on"):
        return False
    try:
        (fh, fm), (th, tm) = (map(int, str(q.get(k) or "").split(":")) for k in ("from", "to"))
    except (ValueError, TypeError):
        return False
    at = at or clock.now()
    now_m, start, end = at.hour * 60 + at.minute, fh * 60 + fm, th * 60 + tm
    if start == end:
        return False
    return start <= now_m < end if start < end else (now_m >= start or now_m < end)


def career_summary(status, results):
    """Only aggregate counts and a closed vocabulary can leave the machine."""
    from .say import join

    labels = {"failed": T("server.careers.failed"), "partial": T("server.careers.partial"),
              "succeeded": T("server.careers.succeeded"), "empty": T("server.careers.empty"),
              "matched": T("server.careers.matched"), "unmatched": T("server.careers.unmatched"),
              "unrecognized": T("server.careers.unrecognized"), "restricted": T("server.careers.restricted"),
              "timeout": T("server.careers.timeout")}
    outcomes = dict.fromkeys([status, *(r["outcome"] for r in results)])
    return T("server.careers.summary", p0=sum(r.get("count", 0) for r in results),
             p1=sum(r.get("matched", 0) for r in results),
             p2=join(" · ", [labels[k] for k in outcomes if k in labels]))


def _current_preview(s, ref, preferences):
    from .careers import _batch, _batches, _preference_key, _same_site
    from .models import CareerFollow

    parts = ref.split(":")
    if len(parts) != 5:
        return None
    _, generation, revision, key, batch_id = parts
    if key != _preference_key(generation, preferences):
        return None
    batch = _batch(s, int(batch_id))
    if not batch or batch.operation != "preview" or batch.generation != generation or batch.revision != revision:
        return None
    follow = s.query(CareerFollow).filter_by(generation=generation, revision=revision).first()
    if not follow:
        return None
    newer = any(b.id > batch.id and _same_site(b, batch.site_id) for b in _batches(s, follow, operation="preview"))
    return None if newer else batch


def flush_careers(at: Any = None) -> int:
    """Claim each local summary once, respecting channel preferences even after quiet hours."""
    from sqlalchemy import text
    from . import careers, i18n

    if quiet_now(at) or careers._switching():
        return 0
    if not careers._FOLDED:
        # A notice of an earlier build names its batch, and is renamed to its task when the batches are folded into
        # their tasks. Until that is done - an update that is still switching puts it off - the notices wait.
        careers.fold_batches()
        if not careers._FOLDED:
            return 0
    with db.session() as s:
        s.execute(text("BEGIN IMMEDIATE"))
        rows = [(n.id, n.ref) for n in s.query(Notification).filter(
            Notification.held == 1, Notification.ref.startswith("career:"))]
        if rows:
            s.query(Notification).filter(Notification.id.in_([r[0] for r in rows])).update({"held": 0})
    if rows and db.get_setting("notify.task_result"):
        try:
            channels = _channels()
        except Exception:
            log.warning("Could not resolve career notification channels")
            with db.session() as s:
                s.query(Notification).filter(Notification.ref.in_([ref for _, ref in rows])).update(
                    {"error": i18n.tr(T("server.careers.deliveryFailed"))})
            return len(rows)
        for ch in channels:
            if not _wants(ch, "task_result", "") or not db.get_setting("notify.task_result"):
                continue
            preferences = careers._preferences()
            with db.session() as s:
                current = [(i, ref, batch) for i, ref in rows if (batch := _current_preview(s, ref, preferences))]
            if current:
                # Never forward stored local text, even when a quiet-hours summary is due.
                payload = career_summary(
                    "failed" if all(b.status == "failed" for _, _, b in current) else
                    "partial" if any(b.status != "succeeded" for _, _, b in current) else "succeeded",
                    [result for _, _, b in current for result in b.results])
                try:
                    ch.send(i18n.tr(payload))
                except Exception:
                    log.warning("Career summary delivery failed")
                    update = {"error": i18n.tr(T("server.careers.deliveryFailed"))}
                else:
                    update = {"sent": 1}
                with db.session() as s:
                    s.query(Notification).filter(Notification.ref.in_([ref for _, ref, _ in current])).update(update)
    return len(rows)


def flush_held(at: Any = None) -> int:
    """The quiet hours are over: what was kept back goes out, as one message (not a burst of them at eight in the morning)."""
    if quiet_now(at):
        return 0
    from . import i18n

    careers_count = flush_careers(at)
    with db.session() as s:
        rows = [(n.id, n.text) for n in s.query(Notification).filter(
            Notification.held == 1, ~Notification.ref.startswith("career:")).order_by(Notification.id)]
    if not rows:
        return careers_count
    head = i18n.tr(T("server.notify.noticeSFromThe", p0=len(rows)))
    parts, size = [], len(head)
    for _, text in rows:
        piece = i18n.tr_lines(text)
        if size + len(piece) > 3300:
            parts.append(i18n.tr(T("server.notify.andMoreSeeActivity", p0=len(rows) - len(parts))))
            break
        parts.append(piece)
        size += len(piece) + 2
    sent, err = False, ""
    for ch in _channels():
        try:
            ch.send(head + "\n\n" + "\n\n".join(parts))
            sent = True
        except Exception as e:  # noqa: BLE001
            err = str(e)
            log.warning("held notifications could not be sent: %s", err)
    with db.session() as s:
        for n in s.query(Notification).filter(Notification.id.in_([i for i, _ in rows])):
            n.held, n.sent, n.error = 0, int(sent), err
    return len(rows) + careers_count


def send(category: str, card: Card | str, *, ref: str = "", path: str = "", tag: str = "", through_quiet: bool = False, todo_id: int | None = None) -> bool:
    """Record a notification and push it to every configured channel.
    ``card`` is normally a ``messages.Card``; a bare string is sent as a one-line card.

    In the quiet hours it is recorded and kept back (flush_held sends it when they end) - unless ``through_quiet``:
    something the applicant is waiting for right now, having started it themselves (the approval on their phone of a
    sign-in they asked for)."""
    assert category in CATEGORIES, category
    if isinstance(card, str):
        card = Card("🔔", card)
    if path and not card.path:
        card.path = path
    if ref.startswith("application:") and card.path == "/jobs" and ref[12:].split(":")[0].isdigit():
        # news about an application leads to the application - everything about it is on one page
        card.path, card.link = f"/applications/{ref[12:].split(':')[0]}", T("server.notify.openThisApplication")
    base = str(db.get_setting("app.base_url"))
    text = card.plain(base)       # the record kept in the program stays in the source language; the interface translates what it shows
    out = card.localized()        # what leaves the program follows the interface language
    failed_card = category == "todo" and todo_id and ref.startswith("application:") and tag == "application_failed"
    result_enabled = failed_card and db.get_setting("notify.task_result")
    category_enabled = bool(db.get_setting(f"notify.{category}")) or tag in ALWAYS
    enabled = category_enabled or result_enabled
    sent, err = False, ""
    hold = enabled and not through_quiet and quiet_now()
    if hold:
        with db.session() as s:
            s.add(Notification(category=category, text=text, ref=ref, sent=0, error="", held=1))
        return False
    pushed: dict[str, str] = {}
    if enabled:
        from . import actions

        try:
            buttons = actions.decorate(out, ref, todo_id)
        except Exception:  # noqa: BLE001 - a card without buttons still has its link
            log.exception("the buttons of a card could not be made")
            buttons = []
        for ch in _channels():
            if not ((category_enabled and _wants(ch, category, tag)) or (result_enabled and _wants(ch, "task_result", ""))):
                continue
            try:
                rich = getattr(ch, "send_card", None)
                mid = (rich(out, base, buttons) if buttons else rich(out, base)) if rich else ch.send(out.plain(base))
                if mid:
                    pushed[getattr(ch, "name", "")] = str(mid)
                sent = True
            except Exception as e:  # noqa: BLE001 - a failed push must not break the task
                err = str(e)
                log.warning("notification failed: %s", err)
    with db.session() as s:
        s.add(Notification(category=category, text=text, ref=ref, sent=int(sent), error=err, pushed=pushed or None, todo_id=todo_id))
    return sent


def test_message(only: str = "") -> None:
    chans = [c for c in _channels() if not only or c.name == only]
    if not chans:
        raise RuntimeError(T("server.notify.noNotificationChannelIs"))
    base = str(db.get_setting("app.base_url"))
    for ch in chans:
        ch.send_card(messages.test().localized(), base)


def add_todo(kind: str, title: str, *, body: str = "", ref: str = "", payload: dict | None = None, push: bool = True) -> int:
    """Create a to-do (deduplicated on kind+ref while open) and notify.
    ``push=False`` when the caller sends its own, more specific notification for the same event.

    One thing that many tasks wait for is one card and one notice: the second task to meet it finds the card there."""
    with db.session() as s:
        existing = s.query(Todo).filter_by(kind=kind, ref=ref, status="open").first() if ref else None
        if existing:
            if kind == "takeover" and (existing.payload or {}).get("status_mail"):
                # A shared login card remains until all its status checks are settled.
                # A separate application needing the same login owns it independently.
                data = dict(existing.payload)
                if (payload or {}).get("status_mail"):
                    data["status_mail"] = sorted(set(data["status_mail"] + payload["status_mail"]))
                else:
                    data.pop("status_mail")
                existing.payload = data
            return existing.id
        if kind == "answer" and payload and payload.get("draft_id"):
            from . import delivery_review
            from .models import Draft

            draft = s.get(Draft, int(payload["draft_id"]))
            if draft:
                payload = {**payload, **delivery_review.reference(delivery_review.current(s, draft))}
        t = Todo(kind=kind, title=title, body=body, ref=ref, payload=payload or {})
        s.add(t)
        s.flush()
        tid = t.id
    if push:
        send("todo", messages.todo(kind, title, body, payload=payload), ref=ref, todo_id=tid,
             tag="application_failed" if kind == "failed" and ref.startswith("application:") else "")
    return tid


def close_todos(kind: str, ref: str) -> None:
    from .models import now

    with db.session() as s:
        if kind == "mail_unmatched" and ref.startswith("mail:"):
            message_id = ref[5:]
            for card in s.query(Todo).filter_by(kind="takeover", status="open"):
                waiting = (card.payload or {}).get("status_mail", [])
                if message_id in waiting:
                    remaining = [m for m in waiting if m != message_id]
                    if remaining:
                        card.payload = {**card.payload, "status_mail": remaining}
                    else:
                        card.status, card.done_at = "done", now()
        for t in s.query(Todo).filter_by(kind=kind, ref=ref, status="open"):
            t.status, t.done_at = "done", now()
