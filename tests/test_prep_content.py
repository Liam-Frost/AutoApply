"""Typed preparation content: the check of what the model writes (questions, pieces, citations), the program's own
score, the question bank and its versions, practice runs (what the page may see before and after an answer, a mock's
time), progress through a piece, the plan ticked by the work, what to do next - and rows from before all this still
read as they did."""
from __future__ import annotations

from datetime import timedelta

import pytest

from autoapply import db, llm

OPTS = [{"id": "a", "text": "Alpha"}, {"id": "b", "text": "Beta"}, {"id": "c", "text": "Gamma"}, {"id": "d", "text": "Delta"}]


def q_single(**kw):
    return {"qtype": "single_choice", "title": "Join", "prompt": "Which join keeps every row of the left table?", "payload": {"options": OPTS},
            "solution": {"correct": "b", "why": [{"id": "b", "text": "It keeps the left rows"}, {"id": "zz", "text": "no such option"}], "explanation": "LEFT JOIN."},
            "competencies": ["sql joins"], **kw}


def q_multi():
    return {"qtype": "multiple_choice", "title": "Aggregates", "prompt": "Which are aggregate functions?", "payload": {"options": OPTS, "min": 1, "max": 9},
            "solution": {"correct": ["a", "c"], "why": {}, "explanation": "SUM and AVG."}, "competencies": ["sql"]}


def q_sjt():
    return {"qtype": "sjt", "title": "Deadline", "prompt": "A colleague misses a deadline you depend on.", "payload": {"scenario": "Friday, 4 pm.", "options": OPTS},
            "solution": {"most": "a", "least": "d", "why": [], "explanation": "Talk first."}, "competencies": ["teamwork"]}


def q_rank():
    return {"qtype": "ranking", "title": "Order", "prompt": "Order the steps.", "payload": {"options": OPTS[:3]}, "solution": {"order": ["c", "a", "b"], "explanation": ""}}


def q_coding():
    return {"qtype": "coding", "title": "Two sum", "prompt": "Return the indices of two numbers adding up to a target.",
            "payload": {"languages": ["python", "java"], "starter": [{"language": "python", "code": "def solve(nums, target):\n    pass"},
                                                                     {"language": "java", "code": "class Solution {}"}],
                        "examples": [{"input": "[2,7], 9", "output": "[0,1]", "explanation": ""}], "constraints": ["n <= 10^5"]},
            "solution": {"approach": "One pass with a dictionary.", "code": [{"language": "python", "code": "def solve(nums, target): ..."}],
                         "complexity": {"time": "O(n)", "space": "O(n)"}, "tests": [], "points": ["uses a hash map"]}}


def q_open():
    return {"qtype": "behavioral", "title": "Conflict", "prompt": "Tell us about a disagreement.", "payload": {"star": True},
            "solution": {"points": ["own actions", "a result"], "outline": "STAR", "follow_ups": [], "pitfalls": []}}


def _session_with_claims():
    from autoapply.models import PrepClaim
    from autoapply.prep import sessions

    sid = sessions.create(manual={"company": "Northwind Example", "role": "Junior Analyst", "stage": "oa"})["id"]
    with db.session() as s:
        c1, c2 = PrepClaim(session_id=sid, topic="format", statement="75 minutes", status="confirmed"), PrepClaim(session_id=sid, topic="sql", statement="Window functions", status="reported")
        s.add_all([c1, c2])
        s.flush()
        return sid, c1.id, c2.id


def _client():
    from fastapi.testclient import TestClient

    from autoapply.api.main import app

    return TestClient(app)


# --- the check ---------------------------------------------------------------------------------------------------------

def test_a_question_is_checked_strictly_where_the_scoring_would_break():
    from autoapply.prep import content as C

    clean, problems = C.validate_question(q_single(prompt="See {{claim:7}} and {{claim:8}}"), claim_ids={7})
    assert clean["prompt"] == "See {{claim:7}} and " and clean["solution"]["why"] == {"b": "It keeps the left rows"} and clean["provenance"] == "original"
    bad = [q_single(payload={"options": [{"id": "a", "text": "x"}, {"id": "a", "text": "y"}]}),       # an id twice
           q_single(solution={"correct": "z"}), q_single(qtype="essay"), q_single(prompt=""),
           {**q_sjt(), "solution": {"most": "a", "least": "a"}}, {**q_rank(), "solution": {"order": ["a", "b"]}},
           {**q_coding(), "payload": {"languages": [], "starter": []}}, {**q_open(), "solution": {"points": []}},
           {**q_multi(), "solution": {"correct": ["a", "zz"]}}, {"qtype": "sql", "prompt": "x", "payload": {"tables": []}, "solution": {"query": "select 1"}}]
    for q in bad:
        got, why = C.validate_question(q, claim_ids=set())
        assert got is None and why, q
    many = q_single(payload={"options": [{"id": f"o{i}", "text": str(i)} for i in range(30)]}, solution={"correct": "o1"})
    assert len(C.validate_question(many, claim_ids=set())[0]["payload"]["options"]) == C.CAP["options"]
    code = C.validate_question(q_coding(), claim_ids=set())[0]
    assert set(code["payload"]["starter"]) == {"python", "java"} and code["solution"]["code"]["python"].startswith("def solve")
    sjt = C.validate_question(q_sjt(), claim_ids=set())[0]
    assert sjt["payload"]["ask"] == "most_least" and sjt["solution"]["basis"] == "reference" and "solution" not in sjt["payload"]
    assert C.validate_question(q_multi(), claim_ids=set())[0]["payload"]["max"] == 4


