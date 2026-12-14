"""Cursor usage estimated for one finished turn."""

from __future__ import annotations

STYLE = "steps"
STORED_JSON = False


def from_step(usage, context: int | None, model: str | None, count: int) -> dict:
    return {
        "kind": "usage",
        "key": f"cursor:{count}",
        "model": model,
        "inp": usage.input,
        "out": usage.output,
        "cc5": usage.cache_creation,
        "cc1": 0,
        "cr": usage.cache_read,
        "estimated_context": context,
    }


def reads_stored_json() -> bool:
    return STORED_JSON


def keeps_shell_cwd() -> bool:
    return False


def note_line(host, index: int, line: str) -> None:
    return None


def reads_steps() -> bool:
    return True


def result_cost(event):
    return None


def call_place(host, call_id: str) -> tuple[str, str]:
    return "pending", call_id
