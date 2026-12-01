"""Preparation research - the run (prep/research.py) and the model's own web search (llm_sdk.research): the invitation's
claims first, the model's or the program's search, the program's check of each quote, a second run, cancelling, no
way of searching at all, and what the research records about its cost. No network and no model: the command line, the
search, the pages and llm.json are replaced; the employers are made up."""
from __future__ import annotations

import io
import json
from datetime import timedelta

import pytest

from autoapply import db

SUMMARY = "Please complete the HackerRank assessment for Acme Robotics. It takes about 90 minutes and has two coding tasks."
PAGE_TEXT = ("Acme Robotics early careers. Our online assessment is hosted on HackerRank. It has two coding questions and one SQL question. "
             "You have 90 minutes to finish it. Good luck!")


def _session(*, summary: str = SUMMARY) -> int:
    """A calendar round from an employer's mail (an assessment) and its session."""
    from autoapply import clock, reminders
    from autoapply.models import Application, Job, MailEvent
    from autoapply.prep import sessions

    db.set_setting("time.zone", "UTC")
    with db.session() as s:
        job = Job(source="manual", source_id="r1", company="Acme Robotics", title="Software Engineering Intern", apply_url="https://acme.example/jobs/1", jd_text="x" * 300)
        s.add(job)
        s.flush()
        a = Application(job_id=job.id, status="confirmed")
        s.add(a)
        s.flush()
        app_id = a.id
        s.add(MailEvent(message_id="m-acme-oa", application_id=app_id, category="assessment", subject="Your Acme Robotics online assessment", summary=summary,
                        asks={"action": "Complete the online assessment", "due_text": "by Friday 11:59 PM"}))
    due = (clock.now() + timedelta(days=3)).replace(second=0, microsecond=0)
    tid = reminders.from_mail(app_id, "Acme Robotics · Software Engineering Intern", "assessment", "new", summary,
                              {"action": "Complete the online assessment", "due": due.isoformat(timespec="minutes"), "due_text": "by Friday 11:59 PM"}, "m-acme-oa")
    return sessions.create(todo_id=tid)["id"]


def _page(url: str, text: str = PAGE_TEXT, read: str = "ok", why: str = ""):
    from autoapply.prep import search

    return search.Page(final_url=url, title="Acme Robotics early careers" if read == "ok" else "", text=text if read == "ok" else "", read=read, why=why)


@pytest.fixture()
def pages(monkeypatch):
    """search.read gives these pages (anything else: an error); the addresses read are listed."""
    from autoapply.prep import search

    book = {"https://careers.acme.example/early-careers": _page("https://careers.acme.example/early-careers"),
            "https://forum.example/t/acme-oa": _page("https://forum.example/t/acme-oa", read="blocked", why="check_page")}
    seen: list[str] = []

    def read(url):
        seen.append(url)
        return book.get(url) or _page(url, read="error", why="error")

    monkeypatch.setattr(search, "read", read)
    return {"book": book, "seen": seen}


def _state(provider: str, why: str = "", own: str = "browser"):
    return lambda: {"provider": provider, "ready": provider != "none", "setting": "auto", "engine": "bing", "why": why,
                    "search": provider if provider in ("browser", "brave", "searxng") else own, "browser": "playwright"}


MODEL_ANSWER = {
    "claims": [
        {"topic": "platform", "statement": "The assessment is on HackerRank with two coding questions and one SQL question.", "status": "confirmed",
         "url": "https://careers.acme.example/early-careers", "quote": "It has two coding questions and one SQL question.", "source_kind": "employer", "date": "2026",
         "scope": "2027 interns"},
        {"topic": "duration", "statement": "Candidates say it took two hours.", "status": "reported", "url": "https://careers.acme.example/early-careers",
         "quote": "You have two hours to finish it.", "source_kind": "employer", "date": "", "scope": ""},
        {"topic": "questions", "statement": "A candidate reports a graph question.", "status": "reported", "url": "https://forum.example/t/acme-oa",
         "quote": "I got a graph question", "source_kind": "candidate", "date": "2025-10", "scope": ""},
        {"topic": "scoring", "statement": "Probably scored automatically, since HackerRank tests are.", "status": "inferred", "url": "", "quote": "",
         "source_kind": "other", "date": "", "scope": ""},
        {"topic": "format", "statement": "A guide says there is a personality part.", "status": "reported", "url": "https://guide.example/acme",
         "quote": "", "source_kind": "search_snippet", "date": "", "scope": ""},
    ],
    "unknown": ["How the SQL question is scored"],
    "queries": ["Acme Robotics online assessment HackerRank", "Acme Robotics intern OA reddit"],
}