def test_a_piece_drops_what_the_page_cannot_show_and_says_so():
    from autoapply.prep import content as C

    module = {"sections": [{"id": "s1", "title": "Joins", "blocks": [
        {"id": "b1", "type": "markdown", "text": "Known {{claim:1}}, unknown {{claim:99}}"},
        {"id": "b1", "type": "takeaway", "text": "Same id again"},
        {"id": "b3", "type": "hologram", "text": "?"},
        {"id": "b4", "type": "question_ref", "key": "nope"},
        {"id": "b5", "type": "question_ref", "key": "k1"},
        {"id": "b6", "type": "resource", "title": "x", "url": "javascript:alert(1)"},
        {"id": "b7", "type": "context_ref", "what": "due"},
        {"id": "b8", "type": "table", "caption": "t", "columns": ["a", "b"], "rows": [["1", "2", "3"]]}]}], "set_ids": [5, 6], "prerequisites": ["SQL"]}
    clean, problems = C.validate_content("knowledge_module", module, claim_ids={1}, question_keys={"k1"}, roots={5})
    blocks = clean["sections"][0]["blocks"]
    assert [b["type"] for b in blocks] == ["markdown", "takeaway", "question_ref", "context_ref", "table"]
    assert blocks[0]["text"] == "Known {{claim:1}}, unknown " and len({b["id"] for b in blocks}) == len(blocks)
    assert blocks[-1]["rows"] == [["1", "2"]] and clean["set_ids"] == [5]
    assert any("hologram" in p for p in problems) and any("question_ref" in p for p in problems) and any("set_ids" in p for p in problems)
    with pytest.raises(ValueError):
        C.validate_content("external_resource", {"url": "ftp://x"}, claim_ids=set())
    with pytest.raises(ValueError):
        C.validate_content("novel", {}, claim_ids=set())
    with pytest.raises(ValueError):
        C.validate_content("checklist", {"items": []}, claim_ids=set())
    cl, _ = C.validate_content("checklist", {"items": [{"id": "x", "text": "ID card", "required": True, "claim_ids": [1, 2]}, {"id": "x", "text": "Water"}]}, claim_ids={1})
    assert [i["id"] for i in cl["items"]] == ["x", "i2-1"] and cl["items"][0]["claim_ids"] == [1]
    # the schemas the model writes to are strict and complete
    import json

    for ctype in C.CTYPES[:-1]:
        json.dumps(C.content_schema(ctype))
    assert {v["properties"]["qtype"]["enum"][0] for v in C.question_schema()["anyOf"]} >= {"single_choice", "sjt", "coding", "sql", "video"}
    assert C.cited({"a": "x {{claim:3}} {{claim:1}}", "claim_ids": [2, 3]}) == [3, 1, 2]


def test_the_programs_own_score():
    from autoapply.prep import content as C

    single = C.validate_question(q_single(), claim_ids=set())[0]
    assert C.score("single_choice", single["payload"], single["solution"], {"choice": "b"})["correct"] is True
    assert C.score("single_choice", single["payload"], single["solution"], {"choice": "a"})["points"] == 0
    m = C.score("multiple_choice", {}, {"correct": ["a", "c"]}, {"choices": ["a", "b"]})
    assert m["points"] == 0 and m["detail"] == {"right": ["a"], "wrong": ["b"], "missed": ["c"], "partial": 0.5}
    assert C.score("sjt", {}, {"most": "a", "least": "d"}, {"most": "a", "least": "b"}) == {"points": 1, "max": 2, "correct": False,
                                                                                            "detail": {"most": True, "least": False, "basis": "reference"}}
    r = C.score("ranking", {}, {"order": ["c", "a", "b"]}, {"order": ["c", "b", "a"]})
    assert r["points"] == 1 and r["max"] == 3 and r["detail"]["positions"] == [True, False, False]
    assert C.score("coding", {}, {}, {"code": "x"}) is None and C.score("behavioral", {}, {}, {"text": "x"}) is None
    with pytest.raises(ValueError):
        C.check_response("sjt", {"options": OPTS}, {"most": "a", "least": "a"})
    with pytest.raises(ValueError):
        C.check_response("single_choice", {"options": OPTS}, {"choice": "zz"})
    assert C.check_response("behavioral", {}, {"star": {"s": "S", "t": "", "a": "A", "r": "R"}})["text"] == "S\n\nA\n\nR"


