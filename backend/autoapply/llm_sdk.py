"""Claude through the Claude Agent SDK, authenticated by the user's Claude subscription.

The SDK drives the Claude Code CLI bundled in its wheel. That CLI uses the login
in ``~/.claude`` (``autoapply claude-login``) or a long-lived token from
``claude setup-token`` saved in Settings. Built-in tools, user settings and
CLAUDE.md are all switched off: the CLI is used as a model endpoint only.

The SDK is async and the rest of the app is sync (and often inside a Playwright
sync session), so queries run on one background event-loop thread. Tool calls
are handed back to the calling thread, which is the only thread allowed to
touch its Playwright page.
"""

from __future__ import annotations

import asyncio
import concurrent.futures as cf
import json as _json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .agentbudget import Spent

SERVER = "autoapply"
_loop: asyncio.AbstractEventLoop | None = None
_lock = threading.Lock()


# One message between the command line and the program, at most. Its own limit is 1 MiB, and one tool answer with a
# picture in it came to more: the run ended there. (Pictures are made small before they are sent - llm.fit_picture -
# so this is room to spare, not what is relied on.)
MESSAGE_BYTES = 8 * 1024 * 1024


class SDKError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, unavailable: bool = False, refused: bool = False) -> None:
        super().__init__(message)
        self.status, self.unavailable, self.refused = status, unavailable, refused


@dataclass
class SDKResult:
    text: str = ""
    structured: Any = None
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    stopped: str = "end_turn"
    steps: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None      # as reported: input_tokens (uncached), cache_read_input_tokens, cache_creation_input_tokens, output_tokens
    cost_usd: float | None = None            # what the command line says the query would cost on the API
    api_ms: int | None = None
    session_id: str = ""
    model_usage: dict[str, Any] | None = None
    summarized: int = 0                      # how many times the command line summarized the older part of the conversation


def cli_path() -> str | None:
    try:
        import claude_agent_sdk

        root = Path(claude_agent_sdk.__file__).parent / "_bundled"
        for name in ("claude.exe", "claude"):
            if (root / name).exists():
                return str(root / name)
    except ImportError:
        return None
    return shutil.which("claude")


# The system text is given to the command line as an argument, and Windows takes 32,767 characters for a whole command
# line. An application's system text is the manual and the brief of the run (so that neither is lost when the
# conversation is summarized): with a long posting, a full profile and a journal of several runs that is more. Windows
# then refuses to start the process with "file not found" - which read, to the applicant, as "Claude is not installed".
# A long text goes in a file the command line reads instead.
ARGUMENT_LIMIT = 6000


def _as_file(system: str) -> str:
    """The path of a file holding ``system`` when it is too long to be an argument, else ''. The caller removes it."""
    if len(system) <= ARGUMENT_LIMIT:
        return ""
    fd, path = tempfile.mkstemp(prefix="autoapply-system-", suffix=".md")
    with os.fdopen(fd, "w", encoding="utf-8", newline=chr(10)) as f:
        f.write(system)
    return path


def _env(token: str | None) -> dict[str, str]:
    env: dict[str, str] = {}
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    if os.environ.get("ANTHROPIC_API_KEY"):
        env["ANTHROPIC_API_KEY"] = ""  # subscription mode must not fall back to a metered key
    from . import net

    env.update(net.env() if net.mode() != "system" else _system_proxy())
    return env


def _system_proxy() -> dict[str, str]:
    """The CLI only honours HTTPS_PROXY / HTTP_PROXY, not the Windows system proxy the browser uses.
    Without this the browser authorises fine and the CLI's token exchange goes out directly."""
    if any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")):
        return {}
    import urllib.request

    # Not getproxies(): a lone NO_PROXY in the environment makes it skip the registry.
    reg = getattr(urllib.request, "getproxies_registry", None)
    px = reg() if reg else urllib.request.getproxies()
    url = px.get("https") or px.get("http")
    if not url:
        return {}
    if "://" not in url:
        url = "http://" + url
    elif url.startswith("https://"):
        url = "http://" + url[len("https://"):]  # the registry entry names a plain HTTP proxy
    return {"HTTPS_PROXY": url, "HTTP_PROXY": url}