def _model(monkeypatch, answer=None, *, text=None, seen=None, **kw):
    from autoapply import llm_sdk

    def research(prompt, **k):
        if seen is not None:
            seen.append((prompt, k))
        body = text if text is not None else "Here is what I found.\n```json\n" + json.dumps(answer or MODEL_ANSWER) + "\n```\nDone."
        return llm_sdk.ResearchResult(text=body, searches=2, fetches=1, queries=["q1"], turns=3, **kw)

    monkeypatch.setattr(llm_sdk, "research", research)


def _claims(sid: int) -> list[dict]:
    from autoapply.prep import sessions

    return sessions.get(sid)["claims"]


def test_the_model_researches_and_the_program_checks_each_quote(app_env, monkeypatch, pages):
    from autoapply.prep import research, search, sessions

    sid = _session()
    seen: list = []
    monkeypatch.setattr(search, "state", _state("model"))
    _model(monkeypatch, seen=seen)
    out = research.run(sid, "quick")
    assert out["state"] == "done" and out["provider"] == "model" and out["unknown"] == 1

    prompt, kw = seen[0]
    assert "Acme Robotics" in prompt and "Software Engineering Intern" in prompt and "online assessment" in prompt and "HackerRank" in prompt
    assert "Test Applicant" not in prompt and kw["max_turns"] == research.LIMITS["quick"]["turns"] and kw["timeout"] <= research.LIMITS["quick"]["seconds"]

    claims = _claims(sid)
    web = {c["topic"]: c for c in claims if c["source"] and c["source"]["url"]}
    assert web["platform"]["verified"] is True and web["platform"]["status"] == "confirmed" and web["platform"]["scope"] == "2027 interns"
    assert web["duration"]["verified"] is False and web["duration"]["status"] == "reported"     # (the quote is not on the page: kept, shown unverified)
    assert web["questions"]["verified"] is False and web["questions"]["source"]["read"] == "blocked"
    assert web["format"]["source"]["read"] == "search_only"
    inferred = [c for c in claims if c["topic"] == "scoring"]
    assert inferred and inferred[0]["source"] is None and inferred[0]["status"] == "inferred"

    # the invitation's own claims: confirmed, from the mail, nothing fetched for them
    mail = [c for c in claims if c["source"] and not c["source"]["url"]]
    topics = {c["topic"]: c for c in mail}
    assert {"deadline", "what to do", "duration", "platform"} <= set(topics)
    assert all(c["status"] == "confirmed" and c["source"]["kind"] == "employer" and c["source"]["read"] == "ok" for c in mail)
    assert topics["platform"]["statement"] == "HackerRank" and topics["duration"]["statement"] == "90 minutes" and topics["duration"]["verified"] is True
    assert "by Friday 11:59 PM" in topics["deadline"]["statement"]

    got = sessions.get(sid)
    rs = got["session"]["research"]
    assert rs["state"] == "done" and rs["provider"] == "model" and rs["finished_at"] and rs["mode"] == "quick"
    assert rs["queries"] == MODEL_ANSWER["queries"] and rs["unknown"] == ["How the SQL question is scored"]
    steps = [x["text"].split(":")[0] for x in rs["steps"]]
    assert steps[:3] == ["started", "invitation", "asking_model"] and steps[-1] == "done" and "checking" in steps
    src = {x["url"]: x for x in got["sources"]}
    assert "two coding questions" in src["https://careers.acme.example/early-careers"]["excerpt"]
    assert src["https://careers.acme.example/early-careers"]["fingerprint"]
    assert "https://guide.example/acme" not in pages["seen"] or src["https://guide.example/acme"]["read"] in ("error", "search_only")


def test_the_model_answer_may_have_prose_around_it_or_nothing_usable(app_env):
    from autoapply.prep import research

    assert research.parse('Sure! {"claims": [], "unknown": ["x"]} hope that helps')["unknown"] == ["x"]
    assert research.parse('{"note": 1} and then {"claims": [{"statement": "a"}]}')["claims"] == [{"statement": "a"}]
    assert research.parse("no json here") == {}
    assert research.quote_in("“Two  coding questions” – and one SQL", 'It has "two coding questions" - and one SQL question.')
    assert research.quote_in("It has two coding questions ... You have 90 minutes", PAGE_TEXT)
    assert not research.quote_in("It has three coding questions", PAGE_TEXT)