# --- the bank, its versions and the page of a piece ---------------------------------------------------------------------

def test_a_set_its_questions_and_the_page_of_a_piece(app_env):
    from autoapply.prep import questions, sessions

    sid, c1, c2 = _session_with_claims()
    art = questions.add_set(sid, title="SQL warm-up", intro=f"Window functions {{{{claim:{c2}}}}}", questions=[q_single(prompt=f"Which? {{{{claim:{c1}}}}}"), q_multi(),
                                                                                                           {"qtype": "single_choice", "prompt": "broken"}],
                            config={"minutes": 10, "allow_back": True})
    assert art["ctype"] == "question_set" and art["root"] == art["id"] and len(art["content"]["question_keys"]) == 2 and art["problems"]
    c = _client()
    page = c.get(f"/api/preparation/artifacts/{art['id']}").json()
    assert [q["qtype"] for q in page["questions"]] == ["single_choice", "multiple_choice"] and all("solution" not in q for q in page["questions"])
    assert [(x["id"], x["n"]) for x in page["claims"]] == [(c2, 1), (c1, 2)] and page["session"]["company"] == "Northwind Example"
    assert "solution" not in str(page["artifact"]["content"])
    # a module that names the set and a question
    mod = sessions.add_content(sid, "knowledge_module", title="Joins", content={"sections": [{"id": "s1", "title": "One", "blocks": [
        {"id": "a", "type": "question_ref", "key": art["content"]["question_keys"][0]}, {"id": "b", "type": "set_ref", "set_id": art["id"]}]}]})
    assert [b["type"] for b in mod["content"]["sections"][0]["blocks"]] == ["question_ref", "set_ref"] and mod["problems"] == []
    listed = c.get(f"/api/preparation/sessions/{sid}").json()
    row = next(a for a in listed["artifacts"] if a["id"] == mod["id"])
    assert "content" not in row and row["ctype"] == "knowledge_module" and row["root"] == mod["id"] and listed["practices"] == []
    # an edit: a new version, the same root
    v2 = c.patch(f"/api/preparation/artifacts/{mod['id']}", json={"title": "Joins, again"}).json()
    assert v2["version"] == 2 and v2["root"] == mod["id"] and v2["content"]["sections"][0]["blocks"][0]["type"] == "question_ref" and v2["by"] == "user"
    by_root = c.get(f"/api/preparation/artifacts/{mod['id']}").json()      # (the root leads to the current version)
    assert by_root["artifact"]["id"] == v2["id"] and by_root["artifact"]["root"] == mod["id"] and by_root["requested_id"] == mod["id"]
    assert c.patch(f"/api/preparation/artifacts/{mod['id']}", json={"body": "x"}).status_code == 400
    assert c.patch(f"/api/preparation/artifacts/{mod['id']}", json={"content": {"sections": []}}).status_code == 400
    assert c.get("/api/preparation/artifacts/99999").status_code == 404


def test_an_answer_keeps_the_exact_question_after_a_new_version(app_env):
    from autoapply.prep import practice, questions

    sid, _, _ = _session_with_claims()
    art = questions.add_set(sid, title="Set", questions=[q_single()])
    p = practice.start(art["id"], "learning")
    qid = p["question_ids"][0]
    got = practice.answer(p["id"], qid, {"choice": "b"})
    assert got["attempt"]["score"]["correct"] is True and got["solution"]["correct"] == "b" and got["task_id"] is None
    new = questions.new_question_version(qid, prompt="Which join keeps the left rows (reworded)?")
    assert new["version"] == 2 and new["key"] == questions.set_questions(art["id"])[0]["key"] and new["id"] != qid
    assert [q["id"] for q in questions.set_questions(art["id"])] == [new["id"]]            # the set follows the new version
    view = practice.get(p["id"])
    assert [q["id"] for q in view["questions"]] == [qid] and view["attempts"][str(qid)]["question_id"] == qid   # the practice keeps what it asked
    again = practice.start(art["id"], "learning", fresh=True)
    assert again["question_ids"] == [new["id"]] and practice.get(p["id"])["practice"]["state"] == "abandoned"
    # more questions: a new version of the set, the same root
    more = questions.append_to_set(art["id"], [q_multi()])
    assert more["version"] == 2 and more["root"] == art["id"] and len(more["content"]["question_keys"]) == 2


# --- practice: what the page may see -------------------------------------------------------------------------------------

