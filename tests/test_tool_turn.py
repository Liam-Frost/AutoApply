"""Exercise the real agent loops against scripted responses, without a model or browser."""

import concurrent.futures as cf
import json
import sys
import threading
from types import SimpleNamespace

import pytest

from autoapply import db, llm, llm_openai, toolbridge
from autoapply.agent.hands import Hands
from autoapply.agent.run import Desk
from test_budget import _chatgpt, _claude_command_line, _Runtime


@pytest.fixture
def form(app_env, tmp_path):
    hands = Hands(SimpleNamespace(url="https://careers.acme.example/apply"))
    actions = []
    hands.press = lambda keys: actions.append(keys) or "pressed"
    hands.click = lambda ref: actions.append(ref) or "clicked"
    desk = Desk(tmp_path, hands, site="local", mode="prepare")
    return desk, actions


def _run(desk):
    return llm.agent("apply", desk.guard(desk.hands.tools() + desk.tools()), system="test", kind="apply")


SEND = ("sending", {"answers": [], "files": []})
TAB = ("press", {"keys": "Tab"})
SUBMIT = ("click", {"ref": "submit"})
EDIT = ("click", {"ref": "edit"})


@pytest.mark.parametrize("service", ["anthropic", "deepseek"])
@pytest.mark.parametrize("together", [True, False])
def test_every_queued_action_gets_the_refusal_and_a_fresh_response_can_act(form, monkeypatch, service, together):
    desk, actions = form
    db.set_setting("llm.provider", service)
    responses = iter([[SEND, TAB, SUBMIT] if together else [SEND], [EDIT, TAB], []])
    seen = []

    def create(**kw):
        seen.append([t["content"] for t in kw["messages"][-1]["content"]] if seen else [])
        tools = [SimpleNamespace(type="tool_use", id=str(i), name=name, input=args)
                 for i, (name, args) in enumerate(next(responses))]
        return SimpleNamespace(stop_reason="tool_use" if tools else "end_turn", content=tools)

    def post(self, body, **kw):
        messages = body["messages"]
        seen.append([m["content"] for m in messages if m["role"] == "tool"])
        tools = [{"type": "function", "id": str(i), "function": {"name": name, "arguments": json.dumps(args)}}
                 for i, (name, args) in enumerate(next(responses))]
        return {"choices": [{"message": {"tool_calls": tools}}]}

    monkeypatch.setattr(llm, "_create", create)
    monkeypatch.setattr(llm_openai.Client, "_post", post)
    monkeypatch.setattr(llm, "_other", lambda small: ({"base_url": "https://test.example", "key": "test"}, "test"))
    result = _run(desk)
    assert len(seen) == 3 and "does not send" in seen[1][0]
    assert len(seen[1]) == (3 if together else 1)
    assert all("Not carried out" in answer for answer in seen[1][1:])
    assert actions == ["edit", "Tab"]
    assert result.budget["steps"] == len(result.steps) == len(seen[1]) + 2
    assert llm.tool_turn.get() is None


def test_claude_streamed_tools_share_one_response_even_across_assistant_messages(form, monkeypatch):
    desk, actions = form
    _claude_command_line(monkeypatch, {})
    import claude_agent_sdk as sdk

    def refuse(**kwargs):
        raise ValueError("hidden-from-model")

    desk.hidden.add("hidden-from-model")
    desk.sending = refuse

    async def query(prompt, options):
        assert options.include_partial_messages
        tools = {t.name: t.handler for t in options.mcp_servers["autoapply"]}
        for mid, calls in [("a", [SEND, TAB, SUBMIT]), ("b", [EDIT])]:
            yield SimpleNamespace(event={"type": "message_start", "message": {"id": mid}})
            for name, args in calls:
                msg = sdk.AssistantMessage()
                msg.message_id, msg.stop_reason = mid, "tool_use"
                yield msg
                await tools[name](args)

    monkeypatch.setattr(sdk, "query", query)
    result = _run(desk)
    assert actions == ["edit"]
    assert [s["ok"] for s in result.steps] == [False, False, False, True]
    assert "hidden-from-model" not in str(result.steps)
    assert all("Not carried out" in step["output"] for step in result.steps[1:3])


def test_codex_pending_bridge_requests_precede_the_result_but_new_requests_do_not(form, monkeypatch):
    desk, actions = form
    queued = threading.Event()
    sending = desk.sending

    def wait_for_batch(**kwargs):
        assert queued.wait(timeout=5)
        return sending(**kwargs)

    desk.sending = wait_for_batch

    class Runtime(_Runtime):
        def thread_start(self, **kwargs):
            token = kwargs["config"]["mcp_servers"]["autoapply"]["url"].rsplit("/", 1)[1]
            bridge = toolbridge._open[token]
            tools = {t.name: t for t in bridge.tools}

            def run():
                replies = []
                for name, args in [SEND, TAB, SUBMIT]:
                    reply = cf.Future()
                    bridge.calls.put((tools[name], args, reply))
                    replies.append(reply)
                queued.set()
                assert "does not send" in replies[0].result(timeout=5)
                for reply in replies[1:]:
                    assert "Not carried out" in str(reply.exception(timeout=5))
                out = toolbridge.handle(token, {"id": 4, "method": "tools/call", "params": {"name": EDIT[0], "arguments": EDIT[1]}})
                assert not out["result"]["isError"]
                return SimpleNamespace(final_response="done")

            return SimpleNamespace(turn=lambda *a, **kw: SimpleNamespace(run=run))

    _chatgpt(monkeypatch, Runtime())
    result = _run(desk)
    assert actions == ["edit"]
    assert [s["ok"] for s in result.steps] == [True, False, False, True]


