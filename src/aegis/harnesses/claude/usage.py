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