def status(token: str | None = None) -> dict[str, Any]:
    """Login state of the bundled CLI. Never returns the account e-mail or any token."""
    exe = cli_path()
    if not exe:
        return {"available": False, "logged_in": False, "detail": "Claude Code CLI not found (uv sync installs it with claude-agent-sdk)"}
    if token:
        return {"available": True, "logged_in": True, "method": "token", "plan": ""}
    try:
        out = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=30, env={**os.environ, **_env(None)})
        data = _json.loads(out.stdout or "{}")
    except Exception as e:  # noqa: BLE001
        return {"available": True, "logged_in": False, "detail": f"could not read login status: {type(e).__name__}"}
    expired = False
    try:
        from datetime import datetime, timezone

        exp = data.get("loginExpiresAt")
        expired = bool(exp) and datetime.fromisoformat(exp.replace("Z", "+00:00")) < datetime.now(timezone.utc)
    except ValueError:
        pass
    if expired:
        return {"available": True, "logged_in": False, "method": data.get("authMethod", ""), "plan": data.get("subscriptionType", ""),
                "detail": "login expired; run `autoapply claude-login`"}
    return {
        "available": True,
        "logged_in": bool(data.get("loggedIn")),
        "method": data.get("authMethod", ""),
        "plan": data.get("subscriptionType", ""),
    }


def login() -> int:
    """Interactive login in the current terminal (opens the browser)."""
    exe = cli_path()
    if not exe:
        raise SDKError("Claude Code CLI not found", unavailable=True)
    return subprocess.call([exe, "auth", "login"], env={**os.environ, **_env(None)})


def _ensure_loop() -> asyncio.AbstractEventLoop:
    global _loop
    with _lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, name="claude-sdk", daemon=True).start()
        return _loop


def _mcp_content(out: Any) -> list[dict[str, Any]]:
    """Tool output (str or Anthropic-style blocks) -> MCP content blocks."""
    if not isinstance(out, list):
        return [{"type": "text", "text": str(out)}]
    blocks = []
    for b in out:
        if b.get("type") == "image":
            src = b["source"]
            blocks.append({"type": "image", "data": src["data"], "mimeType": src["media_type"]})
        else:
            blocks.append({"type": "text", "text": b.get("text", "")})
    return blocks


async def _run(content: Any, *, system: str | None, model: str, effort: str | None, schema: dict[str, Any] | None,
               tools: list[Any], max_turns: int | None, token: str | None, calls: "queue.Queue[Any]", timeout: float, res: SDKResult) -> SDKResult:
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, RateLimitEvent, ResultMessage, SystemMessage, create_sdk_mcp_server, query, tool
    sdk_tools = []
    turn = None
    for t in tools:

        def make(t: Any = t):  # noqa: ANN202
            @tool(t.name, t.description, t.input_schema)
            async def handler(args: dict[str, Any]) -> dict[str, Any]:
                reply: cf.Future = cf.Future()
                calls.put((t, args or {}, reply, turn or object()))
                step: dict[str, Any] = {"tool": t.name, "input": args}
                try:
                    out = await asyncio.wrap_future(reply)
                    step["ok"], step["output"] = True, (out if isinstance(out, str) else "[blocks]")[:2000]
                    payload: dict[str, Any] = {"content": _mcp_content(out)}
                except Exception as e:  # noqa: BLE001 - errors go back to the model
                    step["ok"], step["output"] = False, f"{type(e).__name__}: {e}"[:2000]
                    payload = {"content": [{"type": "text", "text": step["output"]}], "is_error": True}
                res.steps.append(step)
                calls.put(("step", step))
                return payload

            return handler

        sdk_tools.append(make())

    opts = ClaudeAgentOptions(
        tools=[],  # no built-in tools (no shell, no file access)
        setting_sources=[],  # ignore the user's Claude Code settings, CLAUDE.md, hooks
        system_prompt=system or "",
        model=model,
        effort=effort,  # type: ignore[arg-type]
        max_turns=max_turns,
        include_partial_messages=any(t.name == "sending" for t in tools),
        cwd=tempfile.gettempdir(),
        env=_env(token),
        max_buffer_size=MESSAGE_BYTES,
        output_format={"type": "json_schema", "schema": schema} if schema else None,
        mcp_servers={SERVER: create_sdk_mcp_server(SERVER, tools=sdk_tools)} if sdk_tools else {},
        allowed_tools=[f"mcp__{SERVER}__{t.name}" for t in tools],
        strict_mcp_config=True,
    )

    async def prompt():  # noqa: ANN202
        yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}

    async def consume() -> None:
        nonlocal turn
        message_id = None
        async for msg in query(prompt=prompt(), options=opts):
            # One assistant response can arrive as several messages, one per tool.
            # Capture the boundary at message_start, before streamed tools can run.
            event = getattr(msg, "event", None)
            if isinstance(event, dict) and event.get("type") == "message_start":
                message_id = (event.get("message") or {}).get("id")
                turn = object()
                continue
            if isinstance(msg, AssistantMessage):
                mid = getattr(msg, "message_id", None)
                if mid and mid != message_id:
                    message_id, turn = mid, object()
            if isinstance(msg, RateLimitEvent):   # how much of the subscription's allowance is used: kept for the settings page and the low-allowance warning
                try:
                    from . import quota

                    info = msg.rate_limit_info
                    quota.remember_claude(info.raw or {"status": info.status, "rateLimitType": info.rate_limit_type, "resetsAt": info.resets_at})
                except Exception:  # noqa: BLE001 - bookkeeping must never fail a call
                    pass
                continue
            if isinstance(msg, SystemMessage):
                if msg.subtype == "compact_boundary":      # the command line summarized the older part of the conversation: said to whoever follows the run
                    meta = (msg.data or {}).get("compact_metadata") or {}
                    res.summarized += 1
                    calls.put(("step", {"event": "summarized", "tokens_before": meta.get("pre_tokens")}))
                continue
            if isinstance(msg, AssistantMessage) and msg.stop_reason == "refusal":
                raise SDKError("the model declined this request", refused=True)
            if isinstance(msg, ResultMessage):
                u = msg.usage or {}
                res.turns = msg.num_turns
                res.input_tokens = int(u.get("input_tokens", 0) or 0) + int(u.get("cache_read_input_tokens", 0) or 0) + int(u.get("cache_creation_input_tokens", 0) or 0)
                res.output_tokens = int(u.get("output_tokens", 0) or 0)
                # kept before any error is raised: a query that failed part-way has still used what it reports
                res.usage, res.cost_usd, res.api_ms, res.session_id = (dict(u) if u else None), msg.total_cost_usd, msg.duration_api_ms, msg.session_id or ""
                try:
                    res.model_usage = {k: dict(v) for k, v in (msg.model_usage or {}).items()} or None
                except Exception:  # noqa: BLE001
                    res.model_usage = None
                res.text, res.structured = msg.result or "", msg.structured_output
                if msg.stop_reason == "refusal":
                    raise SDKError("the model declined this request", refused=True)
                if msg.subtype == "error_max_turns" or msg.terminal_reason == "max_turns":
                    res.stopped = "max_steps"
                elif msg.is_error:
                    detail = (msg.result or "; ".join(msg.errors or []) or msg.subtype)[:400]
                    st = msg.api_error_status
                    low = detail.lower()
                    raise SDKError(detail, status=st, unavailable=st in (401, 403) or "login" in low or "authenticat" in low)

    system_file = _as_file(system or "")
    if system_file:
        opts.system_prompt = {"type": "file", "path": system_file}
    try:
        await asyncio.wait_for(consume(), timeout)
    finally:
        if system_file:
            Path(system_file).unlink(missing_ok=True)
    return res


