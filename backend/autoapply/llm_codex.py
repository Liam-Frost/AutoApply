"""ChatGPT subscription, through OpenAI's official Codex SDK (``openai-codex``).

How it fits together:
* Sign-in is the SDK's own "Sign in with ChatGPT" (browser) flow; this program never sees a password or token.
* Writing and structured output: one turn on a fresh thread, with ``output_schema`` for JSON.
* Tool use (the model operating a web page through this program's tools): Codex takes tools from MCP servers.
  ``toolbridge`` serves the tools of the current run on a one-off local address inside this program's own server;
  the thread is started with that address as its only MCP server. Tool functions still run on the calling thread
  (the one that owns the browser page), exactly as with the Claude backend.

The SDK is an optional install (it ships a ~190 MB runtime): ``uv sync --extra chatgpt``.

STATUS: text, structured output and a tool call through the bridge were run with a real ChatGPT account (2026-11-14).
The sign-in flow from this program (login_chatgpt) and a full site-exploration run have not been exercised.
"""

from __future__ import annotations

from .say import say as T

import concurrent.futures as cf
import json as _json
import logging
import queue
import tempfile
import threading
from typing import Any, Callable

from .agentbudget import Spent

log = logging.getLogger("autoapply.llm_codex")
WIND_DOWN = 15.0      # seconds an interrupted turn is given to end by itself before its runtime is closed

RULES = ("You are used as a plain language model here, not as a coding agent. Do not run shell commands, do not read or write files, "
         "do not browse. Use only the tools named autoapply (if any are provided) and answer from the text you are given.")


class Unavailable(RuntimeError):
    pass


class Failed(RuntimeError):
    pass


def installed() -> bool:
    try:
        import openai_codex  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def _codex():  # noqa: ANN202
    try:
        from openai_codex import Codex
    except Exception as e:  # noqa: BLE001
        raise Unavailable(T("server.llm_codex.theChatgptAddOn")) from e
    return Codex()


_login: dict[str, Any] = {"state": "", "url": "", "error": ""}


def status() -> dict[str, Any]:
    if not installed():
        return {"installed": False, "logged_in": False, "login": dict(_login)}
    try:
        with _codex() as c:
            acc = c.account()
        d = acc.model_dump() if hasattr(acc, "model_dump") else {}
        a = d.get("account") or {}
        val = lambda x: str(getattr(x, "value", x) or "")  # noqa: E731
        return {"installed": True, "logged_in": bool(a), "method": val(a.get("type")), "plan": val(a.get("plan_type")), "login": dict(_login)}
    except Exception as e:  # noqa: BLE001
        return {"installed": True, "logged_in": False, "detail": f"{type(e).__name__}: {str(e)[:160]}", "login": dict(_login)}


def login() -> dict[str, Any]:
    """Start "Sign in with ChatGPT": opens the sign-in page in the user's browser and waits for it in the background."""
    codex = _codex()
    codex.__enter__()
    try:
        h = codex.login_chatgpt()
    except Exception as e:  # noqa: BLE001
        codex.__exit__(None, None, None)
        raise Failed(T("server.llm_codex.couldntStartSignIn", p0=type(e).__name__, p1=str(e)[:200])) from e
    _login.update(state="waiting", url=h.auth_url, error="")

    def wait() -> None:
        try:
            done = h.wait()
            ok = bool(getattr(done, "success", True))
            _login.update(state="done" if ok else "failed", error="" if ok else str(getattr(done, "error", "") or T("server.llm_codex.signInDidntFinish")))
        except Exception as e:  # noqa: BLE001
            _login.update(state="failed", error=f"{type(e).__name__}: {str(e)[:160]}")
        finally:
            codex.__exit__(None, None, None)

    threading.Thread(target=wait, daemon=True, name="chatgpt-login").start()
    try:
        import webbrowser

        webbrowser.open(h.auth_url)
    except Exception:  # noqa: BLE001
        pass
    return {"auth_url": h.auth_url}


def models() -> list[str]:
    """The models this ChatGPT account can use."""
    try:
        with _codex() as c:
            r = c.models()
    except Unavailable:
        raise
    except Exception as e:  # noqa: BLE001
        raise Failed(T("server.llm_codex.couldntLoadTheModel", p0=type(e).__name__, p1=str(e)[:160])) from e
    d = r.model_dump() if hasattr(r, "model_dump") else {}
    rows = d.get("data") or d.get("models") or []
    return [str(m.get("id") or m.get("model") or m.get("slug") or "") for m in rows if isinstance(m, dict) and (m.get("id") or m.get("model") or m.get("slug"))]