def test_the_program_searches_reads_and_asks_any_model_for_the_claims(app_env, monkeypatch, pages):
    from autoapply import llm
    from autoapply.prep import research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("browser"))
    asked: list = []

    def fake_json(prompt, schema, **kw):
        if "claims" in schema["properties"]:        # (the summary of the claims, asked after this, is not what this test reads)
            asked.append((prompt, kw))
        if "queries" in schema["properties"]:
            return {"queries": ["Acme Robotics online assessment", "Acme Robotics Test Applicant", "Acme Robotics intern OA reddit"]}
        return {"claims": [{"topic": "format", "statement": "Two coding questions and one SQL question.", "status": "confirmed",
                            "url": "https://careers.acme.example/early-careers", "quote": "two coding questions and one SQL question", "source_kind": "employer",
                            "date": "", "scope": ""},
                           {"topic": "questions", "statement": "A candidate mentions a graph question.", "status": "reported", "url": "https://other.example/x",
                            "quote": "", "source_kind": "search_snippet", "date": "", "scope": ""}],
                "unknown": ["The time limit of each task"]}

    monkeypatch.setattr(llm, "json", fake_json)
    searched: list = []

    def fake_search(q, *, limit=8):
        searched.append(q)
        return [search.Result("https://forum.example/t/acme-oa", "Acme OA thread", "I took it"),
                search.Result("https://careers.acme.example/early-careers", "Early careers", "Our assessment"),
                search.Result("https://careers.acme.example/other", "Another Acme page", "same site"),
                search.Result("https://other.example/x", "Someone's notes", "a graph question")]

    monkeypatch.setattr(search, "search", fake_search)
    out = research.run(sid, "quick")
    assert out["state"] == "done" and out["provider"] == "browser"
    # the query with the applicant's name never went out; the limits of the mode hold
    assert searched == ["Acme Robotics online assessment", "Acme Robotics intern OA reddit"]
    assert all("Test Applicant" not in q for q in searched)
    # the employer's page first, one page per site, at most the mode's pages
    assert pages["seen"][:2] == ["https://careers.acme.example/early-careers", "https://forum.example/t/acme-oa"]
    assert "https://careers.acme.example/other" not in pages["seen"]
    extract_prompt = asked[-1][0]
    assert "PAGE (read by the program) https://careers.acme.example/early-careers" in extract_prompt and "SEARCH RESULT" in extract_prompt

    got = sessions.get(sid)
    web = {c["topic"]: c for c in got["claims"] if c["source"] and c["source"]["url"]}
    assert web["format"]["verified"] is True and web["format"]["source"]["kind"] == "employer"
    assert web["questions"]["source"]["read"] in ("search_only", "error")
    src = {x["url"]: x for x in got["sources"]}
    assert src["https://forum.example/t/acme-oa"]["read"] == "blocked" and src["https://forum.example/t/acme-oa"]["kind"] == "other"
    assert research.kind_of("https://www.reddit.com/r/csMajors/comments/x/acme_oa/", "Acme Robotics") == "candidate"
    assert research.kind_of("https://www.hackerrank.com/work/candidates", "Acme Robotics") == "platform"
    assert research.kind_of("https://careers.acmerobotics.example/students", "Acme Robotics Inc.") == "employer"
    assert got["session"]["research"]["queries"] == searched and got["session"]["research"]["unknown"] == ["The time limit of each task"]


def test_the_program_makes_plain_queries_when_no_model_answers(app_env, monkeypatch, pages):
    from autoapply import llm
    from autoapply.prep import research, search

    sid = _session()
    monkeypatch.setattr(search, "state", _state("browser"))
    monkeypatch.setattr(llm, "json", lambda *a, **k: (_ for _ in ()).throw(llm.LLMUnavailable("no model")))
    searched: list = []
    monkeypatch.setattr(search, "search", lambda q, *, limit=8: searched.append(q) or [search.Result("https://careers.acme.example/early-careers", "Early careers", "")])
    out = research.run(sid, "standard")
    assert out["state"] == "done" and len(searched) == research.LIMITS["standard"]["searches"]
    assert searched[0] == "Acme Robotics online assessment"
    from autoapply.prep import sessions

    got = sessions.get(sid)
    assert any("could not be reached" in u for u in got["session"]["research"]["unknown"])
    assert any(x["url"] == "https://careers.acme.example/early-careers" and x["read"] == "ok" for x in got["sources"])


