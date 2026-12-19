"""Freebuff's saved conversation as idempotent Aegis transcript updates.

Freebuff 0.2.38 persists a conversation as one ``chat-messages.json`` array
under ``<config>/projects/<cwd-name>/chats/<conversation-id>/``. The CLI
rewrites the whole array at checkpoints; a snapshot can be truncated or still
be the previous one while the write lands. ``parse_snapshot`` folds only a
valid array against what was already emitted (``seen``), so re-reading the
same snapshot emits nothing and a partial write never erases a row.

The records returned here are the driver's own JSON objects; ``stream.Parser``
turns them into the transcript's typed events. A pending Aegis turn is matched
by the first new provider user id after the saved baseline, never by its text
alone; ``echo`` replaces Aegis's pending send with the provider's own row.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

# How an interrupted provider reply is marked in the saved conversation.
INTERRUPTED = "[response interrupted]"


def normalize_text(text: str) -> str:
    """Line endings as Freebuff stores them on a POSIX PTY."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def fingerprint(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _copy_seen(seen: dict) -> dict:
    out: dict = {}
    for mid, state in seen.items():
        if not isinstance(state, dict):
            continue
        out[mid] = {
            **state,
            "blocks": {
                str(k): dict(v)
                for k, v in (state.get("blocks") or {}).items()
                if isinstance(v, dict)
            },
        }
    return out


def _block_text(block: Any) -> str:
    return normalize_text(str((block or {}).get("content") or ""))


def parse_snapshot(
    messages: list[dict], seen: dict, pending: dict | None
) -> tuple[list[dict], dict, dict | None, dict | None]:
    """Fold one valid snapshot.

    Returns ``(records, seen, pending, reply)``. ``reply`` describes the latest
    assistant record after the pending turn's user record when there is one:
    ``{"id", "complete", "interrupted"}``. The caller decides whether the
    provider is also back at its ready prompt before ending the turn.
    """
    seen = _copy_seen(seen)
    pending = deepcopy(pending) if pending is not None else None
    records: list[dict] = []
    positions: dict[str, int] = {}
    baseline = set((pending or {}).get("baseline") or [])

    for index, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        mid = msg.get("id")
        if not isinstance(mid, str) or not mid:
            continue
        variant = msg.get("variant")
        positions[mid] = index

        if variant == "user":
            if mid in seen:
                continue
            text = normalize_text(str(msg.get("content") or ""))
            if (
                pending is not None
                and pending.get("phase") in ("prepared", "submitted", "unknown")
                and mid not in baseline
            ):
                if text == normalize_text(str(pending.get("text") or "")):
                    records.append({"type": "echo", "text": pending["text"]})
                    pending["phase"] = "acked"
                    pending["user_id"] = mid
                    pending.pop("mismatch", None)
                else:
                    pending["mismatch"] = True
            else:
                records.append({"type": "external_user", "id": mid, "text": text})
            seen[mid] = {"variant": "user", "text_fp": fingerprint(text)}
            continue

        if variant != "ai":
            continue

        raw_state = seen.get(mid)
        state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
        if not state:
            state = {"variant": "ai", "blocks": {}}
        state.setdefault("variant", "ai")
        blocks: dict[str, Any] = state.setdefault("blocks", {})
        if not isinstance(blocks, dict):
            blocks = {}
            state["blocks"] = blocks
        state["complete"] = bool(msg.get("isComplete"))
        interrupted = False

        raw_blocks = msg.get("blocks")
        if not isinstance(raw_blocks, list):
            raw_blocks = []
        if not raw_blocks and isinstance(msg.get("content"), str) and msg["content"]:
            raw_blocks = [
                {"type": "text", "content": msg["content"], "textType": "text"}
            ]

        for position, block in enumerate(raw_blocks):
            key = str(position)
            bstate = dict(blocks.get(key) or {})
            blocks[key] = bstate
            if not isinstance(block, dict):
                if not bstate.get("reported"):
                    records.append({"type": "unsupported", "block": "invalid"})
                    bstate["reported"] = True
                continue
            kind = str(block.get("type") or "unknown")

            if kind == "mode-divider":
                bstate["divider"] = True
                continue

            if kind == "text":
                content = _block_text(block)
                text_type = str(block.get("textType") or "text")
                if text_type == "reasoning":
                    if content and bstate.get("fp") != fingerprint(content):
                        records.append(
                            {
                                "type": "thinking",
                                "key": f"fb-{mid}-{position}",
                                "text": content,
                            }
                        )
                        bstate["fp"] = fingerprint(content)
                    else:
                        bstate.setdefault("fp", fingerprint(content))
                elif INTERRUPTED in content:
                    interrupted = True
                    bstate["interrupted"] = True
                    bstate["fp"] = fingerprint(content)
                elif content.strip():
                    if bstate.get("fp") != fingerprint(content):
                        records.append(
                            {
                                "type": "text",
                                "key": f"fb-{mid}-{position}",
                                "text": content,
                            }
                        )
                        bstate["fp"] = fingerprint(content)
                else:
                    bstate.setdefault("fp", fingerprint(content))
                continue

            if kind == "tool":
                name = str(block.get("toolName") or block.get("name") or "Tool")
                provider_id = block.get("toolCallId") or block.get("id")
                tool_id = f"fb-{mid}-{provider_id or position}"
                raw_input = block.get("input")
                if isinstance(raw_input, dict):
                    tool_input = raw_input
                elif raw_input in (None, ""):
                    tool_input = {}
                else:
                    tool_input = {"input": raw_input}
                if not bstate.get("called"):
                    records.append(
                        {
                            "type": "tool_call",
                            "id": tool_id,
                            "name": name,
                            "input": tool_input,
                        }
                    )
                    bstate["called"] = True
                if "output" in block and block.get("output") is not None:
                    raw_output = block.get("output")
                    if isinstance(raw_output, str):
                        text = raw_output
                    else:
                        text = json.dumps(raw_output, ensure_ascii=False, indent=1)
                    output_fp = fingerprint(text)
                    if bstate.get("output_fp") != output_fp:
                        records.append(
                            {
                                "type": "tool_output",
                                "id": tool_id,
                                "text": text,
                                "error": bool(
                                    block.get("isError")
                                    or block.get("is_error")
                                    or block.get("error")
                                ),
                            }
                        )
                        bstate["output_fp"] = output_fp
                continue

            if not bstate.get("reported"):
                records.append({"type": "unsupported", "block": kind})
                bstate["reported"] = True

        state["interrupted"] = interrupted
        seen[mid] = state

    reply: dict | None = None
    if (
        pending is not None
        and pending.get("phase") == "acked"
        and isinstance(pending.get("user_id"), str)
        and pending["user_id"] in positions
    ):
        user_pos = positions[pending["user_id"]]
        replies = [
            (pos, msg_id)
            for msg_id, pos in positions.items()
            if pos > user_pos and (seen.get(msg_id) or {}).get("variant") == "ai"
        ]
        if replies:
            _, last_id = max(replies)
            state = seen.get(last_id) or {}
            reply = {
                "id": last_id,
                "complete": bool(state.get("complete")),
                "interrupted": bool(state.get("interrupted")),
            }

    return records, seen, pending, reply
