"""SQLite engine, session helper, and key/value settings access."""

from __future__ import annotations

import logging
import json
from contextlib import contextmanager
from typing import Any, Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from . import config

_engine = None
_Session: sessionmaker[Session] | None = None


def _dumps(value: Any) -> str:
    from . import say as _say

    return _say.dumps(value)


def _loads(text: str) -> Any:
    from . import say as _say

    return _say.loads(text)


def get_engine():
    global _engine, _Session
    if _engine is None:
        from . import say as _say

        _engine = create_engine(
            f"sqlite:///{config.DB_PATH}",
            connect_args={"check_same_thread": False, "timeout": 30},
            # A request reads a setting while it holds its own session (get_setting opens one of its own), so it needs
            # a second connection. With a capped pool, as many requests as the cap each held one and waited for the
            # other: none could finish, every one timed out after 30 seconds, and the page's polling kept the pool
            # full - the program answered nothing for over an hour (2026-12-22). A connection to the file is cheap:
            # beyond the five kept open, as many as are asked for are made and closed again.
            max_overflow=-1,
            # (what the program wrote keeps its key in JSON columns too: read back, it is said in the reader's language)
            json_serializer=_say.dumps, json_deserializer=_say.loads,
        )

        @event.listens_for(_engine, "connect")
        def _pragmas(dbapi_conn, _):  # noqa: ANN001
            from . import material_migration

            material_migration.register_writer(dbapi_conn)
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")  # wait for a short writer instead of failing
            cur.close()

        _Session = sessionmaker(_engine, expire_on_commit=False)

        @event.listens_for(_Session, "before_flush")
        def _status_history(session, _ctx, _instances):  # noqa: ANN001
            """Whoever changes an application's status - the agent's run, the mail tracker, the user - the change is kept."""
            from sqlalchemy import inspect as sa_inspect

            from .models import Application, ApplicationEvent, SENT

            for obj in list(session.dirty):
                if isinstance(obj, Application) and obj.id is not None:
                    h = sa_inspect(obj).attrs.status.history
                    if h.has_changes() and h.added and (not h.deleted or h.deleted[0] != h.added[0]):
                        session.add(ApplicationEvent(application_id=obj.id, old=str(h.deleted[0]) if h.deleted else "", new=str(h.added[0]),
                                                     source=str(obj.__dict__.pop("_moved_by", "") or ""), note=str(obj.__dict__.pop("_moved_note", "") or "")))
                        if str(h.added[0]) in SENT:      # whichever way it was sent: what waited on it is closed (lifecycle.settle)
                            session.info.setdefault("sent", set()).add(obj.id)
                        elif str(h.added[0]) == "withdrawn":      # whichever way it was withdrawn: what was on its way stops (lifecycle.withdraw)
                            session.info.setdefault("withdrawn", set()).add(obj.id)

        @event.listens_for(_Session, "after_commit")
        def _settle_sent(session):  # noqa: ANN001
            ids, gone = session.info.pop("sent", None), session.info.pop("withdrawn", None)
            if not ids and not gone:
                return
            from . import lifecycle

            for i in ids or ():
                try:
                    lifecycle.settle(i)
                except Exception:  # noqa: BLE001 - the status change itself is committed; closing the cards must not undo it
                    logging.getLogger("autoapply.db").exception("could not settle application %s", i)
            for i in gone or ():
                try:
                    lifecycle.withdraw(i)
                except Exception:  # noqa: BLE001
                    logging.getLogger("autoapply.db").exception("could not close what waited on withdrawn application %s", i)

        @event.listens_for(_Session, "after_rollback")
        def _forget_sent(session):  # noqa: ANN001
            session.info.pop("sent", None)
            session.info.pop("withdrawn", None)
    return _engine


def reset_engine() -> None:
    """Drop the cached engine (tests point config.DB_PATH elsewhere)."""
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _Session = None


def init_db() -> None:
    from . import material_migration, models, onboarding_runtime

    onboarding_runtime.check_process()
    # An explicit BEGIN covers SQLite DDL too. No older writer can interleave
    # a change between the backup, additive schema and activation of the guard.
    with get_engine().begin() as c:
        c.exec_driver_sql("BEGIN IMMEDIATE")
        checkpoint = material_migration.preflight(c)
        models.Base.metadata.create_all(c)
        _add_missing_columns(c)
        material_migration.take_over(c, checkpoint)
    from .recruitment_migration import backfill

    backfill()
    from . import consents

    consents.migrate()
    material_migration.resume()
    from . import careers
    careers.fold_batches()


