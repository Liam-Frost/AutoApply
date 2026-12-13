"""The owner's main source is their school portal: an upgrade keeps it shown and scanned, and choosing the school
again resumes its scanning without a second switch."""
from fastapi.testclient import TestClient
import pytest

from autoapply import db, discover, persona, rules
from autoapply.models import Job, Setting


def _before_201(persona_value, *, scanning=True, posting=False):
    """A data folder of a version before #201: the guide done, the school portal's source as it was."""
    with db.session() as s:
        s.query(Setting).filter(Setting.key.in_(("persona", "sources.pdportal", "onboarding.done", "migrated.school_portal")))\
            .delete(synchronize_session=False)
        s.add(Setting(key="onboarding.done", value="true"))
        s.add(Setting(key="sources.pdportal", value=db._dumps(scanning)))
        if persona_value is not None:
            s.add(Setting(key="persona", value=db._dumps(persona_value)))
        if posting:
            s.add(Job(source="pdportal", source_id="pd:1", company="Fictional Co", title="Developer Co-op"))


@pytest.mark.parametrize("before", [
    {"stage": "student", "field": "software", "portal": "ubc"},      # chosen in the guide
    {"stage": "student", "field": "software", "portal": ""},         # an older guide that did not ask
    {"stage": "student", "field": "software"},
    None,                                                             # no persona at all
])
def test_an_upgraded_install_that_used_the_school_portal_keeps_it_shown_and_scanned(app_env, before):
    _before_201(before)
    persona.migrate()
    assert persona.features()["portal"] == "ubc"
    assert discover._school_scan(db.all_settings())
    from autoapply.say import say as T
    assert str(T("server.rules.theSchoolPortalIs")) in [str(line["text"]) for line in rules.what_i_apply_to()]
    persona.migrate()       # once: a later choice of the owner is not overruled
    assert persona.get()["portal"] == "ubc"


def test_postings_from_the_portal_keep_it_shown_without_turning_scanning_on(app_env):
    _before_201({"stage": "student", "field": "software"}, scanning=False, posting=True)
    persona.migrate()
    assert persona.features()["portal"] == "ubc" and not db.get_setting("sources.pdportal")


def test_an_install_that_never_used_it_stays_without_it(app_env):
    _before_201({"stage": "student", "field": "software"}, scanning=False)
    persona.migrate()
    assert persona.features()["portal"] == "" and not discover._school_scan(db.all_settings())


def test_choosing_the_school_again_resumes_its_scanning(app_env):
    db.set_setting("persona", {"stage": "student", "field": "software", "portal": "ubc"})
    db.set_setting("sources.pdportal", True)
    c = TestClient(__import__("autoapply.api.main", fromlist=["app"]).app)

    def school(portal):
        rev = c.get("/api/persona").json()["revision"]
        r = c.put("/api/persona", json={"persona": {"portal": portal}, "expected_revision": rev, "request_id": f"school-{portal}-{rev}"})
        assert r.status_code == 200, r.text

    school("")
    assert not db.get_setting("sources.pdportal") and not discover._school_scan(db.all_settings())
    school("ubc")
    assert db.get_setting("sources.pdportal") and discover._school_scan(db.all_settings())