def logout() -> None:
    with _codex() as c:
        c.logout()
    _login.update(state="", url="", error="")


class _BridgeCalls(queue.Queue):
    """Deliver MCP requests immediately. SDK events only tell us which calls share a response."""

    def __init__(self):
        super().__init__()
        self.last: cf.Future | None = None
        self.batches: dict[str, object] = {}
        self.active: object | None = None
        self.early: object | None = None

    def submit_call(self, call_id: str, entry: tuple) -> None:
        self.put((*entry, call_id))

    def events(self, stream):
        # A turn spans many responses. A code-mode call can issue several MCP
        # requests with ids different from its own, even after response completion.
        batch = None
        wrappers = set()
        for event in stream:
            if event.method == "rawResponseItem/completed":
                item = event.payload.params["item"]
                kind, key = item["type"], item.get("call_id")
                with self.mutex:
                    if kind in ("function_call", "custom_tool_call"):
                        if batch is None:
                            wrappers.clear()
                            batch = self.early or object()
                        self.active, self.early = batch, None
                        if key:
                            self.batches[key] = batch
                        if kind == "custom_tool_call":
                            wrappers.add(key)
                    elif kind == "custom_tool_call_output":
                        wrappers.discard(key)
                        if not wrappers and batch is None:
                            self.active = None
                    elif batch is None and kind in ("message", "reasoning"):
                        self.active = None
                        wrappers.clear()
            elif event.method == "rawResponse/completed":
                with self.mutex:
                    self.active = batch if wrappers else None
                    self.early = batch = None
            yield event

    def _put(self, item):
        # Queue.put holds the mutex shared with events(). Before a declaration,
        # overlap is the only evidence that requests belong to the same response.
        if item is not None:
            key = item[3] if len(item) == 4 else None
            group = self.batches.pop(key, self.active)
            if group is None:
                group = object() if self.last is None or self.last.done() else self.turn
                self.early = group
            self.turn, self.last = group, item[2]
            item = (*item[:3], group)
        super()._put(item)