def test_a_second_run_replaces_the_web_claims_but_keeps_a_corrected_one(app_env, monkeypatch, pages):
    from autoapply.prep import research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("model"))
    _model(monkeypatch)
    research.run(sid, "quick")
    first = _claims(sid)
    wrong = next(c for c in first if c["topic"] == "duration" and c["source"] and c["source"]["url"])
    sessions.correct_claim(wrong["id"], statement="It took 90 minutes for me.", reason="I took it last year")
    mail_count = sum(1 for c in first if c["source"] and not c["source"]["url"])

    _model(monkeypatch, {"claims": [{"topic": "topics", "statement": "Graphs and SQL joins come up.", "status": "reported",
                                     "url": "https://careers.acme.example/early-careers", "quote": "one SQL question", "source_kind": "employer"}],
                         "unknown": [], "queries": ["Acme Robotics OA topics"]})
    out = research.run(sid, "quick")
    assert out["state"] == "done"
    after = _claims(sid)
    kept = [c for c in after if c["id"] == wrong["id"]]
    assert kept and kept[0]["correction"]["statement"] == "It took 90 minutes for me." and kept[0]["source"]["url"] == "https://careers.acme.example/early-careers"
    web = [c for c in after if c["source"] and c["source"]["url"] and c["id"] != wrong["id"]]
    assert [c["topic"] for c in web] == ["topics"] and web[0]["verified"] is True
    assert sum(1 for c in after if c["source"] and not c["source"]["url"]) == mail_count          # (the invitation's: made again, not twice)
    assert not any(c["topic"] == "platform" and c["source"] and c["source"]["url"] for c in after)


def test_cancelled_between_steps_it_stops_and_keeps_what_is_stored(app_env, monkeypatch, pages):
    from autoapply.prep import research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("browser"))
    from autoapply import llm

    monkeypatch.setattr(llm, "json", lambda *a, **k: {"queries": ["Acme Robotics online assessment", "Acme Robotics OA reddit"]})
    searched: list = []

    def fake_search(q, *, limit=8):
        searched.append(q)
        research.cancel(sid)        # the applicant cancels while the first search runs
        return [search.Result("https://careers.acme.example/early-careers", "Early careers", "")]

    monkeypatch.setattr(search, "search", fake_search)
    out = research.run(sid, "quick")
    assert out["state"] == "cancelled" and len(searched) == 1 and pages["seen"] == []
    got = sessions.get(sid)
    assert got["session"]["research"]["state"] == "cancelled" and got["session"]["research"]["finished_at"]
    assert got["claims"] and all(c["source"] and not c["source"]["url"] for c in got["claims"])     # the invitation's stay
    assert [x["text"] for x in got["session"]["research"]["steps"]][-1] == "cancelled"


def test_cancel_takes_a_queued_research_out_of_the_queue(app_env):
    from autoapply import tasks
    from autoapply.models import Task
    from autoapply.prep import ref_research, research, sessions

    sid = _session()
    assert research.cancel(sid) == {"state": "none", "task_cancelled": False}
    tid = tasks.enqueue("prep_research", ref=ref_research(sid), payload={"session_id": sid, "mode": "quick"})
    sessions.note_research(sid, state="queued", mode="quick", task_id=tid)
    assert research.cancel(sid) == {"state": "cancelled", "task_cancelled": True}
    with db.session() as s:
        assert s.get(Task, tid).status == "cancelled"
    assert sessions.research_state(sid) == "cancelled"
    # a task that then starts anyway does nothing
    assert research.run(sid, "quick")["state"] == "cancelled"


def test_the_model_run_can_be_cancelled_while_the_model_works(app_env, monkeypatch, pages):
    from autoapply import llm_sdk
    from autoapply.prep import research, search

    sid = _session()
    monkeypatch.setattr(search, "state", _state("model"))

    def research_(prompt, *, should_stop=None, **k):
        research.cancel(sid)        # the applicant cancels while the model is at work: the command line is asked through should_stop
        assert should_stop is not None and should_stop() is True
        return llm_sdk.ResearchResult(stopped="cancelled", searches=1)

    monkeypatch.setattr(llm_sdk, "research", research_)
    out = research.run(sid, "quick")
    assert out["state"] == "cancelled" and pages["seen"] == []


