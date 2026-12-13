"""The preparation pipeline with a stand-in model (never a real one): the summary of the research, the planner (tasks
kept, objectives not written twice, a general module of another preparation linked, activities linked to the pieces
written), the slim context of a piece (no date, no "today", only the material its type uses), a model answer that cannot
be used (asked once more, then a failure that keeps what was there), a Markdown piece converted, the helps on a
question or a piece, and a research of one part that adds to the claims. The employers are made up."""
from __future__ import annotations

import json
import re

import pytest

from autoapply import db, llm

OPTS = [{"id": "a", "text": "INNER JOIN"}, {"id": "b", "text": "LEFT JOIN"}, {"id": "c", "text": "CROSS JOIN"}]


def q_single(title: str = "Left rows", **kw):
    return {"qtype": "single_choice", "title": title, "prompt": "Which join keeps every row of the left table?", "payload": {"options": OPTS},
            "solution": {"correct": "b", "why": [{"id": "b", "text": "It keeps the left rows"}], "explanation": "LEFT JOIN."}, "competencies": ["sql joins"],
            "difficulty": "easy", "minutes": 2, "component": "", "provenance": "original", "provenance_note": "", **kw}


def q_open(title: str = "A disagreement"):
    return {"qtype": "behavioral", "title": title, "prompt": "Tell us about a disagreement with a teammate.", "payload": {"star": True},
            "solution": {"points": ["own actions", "a result"], "outline": "STAR", "model_answer": "", "follow_ups": [], "pitfalls": []},
            "difficulty": "medium", "minutes": 5, "competencies": ["teamwork"], "component": "", "provenance": "original", "provenance_note": ""}


def _first_claim(prompt: str) -> int | None:
    m = re.search(r"\{\{claim:(\d+)\}\}", prompt)
    return int(m.group(1)) if m else None


def piece(ctype: str, prompt: str) -> dict:
    """A good answer of the model for a piece of this type (citing the first claim it was given, and one of no session)."""
    c = _first_claim(prompt)
    cite = f" {{{{claim:{c}}}}}" if c else ""
    head = {"title": f"New {ctype}", "summary": "What it trains.", "objectives": ["Do the thing"], "minutes": 10}
    if ctype == "question_set":
        return {**head, "intro": "Original practice." + cite, "questions": [q_single(), q_single("Right rows"), q_open()]}
    if ctype == "knowledge_module":
        return {**head, "content": {"sections": [
            {"id": "s1", "title": "Window functions", "blocks": [{"id": "b1", "type": "markdown", "text": "Rank rows per group." + cite + " {{claim:99999}}"},
                                                                 {"id": "b2", "type": "question_ref", "key": "q1"},
                                                                 {"id": "b3", "type": "context_ref", "what": "due", "component": ""}]},
            {"id": "s2", "title": "Pitfalls", "blocks": [{"id": "b4", "type": "pitfalls", "items": ["Ties in the sort key"]}]}], "prerequisites": []},
            "questions": [q_single()]}
    if ctype == "checklist":
        return {**head, "content": {"items": [{"id": "i1", "text": "Test the link" + cite, "required": True, "claim_ids": [c] if c else [], "group": "logistics"}]}}
    if ctype == "interview_guide":
        return {**head, "content": {"format": [{"label": "Length", "value": "45 min", "status": "reported", "claim_ids": [c] if c else []}],
                                    "sections": [{"id": "s1", "title": "Approach", "blocks": [{"id": "b1", "type": "markdown", "text": "Use STAR."}]}]},
                "questions": [q_open()]}
    return {**head, "content": {"sections": [{"id": "s1", "title": "The team", "blocks": [{"id": "b1", "type": "markdown", "text": "They build robots." + cite}]}]}}


class Model:
    """llm.json as the tests give it: answers by what is asked (the schema's fields), keeps every call."""

    def __init__(self, tasks=None, *, broken: int = 0, synth=None, convert=None):
        self.calls: list[dict] = []
        self.tasks = tasks or []
        self.broken = broken        # how many pieces in a row come back unusable
        self.synth = synth
        self.convert = convert

    def __call__(self, prompt, schema, *, system=None, **kw):
        props = set(schema["properties"])
        self.calls.append({"prompt": prompt, "system": system or "", "props": props})
        if "tasks" in props:
            return {"tasks": self.tasks}
        if "overview" in props:
            return self.synth
        if "problems" in props:
            return self.convert
        if "title" in props:
            ctype = re.search(r"^Type: (\w+)", prompt, re.M).group(1)
            if self.broken:
                self.broken -= 1
                return {"title": "Broken", "summary": "", "objectives": [], "minutes": 5, "intro": "", "content": {"sections": []}, "questions": [{"qtype": "dance"}]}
            return piece(ctype, prompt)
        if props == {"text"}:
            return {"text": "TEXT: think of the left table."}
        if props == {"questions"}:
            return {"questions": [q_single("Similar one"), q_single("Similar two")]}
        if props == {"sections"}:
            return {"sections": [{"id": "s2", "title": "Pitfalls", "blocks": [{"id": "n1", "type": "pitfalls", "items": ["Ties", "NULLs sort first"]},
                                                                               {"id": "n2", "type": "example", "title": "Ties", "problem": "Two equal scores",
                                                                                "steps": ["Add a tie-break"], "result": "Stable order"}]},
                                 {"id": "nope", "title": "Invented", "blocks": []}]}
        raise AssertionError(f"unexpected call: {sorted(props)}")

    def pieces(self):
        return [c for c in self.calls if "title" in c["props"] and "tasks" not in c["props"]]


