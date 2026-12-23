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


def grid_answers(old, new):
    """Align columns by id, then rows, then compare individual cells."""
    deadline = time() + 0.25
    yield from answers(old["columns"], new["columns"], ("columns",), deadline)
    positions = {col["id"]: i for i, col in enumerate(old["columns"])}
    layout = [positions.get(col["id"]) for col in new["columns"]]
    before = [[row[i] if i is not None else "" for i in layout] for row in old["rows"]]
    after = new["rows"]

    # A column removal changes the width of every row. Align only on the
    # surviving columns. Prefer a unique field shared by the most rows so
    # edits to other fields do not disguise a removal as a replacement.
    shared = [i for i, pos in enumerate(layout) if pos is not None]
    keys = shared
    best = 0
    for i in shared:
        a, b = ({row[i] for row in rows} for rows in (before, after))
        if len(a) == len(before) and len(b) == len(after) and len(a & b) > best:
            keys, best = [i], len(a & b)
    left, right = ([[row[i] for i in keys] for row in rows] for rows in (before, after))
    # Splices use original row offsets. Remember the original indices of
    # retained rows, so later cell changes still point to the right row.
    origins = list(range(len(before)))
    shift = 0
    for start, count, inserted in list_edits(left, right, deadline):
        if count == len(inserted):
            continue
        at = start + shift
        values = after[at : at + len(inserted)]
        yield {"path": ("rows",), "splice": [start, count, values]}
        origins[at : at + count] = [-1] * len(values)
        shift += len(values) - count
    for i, row in zip(origins, after, strict=True):
        if i >= 0:
            for j, value in enumerate(row):
                yield from answers(before[i][j], value, ("rows", i, j), deadline)


def message(
    current,
    before,
    version,
    previous_version,
    response,
    previous_response,
    files,
    *,
    grid=False,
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
    else:
        changes = grid_answers if grid else answers
        delta = list(changes(previous_response, response))
        if grid and [c["id"] for c in previous_response["columns"]] != [
            c["id"] for c in response["columns"]
        ]:
            lines.append(
                "Apply columns first. Match cells by column id, starting new columns blank."
            )
        if delta:
            lines.append(
                "Response changes (original paths, zero-based): " + encode(delta)
            )
    if len(lines) == 1:
        lines.append("No changes.")
    return "\n".join(lines)
