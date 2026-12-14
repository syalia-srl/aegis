"""OpenCode usage carried by one stored line."""

from __future__ import annotations

import json

STYLE = "requests"
STORED_JSON = True
READ_WITH_STAMP = False
DEDUP = True


def read_line(line: str) -> dict | None:
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    return read_obj(obj)


def read_obj(obj: dict) -> dict | None:
    if obj.get("type") not in ("session.step.ended", "session.step.failed"):
        return None
    data = obj.get("data") or {}
    tokens = data.get("tokens")
    if not isinstance(tokens, dict):
        return None
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    return {
        "kind": "usage",
        "key": f"opencode:{data.get('assistantMessageID')}",
        "model": "opencode",
        "inp": int(tokens.get("input") or 0),
        "out": int(tokens.get("output") or 0) + int(tokens.get("reasoning") or 0),
        "cc5": int(cache.get("write") or 0),
        "cc1": 0,
        "cr": int(cache.get("read") or 0),
    }