def test_learning_shows_a_solution_once_answered_and_queues_feedback_on_open_answers(app_env, monkeypatch):
    from autoapply import handlers, tasks  # noqa: F401
    from autoapply.prep import questions

    sid, _, _ = _session_with_claims()
    art = questions.add_set(sid, title="Set", questions=[q_single(), q_coding(), q_sjt()])
    c = _client()
    p = c.post(f"/api/preparation/sets/{art['id']}/practice", json={"mode": "learning"}).json()
    assert c.post(f"/api/preparation/sets/{art['id']}/practice", json={"mode": "learning"}).json()["id"] == p["id"]      # resumed
    q1, q2, q3 = p["question_ids"]
    view = c.get(f"/api/preparation/practice/{p['id']}").json()
    assert view["solutions"] == {} and all("solution" not in q for q in view["questions"]) and view["set"]["root"] == art["id"]
    assert c.patch(f"/api/preparation/practice/{p['id']}", json={"position": 1, "drafts": {str(q2): {"language": "python", "code": "x"}, "999": {}}, "flags": [q3, 4242]}).json()["drafts"] == {
        str(q2): {"language": "python", "code": "x"}}
    assert c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q1, "response": {"choice": "zz"}}).status_code == 400
    a1 = c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q1, "response": {"choice": "a"}}).json()
    assert a1["solution"]["correct"] == "b" and a1["attempt"]["score"]["correct"] is False
    a2 = c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q2, "response": {"language": "python", "code": "def solve(): return []"}}).json()
    assert a2["task_id"] and a2["attempt"]["evaluating_task"] == a2["task_id"] and a2["attempt"]["score"] is None
    view = c.get(f"/api/preparation/practice/{p['id']}").json()
    assert set(view["solutions"]) == {str(q1), str(q2)} and view["practice"]["drafts"] == {} and view["practice"]["flags"] == [q3]

    def model(prompt, schema, *, system=None, **kw):
        assert "uses a hash map" in prompt and "not executed" in prompt
        return {"rubric": "technical", "summary": "Returns nothing.", "items": [{"point": "approach", "quote": "return []", "feedback": "No search."}], "limits": "Read, not run."}

    monkeypatch.setattr(llm, "json", model)
    assert tasks.drain() == 1
    ev = c.get(f"/api/preparation/practice/{p['id']}").json()["attempts"][str(q2)]["evaluation"]
    assert ev["by"] == "model" and ev["executed"] is False and ev["items"][0]["quote"] == "return []"
    done = c.post(f"/api/preparation/practice/{p['id']}/finish").json()
    assert done["result"]["answered"] == 2 and done["result"]["total"] == 3 and done["result"]["wrong"] == [q1] and done["result"]["max_points"] == 3
    assert done["result"]["weak"] == ["sql joins"]
    # redo the wrong ones: exactly those questions
    redo = c.post(f"/api/preparation/sets/{art['id']}/practice", json={"mode": "learning", "question_ids": done["result"]["wrong"]}).json()
    assert redo["question_ids"] == [q1] and redo["id"] != p["id"]
    other = questions.add_set(sid, title="Other", questions=[q_open()])
    assert c.post(f"/api/preparation/sets/{other['id']}/practice", json={"question_ids": [q1]}).status_code == 400
    assert c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q3, "response": {"most": "a", "least": "d"}}).status_code == 400   # finished


def test_a_mock_hides_everything_until_it_is_finished_and_has_a_time_limit(app_env):
    from autoapply.models import PrepPractice
    from autoapply.prep import questions

    sid, _, _ = _session_with_claims()
    art = questions.add_set(sid, title="Mock", questions=[q_single(), q_open()], config={"minutes": 15, "allow_back": True})
    c = _client()
    p = c.post(f"/api/preparation/sets/{art['id']}/practice", json={"mode": "mock"}).json()
    assert p["seconds_allowed"] == 900 and p["deadline_at"].endswith("+00:00") and 0 < p["seconds_left"] <= 900
    q1, q2 = p["question_ids"]
    a = c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q1, "response": {"choice": "a"}}).json()
    assert "solution" not in a and a["attempt"]["score"] is None and a["task_id"] is None
    c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q1, "response": {"choice": "b"}})        # changed: the latest counts
    c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q2, "response": {"text": "I listened first, then proposed a test."}})
    view = c.get(f"/api/preparation/practice/{p['id']}").json()
    assert view["solutions"] == {} and view["attempts"][str(q1)]["score"] is None
    assert all(x["score"] is None for x in c.get(f"/api/preparation/sessions/{sid}").json()["attempts"])
    with db.session() as s:
        s.get(PrepPractice, p["id"]).deadline_at -= timedelta(minutes=20)
    late = c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q2, "response": {"text": "too late"}})
    assert late.status_code == 400 and "time" in late.json()["detail"]
    done = c.post(f"/api/preparation/practice/{p['id']}/finish").json()
    assert done["result"]["points"] == 1 and done["result"]["answered"] == 2 and len(done["task_ids"]) == 1
    view = c.get(f"/api/preparation/practice/{p['id']}").json()
    assert set(view["solutions"]) == {str(q1), str(q2)} and view["attempts"][str(q1)]["score"]["correct"] is True
    assert c.post(f"/api/preparation/practice/{p['id']}/finish").json()["result"] == done["result"]     # (again: the same)
    assert c.post(f"/api/preparation/practice/{p['id']}/abandon").json()["state"] == "finished"