def call(content: Any, *, system: str | None, model: str, effort: str | None = None, schema: dict[str, Any] | None = None,
         tools: list[Any] | None = None, max_turns: int | None = 1, token: str | None = None,
         on_step: Callable[[dict[str, Any]], None] | None = None, timeout: float = 900, budget: Any = None) -> SDKResult:
    """Run one query. Tool functions execute on the calling thread.

    ``budget`` (agentbudget.Budget, for an agent): the tools spend from it and its deadline bounds the whole query.
    When it ends, the query is cancelled - which ends the command line's process with it - and what was done so far
    is returned with ``stopped`` saying why ("max_steps" or "timeout"). The command line's own count of turns is not
    used for an agent (``max_turns=None``): there is one count, and it is the budget's."""
    from claude_agent_sdk import ClaudeSDKError, CLINotFoundError

    calls: queue.Queue[Any] = queue.Queue()
    res = SDKResult()       # filled as the answer arrives, so that an error can still say what was used
    if budget is not None:
        timeout = budget.left() + 60      # (the loop's own limit, behind the budget's: it only ends a query that is stuck)
    fut = asyncio.run_coroutine_threadsafe(
        _run(content, system=system, model=model, effort=effort, schema=schema, tools=tools or [], max_turns=max_turns,
             token=token, calls=calls, timeout=timeout, res=res),
        _ensure_loop(),
    )
    fut.add_done_callback(lambda _f: calls.put(None))
    stopped = ""

    def stop(why: str) -> None:
        nonlocal stopped
        if not stopped:
            stopped = why
            fut.cancel()

    while True:
        try:
            item = calls.get(timeout=30 if stopped else budget.left() if budget is not None else None)
        except queue.Empty:
            if stopped:
                break      # the cancelled query did not say it was over; nothing more is coming from it
            if budget.expired():
                stop(budget.ended)      # the model was still thinking when the time was up
            continue
        if item is None:
            break
        if item[0] == "step":
            if on_step:
                on_step(item[1])
            continue
        t, args, reply, turn = item
        if stopped:      # asked for while the query was being cancelled: not carried out
            reply.cancel()
            continue
        try:
            reply.set_result(t.call(args, turn))
        except Spent as e:     # the budget does not cover this call: it was not carried out, and the query ends here
            reply.set_exception(e)
            stop(e.why)
        except Exception as e:  # noqa: BLE001
            reply.set_exception(e)
    if stopped:
        res.stopped = stopped
        return res
    def failed(err: SDKError) -> SDKError:
        err.partial = res      # type: ignore[attr-defined]
        return err

    try:
        return fut.result()
    except SDKError as e:
        raise failed(e)
    except CLINotFoundError as e:
        if cli_path() and Path(cli_path() or "").exists():
            # (the SDK says "not found" for any refusal to start the process; the file is there)
            raise failed(SDKError(f"the Claude command line is installed but could not be started ({str(e.__cause__ or e)[:200]})")) from e
        raise failed(SDKError(f"Claude Code CLI not found: {e}", unavailable=True)) from e
    except (asyncio.TimeoutError, TimeoutError) as e:
        raise failed(SDKError(f"no answer from Claude within {int(timeout)}s")) from e
    except ClaudeSDKError as e:
        low = str(e).lower()
        raise failed(SDKError(str(e)[:400], unavailable="login" in low or "authenticat" in low or "not logged in" in low)) from e


