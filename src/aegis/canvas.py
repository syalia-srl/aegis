"""Revisioned documents for collaborative artifacts."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Literal

from pydantic import BaseModel, Field

from .ops import OpError


class Edit(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["text", "insert", "state", "comment"]
    block: str = Field(min_length=1, max_length=128)
    start: int = Field(0, ge=0)
    end: int = Field(0, ge=0)
    text: str = Field("", max_length=65536)
    value: Any = None
    path: list[str | int] = Field(default_factory=list, max_length=16)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as f:
        try:
            json.dump(doc, f, ensure_ascii=True)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


class Prose(HTMLParser):
    """Import leaf prose that can be patched without removing page controls."""

    tags = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "figcaption", "li"}
    markers = {"b": "**", "strong": "**", "i": "*", "em": "*", "code": "`", "span": ""}

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[dict] = []
        self.pending: tuple[str, str] | None = None
        self.inline: list[tuple[str, str]] = []
        self.plain: list[str] = []
        self.markdown: list[str] = []
        self.index = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.tags:
            target = dict(attrs).get("id") or f"@{self.index}"
            self.index += 1
            self.pending = (tag, target)
            self.inline.clear()
            self.plain.clear()
            self.markdown.clear()
        elif self.pending and tag in self.markers:
            marker = self.markers[tag]
            self.markdown.append(marker)
            self.inline.append((tag, marker))
        elif self.pending and tag == "a":
            href = (
                (dict(attrs).get("href") or "").replace(" ", "%20").replace(")", "%29")
            )
            self.markdown.append("[")
            self.inline.append((tag, f"]({href})"))
        elif self.pending and tag == "br":
            self.markdown.append("  \n")
        else:
            self.pending = None

    def handle_data(self, data):
        if self.pending:
            self.plain.append(data)
            self.markdown.append(data)

    def handle_endtag(self, tag):
        if not self.pending:
            return
        if self.inline and self.inline[-1][0] == tag:
            self.markdown.append(self.inline.pop()[1])
            return
        if self.pending[0] == tag and not self.inline:
            _, target = self.pending
            plain = "".join(self.plain).strip()
            text = "".join(self.markdown).strip()
            if text and len(text) <= 65536:
                self.blocks.append(
                    {
                        "id": f"html-{self.index}",
                        "kind": "text",
                        "target": target,
                        "original": plain,
                        "initial_markdown": text,
                        "text": text,
                    }
                )
            self.pending = None


def import_prose(source: str) -> list[dict]:
    parser = Prose()
    parser.feed(source)
    return parser.blocks


def initialize(path: Path, markdown: str, state: Any, source: str = "") -> None:
    save(
        path,
        {
            "revision": 0,
            "blocks": [
                {"id": "intro", "kind": "text", "text": markdown},
                *import_prose(source),
                {"id": "component", "kind": "component"},
                {"id": "outro", "kind": "text", "text": ""},
            ],
            "state": state,
            "comments": {},
            "operations": [],
            "sends": {},
            "sent": 0,
        },
    )


def snapshot(doc: dict, since: int = 0, through: int | None = None) -> dict:
    revision = doc["revision"] if through is None else through
    if not since <= revision <= doc["revision"]:
        raise OpError("bad_revision", "The requested revision range does not exist")
    blocks, state, comments = doc["blocks"], doc["state"], doc["comments"]
    if revision < doc["revision"]:
        for op in reversed(doc["operations"][revision:]):
            if op["kind"] == "insert":
                blocks = [block for block in blocks if block["id"] != op["inserted"]]
            elif op["kind"] == "text":
                block = next(b for b in blocks if b["id"] == op["block"])
                at = op["start"]
                block["text"] = (
                    block["text"][:at]
                    + op["before"]
                    + block["text"][at + len(op["text"]) :]
                )
            elif op["kind"] == "state":
                rollback = op | {"value": deepcopy(op["before"])}
                doc["state"] = state
                _state_edit(doc, rollback)
                state = doc["state"]
                if op["path"] and not op.get("existed", True):
                    parent = state
                    for part in op["path"][:-1]:
                        parent = parent[part]
                    del parent[op["path"][-1]]
            elif op["before"] is None:
                comments.pop(op["block"], None)
            else:
                comments[op["block"]] = op["before"]
    return {
        "revision": revision,
        "blocks": blocks,
        "state": state,
        "comments": comments,
        "operations": doc["operations"][since:revision],
    }


def _conflict(doc: dict, op: dict) -> None:
    raise OpError(
        "canvas_conflict",
        "This location changed since it was read",
        {
            "revision": doc["revision"],
            "operation": op,
        },
    )


def _state_edit(doc: dict, op: dict) -> None:
    keys = op["path"]
    if not keys:
        op["before"] = doc["state"]
        doc["state"] = op["value"]
        return
    target = doc["state"]
    try:
        for key in keys[:-1]:
            if isinstance(target, list) and (not isinstance(key, int) or key < 0):
                raise TypeError
            target = target[key]
        key = keys[-1]
        if isinstance(target, dict) and isinstance(key, str):
            op["existed"] = key in target
            op["before"] = target.get(key)
        elif isinstance(target, list) and isinstance(key, int) and key >= 0:
            op["before"] = target[key]
        else:
            raise TypeError
        target[key] = op["value"]
    except (TypeError, KeyError, IndexError) as e:
        raise OpError("bad_component_path", "The component value does not exist") from e


def apply(path: Path, revision: int, nonce: str, by: str, edit: Edit) -> dict:
    doc = load(path)
    if any(op["nonce"] == nonce and op["by"] == by for op in doc["operations"]):
        return snapshot(doc, revision)
    if revision > doc["revision"]:
        raise OpError("bad_revision", "This revision does not exist")
    op = edit.model_dump()
    for previous in doc["operations"][revision:]:
        if previous["block"] != edit.block or previous["kind"] != edit.kind:
            continue
        if edit.kind == "text":
            if previous["end"] <= op["start"]:
                shift = len(previous["text"]) - (previous["end"] - previous["start"])
                op["start"] += shift
                op["end"] += shift
            elif previous["start"] < op["end"]:
                if by != "person" or previous["by"] != "agent":
                    _conflict(doc, previous)
                op.setdefault("overwrites", []).append(previous["revision"])
                op["start"] = min(op["start"], previous["start"])
                new_end = previous["start"] + len(previous["text"])
                op["end"] = new_end + max(0, op["end"] - previous["end"])
        elif edit.kind == "state":
            shorter = min(len(previous["path"]), len(edit.path))
            if previous["path"][:shorter] == edit.path[:shorter]:
                _conflict(doc, previous)
        elif edit.kind != "insert":
            _conflict(doc, previous)
    if edit.kind == "text":
        block = next((b for b in doc["blocks"] if b["id"] == edit.block), None)
        if block is None or block["kind"] != "text":
            raise OpError("bad_block", "This text block does not exist")
        start, end = op["start"], op["end"]
        source = block["text"]
        if not 0 <= start <= end <= len(source):
            raise OpError("bad_range", "The text range is outside the block")
        op["before"] = source[start:end]
        op["context"] = source[max(0, start - 80) : end + 80]
        block["text"] = source[:start] + edit.text + source[end:]
    elif edit.kind == "insert":
        position = next(
            (i for i, b in enumerate(doc["blocks"]) if b["id"] == edit.block), None
        )
        if position is None:
            raise OpError("bad_block", "The insertion anchor does not exist")
        op["inserted"] = nonce
        inserted = {"id": nonce, "kind": "text", "text": edit.text}
        anchor = doc["blocks"][position]
        if "target" in anchor or "after" in anchor:
            inserted["after"] = anchor["id"]
        doc["blocks"].insert(position + 1, inserted)
    elif edit.kind == "state":
        _state_edit(doc, op)
    else:
        op["before"] = doc["comments"].get(edit.block)
        doc["comments"][edit.block] = {"text": edit.text, "anchor": edit.value}
    doc["revision"] += 1
    doc["operations"].append(
        op | {"revision": doc["revision"], "nonce": nonce, "by": by}
    )
    save(path, doc)
    return snapshot(doc, revision)


def human_changes(doc: dict, revision: int) -> list[dict]:
    """The attributed edits in this send, keeping only the final control value."""
    result = []
    latest: dict[str, dict] = {}
    text = {
        block["id"]: block["text"] for block in doc["blocks"] if block["kind"] == "text"
    }
    scope = doc["operations"][doc["sent"] : revision]
    for op in reversed(doc["operations"][doc["sent"] :]):
        if op["kind"] != "text":
            continue
        block = op["block"]
        at = op["start"]
        text[block] = (
            text[block][:at] + op["before"] + text[block][at + len(op["text"]) :]
        )
    pending: dict[str, tuple[str, int]] = {}

    def flush(block: str) -> None:
        before, rev = pending.pop(block)
        after = text[block]
        for tag, start, end, first, last in SequenceMatcher(
            None, before, after
        ).get_opcodes():
            if tag != "equal":
                result.append(
                    {
                        "kind": "text",
                        "block": block,
                        "start": start,
                        "end": end,
                        "before": before[start:end],
                        "text": after[first:last],
                        "context": before[max(0, start - 80) : end + 80],
                        "after_context": after[max(0, first - 80) : last + 80],
                        "revision": rev,
                    }
                )

    state_doc = {"state": snapshot(deepcopy(doc), through=doc["sent"])["state"]}
    state_base = None
    state_revision = 0

    def flush_state() -> None:
        nonlocal state_revision
        if not state_revision:
            return

        def diff(before: Any, after: Any, path: list) -> None:
            if before == after:
                return
            if (
                isinstance(before, dict)
                and isinstance(after, dict)
                and before.keys() <= after.keys()
            ):
                for key, value in after.items():
                    diff(before.get(key), value, [*path, key])
            else:
                result.append(
                    {
                        "kind": "state",
                        "block": "component",
                        "path": path,
                        "before": before,
                        "value": deepcopy(after),
                        "revision": state_revision,
                    }
                )

        diff(state_base, state_doc["state"], [])
        state_revision = 0

    for op in scope:
        block = op["block"]
        if op["kind"] == "text":
            source = text[block]
            if op["by"] == "person":
                pending[block] = (pending.get(block, (source, 0))[0], op["revision"])
            elif block in pending:
                flush(block)
            text[block] = source[: op["start"]] + op["text"] + source[op["end"] :]
        elif op["kind"] == "state":
            if op["by"] == "person":
                if not state_revision:
                    state_base = deepcopy(state_doc["state"])
                state_revision = op["revision"]
            else:
                flush_state()
            _state_edit(state_doc, deepcopy(op))
        elif op["by"] == "person":
            if op["kind"] == "comment":
                before = (
                    latest[block]["before"] if block in latest else op.get("before")
                )
                latest[block] = op | {"before": before}
            elif op["text"]:
                result.append(op)
    flush_state()
    for block in list(pending):
        flush(block)
    return sorted(result + list(latest.values()), key=lambda op: op["revision"])


def install_bridge(path: Path, source: str) -> None:
    bridge = '<script src="/static/js/canvas-page.js"></script>'
    if "/static/js/artifact.js" not in source:
        bridge += '<script src="/static/js/artifact.js"></script>'
    # Keep the doctype in front so the browser retains standards mode.
    opening = source.lstrip()
    if opening.lower().startswith("<!doctype") and ">" in opening:
        index = source.index(">") + 1
    else:
        index = 0
    path.write_text(source[:index] + bridge + source[index:], encoding="utf-8")
