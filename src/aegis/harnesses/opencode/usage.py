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


def reads_with_stamp() -> bool:
    return READ_WITH_STAMP


def reads_stored_json() -> bool:
    return STORED_JSON


def keeps_shell_cwd() -> bool:
    return False


def note_line(host, index: int, line: str) -> None:
    host._usage_line("opencode", line)


def reads_steps() -> bool:
    return False


def result_cost(event):
    return None


def call_place(host, call_id: str) -> tuple[str, str]:
    return "pending", call_id


def note_model(obj: dict, model: str) -> str:
    return model


def scan_line(scanner, scan, ts: str, obj: dict, model: str) -> str:
    found = read_obj(obj)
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