# --- research: the model's own web search (prep/research.py) ----------------------------------------------------------
# Everything above uses the command line as a model endpoint with no built-in tool at all. The research of a hiring
# round is the one use that needs the web: here the command line runs with ONLY its WebSearch and WebFetch tools - no
# shell, no files, no MCP server, no user settings - and the answer is the model's text. A separate entry point, so that
# the tool-less one stays exactly as it is.
#
# It is started as a plain process rather than through the SDK: the SDK hands the command line this process's whole
# environment, and a variable that names another account or another endpoint (ANTHROPIC_BASE_URL, a CLAUDE_CODE_* of a
# session this program happens to be started from) made the command line answer as that one (the research spike,
# 2026-11-29). The command line gets the environment without them, plus the program's own (_env: the login, the proxy).

RESEARCH_TOOLS = ("WebSearch", "WebFetch")


@dataclass
class ResearchResult:
    """What a research query did: the model's final ``text``, how many web searches and page fetches it made (and
    what it searched for / opened), its turns, tokens and cost as the command line reported them, and how it ended
    (``stopped``: "end_turn" | "max_steps" | "timeout" | "cancelled")."""

    text: str = ""
    searches: int = 0
    fetches: int = 0
    queries: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    usage: dict[str, Any] | None = None
    cost_usd: float | None = None
    stopped: str = "end_turn"
    session_id: str = ""
    seconds: float = 0.0


def _research_env(token: str | None) -> dict[str, str]:
    """The command line's environment for research: this process's, without any ANTHROPIC* / CLAUDE* variable it
    inherited (they could name another account or endpoint), with the program's own login and proxy (_env)."""
    base = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ANTHROPIC", "CLAUDE"))}
    return {**base, **{k: v for k, v in _env(token).items() if v != "" or not k.upper().startswith("ANTHROPIC")}}


def _research_line(line: str, res: ResearchResult) -> dict[str, Any] | None:
    """One line of the command line's stream-json output: counts the tool uses; returns the final result message."""
    try:
        msg = _json.loads(line)
    except ValueError:
        return None
    if not isinstance(msg, dict):
        return None
    if msg.get("type") == "assistant":
        for b in ((msg.get("message") or {}).get("content") or []):
            if not isinstance(b, dict) or b.get("type") not in ("tool_use", "server_tool_use"):
                continue
            name, args = str(b.get("name") or ""), b.get("input") or {}
            if name in ("WebSearch", "web_search"):
                res.searches += 1
                if args.get("query"):
                    res.queries.append(str(args["query"])[:300])
            elif name in ("WebFetch", "web_fetch"):
                res.fetches += 1
                if args.get("url"):
                    res.urls.append(str(args["url"])[:2000])
        return None
    return msg if msg.get("type") == "result" else None