def run(prompt: Any, *, system: str | None = None, model: str = "", schema: dict[str, Any] | None = None, tools: list[Any] | None = None,
        on_step: Callable[[dict[str, Any]], None] | None = None, base_url: str = "", timeout: float = 3600,
        budget: Any = None, effort: str = "") -> tuple[str, list[dict[str, Any]], dict[str, int], str]:
    """One turn (with tool use if ``tools`` is given). Returns (final_text, steps, usage, stopped). Tool functions run
    on the calling thread.

    ``budget`` (agentbudget.Budget, for an agent): the tools spend from it, and its deadline is a moment on the clock -
    the wait for the runtime's next message is until then, not ``timeout`` over again with every message, which a
    runtime that keeps calling tools never reaches. When the budget ends the run is ended on both sides: the address
    the runtime calls the tools at stops answering, and its turn is interrupted (closed, if it does not wind down).
    ``stopped`` says how it ended: "end_turn", "max_steps" or "timeout"."""
    from . import toolbridge

    if not isinstance(prompt, str):
        raise Failed(T("server.llm_codex.attachingImagesOrFiles"))
    codex = _codex()
    calls = _BridgeCalls()
    steps: list[dict[str, Any]] = []
    bridge = toolbridge.open(tools or [], calls) if tools else None
    result: cf.Future = cf.Future()
    running: dict[str, Any] = {}
    stopped = "end_turn"

    def stop(why: str) -> None:
        """The budget is used up: no more tool calls are answered, and the runtime is told to stop thinking."""
        nonlocal stopped
        stopped = why
        if bridge is not None:
            bridge.close()
        try:
            if running.get("turn") is not None:
                running["turn"].interrupt()
        except Exception:  # noqa: BLE001 - it is closed below if this did not end it
            log.debug("the turn could not be interrupted", exc_info=True)

    def work() -> None:
        try:
            from openai_codex import Sandbox

            cfg: dict[str, Any] = {}
            if bridge is not None:
                cfg["mcp_servers"] = {"autoapply": {"url": f"{base_url.rstrip('/')}/mcp/run/{bridge.token}", "default_tools_approval_mode": "approve",
                                                    "startup_timeout_sec": 30, "tool_timeout_sec": 300}}
            with codex as c, tempfile.TemporaryDirectory(prefix="autoapply-codex-", ignore_cleanup_errors=True) as d:  # an empty folder: nothing for an agent to read
                instructions = (system or "") + "\n\n" + RULES
                # The typed thread_start helper omits experimentalRawEvents in
                # 0.177.1. Use the SDK's JSON form with the same approval defaults.
                client = getattr(c, "_client", None)
                if client is not None and bridge and any(t.name == "sending" for t in bridge.tools):
                    from openai_codex import Thread

                    bridge.submit_call = calls.submit_call
                    started = client.thread_start({"baseInstructions": instructions, "config": cfg, "cwd": d,
                                                   "ephemeral": True, "sandbox": Sandbox.read_only.value, "model": model or None,
                                                   "approvalPolicy": "on-request", "approvalsReviewer": "auto_review",
                                                   "experimentalRawEvents": True})
                    th = Thread(client, started.thread.id)
                else:
                    th = c.thread_start(base_instructions=instructions, config=cfg or None, cwd=d, ephemeral=True, sandbox=Sandbox.read_only, model=model or None)
                more: dict[str, Any] = {}
                if effort:      # how hard the model thinks, when the applicant chose (else the account's own default)
                    from openai_codex.generated.v2_all import ReasoningEffort

                    more["effort"] = ReasoningEffort(effort)
                turn = th.turn(prompt, output_schema=schema, **more)
                running.update(turn=turn, runtime=c)      # for the thread that owns the page, to end it from there
                if bridge and bridge.submit_call:
                    # Keep the SDK's final answer selection, errors and metering.
                    from openai_codex._run import _collect_turn_result

                    r = _collect_turn_result(calls.events(turn.stream()), turn_id=turn.id)
                else:
                    r = turn.run()
                err = getattr(r, "error", None)
                if err is not None:
                    raise Failed(str(getattr(err, "message", err))[:400])
                u = getattr(r, "usage", None)
                tot = getattr(u, "total", u)
                g = lambda k: int(getattr(tot, k, 0) or 0)  # noqa: E731
                usage = {"input": g("input_tokens"), "output": g("output_tokens"), "cached": g("cached_input_tokens"), "cache_write": g("cache_write_input_tokens"),
                         "reasoning": g("reasoning_output_tokens"), "total": g("total_tokens")}
                result.set_result((r.final_response or "", usage))
        except Exception as e:  # noqa: BLE001
            if not result.done():
                result.set_exception(e)
        finally:
            calls.put(None)

    threading.Thread(target=work, daemon=True, name="chatgpt-turn").start()
    try:
        while True:  # tool calls arrive from the bridge; run them here, on the thread that owns the page
            try:
                item = calls.get(timeout=budget.left() if budget is not None else timeout)
            except queue.Empty:
                if budget is None or not budget.expired():
                    raise
                stop(budget.ended)      # the runtime was still thinking when the time was up
                break
            if item is None:
                break
            t, args, reply, batch = item
            if not reply.set_running_or_notify_cancel():
                continue
            step: dict[str, Any] = {"tool": t.name, "input": args}
            try:
                out = t.call(args, batch)
                step.update(ok=True, output="[blocks]" if isinstance(out, list) else str(out)[:2000])
                reply.set_result(out)
            except Spent as e:      # the budget does not cover this call: it is not carried out, and the run ends here
                reply.set_exception(e)
                stop(e.why)
                break
            except Exception as e:  # noqa: BLE001 - errors go back to the model
                step.update(ok=False, output=f"{type(e).__name__}: {e}"[:2000])
                reply.set_exception(e)
            steps.append(step)
            if on_step:
                on_step(step)
    except queue.Empty as e:
        raise Failed(T("server.llm_codex.chatgptTimedOutOn")) from e
    finally:
        if bridge is not None:
            bridge.close()
    if stopped != "end_turn":
        try:      # an interrupted turn winds down by itself; one that does not is ended with its runtime
            result.result(timeout=WIND_DOWN)
        except Exception:  # noqa: BLE001 - whatever it ends with, the run is over
            try:
                if not result.done() and running.get("runtime") is not None:
                    running["runtime"].close()
            except Exception:  # noqa: BLE001
                log.debug("the runtime could not be closed", exc_info=True)
        return "", steps, {}, stopped
    try:
        text, usage = result.result(timeout=30)
    except (Unavailable, Failed):
        raise
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {str(e)[:300]}"
        low = msg.lower()
        if any(w in low for w in ("login", "auth", "unauthorized", "usage limit", "rate limit", "quota", "not signed in")):
            raise Unavailable(T("server.llm_codex.chatgptSignInIs", p0=msg)) from e
        raise Failed(T("server.llm_codex.chatgptError", p0=msg)) from e
    return text, steps, usage, stopped


