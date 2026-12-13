"""Defaults are the automatic ones, and an upgrade never lowers the automation the owner already had."""
from fastapi.testclient import TestClient

from autoapply import consents, db, outbox, tasks
from autoapply.agent import work
from autoapply.api.main import app
from autoapply.models import ActionConsent, Setting, Task, now


def _as_before(settings: dict, *, flags=()):
    """The database of an earlier version: no consent rows, these settings stored, these migration flags set."""
    with db.session() as s:
        s.query(ActionConsent).delete()
        s.query(Setting).filter(Setting.key.like("migrated.action_consents.%")).delete(synchronize_session=False)
        for key, value in settings.items():
            s.merge(Setting(key=key, value=db._dumps(value)))
        for flag in flags:
            s.add(Setting(key=flag, value="true"))


def _queued(kind, ref, payload):
    tid = tasks.enqueue(kind, ref=ref, payload=payload)
    with db.session() as s:
        return s.get(Task, tid).payload


def test_new_installation_starts_automatic_with_mail_reviewed(app_env):
    view = TestClient(app).get("/api/consents").json()["actions"]
    assert {a: v["choice"] for a, v in view.items()} == {"scan": "off", "schedule": "on", "prepare": "on", "web": "auto", "mail": "review"}
    assert all(v["origin"] == "default" and "paused" not in v for v in view.values())
    assert work.policy("Example Co") == "auto" and outbox.policy() == "review"
    assert db.get_setting("submit.policy") == "auto" and db.get_setting("mail.send") == "review"
    # Skipping or finishing the wizard without touching a choice leaves all of it on.
    TestClient(app).post("/api/persona/skip")
    assert consents.enabled("schedule") and consents.enabled("prepare") and consents.enabled("web")
    assert next(x for x in tasks.schedule_status() if x["kind"] == "discover")["minutes"] > 0


def test_upgrade_keeps_automatic_settings_as_the_owners_choice(app_env):
    _as_before({"submit.policy": "auto", "mail.send": "auto", "schedule.discover_minutes": 720, "queue.min_score_for_draft": 8.0})
    consents.migrate()
    view = _session_view()
    for action, choice in {"web": "auto", "mail": "auto", "schedule": "on", "prepare": "on"}.items():
        assert view[action]["choice"] == choice and view[action]["origin"] == "legacy"
    assert db.get_setting("submit.policy") == "auto" and db.get_setting("mail.send") == "auto"
    with db.session() as s:
        assert all(row.confirmed_at for row in s.query(ActionConsent))
    # ... and it still scans on schedule, prepares and sends by itself.
    assert next(x for x in tasks.schedule_status() if x["kind"] == "discover")["minutes"] == 720
    assert consents.still_valid(_queued("discover", "schedule", {}), "schedule")
    apply = _queued("apply", "job:7", {"job_id": 7, "auto_prepare": True})
    assert consents.still_valid(apply, "prepare") and consents.still_valid(apply, "web") and consents.still_valid(apply, "mail")
    assert work.policy("Example Co") == "auto" and outbox.policy() == "auto"
    # A second start changes nothing.
    consents.migrate()
    assert _session_view() == view


def test_upgrade_keeps_an_owner_who_had_chosen_less(app_env):
    _as_before({"submit.policy": "hand_over", "schedule.discover_minutes": 0})
    consents.migrate()
    assert work.policy() == "hand_over" and not consents.enabled("schedule")
    assert consents.enabled("prepare")      # never stored: the default it had then


def _session_view():
    with db.session() as s:
        return consents.view(s)["actions"]


def _hit_by_the_first_migration(extra=()):
    """What the first consent migration left: unconfirmed legacy rows, auto written over with approve / review."""
    _as_before({"submit.policy": "approve", "mail.send": "review", "schedule.discover_minutes": 720, "queue.min_score_for_draft": 8.0},
               flags=("migrated.action_consents.v1",))
    with db.session() as s:
        for action, choice in {"web": "auto", "mail": "auto", "schedule": "on", "prepare": "on"}.items():
            s.add(ActionConsent(action=action, revision=1, choice=choice, origin="legacy", confirmed_at=None))
        for action, choice in extra:
            s.query(ActionConsent).filter_by(action=action).update({"revoked_at": now()})
            s.add(ActionConsent(action=action, revision=2, choice=choice, origin="user", confirmed_at=now()))


def test_repair_restores_what_the_first_migration_paused(app_env):
    _hit_by_the_first_migration()
    consents.migrate()
    view = _session_view()
    assert {a: view[a]["choice"] for a in ("web", "mail", "schedule", "prepare")} == {"web": "auto", "mail": "auto", "schedule": "on", "prepare": "on"}
    assert all(view[a]["revision"] == 1 for a in ("web", "mail", "schedule", "prepare"))     # nothing queued under them is withdrawn
    assert db.get_setting("submit.policy") == "auto" and db.get_setting("mail.send") == "auto"
    assert work.policy() == "auto" and outbox.policy() == "auto"


def test_repair_respects_a_newer_choice_of_the_owner(app_env):
    _hit_by_the_first_migration(extra=(("web", "approve"), ("schedule", "off")))
    consents.migrate()
    view = _session_view()
    assert view["web"]["choice"] == "approve" and view["web"]["origin"] == "user"
    assert view["schedule"]["choice"] == "off"
    assert db.get_setting("submit.policy") == "approve"
    assert view["mail"]["choice"] == "auto" and view["prepare"]["choice"] == "on"     # not chosen since: repaired


def choose(c, action, choice, rid):
    old = c.get("/api/consents").json()["actions"][action]
    r = c.put(f"/api/consents/{action}", json={"choice": choice, "request_id": rid, "expected_revision": old["revision"]})
    assert r.status_code == 200, r.text
    return r.json()["actions"][action]["revision"]


def test_queued_work_keeps_its_permission_unless_the_choice_narrows(app_env):
    c = TestClient(app)
    payload = _queued("apply", "job:3", {"job_id": 3, "auto_prepare": True})
    # The same choice saved again (a settings page, a programmatic write) is no new grant and withdraws nothing.
    choose(c, "web", "auto", "same")
    db.set_setting("schedule.discover_minutes", 720)
    db.set_setting("queue.min_score_for_draft", 8.0)
    assert consents.revision("prepare") <= 1 and consents.still_valid(payload, "web") and consents.still_valid(payload, "prepare")
    # Wider is fine: queued under approve, now automatic.
    choose(c, "web", "approve", "narrow")
    narrowed = _queued("apply", "job:4", {"job_id": 4})
    assert not consents.still_valid(payload, "web") and not consents.still_valid(narrowed, "web")
    choose(c, "web", "auto", "wider")
    assert consents.still_valid(narrowed, "web")
    # A narrowing after queueing withdrew it for good, even when the owner widened again later.
    assert not consents.still_valid(payload, "web")
    assert consents.kept("web", None) and not consents.kept("web", -1)
