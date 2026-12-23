"""Render only submitted changes. Full snapshots stay in the document and receipt."""

import json
from time import time

from diff_match_patch import diff_match_patch


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def edits(old, new, deadline=None):
    """Splices at zero-based character offsets in the original text."""
    differ = diff_match_patch()
    # Disable the half-match shortcut: its repeated substring search
    # ignores the deadline. Pass the deadline directly to Myers instead.
    differ.Diff_Timeout = 0
    if deadline is None:
        deadline = time() + 0.25
    start = deleted = 0
    inserted = ""
    for kind, text in differ.diff_main(old, new, checklines=False, deadline=deadline):
        if kind == differ.DIFF_DELETE:
            deleted += len(text)
        elif kind == differ.DIFF_INSERT:
            inserted += text
        else:
            if deleted or inserted:
                yield [start, deleted, inserted]
            start += deleted + len(text)
            deleted, inserted = 0, ""
    if deleted or inserted:
        yield [start, deleted, inserted]


def list_edits(old, new, deadline):
    # Compare one symbol per item. Identical rows share a symbol even when
    # their keys were serialized in a different order.
    symbols = {}

    def symbol(item):
        return symbols.setdefault(json.dumps(item, sort_keys=True), chr(len(symbols)))

    a, b = ("".join(map(symbol, items)) for items in (old, new))
    spans = list(edits(a, b, deadline))
    # A deletion plus an insertion can keep the length unchanged. Prefer
    # alignment if it preserves more items. Break ties by position so
    # editing duplicate rows still sends just the changed cells.
    if len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= sum(
        n for _, n, _ in spans
    ):
        yield 0, len(old), new
        return
    shift = 0
    for start, deleted, inserted in spans:
        at = start + shift
        yield start, deleted, new[at : at + len(inserted)]
        shift += len(inserted) - deleted


def answers(old, new, path=(), deadline=None):
    """JSON paths address the old response, including zero-based array indices."""
    if deadline is None:
        deadline = time() + 0.25
    if type(old) is type(new) and isinstance(old, dict):
        for key in old:
            if key not in new:
                yield {"path": (*path, key), "remove": True}
        for key, value in new.items():
            if key in old:
                yield from answers(old[key], value, (*path, key), deadline)
            else:
                yield {"path": (*path, key), "value": value}
    elif isinstance(old, list) and isinstance(new, list):
        for i, count, inserted in list_edits(old, new, deadline):
            if count == len(inserted):
                for n, value in enumerate(inserted, start=i):
                    yield from answers(old[n], value, (*path, n), deadline)
            else:
                yield {"path": path, "splice": [i, count, inserted]}
    elif type(old) is not type(new) or old != new:
        if isinstance(old, str) and isinstance(new, str) and len(new) > 256:
            yield {"path": path, "edits": list(edits(old, new, deadline))}
        else:
            yield {"path": path, "value": new}


def message(
    current, before, version, previous_version, response, previous_response, files
):
    aid, revision = current["id"], current["revision"]
    lines = [
        f"Markdown {aid}, revision {revision}, state {version} (since r{before['revision']}, state {previous_version})"
    ]
    if files:
        lines.append(
            "Source edits [original character offset, delete count, insert text], zero-based:"
        )
        remaining = 4096
        deadline = time() + 0.25
        for file in files:
            key = file.split(".")[1]
            for edit in edits(before[key], current[key], deadline):
                line = f"{file} {encode(edit)}"
                remaining -= len(line.encode())
                if remaining < 0:
                    lines.append(
                        f"{file}: more edits omitted. Full source: artifact_read(id={aid!r}, revision={revision})."
                    )
                    break
                lines.append(line)
    if previous_response is None and response is not None:
        lines.append("Response: " + encode(response))
    elif delta := list(answers(previous_response, response)):
        lines.append("Response changes (original paths, zero-based): " + encode(delta))
    if len(lines) == 1:
        lines.append("No changes.")
    return "\n".join(lines)