def test_a_mock_whose_time_ran_out_takes_the_drafts_saved_in_time_as_its_answers(app_env):
    from autoapply.models import PrepPractice
    from autoapply.prep import questions

    sid, _, _ = _session_with_claims()
    art = questions.add_set(sid, title="Mock", questions=[q_single(), q_open(), q_multi(), q_sjt()], config={"minutes": 15, "allow_back": True})
    c = _client()
    p = c.post(f"/api/preparation/sets/{art['id']}/practice", json={"mode": "mock"}).json()
    q1, q2, q3, q4 = p["question_ids"]
    c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q1, "response": {"choice": "a"}})
    # typed and autosaved before the deadline, never sent: q1 changed, q2 written, q3 half chosen (none: not an answer)
    c.patch(f"/api/preparation/practice/{p['id']}", json={"drafts": {str(q1): {"choice": "b"}, str(q2): {"text": "I listened first."}, str(q3): {"choices": []}}})
    with db.session() as s:
        s.get(PrepPractice, p["id"]).deadline_at -= timedelta(minutes=20)
    # after the deadline a draft is not taken any more (and an answer is refused)
    assert c.patch(f"/api/preparation/practice/{p['id']}", json={"drafts": {str(q4): {"most": "a", "least": "d"}}}).json()["drafts"].get(str(q4)) is None
    assert c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": q4, "response": {"most": "a", "least": "d"}}).status_code == 400
    done = c.post(f"/api/preparation/practice/{p['id']}/finish").json()
    assert done["result"]["answered"] == 2 and done["result"]["points"] == 1 and len(done["task_ids"]) == 1     # (q1's latest is b, the right one)
    view = c.get(f"/api/preparation/practice/{p['id']}").json()
    assert view["attempts"][str(q2)]["answer"] == "I listened first." and str(q3) not in view["attempts"] and view["practice"]["drafts"] == {}


def test_a_mock_shows_no_help_until_it_is_finished(app_env):
    from autoapply.prep import practice, questions

    sid, _, _ = _session_with_claims()
    art = questions.add_set(sid, title="Mock", questions=[q_single()], config={"minutes": 15})
    p = practice.start(art["id"], "mock")
    qid = p["question_ids"][0]
    practice.note_assist(qid, "hint", "Think of the left table.")
    assert practice.get(p["id"])["assist"] == {}
    learning = practice.start(art["id"], "learning")
    assert [x["text"] for x in practice.get(learning["id"])["assist"][str(qid)]] == ["Think of the left table."]
    practice.finish(p["id"])
    assert practice.get(p["id"])["assist"][str(qid)][0]["action"] == "hint"


def test_an_earlier_version_is_read_as_it_was_when_asked_for_exactly(app_env):
    from autoapply.prep import sessions

    sid, _, _ = _session_with_claims()
    mod = sessions.add_content(sid, "knowledge_module", title="Joins", content={"sections": [{"id": "s1", "title": "One", "blocks": [{"id": "a", "type": "markdown", "text": "v1"}]}]})
    c = _client()
    v2 = c.patch(f"/api/preparation/artifacts/{mod['id']}", json={"title": "Joins, again"}).json()
    assert c.get(f"/api/preparation/artifacts/{mod['id']}").json()["artifact"]["id"] == v2["id"]          # (by default: the current one)
    old = c.get(f"/api/preparation/artifacts/{mod['id']}?exact=1").json()["artifact"]
    assert old["id"] == mod["id"] and old["title"] == "Joins" and old["current"] is False and old["root"] == mod["id"]
    now = c.get(f"/api/preparation/artifacts/{v2['id']}?exact=1").json()["artifact"]
    assert now["id"] == v2["id"] and now["current"] is True


# --- progress, the plan, what to do next ---------------------------------------------------------------------------------

