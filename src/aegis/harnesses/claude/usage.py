"""Claude usage carried by one stored line."""

from __future__ import annotations

import json

from ...usage.store import split_cache

STYLE = "messages"
STORED_JSON = True
KEEPS_SHELL_CWD = True


def read_line(line: str, index: int) -> dict | None:
    """What one Claude line says about usage, or None when it says nothing."""
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("type") == "result":
        usage = obj.get("usage")
        if not isinstance(usage, dict):
            return {"kind": "result", "usage": None, "cost": obj.get("total_cost_usd")}
        cc5, cc1, _ = split_cache(usage)
        return {
            "kind": "result",
            "cost": obj.get("total_cost_usd"),
            "usage": {
                "model": None,
                "inp": int(usage.get("input_tokens") or 0),
                "out": int(usage.get("output_tokens") or 0),
                "cc5": cc5,
                "cc1": cc1,
                "cr": int(usage.get("cache_read_input_tokens") or 0),
            },
        }
    if obj.get("subtype") == "init":
        return {"kind": "init", "key_source": obj.get("apiKeySource")}
    if obj.get("type") != "assistant":
        return None
    message = obj.get("message") or {}
    usage = message.get("usage")
    parsed = None
    if isinstance(usage, dict):
        cc5, cc1, _ = split_cache(usage)
        parsed = {
            "inp": int(usage.get("input_tokens") or 0),
            "out": int(usage.get("output_tokens") or 0),
            "cc5": cc5,
            "cc1": cc1,
            "cr": int(usage.get("cache_read_input_tokens") or 0),
        }
    tools = [
        str(block.get("id"))
        for block in message.get("content") or []
        if isinstance(block, dict) and block.get("type") == "tool_use"
    ]
    return {
        "kind": "assistant",
        "id": str(message.get("id") or f"r{index}"),
        "model": message.get("model"),
        "usage": parsed,
        "tools": tools,
    }


def reads_stored_json() -> bool:
    return STORED_JSON


def keeps_shell_cwd() -> bool:
    return KEEPS_SHELL_CWD


def note_line(host, index: int, line: str) -> None:
    host._claude_line(index, line)


def reads_steps() -> bool:
    return False


def result_cost(event):
    return event.cost_usd


def call_place(host, call_id: str) -> tuple[str, str]:
    return "message", host._mid.get(call_id, f"c:{call_id}")


def note_model(obj: dict, model: str) -> str:
    if obj.get("type") == "system" and obj.get("subtype") == "init":
        return obj.get("model") or model
    return model


def scan_line(scanner, scan, ts: str, obj: dict, model: str) -> str:
    if obj.get("type") != "assistant":
        return model
    message = obj.get("message")
    if not isinstance(message, dict):
        return model
    mid = message.get("id")
    if not mid or mid in scanner.seen:
        return model
    scanner.seen.add(mid)
    usage = message.get("usage") or {}
    cc5, cc1, reported = split_cache(usage)
    call = (
        scan,
        ts,
        message.get("model") or model,
        int(usage.get("input_tokens") or 0),
        int(usage.get("output_tokens") or 0),
        cc5,
        cc1,
        int(usage.get("cache_read_input_tokens") or 0),
    )
    if reported:
        scanner._add_call(call, 0.0)
    else:
        scanner._unsplit.append(call)
    return model


def outside_call(record: dict) -> dict | None:
    """One assistant message from a Claude Code transcript file, or None."""
    if record.get("type") != "assistant":
        return None
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    usage = message.get("usage") or {}
    cc5, cc1, _ = split_cache(usage)
    return {
        "id": message.get("id"),
        "model": message.get("model"),
        "inp": usage.get("input_tokens", 0) or 0,
        "out": usage.get("output_tokens", 0) or 0,
        "cc5": cc5,
        "cc1": cc1,
        "cr": usage.get("cache_read_input_tokens", 0) or 0,
    }