def test_without_any_way_of_searching_the_research_is_done_with_the_invitation_only(app_env, monkeypatch):
    from autoapply import llm_sdk
    from autoapply.prep import research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("none", "no_browser"))
    monkeypatch.setattr(llm_sdk, "research", lambda *a, **k: pytest.fail("no search was possible"))
    monkeypatch.setattr(search, "search", lambda *a, **k: pytest.fail("no search was possible"))
    out = research.run(sid, "quick")
    assert out["state"] == "done" and out["provider"] == "none" and out["unknown"] == 1
    got = sessions.get(sid)
    rs = got["session"]["research"]
    assert rs["provider"] == "none" and "Web search was not available" in rs["unknown"][0] and "no_browser" in rs["unknown"][0]
    assert got["claims"] and all(c["status"] == "confirmed" and not c["source"]["url"] for c in got["claims"])
    assert any(x["text"] == "no_search: no_browser" for x in rs["steps"])


def test_a_model_that_cannot_be_used_fails_the_research_and_says_why(app_env, monkeypatch):
    from autoapply.prep import research, search, sessions

    sid = _session()
    # the model's own search, and no search of the program's own to fall back to
    monkeypatch.setattr(search, "state", _state("model", own="none"))
    monkeypatch.setattr(search, "search", lambda *a, **k: pytest.fail("there is no search of the program's own"))
    # (llm_sdk.research is the tests' own here: no model answers)
    out = research.run(sid, "quick")
    assert out["state"] == "failed"
    rs = sessions.get(sid)["session"]["research"]
    assert rs["state"] == "failed" and "no model in tests" in rs["error"]
    assert all(not c["source"]["url"] for c in sessions.get(sid)["claims"])


def test_when_the_models_search_cannot_be_used_the_programs_own_search_does_the_research(app_env, monkeypatch, pages):
    from autoapply import llm, llm_sdk
    from autoapply.prep import research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("model", own="brave"))

    def no_login(prompt, **k):
        raise llm_sdk.SDKError("Not logged in · Please run /login", unavailable=True)

    monkeypatch.setattr(llm_sdk, "research", no_login)
    monkeypatch.setattr(llm, "json", lambda prompt, schema, **k: {"queries": ["Acme Robotics online assessment"]} if "queries" in schema["properties"] else
                        {"claims": [{"topic": "format", "statement": "Two coding questions and one SQL question.", "status": "confirmed",
                                     "url": "https://careers.acme.example/early-careers", "quote": "two coding questions and one SQL question",
                                     "source_kind": "employer", "date": "", "scope": ""}], "unknown": []})
    searched: list = []
    monkeypatch.setattr(search, "search", lambda q, *, limit=8: searched.append(q) or [search.Result("https://careers.acme.example/early-careers", "Early careers", "")])
    out = research.run(sid, "quick")
    assert out["state"] == "done" and out["provider"] == "brave" and searched[0] == "Acme Robotics online assessment"
    rs = sessions.get(sid)["session"]["research"]
    assert rs["state"] == "done" and rs["provider"] == "brave" and not rs["error"]
    codes = [x["text"].split(":")[0] for x in rs["steps"]]
    assert codes.index("model_failed") < codes.index("fallback") < codes.index("queries") and "fallback: brave" in [x["text"] for x in rs["steps"]]
    assert any(c["verified"] and c["source"]["url"] for c in sessions.get(sid)["claims"])


def test_the_research_keeps_to_its_wall_clock(app_env, monkeypatch, pages):
    """A slow search engine: the run stops searching and reading when its time is up, says so, and still finishes."""
    from autoapply import llm
    from autoapply.prep import research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("browser"))
    monkeypatch.setattr(llm, "json", lambda prompt, schema, **k: {"queries": ["Acme Robotics online assessment", "Acme Robotics OA reddit"]}
                        if "queries" in schema["properties"] else {"claims": [], "unknown": []})
    clock = {"t": 1000.0}

    class FakeTime:        # (the research module's clock only)
        monotonic = staticmethod(lambda: clock["t"])

    monkeypatch.setattr(research, "time", FakeTime)
    searched: list = []

    def slow(q, *, limit=8):
        searched.append(q)
        clock["t"] += research.LIMITS["quick"]["seconds"] + 1        # (this one search took longer than the whole run may)
        return [search.Result("https://careers.acme.example/early-careers", "Early careers", "")]

    monkeypatch.setattr(search, "search", slow)
    out = research.run(sid, "quick")
    assert out["state"] == "done" and len(searched) == 1 and pages["seen"] == []        # (no second search, no page read after the time was up)
    codes = [x["text"].split(":")[0] for x in sessions.get(sid)["session"]["research"]["steps"]]
    assert "time_limit" in codes and codes[-1] == "done"