def test_progress_ticks_the_plan_but_opening_a_piece_does_not(app_env):
    from autoapply.prep import practice, questions, sessions

    sid, c1, _ = _session_with_claims()
    mod = sessions.add_content(sid, "knowledge_module", title="Joins", content={"sections": [{"id": "s1", "title": "A", "blocks": [{"type": "markdown", "text": "x"}]},
                                                                                         {"id": "s2", "title": "B", "blocks": [{"type": "markdown", "text": "y"}]}]})
    chk = sessions.add_content(sid, "checklist", title="Before", content={"items": [{"id": "id", "text": "ID card", "required": True, "claim_ids": [c1]},
                                                                                      {"id": "water", "text": "Water", "required": False}]})
    qs = questions.add_set(sid, title="Set", questions=[q_single()])
    plan = [{"id": "p1", "title": "Study", "minutes": 20, "activity": {"type": "study", "artifact_id": mod["id"]}},
            {"id": "p2", "title": "Practise", "minutes": 10, "activity": {"type": "practice", "artifact_id": qs["id"]}},
            {"id": "p3", "title": "Check", "minutes": 5, "locked": True, "activity": {"type": "checklist", "artifact_id": chk["id"]}},
            {"id": "p4", "title": "Read the intel", "minutes": 5, "activity": {"type": "intel"}}]
    got = sessions.update(sid, plan=plan)
    assert got["plan"][2]["locked"] is True and got["plan"][0]["activity"] == {"type": "study", "artifact_id": mod["id"]}
    with pytest.raises(ValueError):
        sessions.update(sid, plan=[{"title": "x", "activity": {"type": "dance"}}])
    c = _client()
    c.get(f"/api/preparation/artifacts/{mod['id']}")
    c.get(f"/api/preparation/sessions/{sid}")
    assert not any(p["done"] for p in sessions.get(sid)["session"]["plan"])                 # opened, not done
    assert sessions.get(sid)["session"]["next_action"] == {"kind": "study", "plan_item_id": "p1", "artifact_id": mod["id"], "minutes": 20}
    r = c.post(f"/api/preparation/artifacts/{mod['id']}/progress", json={"section_id": "s1"}).json()
    assert r["progress"]["sections"] == ["s1"] and r["progress"]["done"] is False and not r["plan"][0]["done"]
    assert c.post(f"/api/preparation/artifacts/{mod['id']}/progress", json={"section_id": "nope"}).status_code == 400
    r = c.post(f"/api/preparation/artifacts/{mod['id']}/progress", json={"section_id": "s2", "section_done": True}).json()
    assert r["progress"]["done"] is True and r["plan"][0]["done"] is True
    # the practice: done when a practice of the set is finished with every question answered
    p = practice.start(qs["id"], "learning")
    practice.finish(p["id"])
    assert not sessions.get(sid)["session"]["plan"][1]["done"]
    p = practice.start(qs["id"], "learning")
    practice.answer(p["id"], p["question_ids"][0], {"choice": "a"})
    practice.finish(p["id"])
    assert sessions.get(sid)["session"]["plan"][1]["done"]
    # the checklist: done with every required item
    assert c.post(f"/api/preparation/artifacts/{chk['id']}/checklist", json={"add": "Charger"}).json()["items"][-1]["own"] is True
    r = c.post(f"/api/preparation/artifacts/{chk['id']}/checklist", json={"item_id": "id", "checked": True}).json()
    assert r["progress"]["done"] is True and r["plan"][2]["done"] is True and r["progress"]["history"][-1]["done"] is True
    assert c.post(f"/api/preparation/artifacts/{chk['id']}/checklist", json={"remove": "id"}).status_code == 400
    assert c.post(f"/api/preparation/artifacts/{mod['id']}/checklist", json={"item_id": "id"}).status_code == 400
    detail = c.get(f"/api/preparation/artifacts/{chk['id']}").json()
    assert detail["progress"]["checked"] == ["id"] and detail["claims"][0]["id"] == c1
    s = sessions.get(sid)["session"]
    assert s["next_action"]["kind"] == "plan" and s["next_action"]["plan_item_id"] == "p4" and s["plan_progress"]["minutes_left"] == 5
    assert str(mod["id"]) in s["progress"]["study"] and str(chk["id"]) in s["progress"]["checklists"]
    # the applicant unticks a task: nothing ticks it again until there is new work
    sessions.update(sid, plan=[{**x, "done": False} if x["id"] == "p1" else x for x in s["plan"]])
    c.get(f"/api/preparation/sessions/{sid}")
    assert not sessions.get(sid)["session"]["plan"][0]["done"]


