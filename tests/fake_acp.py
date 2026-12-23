"""A stand-in for ``devin acp``, for tests.

It speaks ACP (JSON-RPC on stdio) in the shapes devin 3000.14.30821 answers
(FINDINGS.md; fixture ``tests/fixtures/devin/acp-turn.jsonl``). A plain prompt
is answered "you said: <prompt>". The first word of a prompt runs a script:

    sleep N        a Bash call left running for N seconds, then text. An
                   interrupt cancels it, so the call never completes.
    stream N       N single-word chunks, one every 0.15 s, then text.
    bash D => OUT  a Bash call of D whose output is OUT.
    edit P         an edit call of P completed with a diff.
    ask            a ``session/request_permission`` for a shell command,
                   waited for: the optionId the client picked comes back as
                   text, and "no-answer" when nothing answers within 10 s.
    mcp T JSON     call tool T of the aegis MCP server the session was
                   opened with, its headers included.
    servers        text "servers: <the mcpServers JSON it was opened with>".
    argv           text "argv: <JSON of argv>".
    env            text "env: <AEGIS_SESSION_TOKEN or none>".
    model          text "model: <configId model value> mode: <mode id>".
    big N          a Bash output of N kilobytes on one line.
    exit N         a stderr line, then exit with code N before answering
                   the prompt, as a child that dies under a send does.

``session/new`` answers two models (``swe-2-flash-medium``,
``swe-1-6-slow``) and two modes (``accept-edits``, ``bypass``) as
configOptions ids ``"model"`` and ``"mode"``; there is no ``models`` key and
no ``session/set_model``. Model and mode are set with
``session/set_config_option`` {configId: "model"|"mode", value}, which answers
the full configOptions list. ``session/cancel`` (a notification, no id) makes
the pending ``session/prompt`` answer stopReason ``"cancelled"``.

Quirks, set through environment variables before the fake starts:

``FAKE_ACP_HTTP``       ``"false"`` makes initialize advertise
                        ``mcpCapabilities.http: false``, so aegis refuses the
                        start (default "true").
``FAKE_ACP_AUTH``       ``"1`` makes session/new answer an ``auth_required``
                        error, so aegis ends the start with the login line.
``FAKE_ACP_CANCEL``     ``"ignore"`` makes session/cancel do nothing, so aegis ends the
                        child after its grace (default "answer").
``FAKE_ACP_LOGIN``      the login line aegis reports (default the Devin one).
``FAKE_ACP_LOG=<file>`` gets ``START <pid>`` and one line per request method.

``AEGIS_FAKE_HARNESS_VERSION`` overrides ``--version``.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid

if sys.argv[1:2] == ["--version"]:
    import tomllib

    _v = os.environ.get("AEGIS_FAKE_HARNESS_VERSION")
    if _v is None:
        _toml = os.path.join(
            os.path.dirname(__file__),
            "..",
            "src",
            "aegis",
            "data",
            "tested-harnesses.toml",
        )
        with open(_toml, "rb") as _f:
            _v = tomllib.load(_f)["devin"]["max"]
    if not _v:
        sys.exit(2)
    print("devin {}".format(_v))
    sys.exit(0)

HOME = os.environ.get("FAKE_ACP_HOME") or "/tmp/fake-acp-home"
LOG = os.environ.get("FAKE_ACP_LOG")
HTTP = os.environ.get("FAKE_ACP_HTTP", "true") == "true"
AUTH = os.environ.get("FAKE_ACP_AUTH") == "1"
CANCEL = os.environ.get("FAKE_ACP_CANCEL", "answer") != "ignore"
LOGIN = os.environ.get("FAKE_ACP_LOGIN", "Run 'devin auth login' first")
MODELS = [
    {"value": "swe-2-flash-medium", "name": "SWE-2 Flash Medium"},
    {"value": "swe-1-6-slow", "name": "SWE-1.6 Slow"},
]
MODES = [
    {"id": "accept-edits", "name": "Code"},
    {"id": "bypass", "name": "Bypass Permissions"},
]
OUT = threading.Lock()
COND = threading.Condition()
RESPONSES: dict[int, dict] = {}
REQ = [900]
SESSIONS: dict[str, dict] = {}


def log(text: str) -> None:
    if LOG:
        with open(LOG, "a") as f:
            f.write(text + "\n")


def send(obj: dict) -> None:
    with OUT:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


CONFIG_OPTIONS = [
    {
        "id": "mode",
        "name": "Session Mode",
        "category": "mode",
        "type": "select",
        "currentValue": "accept-edits",
        "options": MODES,
    },
    {
        "id": "model",
        "name": "Model",
        "category": "model",
        "type": "select",
        "currentValue": "swe-2-flash-medium",
        "options": MODELS,
    },
]


def answer(sid: str) -> dict:
    return {
        "sessionId": sid,
        "modes": {"availableModes": MODES, "currentModeId": "accept-edits"},
        "configOptions": CONFIG_OPTIONS,
    }


def open_session(params: dict, sid: str | None) -> dict:
    sid = sid or uuid.uuid4().hex
    SESSIONS[sid] = {
        "model": "swe-2-flash-medium",
        "mode": "accept-edits",
        "mcpServers": params.get("mcpServers") or [],
    }
    return answer(sid)


def need(sid: str) -> dict:
    st = SESSIONS.get(sid)
    if st is None:
        st = {"model": "swe-2-flash-medium", "mode": "accept-edits"}
        SESSIONS[sid] = st
    return st


def ask(sid: str, kind: str, title: str, raw: dict) -> str:
    REQ[0] += 1
    rid = REQ[0]
    send(
        {
            "id": rid,
            "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": uuid.uuid4().hex,
                    "title": title,
                    "kind": kind,
                    "rawInput": raw,
                },
                "options": [
                    {"optionId": "allow-once", "name": "Allow", "kind": "allow_once"},
                    {
                        "optionId": "allow-always",
                        "name": "Always allow",
                        "kind": "allow_always",
                    },
                    {
                        "optionId": "reject-once",
                        "name": "Reject",
                        "kind": "reject_once",
                    },
                ],
            },
        }
    )
    with COND:
        end = time.time() + 10
        while rid not in RESPONSES and time.time() < end:
            COND.wait(0.2)
    msg = RESPONSES.pop(rid, None)
    if msg is None:
        return "no-answer"
    outcome = (msg.get("result") or {}).get("outcome") or {}
    if outcome.get("outcome") == "selected":
        return str(outcome.get("optionId"))
    return str(outcome.get("outcome") or "cancelled")


def mcp_call(tool_name: str, arguments: dict, servers: list) -> tuple[bool, str]:
    """Call the aegis MCP server the session was opened with (like the real
    Devin does over the HTTP entry in session/new's mcpServers)."""
    import urllib.request

    srv = next((s for s in servers if s.get("name") == "aegis"), None)
    if srv is None or not srv.get("url"):
        return False, "no aegis MCP server configured"
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
    )
    headers = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
    }
    for h in srv.get("headers") or []:
        headers[str(h.get("name"))] = str(h.get("value"))
    req = urllib.request.Request(srv["url"], data=body.encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            reply = json.loads(r.read())
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"
    if "error" in reply:
        return False, json.dumps(reply["error"])
    res = reply.get("result") or {}
    text = "\n".join(
        c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text"
    )
    return not res.get("isError"), text


def update(sid: str, **kw) -> None:
    send({"method": "session/update", "params": {"sessionId": sid, "update": kw}})


def say(sid: str, text: str) -> None:
    words = text.split(" ") or [text]
    for i, w in enumerate(words):
        update(
            sid,
            sessionUpdate="agent_message_chunk",
            content={"type": "text", "text": f"{w}{' ' if i < len(words) - 1 else ''}"},
        )


def tool(
    sid: str,
    kind: str,
    title: str,
    raw: dict,
    content: list | None = None,
    tid: str | None = None,
    status: str = "completed",
    raw_out: dict | None = None,
) -> str:
    tid = tid or uuid.uuid4().hex
    update(
        sid,
        sessionUpdate="tool_call",
        toolCallId=tid,
        title=title,
        kind=kind,
        status="pending",
        rawInput=raw,
    )
    update(
        sid,
        sessionUpdate="tool_call_update",
        toolCallId=tid,
        title=title,
        kind=kind,
        status=status,
        content=content or [],
        **({"rawOutput": raw_out} if raw_out is not None else {}),
    )
    return tid


def turn(rid: int, p: dict, cancel_event: threading.Event) -> None:
    sid = str(p.get("sessionId") or "")
    text = " ".join(str(x.get("text") or "") for x in p.get("prompt") or []).strip()
    # Each turn starts with a clean cancel decision: the previous turn's
    # interrupt must not carry into this one.
    cancel_event.clear()
    word, _, args = text.partition(" ")
    if word.startswith("/"):
        word = word[1:]  # aegis sends a slash line as written; scripts are bare
    if word == "exit":
        sys.stderr.write("fake devin is exiting\n")
        sys.stderr.flush()
        os._exit(int(args or 1))
    elif word == "stream":
        for i in range(int(args or 3)):
            if cancel_event.is_set():
                break
            update(
                sid,
                sessionUpdate="agent_message_chunk",
                content={"type": "text", "text": f"chunk{i + 1} "},
            )
            time.sleep(0.15)
        say(sid, f"streamed {int(args or 3)}")
    elif word == "sleep":
        tid = tool(
            sid,
            "execute",
            f"Run sleep {args or 1}",
            {"command": f"sleep {args or 1}"},
            status="in_progress",
        )
        cancel_event.wait(float(args or 1))  # a real agent stops at once on cancel
        if not cancel_event.is_set():
            update(
                sid,
                sessionUpdate="tool_call_update",
                toolCallId=tid,
                title=f"Run sleep {args or 1}",
                kind="execute",
                status="completed",
                content=[],
                rawOutput={"exitCode": 0, "stdout": "", "stderr": ""},
            )
        say(sid, "slept")
    elif word == "bash":
        cmd, _, out = args.partition(" => ")
        tool(
            sid,
            "execute",
            f"Run {cmd}",
            {"command": cmd},
            raw_out={"exitCode": 0, "stdout": out, "stderr": ""},
        )
        say(sid, "ran it")
    elif word == "edit":
        tool(
            sid,
            "edit",
            f"Edit {args}",
            {"path": args},
            [{"type": "diff", "path": args, "oldText": "a", "newText": "b"}],
        )
        say(sid, "edited")
    elif word == "ask":
        kind = args or "execute"
        title = "Run rm -rf /" if kind == "execute" else "Edit notes.md"
        got = ask(
            sid,
            kind,
            title,
            {"command": "rm -rf /"} if kind == "execute" else {"path": "notes.md"},
        )
        say(sid, f"permission {kind}: {got}")
    elif word == "mcp":
        name, _, raw = args.partition(" ")
        ok, out = mcp_call(name, json.loads(raw or "{}"), [])
        say(sid, f"mcp {'ok' if ok else 'failed'}: {out}")
    elif word == "servers":
        say(sid, "servers: " + json.dumps(SESSIONS.get(sid, {}).get("mcpServers", [])))
    elif word == "title":
        update(sid, sessionUpdate="session_info_update", title=args or "Untitled")
        say(sid, "titled")
    elif word == "argv":
        say(sid, "argv: " + json.dumps(sys.argv[1:]))
    elif word == "env":
        say(sid, "env: " + os.environ.get("AEGIS_SESSION_TOKEN", "none"))
    elif word == "model":
        st = need(sid)
        say(sid, f"model: {st.get('model')} mode: {st.get('mode')}")
    elif word == "big":
        tool(
            sid,
            "execute",
            "Run big",
            {"command": "cat big"},
            raw_out={
                "exitCode": 0,
                "stdout": "x" * (int(args or 100) * 1024),
                "stderr": "",
            },
        )
        say(sid, "big done")
    else:
        say(sid, f"you said: {text}")
    # The turn's usage, as devin 3000.14.30821 sends it: a usage_update
    # (tokens now in the context window and the window size) that arrives
    # twice per turn, once for this session and once tagged as a subagent's,
    # plus the usage carried by the session/prompt answer.
    usage = {
        "totalTokens": 38540,
        "inputTokens": 38524,
        "outputTokens": 16,
        "cachedReadTokens": 384,
    }
    update(
        sid,
        sessionUpdate="usage_update",
        used=38540,
        size=262144,
        _meta={
            "cognition.ai/inputTokens": 38524,
            "cognition.ai/outputTokens": 16,
            "cognition.ai/cachedReadTokens": 384,
        },
    )
    update(
        sid,
        sessionUpdate="usage_update",
        used=38540,
        size=262144,
        _meta={
            "cognition.ai/inputTokens": 38524,
            "cognition.ai/outputTokens": 16,
            "cognition.ai/cachedReadTokens": 384,
            "cognition.ai/subagent_context": {"parentAgentId": "root"},
        },
    )
    send(
        {
            "id": rid,
            "result": {
                "stopReason": "cancelled" if cancel_event.is_set() else "end_turn",
                "usage": usage,
            },
        }
    )


class RpcError(Exception):
    def __init__(self, message: str, code: int = -32602) -> None:
        super().__init__(message)
        self.code = code


ASYNC = object()


def handle(msg: dict, cancel_events: dict[str, threading.Event]) -> dict | None:
    method, p = msg.get("method"), msg.get("params") or {}
    log(str(method))
    if method in ("session/new", "session/load"):
        log("mcp " + " ".join(m.get("name", "") for m in p.get("mcpServers") or []))
    if method == "initialize":
        return {
            "protocolVersion": 1,
            "agentCapabilities": {
                "loadSession": True,
                "mcpCapabilities": {"http": HTTP, "sse": True},
            },
            "authMethods": [{"id": "devin-browser"}],
            "agentInfo": {"name": "affogato", "version": "3000.14.30821"},
        }
    if method == "session/new":
        if AUTH:
            raise RpcError("auth_required: not logged in", code=-32003)
        sid = str(p.get("sessionId") or "")
        cancel_events[sid] = threading.Event()
        return open_session(p, sid)
    if method == "session/load":
        sid = str(p.get("sessionId") or "")
        cancel_events.setdefault(sid, threading.Event())
        return {k: v for k, v in answer(sid).items() if k != "sessionId"}
    if method == "session/prompt":
        sid = str(p.get("sessionId") or "")
        cancel_events.setdefault(sid, threading.Event())
        threading.Thread(
            target=turn, args=(msg["id"], p, cancel_events[sid]), daemon=True
        ).start()
        return ASYNC
    if method == "session/set_config_option":
        sid = str(p.get("sessionId") or "")
        st = need(sid)
        cid = p.get("configId")
        value = p.get("value")
        if cid == "model":
            st["model"] = value
        elif cid == "mode":
            st["mode"] = value
        return {"configOptions": CONFIG_OPTIONS}
    if method == "session/cancel":
        # A notification: cancel the pending prompt of its session.
        sid = str(p.get("sessionId") or "")
        ev = cancel_events.get(sid)
        if ev is not None and CANCEL:
            ev.set()
        return None
    raise RpcError(f"the fake does not know {method}", code=-32601)


def main() -> None:
    os.makedirs(HOME, exist_ok=True)
    log(f"START {os.getpid()}")
    cancel_events: dict[str, threading.Event] = {}
    for raw in sys.stdin:
        msg = json.loads(raw)
        if "method" not in msg:
            with COND:
                RESPONSES[msg["id"]] = msg
                COND.notify_all()
            continue
        if "id" not in msg:
            # A notification (session/cancel, notifications/initialized).
            if msg.get("method") == "session/cancel":
                sid = str((msg.get("params") or {}).get("sessionId") or "")
                ev = cancel_events.get(sid)
                if ev is not None and CANCEL:
                    ev.set()
            continue  # notifications/initialized
        try:
            result = handle(msg, cancel_events)
            if result is not ASYNC:
                if result is None:
                    continue  # a notification answer
                send({"id": msg["id"], "result": result})
        except RpcError as e:
            send({"id": msg["id"], "error": {"code": e.code, "message": str(e)}})


if __name__ == "__main__":
    main()