def _session(budget: int = 60, due: str | None = "2030-03-04T14:00") -> tuple[int, int, int]:
    """A manual round with two claims (one about its date) and its budget."""
    from autoapply.models import PrepClaim
    from autoapply.prep import sessions

    sid = sessions.create(manual={"company": "Northwind Example", "role": "Junior Data Analyst", "stage": "oa"})["id"]
    sessions.update(sid, budget_minutes=budget, **({"due_at": due} if due else {}))
    with db.session() as s:
        c1 = PrepClaim(session_id=sid, topic="format", statement="A 75-minute SQL test with window functions", status="confirmed", quote="75 minutes")
        c2 = PrepClaim(session_id=sid, topic="deadline", statement="Due 2030-03-04 14:00", status="confirmed")
        s.add_all([c1, c2])
        s.flush()
        return sid, c1.id, c2.id


def _task(title, activity, minutes, content=None, basis="employer_ask"):
    return {"title": title, "summary": f"Do {title}", "why": "because", "minutes": minutes, "done_when": "done", "basis": basis, "activity": activity,
            "component": "", "url": "", "content": content}


def _spec(ctype, title, objectives, *, reuse=None, claim_ids=(), material=(), shared=False, minutes=10):
    return {"ctype": ctype, "title": title, "summary": "s", "objectives": list(objectives), "component": "", "minutes": minutes, "shared": shared, "reuse": reuse,
            "claim_ids": list(claim_ids), "material": list(material)}


# --- the summary of the research ----------------------------------------------------------------------------------------

def test_the_summary_is_checked_and_stored_and_drops_claims_of_no_session(app_env, monkeypatch):
    from autoapply.prep import research, sessions

    sid, c1, c2 = _session()
    sessions.correct_claim(c1, statement="A 90-minute SQL test", reason="the mail says 90")
    synth = {"overview": [{"field": "duration", "label": "Length", "value": "90 minutes", "status": "confirmed", "claim_ids": [c1, 99999]},
                          {"field": "platform", "label": "Platform", "value": "Made up", "status": "reported", "claim_ids": [99999]},
                          {"field": "scoring", "label": "Scoring", "value": "Not found", "status": "unknown", "claim_ids": []}],
             "components": [{"key": "SQL Part!", "name": "SQL", "summary": "Queries", "format": "online", "minutes": 75, "areas": ["joins"], "status": "confirmed",
                             "claim_ids": [c1]},
                            {"key": "x", "name": "Invented part", "summary": "", "format": "", "minutes": None, "areas": [], "status": "reported", "claim_ids": [4242]}],
             "unknown": ["the language"]}
    model = Model(synth=synth)
    monkeypatch.setattr(llm, "json", model)
    out = research.synthesize(sid)["assessment"]
    prompt = model.calls[0]["prompt"]
    assert "A 90-minute SQL test" in prompt and "corrected by the applicant" in prompt and "A 75-minute" not in prompt     # (the correction wins)
    assert [o["label"] for o in out["overview"]] == ["Length", "Scoring"] and out["overview"][0]["claim_ids"] == [c1]
    assert [(p["key"], p["minutes"]) for p in out["components"]] == [("sql-part", 75)]
    assert out["from_claims"] == sorted([c1, c2]) and out["made_at"] and out["unknown"] == ["the language"]
    assert sessions.get(sid)["session"]["assessment"] == out
    # an answer that is no summary is a failure; the summary before stays
    model.synth = {"claims": []}
    with pytest.raises(ValueError):
        research.synthesize(sid)
    assert sessions.get(sid)["session"]["assessment"] == out
    # no claims: nothing is asked
    other = sessions.create(manual={"company": "Initech Example", "role": "Analyst"})["id"]
    n = len(model.calls)
    assert research.synthesize(other)["assessment"]["components"] == [] and len(model.calls) == n


# --- the planner ------------------------------------------------------------------------------------------------------------