# Columns added after the first release. SQLite has no "ADD COLUMN IF NOT EXISTS", so check first.
_NEW_COLUMNS = {"jobs": {"brief": "TEXT DEFAULT ''", "duplicate_of": "INTEGER", "posted": "VARCHAR DEFAULT ''", "archived_at": "DATETIME", "missed_since": "DATETIME", "jd_partial": "VARCHAR DEFAULT ''",
                         "edited": "JSON", "career_evidence": "JSON", "career_pending": "VARCHAR", "career_pairs": "JSON"},
                "applications": {"note": "TEXT DEFAULT ''", "archived_at": "DATETIME", "recruitment_end": "VARCHAR", "recruitment_end_reason": "TEXT"},
                "recruitment_rounds": {"assessment_availability": "VARCHAR NOT NULL DEFAULT 'unknown'", "application_inactive": "BOOLEAN NOT NULL DEFAULT 0"},
                "mail_events": {"event": "VARCHAR DEFAULT 'new'", "linked_by": "VARCHAR DEFAULT ''", "asks": "JSON", "thread_id": "VARCHAR DEFAULT ''", "round_id": "INTEGER REFERENCES recruitment_rounds(id)", "recruitment_signal": "JSON",
                                "facts": "JSON", "placement": "JSON"},
                "todos": {"round_id": "INTEGER REFERENCES recruitment_rounds(id)", "due_at": "DATETIME", "snoozed_until": "DATETIME"}, "notifications": {"held": "INTEGER DEFAULT 0", "pushed": "JSON", "todo_id": "INTEGER"}, "recruitment_audit": {"source_mail_id": "VARCHAR"}, "application_events": {"source": "VARCHAR DEFAULT ''", "note": "VARCHAR DEFAULT ''"},
                "tasks": {"stages": "JSON", "due_at": "DATETIME"}, "answer_cache": {"origin": "VARCHAR DEFAULT ''"}, "runs": {"spans": "JSON", "site": "VARCHAR", "learned": "JSON"},
                # the preparation's typed content (prep/content.py): rows from before read as a legacy document / a free-text answer
                "prep_sessions": {"round_id": "INTEGER REFERENCES recruitment_rounds(id)", "assessment": "JSON DEFAULT '{}'", "progress": "JSON DEFAULT '{}'", "languages": "JSON DEFAULT '{}'"},
                "prep_sources": {"access": "JSON DEFAULT '{}'"}, "prep_claims": {"evidence_kind": "VARCHAR DEFAULT ''"},
                "candidate_stories": {"question_keys": "JSON NOT NULL DEFAULT '[]'", "reusable": "BOOLEAN NOT NULL DEFAULT 1"},
                "prep_artifacts": {"ctype": "VARCHAR DEFAULT ''", "schema_version": "INTEGER DEFAULT 0", "summary": "TEXT DEFAULT ''", "objectives": "JSON DEFAULT '[]'",
                                   "content": "JSON", "minutes": "INTEGER", "language": "VARCHAR DEFAULT ''", "component": "VARCHAR DEFAULT ''", "shared": "BOOLEAN DEFAULT 0"},
                "prep_attempts": {"kind": "VARCHAR DEFAULT 'custom'", "question_id": "INTEGER", "practice_id": "INTEGER", "response": "JSON", "score": "JSON"}}


def _add_missing_columns(c) -> None:
    from sqlalchemy import text

    for table, cols in _NEW_COLUMNS.items():
        have = {r[1] for r in c.execute(text(f"PRAGMA table_info({table})"))}
        for name, ddl in cols.items():
            if name not in have:
                c.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


@contextmanager
def session() -> Iterator[Session]:
    get_engine()
    assert _Session is not None
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_setting(key: str, default: Any = None) -> Any:
    from .models import Setting

    with session() as s:
        row = s.get(Setting, key)
        if row is not None:
            return _loads(row.value)
    if default is not None:
        return default
    return config.DEFAULT_SETTINGS.get(key)


def set_setting(key: str, value: Any, *, preference_only: bool = False) -> None:
    from . import consents
    from .models import Setting

    with session() as s:
        if not preference_only and key in consents.KEYS:
            from sqlalchemy import text
            s.execute(text("BEGIN IMMEDIATE"))
            consents.programmatic_choice(s, key, value)
        row = s.get(Setting, key)
        if row is None:
            s.add(Setting(key=key, value=_dumps(value)))
        else:
            row.value = _dumps(value)


def all_settings() -> dict[str, Any]:
    from .models import Setting

    out = dict(config.DEFAULT_SETTINGS)
    with session() as s:
        for row in s.query(Setting).all():
            out[row.key] = _loads(row.value)
    return out
