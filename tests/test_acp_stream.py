"""The recorded Devin turn (``fixtures/devin/acp-turn.jsonl``) through the ACP
parser.

The capture is raw stdout of one real turn on devin 3000.14.30821: the
initialize and session/new answers, a thought, four message chunks, a shell
call that completes with ``rawOutput``, and the ``session/prompt`` answer. The
test wraps it in the own lines a session writes around any turn, completes the
call the capture reached, and folds the store back.
"""

import json
from pathlib import Path

from aegis.acp.stream import Parser
from aegis.acp.profile import DEVIN
from aegis.transcript.entries import fold_records

FIXTURE = Path(__file__).parent / "fixtures" / "devin" / "acp-turn.jsonl"
USAGE_FIXTURE = Path(__file__).parent / "fixtures" / "devin" / "turn-usage.jsonl"
SESSION_ID = "sess-1"  # the capture's own session


def lines() -> list[str]:
    return FIXTURE.read_text().splitlines()


def updates():
    """Every ``session/update`` the capture carries, as its update dict."""
    for line in lines():
        update = (json.loads(line).get("params") or {}).get("update")
        if isinstance(update, dict):
            yield update


def records() -> list[dict]:
    """The turn as the store keeps it: aegis's own lines around the capture,
    and the completion of ``cat notes.md``, which the capture's tool update
    reaches mid-turn, as devin sends a shell's result in ``rawOutput``."""
    call = json.loads(lines()[8])["params"]["update"]
    done = json.dumps(
        {
            "method": "session/update",
            "params": {
                "sessionId": SESSION_ID,
                "update": {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call["toolCallId"],
                    "status": "completed",
                    "rawOutput": {"exitCode": 0, "stdout": "DONE\n", "stderr": ""},
                },
            },
        }
    )
    wrapped = [
        json.dumps(
            {
                "method": "aegis/session",
                "params": {
                    "session_id": SESSION_ID,
                    "model": "swe-2-flash-medium",
                    "cwd": "/tmp/work",
                },
            }
        ),
        json.dumps({"method": "aegis/echo", "params": {"text": "read notes.md back"}}),
        *lines(),
        done,
        json.dumps(
            {
                "method": "aegis/turn_done",
                "params": {"stop_reason": "end_turn", "duration_ms": 2400},
            }
        ),
    ]
    return [
        {"i": i, "ts": 1000.0 + i, "src": "devin", "line": line}
        for i, line in enumerate(wrapped)
    ]


def test_the_recorded_turn_folds_back_into_entries():
    entries = fold_records(records()).entries()
    assert any(e["summary"] == "Devin · swe-2-flash-medium" for e in entries)
    assert [e["md"] for e in entries if e["kind"] == "user"] == ["read notes.md back"]

    def text_of(kind: str) -> str:
        parts = "".join(
            str(u.get("content", {}).get("text") or "")
            for u in updates()
            if u.get("sessionUpdate") == kind
        )
        return parts

    thinking = [e for e in entries if e["kind"] == "thinking"]
    prose = [e for e in entries if e["kind"] == "prose"]
    assert [e["md"] for e in thinking] == [text_of("agent_thought_chunk")]
    assert [e["md"] for e in prose] == [text_of("agent_message_chunk")]
    assert prose[0]["status"] == "ok"

    tools = [e for e in entries if e["kind"] == "tool"]
    assert len(tools) == 1
    (cat,) = tools
    assert cat["status"] == "ok"
    # the shell's row carries the stdout that arrived in rawOutput
    assert "DONE" in (cat["detail"].get("result") or "")

    assert any(e["summary"] == "done in 2.4s" for e in entries)


def test_the_lines_a_driver_intercepts_or_drops_draw_nothing():
    p = Parser(DEVIN)
    fixture = lines()
    # 0 and 1 are answers (process.py resolves them into futures); they carry
    # no ``method``, so they fold to nothing.
    for index in (0, 1):
        events = p.feed(fixture[index])
        assert [type(ev).__name__ for ev in events] == ["Ignored"]


def test_each_chunk_line_carries_the_message_so_far():
    p = Parser(DEVIN)
    seen: list[str] = []
    for update in updates():
        if update.get("sessionUpdate") != "agent_message_chunk":
            continue
        (event,) = p.feed(
            json.dumps(
                {
                    "method": "session/update",
                    "params": {"sessionId": SESSION_ID, "update": update},
                }
            )
        )
        seen.append(event.text)
    # a growing prefix: line n carries chunks 1..n, so the last line alone
    # holds the whole message (the store keeps these lines for that reason)
    assert all(b.startswith(a) for a, b in zip(seen, seen[1:]))
    assert seen[-1] == "".join(
        str(u.get("content", {}).get("text") or "")
        for u in updates()
        if u.get("sessionUpdate") == "agent_message_chunk"
    )