@pytest.mark.parametrize("streaming", [False, True])
def test_codex_serial_calls_belong_to_the_response_that_declared_them(form, monkeypatch, streaming):
    """Codex 0.177.1 can finish a response either before or after MCP calls.
    The entire conversation has one turn id. Usage updates are optional."""
    desk, actions = form

    def event(method, **params):
        return SimpleNamespace(method=method, payload=SimpleNamespace(params=params))

    class Runtime(_Runtime):
        @property
        def _client(self):
            return self

        def thread_start(self, params):
            assert params["experimentalRawEvents"] and params["sandbox"] == "read-only" and params["ephemeral"]
            self.token = params["config"]["mcp_servers"]["autoapply"]["url"].rsplit("/", 1)[1]
            return SimpleNamespace(thread=SimpleNamespace(id="thread"))

        def turn(self, *args, **kwargs):
            return SimpleNamespace(id="single-turn", stream=self.stream)

        def stream(self):
            def invoke(key, tool):
                name, args = tool
                out = toolbridge.handle(self.token, {"id": key, "method": "tools/call", "params": {
                    "_meta": {"callId": key}, "name": name, "arguments": args}}, timeout=3)
                assert out["result"]["isError"] == (tool in (TAB, SUBMIT))

            for rid, tools in [("first", [SEND, TAB, SUBMIT]), ("next", [EDIT])]:
                for i, tool in enumerate(tools):
                    yield event("rawResponseItem/completed", item={"type": "function_call", "call_id": rid + str(i)})
                    if streaming:
                        invoke(rid + str(i), tool)
                yield event("rawResponse/completed", responseId=rid)
                if not streaming:
                    for i, tool in enumerate(tools):
                        invoke(rid + str(i), tool)

    def collect(stream, turn_id):
        assert turn_id == "single-turn"
        list(stream)
        return SimpleNamespace(final_response="done")

    _chatgpt(monkeypatch, Runtime())
    sdk = sys.modules["openai_codex"]
    sdk.Thread = lambda client, thread_id: client
    sdk.Sandbox.read_only = SimpleNamespace(value="read-only")
    monkeypatch.setitem(sys.modules, "openai_codex._run", SimpleNamespace(_collect_turn_result=collect))
    result = _run(desk)
    assert actions == ["edit"]
    assert result.final_text == "done"
    assert [s["ok"] for s in result.steps] == [True, False, False, True]


@pytest.mark.parametrize("order", ["absent", "late", "nested", "nested_late", "mismatch", "cancelled"])
def test_codex_mcp_does_not_wait_for_optional_events(form, monkeypatch, order):
    desk, actions = form

    started, resume = threading.Event(), threading.Event()
    if order == "cancelled":
        press = desk.hands.press

        def slow_press(keys):
            started.set()
            assert resume.wait(timeout=5)
            return press(keys)

        desk.hands.press = slow_press

    def event(method, **params):
        return SimpleNamespace(method=method, payload=SimpleNamespace(params=params))

    def declaration(key, kind="function_call"):
        return event("rawResponseItem/completed", item={"type": kind, "call_id": key})

    class Runtime(_Runtime):
        @property
        def _client(self):
            return self

        def thread_start(self, params):
            self.token = params["config"]["mcp_servers"]["autoapply"]["url"].rsplit("/", 1)[1]
            return SimpleNamespace(thread=SimpleNamespace(id="thread"))

        def turn(self, *args, **kwargs):
            return SimpleNamespace(id="turn", stream=self.stream)

        def stream(self):
            def invoke(key, tool, timeout=3):
                name, args = tool
                result = toolbridge.handle(self.token, {"id": key or "no-id", "method": "tools/call", "params": {
                    "_meta": {"callId": key}, "name": name, "arguments": args}}, timeout=timeout)["result"]
                assert ("TimeoutError" in str(result)) == (timeout == 0)
                return result

            if order == "cancelled":
                with cf.ThreadPoolExecutor(max_workers=1) as pool:
                    first = pool.submit(invoke, "blocking", TAB)
                    assert started.wait(timeout=3)
                    try:
                        assert invoke("expired", SUBMIT, timeout=0)["isError"]
                    finally:
                        resume.set()
                    assert not first.result()["isError"]
                assert not invoke("next", EDIT)["isError"]
                return

            if order == "nested":
                yield declaration("outer", "custom_tool_call")
                yield event("rawResponse/completed")
            if order == "mismatch":
                yield declaration("different")
            assert "does not send" in str(invoke("first", SEND))
            if order == "nested_late":
                yield declaration("outer", "custom_tool_call")
                yield event("rawResponse/completed")
            if order == "late":
                yield declaration("first")
                yield declaration("second")
            if order != "absent":
                assert "Not carried out" in str(invoke(None if order == "nested_late" else "second", SUBMIT))
                if order == "nested_late":
                    yield declaration("outer", "custom_tool_call_output")
                elif order != "nested":
                    yield event("rawResponse/completed")
                if order not in ("late", "nested_late"):
                    yield declaration("outer2", "custom_tool_call")
            assert not invoke("fresh", EDIT)["isError"]
            if order == "late":
                yield declaration("fresh")

    def collect(stream, turn_id):
        list(stream)
        return SimpleNamespace(final_response="done")

    _chatgpt(monkeypatch, Runtime())
    sdk = sys.modules["openai_codex"]
    sdk.Thread = lambda client, thread_id: client
    sdk.Sandbox.read_only = SimpleNamespace(value="read-only")
    monkeypatch.setitem(sys.modules, "openai_codex._run", SimpleNamespace(_collect_turn_result=collect))
    result = _run(desk)
    assert actions == (["Tab", "edit"] if order == "cancelled" else ["edit"])
    assert len(result.steps) == (2 if order in ("absent", "cancelled") else 3)
