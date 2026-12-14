"""Codex usage carried by one stored line."""

from __future__ import annotations

import json

STYLE = "requests"
STORED_JSON = True
READ_WITH_STAMP = True
DEDUP = False


def read_line(line: str, stamp: float, seen: int) -> dict | None:
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    return read_obj(obj, stamp, seen)


def read_obj(obj: dict, stamp: float, seen: int) -> dict | None:
    params = obj.get("params") or {}
    if obj.get("method") == "aegis/turn":
        return {"kind": "model", "model": str(params.get("model") or "") or None}
    last = (params.get("tokenUsage") or {}).get("last")
    if obj.get("method") != "thread/tokenUsage/updated" or not isinstance(last, dict):
        return None
    cached = int(last.get("cachedInputTokens") or 0)
    write = int(last.get("cacheWriteInputTokens") or 0)
    return {
        "kind": "usage",
        "key": f"u{seen}:{stamp}",
        "inp": max(0, int(last.get("inputTokens") or 0) - cached - write),
        "out": int(last.get("outputTokens") or 0),
        "cc5": write,
        "cc1": 0,
        "cr": cached,
    }
