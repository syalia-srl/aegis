"""The Freebuff driver's normalized records as the transcript's typed events.

The process adapter writes one JSON object per line on the launch's ``on_line``
(``init``, ``echo``, ``text``, ``thinking``, ``tool_call``, ``tool_output``,
``unsupported``, ``result``). This parser maps them onto the existing event
vocabulary, so the transcript fold renders Freebuff sessions like any other.
"""

from __future__ import annotations

import json

from ..claude.stream import (
    Echo,
    ExternalUser,
    Garbled,
    Ignored,
    Init,
    Result,
    Text,
    Thinking,
    ToolCall,
    ToolOutput,
    Unsupported,
)


class Parser:
    def __init__(self) -> None:
        self.session_id: str | None = None
        self.model: str | None = None
        self.cwd: str | None = None

    def end_turn(self) -> None:
        pass

    def feed(self, line: str) -> list:
        try:
            obj = json.loads(line)
        except ValueError:
            return [Garbled(raw=line)]
        if not isinstance(obj, dict):
            return [Garbled(raw=line)]
        kind = obj.get("type")
        if kind == "init":
            self.session_id = obj.get("session_id")
            self.model = obj.get("model")
            self.cwd = obj.get("cwd")
            return [
                Init(
                    self.session_id,
                    self.model,
                    obj.get("version"),
                    harness=obj.get("harness") or "Freebuff",
                    cwd=self.cwd,
                )
            ]
        if kind == "echo":
            return [Echo(text=str(obj.get("text") or ""))]
        if kind == "external_user":
            return [
                ExternalUser(str(obj["id"]), str(obj.get("text") or ""), "Freebuff")
            ]
        if kind == "text":
            return [
                Text(
                    text=str(obj.get("text") or ""),
                    key=obj.get("key"),
                    parent=None,
                    usage=None,
                )
            ]
        if kind == "thinking":
            return [
                Thinking(
                    text=str(obj.get("text") or ""),
                    key=obj.get("key"),
                    parent=None,
                    usage=None,
                )
            ]
        if kind == "tool_call":
            inp = obj.get("input")
            return [
                ToolCall(
                    id=str(obj["id"]),
                    name=str(obj.get("name") or "Tool"),
                    input=inp if isinstance(inp, dict) else {},
                    parent=None,
                    usage=None,
                )
            ]
        if kind == "tool_output":
            return [
                ToolOutput(
                    id=str(obj["id"]),
                    text=str(obj.get("text") or ""),
                    is_error=bool(obj.get("error")),
                    parent=None,
                )
            ]
        if kind == "unsupported":
            return [Unsupported(str(obj.get("block") or "block"))]
        if kind == "result":
            error = bool(obj.get("error"))
            return [
                Result(
                    is_error=error,
                    subtype=str(
                        obj.get("subtype") or ("error" if error else "success")
                    ),
                    duration_ms=obj.get("duration_ms"),
                    cost_usd=None,
                    stop_reason=obj.get("stop_reason"),
                    context_window=None,
                    error_text=str(obj.get("text") or "") or None if error else None,
                )
            ]
        return [Ignored(type=str(kind))]
