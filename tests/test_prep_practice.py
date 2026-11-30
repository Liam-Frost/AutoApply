"""Practice answers: saved whether the model can be reached or not; the model's feedback quotes the answer (a quote
that is not in it is emptied), a re-evaluation is added; a VA answer recorded elsewhere has nothing to evaluate; and
practising never moves the application."""
from __future__ import annotations

import pytest

from autoapply import db, llm


def _session(stage: str = "technical") -> tuple[int, int]:
    from autoapply.models import Application, Job
    from autoapply.prep import sessions

    with db.session() as s:
        job = Job(source="manual", source_id="pp1", company="Globex Analytics", title="Junior Data Analyst", apply_url="https://globex.example/1", jd_text="SQL " * 100)
        s.add(job)
        s.flush()
        a = Application(job_id=job.id, status="confirmed")
        s.add(a)
        s.flush()
        app_id = a.id
    return sessions.create(application_id=app_id, stage=stage)["id"], app_id


ANSWER = "I would use ROW_NUMBER() partitioned by customer and ordered by order date descending, then keep row 1."


def test_an_answer_is_saved_without_the_model_and_checked(app_env, monkeypatch):
    from autoapply.prep import practice, sessions

    def down(*a, **k):
        raise llm.LLMUnavailable("no model")

    monkeypatch.setattr(llm, "json", down)
    sid, _ = _session()
    a = practice.submit(sid, question="Latest order per customer?", answer=ANSWER, mode="timed", seconds_allowed=300, seconds_used=240,
                        started_at="2026-11-30T10:00:00Z")
    assert a["answer"] == ANSWER and a["mode"] == "timed" and a["seconds_used"] == 240 and a["evaluation"] is None and a["evaluations"] == []
    assert a["submitted_at"] and a["started_at"] == "2026-11-30T10:00:00"
    assert sessions.get(sid)["attempts"][0]["id"] == a["id"]
    with pytest.raises(llm.LLMUnavailable):
        practice.evaluate(a["id"])
    assert sessions.get(sid)["attempts"][0]["answer"] == ANSWER          # (still there)
    for bad in ({"question": "", "answer": "x"}, {"question": "Q", "answer": ""}, {"question": "Q", "answer": "x", "mode": "voice"},
                {"question": "Q", "answer": "x", "colour": "red"}, {"question": "Q", "answer": "x", "seconds_used": "long"}):
        with pytest.raises(ValueError):
            practice.submit(sid, **bad)
    with pytest.raises(KeyError):
        practice.submit(99999, question="Q", answer="A")
    with pytest.raises(KeyError):
        practice.submit(sid, question="Q", answer="A", artifact_id=99999)


def test_a_piece_of_another_session_is_refused(app_env):
    from autoapply.models import PrepArtifact
    from autoapply.prep import practice, sessions

    sid, _ = _session()
    other = sessions.create(manual={"company": "Initech", "role": "QA"})["id"]
    with db.session() as s:
        art = PrepArtifact(session_id=other, kind="questions", title="Bank")
        s.add(art)
        s.flush()
        aid = art.id
    with pytest.raises(ValueError):
        practice.submit(sid, question="Q", answer="A", artifact_id=aid)


def test_the_feedback_quotes_the_answer_and_a_new_one_keeps_the_ones_before(app_env, monkeypatch):
    from autoapply.models import Application
    from autoapply.prep import practice

    seen = []

    def model(prompt, schema, *, system=None, **kw):
        seen.append((prompt, system))
        assert "rubric" in schema["properties"]
        return {"rubric": "technical", "summary": "Right idea; say what happens on ties.",
                "items": [{"point": "concept", "quote": "ROW_NUMBER()  partitioned by customer", "feedback": "Correct choice."},
                          {"point": "edge cases", "quote": "and ties are handled by RANK", "feedback": "Ties are not discussed."},
                          {"point": "counter-example", "quote": "", "feedback": "not shown: give a case where two orders share a date."}],
                "limits": "The model's judgement of the text; it did not run the query."}

    monkeypatch.setattr(llm, "json", model)
    sid, app_id = _session()
    a = practice.submit(sid, question="Latest order per customer?", answer=ANSWER, mode="timed", seconds_allowed=120, seconds_used=150)
    got = practice.evaluate(a["id"])
    ev = got["evaluation"]
    assert ev["by"] == "model" and ev["rubric"] == "technical" and ev["limits"].startswith("The model's judgement")
    assert [i["quote"] for i in ev["items"]] == ["ROW_NUMBER()  partitioned by customer", "", ""]       # (the one not in the answer is emptied)
    assert ev["items"][1]["feedback"] == "Ties are not discussed."
    prompt, system = seen[0]
    assert ANSWER in prompt and "over the time allowed" in prompt and "The program suggests: technical" in prompt and "not shown" in system
    practice.evaluate(a["id"])
    got = practice.self_assess(a["id"], "I forgot ties.")
    assert [e["by"] for e in got["evaluations"]] == ["model", "model", "self"] and got["evaluation"]["by"] == "self"
    assert got["evaluation"] == {"by": "self", "at": got["evaluation"]["at"], "summary": "I forgot ties.", "items": [], "limits": ""}
    with pytest.raises(ValueError):
        practice.self_assess(a["id"], "  ")
    with pytest.raises(KeyError):
        practice.evaluate(99999)
    with db.session() as s:
        assert s.get(Application, app_id).status == "confirmed"           # practising moved nothing


def test_a_va_answer_recorded_elsewhere_has_nothing_to_evaluate(app_env, monkeypatch):
    from autoapply.prep import practice

    calls = []
    monkeypatch.setattr(llm, "json", lambda *a, **k: calls.append(a) or {})
    sid, _ = _session("va")
    a = practice.submit(sid, question="Tell us about a time you disagreed with a stakeholder.", answer="", mode="va", seconds_allowed=90, seconds_used=85)
    assert a["answer"] == "" and a["mode"] == "va"
    got = practice.evaluate(a["id"])
    assert got["skipped"] == "no_answer" and got["evaluation"] is None and calls == []
    assert practice.self_assess(a["id"], "Clear structure, ran close to time.")["evaluation"]["by"] == "self"


def test_quoted():
    from autoapply.prep.practice import quoted

    assert quoted("“ROW_NUMBER()” partitioned", "I use \"ROW_NUMBER()\"\npartitioned by x")
    assert quoted("I use ... partitioned by", "I use ROW_NUMBER() partitioned by x")
    assert not quoted("partitioned by ... I use", "I use ROW_NUMBER() partitioned by x")
    assert not quoted("", "anything") and not quoted("RANK()", "ROW_NUMBER()")