def test_the_task_runs_the_research(app_env, monkeypatch, pages):
    from autoapply import handlers, tasks  # noqa: F401
    from autoapply.models import Task
    from autoapply.prep import ref_research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("model"))
    _model(monkeypatch)
    tid = tasks.enqueue("prep_research", ref=ref_research(sid), payload={"session_id": sid, "mode": "standard"})
    sessions.note_research(sid, state="queued", mode="standard", task_id=tid)
    assert tasks.drain() == 1
    with db.session() as s:
        t = s.get(Task, tid)
        assert t.status == "done" and t.result["state"] == "done" and t.result["verified"] >= 1
    assert sessions.get(sid)["session"]["research"]["mode"] == "standard"


# --- the model's own web search: the command line, its tools, its environment, its cost --------------------------------

class FakeProc:
    def __init__(self, lines: list[dict], code: int = 0):
        self.stdout = io.StringIO("".join(json.dumps(x) + "\n" for x in lines))
        self.stderr = io.StringIO("")
        self.returncode = code
        self.killed = False

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True


STREAM = [
    {"type": "system", "subtype": "init", "tools": ["WebSearch", "WebFetch"]},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch", "input": {"query": "Acme Robotics online assessment"}}]}},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch", "input": {"query": "Acme Robotics OA reddit"}},
                                                  {"type": "tool_use", "name": "WebFetch", "input": {"url": "https://careers.acme.example/early-careers"}}]}},
    {"type": "result", "subtype": "success", "is_error": False, "num_turns": 4, "result": '{"claims": [], "unknown": ["everything"]}',
     "total_cost_usd": 0.21, "session_id": "sess-1",
     "usage": {"input_tokens": 10, "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 1200, "output_tokens": 800}},
]


def test_the_research_command_line_has_only_web_tools_a_clean_environment_and_is_metered(app_env, monkeypatch):
    from autoapply import llm_sdk, secrets
    from autoapply.models import LLMRequest

    monkeypatch.setattr(llm_sdk, "research", llm_sdk.real_research)      # (the real entry point, with the process replaced below)
    monkeypatch.setattr(llm_sdk, "cli_path", lambda: "C:/claude/claude.exe")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example")
    monkeypatch.setenv("CLAUDE_CODE_SSE_PORT", "1234")
    monkeypatch.setenv("CLAUDECODE", "1")
    secrets.put(secrets.CLAUDE_OAUTH_TOKEN, "test-oauth-token")
    started: dict = {}

    def popen(cmd, **kw):
        started.update(cmd=cmd, env=kw["env"])
        return FakeProc(STREAM)

    monkeypatch.setattr(llm_sdk.subprocess, "Popen", popen)
    res = llm_sdk.research("Research the round.", max_turns=7, timeout=60)
    assert (res.searches, res.fetches, res.turns, res.stopped) == (2, 1, 4, "end_turn")
    assert res.queries == ["Acme Robotics online assessment", "Acme Robotics OA reddit"] and res.urls == ["https://careers.acme.example/early-careers"]
    assert '"unknown"' in res.text and res.cost_usd == 0.21

    cmd = started["cmd"]
    assert cmd[cmd.index("--tools") + 1] == "WebSearch,WebFetch" and cmd[cmd.index("--allowedTools") + 1] == "WebSearch,WebFetch"
    assert cmd[cmd.index("--max-turns") + 1] == "7" and cmd[cmd.index("--setting-sources") + 1] == "" and "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--model") + 1] == db.get_setting("llm.model")
    env = started["env"]
    assert "ANTHROPIC_BASE_URL" not in env and "CLAUDE_CODE_SSE_PORT" not in env and "CLAUDECODE" not in env
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "test-oauth-token"

    with db.session() as s:
        rows = s.query(LLMRequest).all()
        assert len(rows) == 1
        r = rows[0]
        assert (r.feature, r.provider, r.kind, r.status, r.turns) == ("prep_research", "claude_subscription", "research", "ok", 4)
        assert r.cost_micros == 210000 and r.cost_source == "provider" and r.cache_read_tokens == 9000 and r.output_tokens == 800
        assert r.raw["searches"] == 2 and r.raw["fetches"] == 1