def test_turn_done_emits_a_result():
    from aegis.claude.stream import Result

    p = Parser(DEVIN)
    results = []
    for r in records():
        for ev in p.feed(r["line"]):
            if isinstance(ev, Result):
                results.append(ev)
    assert len(results) == 1
    assert results[0].is_error is False
    assert results[0].subtype == "success"
    assert results[0].stop_reason == "end_turn"


def test_a_line_longer_than_sixty_kib_is_read():
    """Devin's stdout lines can exceed asyncio's 64 KB readline default
    (FINDINGS.md); the driver raises the limit, and the parser must not choke
    on a long line."""
    p = Parser(DEVIN)
    huge = "x" * (64 * 1024 + 1)
    line = json.dumps(
        {
            "method": "session/update",
            "params": {
                "sessionId": SESSION_ID,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": huge},
                },
            },
        }
    )
    events = p.feed(line)
    assert len(events) == 1
    assert events[0].text == huge


def test_login_line_is_the_devin_auth_line():
    assert DEVIN.login == "Run 'devin auth login' first"


def test_usage_and_context_come_from_the_agent_not_the_subagent_copy():
    """The fixture's two usage_update lines are this session's and a subagent's;
    only the plain one counts, and the prompt result's usage becomes a real Step."""
    from aegis.claude.stream import Result, Step, Usage

    p = Parser(DEVIN)
    fixture = USAGE_FIXTURE.read_text().splitlines()
    updates = [
        json.loads(line)["params"]["update"]
        for line in fixture
        if (json.loads(line).get("params") or {}).get("update", {}).get("sessionUpdate")
        == "usage_update"
    ]
    prompt = json.loads(fixture[-1])
    usage = (prompt.get("result") or {}).get("usage")

    for update in updates:
        p.feed(
            json.dumps(
                {
                    "method": "session/update",
                    "params": {"sessionId": SESSION_ID, "update": update},
                }
            )
        )
    events = p.feed(
        json.dumps(
            {
                "method": "aegis/turn_done",
                "params": {
                    "stop_reason": "end_turn",
                    "duration_ms": 1000,
                    "usage": usage,
                },
            }
        )
    )
    steps = [ev for ev in events if isinstance(ev, Step)]
    assert len(steps) == 1
    u = steps[0].usage
    assert isinstance(u, Usage)
    # Real usage from the session/prompt answer: input, output, cache_read,
    # cache_creation 0.
    assert (u.input, u.cache_creation, u.cache_read, u.output) == (38524, 0, 384, 16)
    # Context tokens from the last non-subagent usage_update's ``used``.
    assert steps[0].context_tokens == 38540
    results = [ev for ev in events if isinstance(ev, Result)]
    assert len(results) == 1
    # The window ``size`` surfaces on the Result so the sidebar shows a pct.
    assert results[0].context_window == 262144


def _update(update: dict) -> str:
    return json.dumps(
        {
            "method": "session/update",
            "params": {"sessionId": SESSION_ID, "update": update},
        }
    )


def test_an_aegis_mcp_call_is_named_by_devins_own_tool_name():
    """Measured on devin 3000.14.30821 in a real aegis session: Devin calls
    aegis's tools through a generic ``mcp_call_tool``, titles the card "Calling
    quota_read from aegis", and names the tool ``mcp__aegis__quota_read`` in
    ``_meta["cognition.ai/inferenceToolName"]``, on every update of the call."""
    from aegis.claude.stream import ToolCall

    meta = {"cognition.ai/inferenceToolName": "mcp__aegis__quota_read"}
    p = Parser(DEVIN)
    first = p.feed(
        _update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "call-1",
                "title": "Calling quota_read from aegis",
                "rawInput": {},
                "_meta": meta,
            }
        )
    )
    calls = [e for e in first if isinstance(e, ToolCall)]
    assert [c.name for c in calls] == ["mcp__aegis__quota_read"]
    later = p.feed(
        _update(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "call-1",
                "status": "in_progress",
                "title": "Called quota_read from aegis",
                "_meta": meta,
            }
        )
    )
    assert all(
        c.name == "mcp__aegis__quota_read" for c in later if isinstance(c, ToolCall)
    )


def test_a_tool_that_is_not_aegis_keeps_the_name_from_its_title():
    from aegis.claude.stream import ToolCall

    p = Parser(DEVIN)
    events = p.feed(
        _update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "call-2",
                "title": "Grep",
                "rawInput": {"pattern": "x"},
                "_meta": {"cognition.ai/inferenceToolName": "grep"},
            }
        )
    )
    (call,) = [e for e in events if isinstance(e, ToolCall)]
    assert not call.name.startswith("mcp__")