def test_the_planner_keeps_done_and_locked_tasks_dedupes_objectives_and_links_pieces(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    sid, c1, c2 = _session(budget=60)
    # a general module of another preparation, on what this round is about
    other = sessions.create(manual={"company": "Globex Example", "role": "Analyst"})["id"]
    shared = sessions.add_content(other, "knowledge_module", title="Window functions", objectives=["Use window functions"], shared=True,
                                  content={"sections": [{"id": "s1", "title": "Rank", "blocks": [{"id": "b1", "type": "markdown", "text": "ROW_NUMBER()"}]}]})
    tasks = [_task("Drill the joins", "practice", 20, _spec("question_set", "Join drills", ["Write joins"], claim_ids=[c1, c2, 777])),
             _task("Learn window functions", "study", 15, _spec("knowledge_module", "Window functions", ["use window functions"]), basis="unverified_topic"),
             _task("More drills", "practice", 15, _spec("question_set", "Group drills", ["Write joins", "Group rows"]), basis="unverified_topic"),
             _task("Ask about the language", "intel", 5, basis="unverified_topic"),
             _task("Last check", "checklist", 5, _spec("checklist", "Before you start", ["Have the link ready"], material=["invitation", "stories"]), basis="final_check")]
    model = Model(tasks)
    monkeypatch.setattr(llm, "json", model)
    out = materials.plan(sid)
    plan = out["plan"]
    planner = model.calls[0]["prompt"]
    assert "Today" not in planner and "hours after this plan is made" in planner and "2030-03-04 14:00" in planner     # (absolute; the hours only to size it)
    assert "General modules that may be reused" in planner and f"id {shared['root']}" in planner
    assert [p["activity"]["type"] for p in plan] == ["practice", "study", "practice", "intel", "checklist"]
    assert sum(p["minutes"] for p in plan) <= 60 and out["failed"] == []
    # the module is the other preparation's, linked and not written again; three pieces were written
    assert plan[1]["activity"]["artifact_id"] == shared["root"] and len(model.pieces()) == 3
    assert plan[3]["activity"]["artifact_id"] is None
    roots = [p["activity"]["artifact_id"] for p in plan]
    got = sessions.get(sid)
    by_root = {a["root"]: a for a in got["artifacts"]}
    assert by_root[roots[0]]["ctype"] == "question_set" and by_root[roots[2]]["ctype"] == "question_set" and by_root[roots[4]]["ctype"] == "checklist"
    assert roots[0] != roots[2] and all(p["artifact_id"] for i, p in enumerate(plan) if i != 3)
    # the second set is asked only for what the first does not cover; a checklist is never given the stories
    second, check = model.pieces()[1]["prompt"], model.pieces()[2]["prompt"]
    assert "- Group rows" in second and "- Write joins" not in second
    assert "The applicant's stories" not in check and "## The invitation" in check
    # the first set's spec named a claim of no session (left out) and the date's claim (never given to a piece)
    first = model.pieces()[0]["prompt"]
    assert f"{{{{claim:{c1}}}}}" in first and f"claim:{c2}" not in first and "2030-03-04" not in first and "Due " not in first
    assert by_root[roots[0]]["basis"]["claims"] == [c1]

    # done and locked tasks are kept as they are; the new plan fits what is left; a piece there is reused by its id
    sessions.update(sid, plan=[{**p, "done": i == 0, "locked": i == 3} for i, p in enumerate(plan)])
    kept = [p for p in sessions.get(sid)["session"]["plan"] if p["done"] or p["locked"]]
    model.tasks = [_task("Drill again", "practice", 20, _spec("question_set", "Join drills", ["Write joins"], reuse=roots[2])),
                   _task("Too long", "study", 40, _spec("knowledge_module", "Everything", ["All of SQL"]), basis="unverified_topic")]
    n = len(model.pieces())
    again = materials.plan(sid)["plan"]
    assert again[:2] == kept and "Tasks kept as they are" in model.calls[-1]["prompt"] and "at most 35 minutes" in model.calls[-1]["prompt"]
    assert [p["title"] for p in again[2:]] == ["Drill again"] and again[2]["activity"]["artifact_id"] == roots[2] and len(model.pieces()) == n


def test_a_piece_the_plan_could_not_write_is_written_for_its_task_when_tried_again(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    sid, c1, _ = _session()
    model = Model([_task("Drill", "practice", 20, _spec("question_set", "Join drills", ["Write joins"], claim_ids=[c1]))], broken=2)
    monkeypatch.setattr(llm, "json", model)
    out = materials.plan(sid)
    [f] = out["failed"]
    assert (f["kind"], f["objective"], f["ctype"]) == ("questions", "Join drills", "question_set") and "could not be used" in f["error"]
    assert "Your previous answer could not be used" in model.pieces()[1]["prompt"] and "unknown qtype" in model.pieces()[1]["prompt"]
    item = out["plan"][0]
    assert item["activity"]["artifact_id"] is None and sessions.get(sid)["artifacts"] == []
    # "try again" (the page sends the old kind and the piece's title): the same spec, linked to its task
    a = materials.generate(sid, f["kind"], f["objective"])
    assert a["title"] == "Join drills" and a["ctype"] == "question_set"
    item = sessions.get(sid)["session"]["plan"][0]
    assert item["activity"]["artifact_id"] == a["root"] and item["artifact_id"] == a["id"]
    assert sessions.get(sid)["session"]["progress"]["pending"] == {}


def test_replanning_keeps_user_changes_made_while_the_model_works(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    sid, _, _ = _session()
    plan = [{"id": "old", "title": "Read the rules", "activity": {"type": "intel"}, "done": False}]
    sessions.update(sid, plan=plan)

    def model(_prompt, _schema, **_opts):
        sessions.update(sid, plan=[{**plan[0], "done": True}])
        return {"tasks": [_task("Study a new topic", "study", 10)]}

    monkeypatch.setattr(llm, "json", model)
    with pytest.raises(ValueError, match="plan changed"):
        materials.plan(sid)
    [kept] = sessions.get(sid)["session"]["plan"]
    assert kept["id"] == "old" and kept["done"]


# --- one piece --------------------------------------------------------------------------------------------------------------

def test_a_piece_two_tasks_share_that_could_not_be_written_is_linked_to_both_when_tried_again(app_env, monkeypatch):
    from autoapply.prep import materials, sessions

    sid, c1, _ = _session()
    model = Model([_task("Drill", "practice", 20, _spec("question_set", "Join drills", ["Write joins"], claim_ids=[c1])),
                   _task("Drill under time", "mock", 20, _spec("question_set", "Join mock", ["Write joins"]))], broken=2)
    monkeypatch.setattr(llm, "json", model)
    out = materials.plan(sid)
    [f] = out["failed"]
    first, second = out["plan"]
    assert first["activity"]["artifact_id"] is None and second["activity"]["artifact_id"] is None and len(model.pieces()) == 2    # (one piece, asked twice)
    assert sessions.get(sid)["session"]["progress"]["pending"][first["id"]]["also"] == [second["id"]]
    a = materials.generate(sid, f["kind"], f["objective"])
    plan = sessions.get(sid)["session"]["plan"]
    assert [(p["activity"]["artifact_id"], p["artifact_id"]) for p in plan] == [(a["root"], a["id"])] * 2
    assert [p["activity"]["type"] for p in plan] == ["practice", "mock"] and sessions.get(sid)["session"]["progress"]["pending"] == {}


def test_a_markdown_piece_is_offered_as_a_document_and_never_linked_as_a_set_to_practise(app_env, monkeypatch):
    from autoapply.models import PrepArtifact
    from autoapply.prep import materials

    sid, _, _ = _session()
    with db.session() as s:
        old = PrepArtifact(session_id=sid, kind="questions", title="Join questions", objective="Write joins", body="## Questions\n1. A join.", version=1, current=True, by="model")
        s.add(old)
        s.flush()
        old_id = old.id
    model = Model([_task("Drill", "practice", 20, _spec("question_set", "Join drills", ["Write joins"])),
                   _task("Read the old questions", "practice", 10, _spec("question_set", "Join questions", ["Something else"], reuse=old_id))])
    monkeypatch.setattr(llm, "json", model)
    out = materials.plan(sid)
    assert f"id {old_id}: legacy document" in model.calls[0]["prompt"]
    drill, reread = out["plan"]
    # The explicit reuse request is incompatible; the second activity still requires a real question set.
    assert len(model.pieces()) == 2
    assert all(p["activity"]["type"] == "practice" and p["activity"]["artifact_id"] != old_id for p in (drill, reread))


def test_new_plan_material_flows_from_queue_to_practice_and_progress(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply.api.main import app
    from autoapply.handlers import _prep_generate
    from autoapply.models import Task

    sid, _, _ = _session()
    model = Model([_task("Read assessment rules", "intel", 5),
                   _task("Study the module", "study", 5, _spec("knowledge_module", "Module", ["Recognize concepts"])),
                   _task("Build STAR stories", "story", 5),
                   _task("Practise responses", "practice", 15, _spec("question_set", "Responses", ["Explain joins"])),
                   _task("Record a timed mock", "mock", 15, _spec("question_set", "Simulation", ["Work under the clock"], minutes=12)),
                   _task("Complete the checklist", "checklist", 5)])
    monkeypatch.setattr(llm, "json", model)
    client = TestClient(app)
    response = client.post(f"/api/preparation/sessions/{sid}/plan")
    with db.session() as s:
        task = s.get(Task, response.json()["task_id"])
        s.expunge(task)
    result = _prep_generate(task)
    assert result["failed"] == []
    prep_url = "/api/preparation"
    session_url = f"{prep_url}/sessions/{sid}"
    detail = client.get(session_url).json()
    actions = {p["activity"]["type"]: p for p in detail["session"]["plan"]}
    artifacts = {a["root"]: a for a in detail["artifacts"]}
    assert set(actions) == {"intel", "story", "study", "practice", "mock", "checklist"}
    assert [actions[key]["activity"]["artifact_id"] for key in ("intel", "story")] == [None, None]
    assert {k: artifacts[actions[k]["activity"]["artifact_id"]]["ctype"] for k in ("practice", "mock", "study", "checklist")} == {
        "practice": "question_set", "mock": "question_set", "study": "knowledge_module", "checklist": "checklist"}
    set_id = actions["mock"]["activity"]["artifact_id"]
    started = client.post(f"{prep_url}/sets/{set_id}/practice", json={"mode": "mock"})
    assert started.status_code == 200, started.text
    run = started.json()
    assert run["seconds_allowed"] == 12 * 60 and run["deadline_at"] and run["question_ids"]
    assert client.post(f"{prep_url}/practice/{run['id']}/finish").status_code == 200
    check_id = actions["checklist"]["activity"]["artifact_id"]
    check = client.post(f"{prep_url}/artifacts/{check_id}/checklist", json={"item_id": "i1", "checked": True})
    assert check.status_code == 200, check.text
    done = client.get(session_url).json()["session"]["plan"]
    assert {p["activity"]["type"] for p in done if p["done"]} == {"mock", "checklist"}


def test_old_mock_plan_keeps_its_source_and_launches_after_conversion(app_env, monkeypatch):
    from autoapply.models import PrepArtifact, PrepSession
    from autoapply.prep import convert, materials, practice, questions, sessions

    sid, c1, _ = _session()
    with db.session() as s:
        old = PrepArtifact(session_id=sid, kind="questions", title="Mock questions", body="# Four practice questions",
                           answers="Original answer notes", basis={"claims": [c1]}, by="user")
        s.add(old)
        s.flush()
        old_id = old.id
        sess = s.get(PrepSession, sid)
        sess.plan = [{"id": "old", "title": "Run a timed mock", "minutes": 8, "artifact_id": old_id, "done": False}]
        sess.progress = {"study": {str(old_id): {"done": True}}, "checklists": {}}
    act = sessions.get(sid)["session"]["plan"][0]["activity"]
    assert act == {"type": "mock", "artifact_id": None, "content_type": "question_set", "legacy_artifact_id": old_id}
    model = Model(convert={**piece("question_set", ""), "problems": []})
    monkeypatch.setattr(llm, "json", model)
    upgraded = convert.run(old_id)
    assert upgraded["root"] == old_id and upgraded["basis"]["claims"] == [c1] and upgraded["title"] == "Mock questions"
    assert upgraded["content"]["config"]["minutes"] == 8 and len(questions.set_questions(old_id)) == 3
    snapshot = sessions.get(sid)["session"]
    assert snapshot["progress"]["study"][str(old_id)]["done"]
    assert snapshot["next_action"]["artifact_id"] == old_id
    with db.session() as s:
        original = s.get(PrepArtifact, old_id)
        assert original.body == "# Four practice questions" and original.answers == "Original answer notes"
    assert practice.start(old_id, "mock")["seconds_allowed"] == 8 * 60
    assert materials.regenerate(old_id)["content"]["config"]["minutes"] == 8


def test_plain_markdown_checklist_converts_without_model_or_research(app_env, monkeypatch):
    from autoapply.models import PrepArtifact
    from autoapply.prep import convert, sessions

    sid, _, _ = _session()
    with db.session() as s:
        old = PrepArtifact(session_id=sid, kind="checklist", title="Before recording",
                           body="## Equipment\n- [ ] Test audio\n- [ ] Plug in laptop")
        s.add(old)
        s.flush()
        old_id = old.id
    sessions.update(sid, plan=[{"id": "checks", "title": "Before recording", "activity": {"type": "checklist", "artifact_id": old_id}}])
    monkeypatch.setattr(llm, "json", lambda *_args, **_kwargs: pytest.fail("plain checklist conversion does not need a model"))
    upgraded = convert.run(old_id)
    assert [i["text"] for i in upgraded["content"]["items"]] == ["Test audio", "Plug in laptop"]
    assert sessions.checklist(old_id, item_id="i1")["progress"]["done"] is False
    assert sessions.checklist(old_id, item_id="i2")["plan"][0]["done"] is True


def test_candidate_story_draft_is_extractive_and_confirmation_is_reusable(app_env, monkeypatch):
    from fastapi.testclient import TestClient

    from autoapply import knowledge
    from autoapply.api.main import app
    from autoapply.handlers import _prep_generate
    from autoapply.models import Task
    from autoapply.prep import materials, questions, sessions

    sid, _, _ = _session()
    sessions.update(sid, plan=[{"id": "story", "title": "Build a STAR story", "activity": {"type": "story"}}])
    knowledge.write("stories", "# Applicant stories\n\n## Batch reporting\n\nReports were late. I checked the scheduler.")

    written = []

    def model(prompt, schema, **kwargs):
        if set(schema["properties"]) == {"full", "concise"}:      # the answers are written by the model from the story
            written.append(prompt)
            return {"full": "MODEL-FULL: I checked why the batch was late and recorded the findings.",
                    "concise": "MODEL-CONCISE: I recorded the findings."}
        assert "Reports were late. I checked the scheduler." in prompt and "per cent" not in prompt
        assert set(schema["properties"]) == {"stories"}
        return {"stories": [{"title": {"source": "stories", "quote": "Batch reporting"},
                             "situation": {"source": "stories", "quote": "Reports were late."},
                             "task": {"source": "", "quote": ""},
                             "action": {"source": "stories", "quote": "I checked the scheduler."},
                             "result": {"source": "stories", "quote": "I improved performance by 50 per cent."},
                             "competencies": ["Troubleshooting"]}]}

    monkeypatch.setattr(llm, "json", model)
    client = TestClient(app)
    queued = client.post(f"/api/preparation/sessions/{sid}/stories/generate")
    assert queued.status_code == 202
    assert [task["id"] for task in client.get(f"/api/tasks?task_id={queued.json()['task_id']}").json()] == [queued.json()["task_id"]]
    with db.session() as s:
        task = s.get(Task, queued.json()["task_id"])
        s.expunge(task)
    ids = _prep_generate(task)["story_ids"]
    assert ids == _prep_generate(task)["story_ids"]
    [draft] = client.get("/api/preparation/stories").json()
    assert draft["id"] == ids[0] and not draft["result"] and not draft["task"] and not draft["confirmed_at"]
    assert [src["field"] for src in draft["sources"]] == ["title", "situation", "action"]
    url = f"/api/preparation/stories/{draft['id']}"
    assert client.patch(url, json={"revision": draft["revision"], "confirmed": True}).status_code == 400
    assert client.post(f"{url}/answer-variants").status_code == 400
    qset = questions.add_set(sid, title="Questions", questions=[q_open()])
    [question] = client.get(f"/api/preparation/sessions/{sid}/story-questions").json()
    assert question["key"] == qset["content"]["question_keys"][0] and question["local"]
    payload = {"revision": draft["revision"], "task": "Check why the batch was late", "result": "I found overlapping runs. I recorded the findings.",
               "confirmed": True, "session_id": sid, "plan_item_id": "story", "question_keys": [question["key"]]}
    confirmed = client.patch(url, json=payload)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["question_keys"] == [question["key"]]
    assert client.patch(url, json=payload).status_code == 409
    assert sessions.get(sid)["session"]["plan"][0]["done"]
    other = sessions.create(manual={"company": "Fabrikam Example", "role": "Analyst"})["id"]
    assert "I found overlapping runs." in materials.context(other)["stories"]
    assert client.get(f"/api/preparation/sessions/{other}/story-questions").json() == [{**question, "local": False}]
    variants = client.post(f"{url}/answer-variants").json()
    assert variants == {"full": "MODEL-FULL: I checked why the batch was late and recorded the findings.",
                        "concise": "MODEL-CONCISE: I recorded the findings."}
    # the model wrote them from the confirmed story and the question it is linked to
    assert len(written) == 1 and "Check why the batch was late" in written[0] and "I found overlapping runs." in written[0]
    assert "per cent" not in written[0]
    # no model available: the story's own fields, put together, are the fallback
    monkeypatch.setattr(llm, "json", lambda *a, **k: (_ for _ in ()).throw(llm.LLMUnavailable("no model")))
    variants = client.post(f"{url}/answer-variants").json()
    assert "Check why the batch was late" in variants["full"] and "Check why the batch was late" not in variants["concise"]
    assert "I recorded the findings." in variants["concise"]
    assert all("per cent" not in text for text in variants.values())
    removed = client.patch(url, json={"revision": confirmed.json()["revision"], "reusable": False})
    assert removed.json()["confirmed_at"] and not removed.json()["reusable"]
    assert "I found overlapping runs." not in materials.context(other)["stories"]


def test_a_piece_gets_a_slim_context_and_is_stored_typed(app_env, monkeypatch):
    from autoapply import knowledge
    from autoapply.prep import materials, questions, sessions

    sid, c1, c2 = _session()
    monkeypatch.setattr(knowledge, "stories", lambda: "# STORY-MARKER\nI built a dashboard.")
    sessions.update(sid, notes="NOTES-MARKER", languages={"study": "en", "practice": "fr"})
    model = Model()
    monkeypatch.setattr(llm, "json", model)
    mod = materials.generate(sid, "review", "window functions for ranking")
    prompt = model.calls[-1]["prompt"]
    assert "Today" not in prompt and "2030" not in prompt and "Budget" not in prompt and "STORY-MARKER" not in prompt and "NOTES-MARKER" not in prompt
    assert f"{{{{claim:{c1}}}}}" in prompt and "window functions for ranking" in prompt and "English" in prompt and "French" in prompt
    assert "context_ref" in model.calls[-1]["system"] and "today" in model.calls[-1]["system"]       # (the editorial standard)
    content = mod["content"]
    [ex_root] = content["set_ids"]
    keys = [q["key"] for q in questions.set_questions(ex_root)]
    blocks = content["sections"][0]["blocks"]
    assert [b["type"] for b in blocks] == ["markdown", "question_ref", "context_ref"] and blocks[1]["key"] == keys[0]
    assert "claim:99999" not in blocks[0]["text"] and f"claim:{c1}" in blocks[0]["text"]
    assert mod["language"] == "en" and questions.set_questions(ex_root)[0]["language"] == "fr" and mod["kind"] == "knowledge_module"
    assert "today" not in json.dumps(content).lower()
    # a deep dive is a practice set built on the applicant's stories
    materials.generate(sid, "deep_dive", "the dashboard project")
    assert "STORY-MARKER" in model.calls[-1]["prompt"] and "Type: question_set" in model.calls[-1]["prompt"]
    with pytest.raises(ValueError):
        materials.generate(sid, "novel")
    with pytest.raises(KeyError):
        materials.generate(99999, "brief")


def test_an_unusable_answer_is_asked_again_and_a_second_failure_keeps_the_piece_there_was(app_env, monkeypatch):
    from autoapply.models import PrepArtifact
    from autoapply.prep import materials, sessions

    sid, _, _ = _session()
    model = Model()
    monkeypatch.setattr(llm, "json", model)
    v1 = materials.generate(sid, "questions", "joins")
    model.broken = 2
    with pytest.raises(ValueError):
        materials.regenerate(v1["id"])
    assert [a["id"] for a in sessions.get(sid)["artifacts"]] == [v1["id"]]
    model.broken = 1
    v2 = materials.regenerate(v1["id"])
    assert (v2["version"], v2["replaces_id"], v2["root"], v2["ctype"]) == (2, v1["id"], v1["id"], "question_set")
    assert '"Left rows"' in model.pieces()[-1]["prompt"]           # (the version before is given to keep)
    with db.session() as s:
        assert {(a.id, a.current) for a in s.query(PrepArtifact)} == {(v1["id"], False), (v2["id"], True)}


# --- a Markdown piece made typed ----------------------------------------------------------------------------------------

def test_a_markdown_piece_is_converted_as_a_new_version_or_not_at_all(app_env, monkeypatch):
    from autoapply.models import PrepArtifact
    from autoapply.prep import convert, questions, sessions

    sid, _, _ = _session()
    with db.session() as s:
        old = PrepArtifact(session_id=sid, kind="questions", title="SQL question bank for the Northwind online assessment on Friday", objective="joins",
                           body="1. Which join keeps every left row? a) INNER b) LEFT c) CROSS", answers="1. b) LEFT - it keeps them.")
        s.add(old)
        s.flush()
        old_id = old.id
    model = Model(convert={"title": "Join bank", "summary": "Joins.", "objectives": ["Pick a join"], "minutes": 5, "intro": "From the old bank.",
                           "questions": [q_single(), q_single("Second")], "problems": ["question 3 has no answer in the document"]})
    monkeypatch.setattr(llm, "json", model)
    with pytest.raises(ValueError, match="no answer"):
        convert.run(old_id)
    assert len(model.calls) == 1 and "c) CROSS" in model.calls[0]["prompt"] and "1. b) LEFT" in model.calls[0]["prompt"]
    assert [a["id"] for a in sessions.get(sid)["artifacts"]] == [old_id]           # (nothing stored)
    model.convert = {**model.convert, "problems": []}
    new = convert.run(old_id)
    assert (new["ctype"], new["kind"], new["replaces_id"], new["root"], new["title"]) == ("question_set", "questions", old_id, old_id, "Join bank")
    qs = questions.set_questions(new["id"])
    assert [q["title"] for q in qs] == ["Left rows", "Second"] and all(q["id"] and q["key"] and q["set_id"] == old_id for q in qs)
    with db.session() as s:
        assert s.get(PrepArtifact, old_id).body.startswith("1. Which join") and not s.get(PrepArtifact, old_id).current
    with pytest.raises(ValueError):
        convert.run(new["id"])         # (typed already)


# --- helps ------------------------------------------------------------------------------------------------------------------

def test_helps_on_a_question_an_answer_and_a_module(app_env, monkeypatch):
    from autoapply.models import PrepAttempt, PrepQuestion
    from autoapply.prep import assist, materials, practice, questions, sessions

    sid, _, _ = _session()
    model = Model()
    monkeypatch.setattr(llm, "json", model)
    s1 = questions.add_set(sid, title="Joins", questions=[q_single(), q_open()])
    p = practice.start(s1["id"], "learning")
    qid = p["question_ids"][0]
    att = practice.answer(p["id"], qid, {"choice": "a"})["attempt"]

    out = assist.run({"action": "similar", "question_id": qid, "session_id": sid})
    assert out["added"] == 2 and "Similar one" in out["notes"][-1]["text"]
    now_set = questions.set_questions(s1["id"])
    assert [q["title"] for q in now_set] == ["Left rows", "A disagreement", "Similar one", "Similar two"]
    cur = next(a for a in sessions.get(sid)["artifacts"] if a["root"] == s1["id"])
    assert cur["version"] == 2 and cur["id"] != s1["id"]
    with db.session() as s:
        assert s.get(PrepAttempt, att["id"]).question_id == qid and s.get(PrepQuestion, qid) is not None     # (the answer keeps its question)

    hint = assist.run({"action": "hint", "question_id": qid, "session_id": sid})
    assert hint["notes"][-1]["action"] == "hint" and "LEFT JOIN" in model.calls[-1]["prompt"] and "never give it away" in model.calls[-1]["prompt"]
    assert practice.get(p["id"])["assist"][str(qid)][-1]["action"] == "hint"
    an = assist.run({"action": "analyse", "attempt_id": att["id"], "session_id": sid})
    with db.session() as s:
        ev = s.get(PrepAttempt, att["id"]).evaluation
    assert an["assist"][-1]["text"].startswith("TEXT") and ev["assist"][-1]["action"] == "analyse"

    mod = materials.generate(sid, "review", "window functions")
    before = mod["content"]["sections"]
    deeper = assist.run({"action": "examples", "artifact_id": mod["id"], "session_id": sid})
    assert deeper["sections"] == ["s2"]
    new = sessions.artifact_detail(mod["id"])["artifact"]
    # (the other section word for word - the check of a stored piece only trims the spaces at the ends of a text)
    assert new["version"] == 2 and json.dumps(new["content"]["sections"][0]).replace(" \"", "\"") == json.dumps(before[0]).replace(" \"", "\"")
    assert [b["type"] for b in new["content"]["sections"][1]["blocks"]] == ["pitfalls", "example"] and len(new["content"]["sections"]) == 2
    with pytest.raises(ValueError):
        assist.run({"action": "deepen", "artifact_id": s1["id"], "session_id": sid})        # (a set has no sections)
    with pytest.raises(ValueError):
        assist.run({"action": "hint", "attempt_id": att["id"]})


# --- a research of one part ---------------------------------------------------------------------------------------------

def test_a_research_of_one_part_adds_claims_and_keeps_the_others(app_env, monkeypatch):
    from autoapply.models import PrepClaim, PrepSource
    from autoapply.prep import research, search, sessions

    sid, c1, _ = _session()
    with db.session() as s:
        src = PrepSource(session_id=sid, url="https://careers.northwind.example/oa", title="Northwind OA", kind="employer", read="ok")
        s.add(src)
        s.flush()
        web = PrepClaim(session_id=sid, topic="platform", statement="The test runs on a coding platform", status="confirmed", source_id=src.id, verified=True,
                        quote="runs on")
        s.add(web)
        s.flush()
        web_id = web.id
    sessions.note_research(sid, state="done", queries=["northwind oa"], unknown=["the language"])
    monkeypatch.setattr(search, "state", lambda: {"provider": "browser", "ready": True, "setting": "auto", "engine": "bing", "why": "", "search": "browser"})
    monkeypatch.setattr(search, "search", lambda q, *, limit=8: [search.Result("https://forum.northwind.example/sql", "SQL part", "window functions")])
    monkeypatch.setattr(search, "read", lambda url: search.Page(final_url=url, title="SQL part", text="The SQL part asks for window functions.", read="ok", why=""))
    asked = []

    def model(prompt, schema, **kw):
        asked.append((prompt, set(schema["properties"])))
        if "queries" in schema["properties"]:
            return {"queries": ["Northwind Example SQL part"]}
        if "overview" in schema["properties"]:
            return {"overview": [], "components": [], "unknown": []}
        return {"claims": [{"topic": "platform", "statement": "The test runs on a coding platform", "status": "confirmed", "url": "https://forum.northwind.example/sql",
                            "quote": "", "source_kind": "candidate", "date": "", "scope": ""},
                           {"topic": "questions", "statement": "The SQL part asks for window functions", "status": "reported", "url": "https://forum.northwind.example/sql",
                            "quote": "The SQL part asks for window functions.", "source_kind": "candidate", "date": "", "scope": ""}], "unknown": ["the scoring"]}

    monkeypatch.setattr(llm, "json", model)
    out = research.run(sid, "quick", focus={"text": "the SQL part"})
    assert out["state"] == "done"
    assert "looks ONLY for: the SQL part" in asked[0][0]
    got = sessions.get(sid)
    statements = [c["statement"] for c in got["claims"]]
    assert statements.count("The test runs on a coding platform") == 1 and "The SQL part asks for window functions" in statements
    kept = next(c for c in got["claims"] if c["id"] == web_id)
    assert kept["verified"] is True and c1 in {c["id"] for c in got["claims"]}                     # (the claims before stay, as they were)
    new = next(c for c in got["claims"] if c["statement"] == "The SQL part asks for window functions")
    assert new["verified"] is True
    assert got["session"]["research"]["unknown"] == ["the language", "the scoring"] and "northwind oa" in got["session"]["research"]["queries"]
    assert any("overview" in props for _, props in asked) and got["session"]["assessment"]["made_at"]      # (summed up at the end)