def test_the_research_command_line_that_fails_or_runs_out_of_time(app_env, monkeypatch):
    from autoapply import llm_sdk
    from autoapply.models import LLMRequest

    monkeypatch.setattr(llm_sdk, "research", llm_sdk.real_research)      # (the real entry point, with the process replaced below)
    monkeypatch.setattr(llm_sdk, "cli_path", lambda: "C:/claude/claude.exe")
    bad = [{"type": "result", "subtype": "success", "is_error": True, "num_turns": 1, "result": "Not logged in · Please run /login", "usage": {}}]
    monkeypatch.setattr(llm_sdk.subprocess, "Popen", lambda cmd, **kw: FakeProc(bad, code=1))
    with pytest.raises(llm_sdk.SDKError) as e:
        llm_sdk.research("Research the round.")
    assert e.value.unavailable

    proc = FakeProc(STREAM[:2])

    class Endless(io.StringIO):
        def __iter__(self):
            yield json.dumps(STREAM[1]) + "\n"
            import time as _t

            while not proc.killed:
                _t.sleep(0.05)

    proc.stdout = Endless()
    monkeypatch.setattr(llm_sdk.subprocess, "Popen", lambda cmd, **kw: proc)
    stops = iter([False, True])
    res = llm_sdk.research("Research the round.", timeout=60, should_stop=lambda: next(stops, True))
    assert res.stopped == "cancelled" and proc.killed and res.searches == 1 and res.text == ""
    with db.session() as s:
        assert [r.status for r in s.query(LLMRequest).order_by(LLMRequest.id)] == ["unavailable", "ok"]


def test_the_research_entry_point_reaches_no_model_in_the_tests(app_env):
    from autoapply import llm_sdk

    with pytest.raises(llm_sdk.SDKError):
        llm_sdk.research("Research the round.")


def test_a_model_that_runs_out_of_time_does_not_lose_the_pages_it_opened(app_env, monkeypatch):
    """What happened on real rounds: the model searched, opened pages and was stopped by the clock before it answered -
    and nothing was kept. The pages it opened are read by the program, and the claims taken out of them."""
    from autoapply import llm, llm_sdk
    from autoapply.prep import research, search, sessions

    sid = _session()
    monkeypatch.setattr(search, "state", _state("model"))
    url = "https://careers.acme.example/assessment"
    monkeypatch.setattr(llm_sdk, "research", lambda prompt, **kw: llm_sdk.ResearchResult(text="", searches=2, fetches=1, queries=["Acme Robotics online assessment"],
                                                                                         urls=[url], stopped="timeout"))
    monkeypatch.setattr(search, "read", lambda u: search.Page(final_url=u, title="The assessment", text="The assessment takes 90 minutes and has three tasks.",
                                                              read="ok", why="", extra={}))
    monkeypatch.setattr(llm, "json", lambda prompt, schema, **kw: {"claims": [{"topic": "duration", "statement": "It takes 90 minutes", "status": "confirmed", "url": url,
                                                                              "quote": "The assessment takes 90 minutes", "source_kind": "employer"}], "unknown": []})
    out = research.run(sid, "quick")
    assert out["state"] == "done"
    got = sessions.get(sid)
    web = [c for c in got["claims"] if c["source"] and c["source"]["url"] == url]
    assert [c["statement"] for c in web] == ["It takes 90 minutes"] and web[0]["verified"]
    assert not any("time limit" in u for u in got["session"]["research"]["unknown"])
    assert research.LIMITS["quick"]["seconds"] * research.MODEL_SHARE >= 180        # (a real research of one round took up to 3 minutes)
    # the service cannot be reached to take the claims out either: the pages read are still listed as sources
    sid = sessions.create(manual={"company": "Acme Robotics", "role": "QA Analyst", "stage": "oa"})["id"]
    monkeypatch.setattr(llm, "json", lambda *a, **k: (_ for _ in ()).throw(llm.LLMUnavailable("no model")))
    research.run(sid, "quick")
    assert url in [x["url"] for x in sessions.get(sid)["sources"]]