def research(prompt: str, *, model: str | None = None, max_turns: int = 20, timeout: float = 300, token: str | None = None,
             should_stop: Callable[[], bool] | None = None) -> ResearchResult:
    """Ask the model to research on the web: the bundled command line with only WebSearch and WebFetch, ``max_turns``
    model turns, ``timeout`` seconds of wall clock; ``should_stop`` (asked every second) ends it early - a cancelled
    research. Returns what it found (ResearchResult; ``stopped`` says how it ended - a run cut off by the time limit or
    the cancel has no text, but its searches and pages are counted). The request is recorded through metering (feature
    prep_research) and counted on the task's usage. SDKError when the command line is missing, the login is not usable
    or it ended with an error.

    ``model``: default the configured main model; ``token``: default the saved long-lived login (secrets)."""
    from . import db, metering, secrets

    exe = cli_path()
    if not exe:
        raise SDKError("Claude Code CLI not found (uv sync installs it with claude-agent-sdk)", unavailable=True)
    model = model or str(db.get_setting("llm.model") or "")
    token = token if token is not None else secrets.get(secrets.CLAUDE_OAUTH_TOKEN)
    tools = ",".join(RESEARCH_TOOLS)
    cmd = [exe, "-p", prompt, "--output-format", "stream-json", "--verbose", "--tools", tools, "--allowedTools", tools, "--max-turns", str(max(1, int(max_turns))),
           "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    res = ResearchResult()
    t0 = time.time()
    with metering.call("research", "prep_research"):
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                    env=_research_env(token), cwd=tempfile.gettempdir())
        except OSError as e:
            err = SDKError(f"the Claude command line could not be started ({e})", unavailable=True)
            metering.record(provider="claude_subscription", model=model, started=t0, status="unavailable", error=str(err), error_type="SDKError")
            raise err from e
        lines: "queue.Queue[str | None]" = queue.Queue()
        errors: list[str] = []

        def pump(stream: Any, into: Callable[[str], None]) -> None:
            try:
                for ln in stream:
                    into(ln)
            finally:
                if stream is proc.stdout:
                    lines.put(None)

        threading.Thread(target=pump, args=(proc.stdout, lines.put), daemon=True, name="claude-research-out").start()
        threading.Thread(target=pump, args=(proc.stderr, lambda s: errors.append(s) if len(errors) < 200 else None), daemon=True, name="claude-research-err").start()
        final: dict[str, Any] | None = None
        ended = False
        while not ended:
            try:
                ln = lines.get(timeout=1)
            except queue.Empty:
                ln = ""
            if ln is None:
                break
            if ln:
                got = _research_line(ln, res)
                final = got or final
            if time.time() - t0 > timeout:
                res.stopped, ended = "timeout", True
            elif should_stop is not None and should_stop():
                res.stopped, ended = "cancelled", True
        if ended:
            proc.kill()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
        res.seconds = round(time.time() - t0, 1)
        if final is not None:
            u = final.get("usage") or {}
            res.turns = int(final.get("num_turns") or 0)
            res.input_tokens = int(u.get("input_tokens", 0) or 0) + int(u.get("cache_read_input_tokens", 0) or 0) + int(u.get("cache_creation_input_tokens", 0) or 0)
            res.output_tokens = int(u.get("output_tokens", 0) or 0)
            res.usage, res.cost_usd, res.session_id = (dict(u) if u else None), final.get("total_cost_usd"), str(final.get("session_id") or "")
            res.text = str(final.get("result") or "")
            if final.get("subtype") == "error_max_turns" or final.get("terminal_reason") == "max_turns":
                res.stopped = "max_steps"
        raw = {"usage": res.usage, "searches": res.searches, "fetches": res.fetches, "session": res.session_id, "stopped": res.stopped}
        failed = final is not None and bool(final.get("is_error")) and res.stopped != "max_steps"
        if final is None and not ended:
            detail = ("".join(errors) or f"the command line ended without an answer (exit {proc.returncode})").strip()[-400:]
        elif failed:
            detail = str(final.get("result") or "; ".join(final.get("errors") or []) or final.get("subtype") or "error")[:400]
        else:
            detail = ""
        status = "ok" if not detail else "unavailable" if re.search(r"login|authenticat|not logged in", detail, re.I) else "rate_limited" if re.search(r"limit|\b429\b", detail) else "error"
        metering.record(provider="claude_subscription", model=model, started=t0, tokens=metering.anthropic_usage(res.usage), raw=raw, reported_cost_usd=res.cost_usd,
                        turns=max(1, res.turns), provider_request_id=res.session_id, status=status if detail else ("timeout" if res.stopped == "timeout" else "ok"),
                        error=detail, error_type="SDKError" if detail else "")
    try:
        from . import llm

        llm.usage().count(max(1, res.turns), res.input_tokens, res.output_tokens)
    except Exception:  # noqa: BLE001 - bookkeeping must never fail the call
        pass
    if detail:
        raise SDKError(detail, status=429 if status == "rate_limited" else None, unavailable=status in ("unavailable", "rate_limited"))
    return res