def test_what_to_do_next_and_the_hub(app_env):
    from autoapply import clock
    from autoapply.models import PrepClaim
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    sid = sessions.create(manual={"company": "Contoso Example", "role": "Analyst", "stage": "oa",
                                  "due_at": (clock.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M")})["id"]
    nxt = lambda: sessions.get(sid)["session"]["next_action"]  # noqa: E731
    assert nxt() == {"kind": "research"}
    with db.session() as s:
        s.add(PrepClaim(session_id=sid, topic="format", statement="60 minutes", status="confirmed"))
    assert nxt() == {"kind": "synthesize"}
    with db.session() as s:
        from autoapply.models import PrepSession

        s.get(PrepSession, sid).assessment = {"made_at": "2026-12-01T10:00:00", "overview": [], "components": [], "unknown": []}
    assert nxt() == {"kind": "plan"}
    chk = sessions.add_content(sid, "checklist", title="Before", content={"items": [{"id": "a", "text": "Laptop charged", "required": True}]})
    sessions.update(sid, plan=[{"id": "x", "title": "Read", "minutes": 10, "artifact_id": None},
                               {"id": "y", "title": "Check", "minutes": 5, "activity": {"type": "checklist", "artifact_id": chk["id"]}}])
    assert nxt()["plan_item_id"] == "x" and nxt()["kind"] == "plan"
    # less than a day before the round: what is to be checked comes first
    sessions.update(sid, due_at=(clock.now() + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M"))
    assert nxt()["kind"] == "checklist" and nxt()["artifact_id"] == chk["id"]
    row = next(r for r in sessions.hub()["rows"] if r["session_id"] == sid)
    assert row["next_action"]["kind"] == "checklist" and row["plan"] == {"done": 0, "total": 2, "minutes": 15, "minutes_left": 15}
    sessions.update(sid, due_at=(clock.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))
    assert nxt() == {"kind": "review"}
    sessions.update(sid, status="done")
    assert nxt() == {"kind": "done"}


def test_the_new_routes_queue_their_work(app_env, monkeypatch):
    from autoapply import handlers, tasks  # noqa: F401
    from autoapply.models import PrepArtifact, PrepAttempt, Task
    from autoapply.prep import questions, research

    sid, c1, _ = _session_with_claims()
    c = _client()
    with db.session() as s:
        legacy = PrepArtifact(session_id=sid, kind="brief", title="Brief", body="# Old")
        att = PrepAttempt(session_id=sid, question="Q", answer="A")
        s.add_all([legacy, att])
        s.flush()
        lid, aid = legacy.id, att.id
    art = questions.add_set(sid, title="Set", questions=[q_single()])
    qid = questions.set_questions(art["id"])[0]["id"]
    assert c.post(f"/api/preparation/sessions/{sid}/synthesize").status_code == 202
    assert c.post(f"/api/preparation/artifacts/{lid}/convert").status_code == 202
    assert c.post(f"/api/preparation/artifacts/{art['id']}/convert").status_code == 400
    for body in ({"action": "hint", "question_id": qid}, {"action": "deepen", "artifact_id": art["id"]}, {"action": "analyse", "attempt_id": aid}):
        assert c.post("/api/preparation/assist", json=body).status_code == 202
    assert c.post("/api/preparation/assist", json={"action": "dance", "question_id": qid}).status_code == 400
    assert c.post("/api/preparation/assist", json={"action": "hint", "question_id": qid, "artifact_id": art["id"]}).status_code == 400
    assert c.post("/api/preparation/assist", json={"action": "hint", "question_id": 99999}).status_code == 404
    assert c.post(f"/api/preparation/sessions/{sid}/research", json={"mode": "quick", "focus": {"claim_id": c1, "text": "duration"}}).status_code == 202
    assert c.post(f"/api/preparation/sessions/{sid}/research", json={"focus": {"claim_id": 99999}}).status_code == 400
    with db.session() as s:
        payloads = {(t.kind, (t.payload or {}).get("what")): t.payload for t in s.query(Task)}
    assert payloads[("prep_research", None)]["focus"] == {"claim_id": c1, "text": "duration"}
    assert {w for k, w in payloads if k == "prep_generate"} == {"synthesize", "convert", "assist"}
    # a part not written yet fails saying so; a research that cannot take a focus is not run as a whole one
    monkeypatch.setattr(research, "run", lambda sid, mode: {"state": "done"})
    if hasattr(research, "synthesize"):
        monkeypatch.delattr(research, "synthesize")
    tasks.drain()
    with db.session() as s:
        failed = {(t.kind, (t.payload or {}).get("what") or (t.payload or {}).get("action")): t.error for t in s.query(Task) if t.status == "failed"}
    assert "research.synthesize" in failed[("prep_generate", "synthesize")] and "focus" in failed[("prep_research", None)]
    # the settings of the languages
    assert c.put("/api/settings", json={"settings": {"prep.study_language": "fr"}}).status_code == 200 and db.get_setting("prep.study_language") == "fr"
    assert c.put("/api/settings", json={"settings": {"prep.practice_language": "klingon"}}).status_code == 400
    assert c.patch(f"/api/preparation/sessions/{sid}", json={"languages": {"study": "zh"}}).json()["languages"] == {"study": "zh", "practice": ""}
    assert c.patch(f"/api/preparation/sessions/{sid}", json={"languages": {"study": "xx"}}).status_code == 400
    from autoapply.models import PrepSession
    from autoapply.prep import sessions

    db.set_setting("prep.practice_language", "en")
    with db.session() as s:
        row = s.get(PrepSession, sid)
        assert sessions.language_of(row, "study") == "zh" and sessions.language_of(row, "practice") == "en"


# --- rows from before ----------------------------------------------------------------------------------------------------

def test_a_database_from_before_is_read_as_it_was(app_env):
    """An existing database with the old tables: init_db adds the columns, and its rows read as a Markdown piece and
    a free-text answer - nothing rewritten."""
    from sqlalchemy import text

    from autoapply.models import PrepArtifact, PrepAttempt, PrepSession

    with db.get_engine().begin() as conn:
        conn.execute(text("DROP TABLE prep_questions"))
        conn.execute(text("DROP TABLE prep_practice"))
        for table, cols in (("prep_sessions", ("assessment", "progress", "languages")),
                            ("prep_artifacts", ("ctype", "schema_version", "summary", "objectives", "content", "minutes", "language", "component", "shared")),
                            ("prep_attempts", ("kind", "question_id", "practice_id", "response", "score"))):
            for col in cols:
                conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {col}"))
        conn.execute(text("INSERT INTO prep_sessions (id, key, company, role, stage, components, role_family, level, date_only, status, budget_minutes, notes, plan, research, created_at, updated_at) "
                          "VALUES (1, 'manual:old', 'Fabrikam Example', 'Analyst', 'oa', '[]', 'general', 'unknown', 0, 'active', 60, '', "
                          "'[{\"id\": \"t1\", \"title\": \"Read\", \"why\": \"\", \"minutes\": 10, \"artifact_id\": 1, \"done\": false}]', '{}', '2026-11-01 10:00:00', '2026-11-01 10:00:00')"))
        conn.execute(text("INSERT INTO prep_artifacts (id, session_id, kind, title, objective, body, answers, version, current, by, basis, created_at) "
                          "VALUES (1, 1, 'brief', 'Old brief', '', '# Old', 'A', 1, 1, 'model', '{}', '2026-11-01 10:00:00')"))
        conn.execute(text("INSERT INTO prep_attempts (id, session_id, artifact_id, question, mode, answer, evaluations) VALUES (1, 1, 1, 'Q?', 'text', 'An answer', '[]')"))
    db.init_db()
    with db.session() as s:
        assert s.get(PrepArtifact, 1).body == "# Old" and s.get(PrepAttempt, 1).kind == "custom" and s.get(PrepSession, 1).progress == {}
    c = _client()
    got = c.get("/api/preparation/sessions/1").json()
    art = got["artifacts"][0]
    assert art["ctype"] == "legacy_document" and art["schema_version"] == 0 and art["body"] == "# Old" and art["root"] == 1 and art["objectives"] == []
    assert got["attempts"][0]["kind"] == "custom" and got["attempts"][0]["answer"] == "An answer" and got["session"]["assessment"] == {}
    assert got["session"]["next_action"] == {"kind": "study", "plan_item_id": "t1", "artifact_id": 1, "minutes": 10}     # (an old task with a piece: study it)
    detail = c.get("/api/preparation/artifacts/1").json()
    assert detail["artifact"]["content"] is None and detail["questions"] == [] and detail["progress"] is None
    assert c.patch("/api/preparation/artifacts/1", json={"body": "# New"}).json()["version"] == 2      # the Markdown edit, as before
    assert c.get("/api/preparation/hub").json()["rows"][0]["next_action"]["kind"] == "study"


def test_a_shared_piece_of_another_session_is_worked_through_for_the_session_that_links_it(app_env):
    from autoapply.prep import questions, sessions

    first, _, _ = _session_with_claims()
    mod = sessions.add_content(first, "knowledge_module", title="SQL basics", shared=True,
                               content={"sections": [{"id": "s1", "title": "A", "blocks": [{"type": "markdown", "text": "x"}]}]})
    qs = questions.add_set(first, title="Shared set", questions=[q_single()], shared=True)
    private = sessions.add_content(first, "checklist", title="Mine", content={"items": [{"id": "a", "text": "x", "required": True}]})
    other = sessions.create(manual={"company": "Litware Example", "role": "Analyst"})["id"]
    sessions.update(other, plan=[{"id": "p1", "title": "Study", "activity": {"type": "study", "artifact_id": mod["id"]}},
                                 {"id": "p2", "title": "Practise", "activity": {"type": "practice", "artifact_id": qs["id"]}},
                                 {"id": "p3", "title": "Check", "activity": {"type": "checklist", "artifact_id": private["id"]}}])
    c = _client()
    listed = c.get(f"/api/preparation/sessions/{other}").json()["artifacts"]
    assert {(a["root"], a["linked"]) for a in listed} == {(mod["id"], True), (qs["id"], True)}            # (a piece that is not shared is not offered)
    page = c.get(f"/api/preparation/artifacts/{mod['id']}?session_id={other}").json()
    assert page["artifact"]["linked"] is True and page["session"]["id"] == other and page["progress"] is None
    assert c.get(f"/api/preparation/artifacts/{private['id']}?session_id={other}").status_code == 400
    r = c.post(f"/api/preparation/artifacts/{mod['id']}/progress", json={"section_id": "s1", "session_id": other}).json()
    assert r["plan"][0]["done"] is True and sessions.get(first)["session"]["progress"]["study"] == {}
    p = c.post(f"/api/preparation/sets/{qs['id']}/practice", json={"mode": "learning", "session_id": other}).json()
    assert p["session_id"] == other
    c.post(f"/api/preparation/practice/{p['id']}/answer", json={"question_id": p["question_ids"][0], "response": {"choice": "b"}})
    c.post(f"/api/preparation/practice/{p['id']}/finish")
    got = sessions.get(other)
    assert got["session"]["plan"][1]["done"] is True and got["attempts"][0]["session_id"] == other and sessions.get(first)["practices"] == []
    # without session_id: the piece's own session, as before
    assert c.post(f"/api/preparation/sets/{qs['id']}/practice", json={"mode": "learning"}).json()["session_id"] == first
    assert c.post(f"/api/preparation/artifacts/{private['id']}/checklist", json={"item_id": "a", "session_id": other}).status_code == 400
