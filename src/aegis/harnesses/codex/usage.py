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


def reads_with_stamp() -> bool:
    return READ_WITH_STAMP


def reads_stored_json() -> bool:
    return STORED_JSON


def keeps_shell_cwd() -> bool:
    return False


def note_line(host, index: int, line: str) -> None:
    host._usage_line("codex", line)


def reads_steps() -> bool:
    return False


def result_cost(event):
    return None


def call_place(host, call_id: str) -> tuple[str, str]:
    return "pending", call_id


def note_model(obj: dict, model: str) -> str:
    return model


def scan_line(scanner, scan, ts: str, obj: dict, model: str) -> str:
    found = read_obj(obj, 0, 0)
    if found is None:
        return model
    if found["kind"] == "model":
        return str(found.get("model") or model)
    key = found["key"]
    if DEDUP:
        if key in scanner.seen:
            return model
        scanner.seen.add(key)
    scanner._add(
        scan,
        ts,
        found.get("model") or model,
        inp=found["inp"],
        out=found["out"],
        cc5=found["cc5"],
        cc1=found["cc1"],
        cache_read=found["cr"],
    )
    return model
