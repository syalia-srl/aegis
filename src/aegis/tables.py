"""Built-in interactive table artifacts (`table.send`).

The agent passes columns and rows (or Markdown / HTML that parses to them)
and an optional edit policy. This module validates that payload, builds the
three sources and checks responses against the original edit policy.
"""

from __future__ import annotations

import html
from collections import Counter
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from . import artifacts

COL_ID = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# GFM table: header row, separator, then body rows.
_MD_ROW = re.compile(r"^\|(.+)\|\s*$")
_MD_SEP = re.compile(r"^\|[\s:\-|]+\|\s*$")


class TableError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _slug(label: str, i: int, used: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    if not base or not base[0].isalpha():
        base = f"c{i}"
    base = base[:32]
    if not COL_ID.match(base):
        base = f"c{i}"
    name, n = base, 2
    while name in used:
        suffix = f"_{n}"
        name = (
            (base[: 32 - len(suffix)] + suffix)
            if len(base) + len(suffix) > 32
            else base + suffix
        )
        n += 1
    used.add(name)
    return name


INPUTS = ("text", "number", "select")
NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
OPTIONS_MAX = 200
OPTION_MAX = 80


def _input_of(c: dict[str, Any], i: int) -> dict[str, Any]:
    """The input kind and, for select, its options; {} for plain text."""
    kind = c.get("input") or "text"
    if kind not in INPUTS:
        raise TableError(
            "bad_params", f"columns[{i}].input {kind!r}: use text, number or select"
        )
    if kind != "select":
        if c.get("options") is not None:
            raise TableError(
                "bad_params", f"columns[{i}].options goes with input select"
            )
        return {} if kind == "text" else {"input": kind}
    opts = c.get("options")
    if not isinstance(opts, list) or not opts:
        raise TableError(
            "bad_params", f"columns[{i}]: select needs options, a non-empty list"
        )
    if len(opts) > OPTIONS_MAX:
        raise TableError("bad_params", f"columns[{i}]: at most {OPTIONS_MAX} options")
    clean: list[str] = []
    for o in opts:
        s = _cell(o).strip()
        if not s or len(s) > OPTION_MAX or "\n" in s:
            raise TableError(
                "bad_params",
                f"columns[{i}]: each option is one line of 1 to {OPTION_MAX} characters",
            )
        clean.append(s)
    if len(set(clean)) != len(clean):
        raise TableError("bad_params", f"columns[{i}]: options repeat")
    return {"input": "select", "options": clean}


def normalize_columns(columns: list[Any]) -> list[dict[str, Any]]:
    if not columns:
        raise TableError("bad_params", "columns must not be empty")
    if len(columns) > 64:
        raise TableError("bad_params", "at most 64 columns")
    used: set[str] = set()
    out: list[dict[str, Any]] = []
    for i, c in enumerate(columns):
        if isinstance(c, str):
            label = c.strip() or f"Column {i + 1}"
            out.append({"id": _slug(label, i, used), "label": label})
            continue
        if not isinstance(c, dict):
            raise TableError(
                "bad_params", f"columns[{i}] must be a string or {{id, label}}"
            )
        label = str(c.get("label") or c.get("id") or f"Column {i + 1}").strip()
        raw = c.get("id")
        if raw is None or raw == "":
            cid = _slug(label, i, used)
        else:
            cid = str(raw)
            if not COL_ID.match(cid):
                raise TableError(
                    "bad_params",
                    f"columns[{i}].id {cid!r}: use [a-z][a-z0-9_]{{0,31}}",
                )
            if cid in used:
                raise TableError("bad_params", f"columns[{i}].id {cid!r} is repeated")
            used.add(cid)
        out.append({"id": cid, "label": label or cid, **_input_of(c, i)})
    return out


def normalize_rows(rows: list[Any], columns: list[dict[str, Any]]) -> list[list[str]]:
    if len(rows) > 2000:
        raise TableError("bad_params", "at most 2000 rows")
    ids = [c["id"] for c in columns]
    out: list[list[str]] = []
    for i, row in enumerate(rows):
        if isinstance(row, dict):
            cells = [_cell(row.get(cid, "")) for cid in ids]
        elif isinstance(row, list | tuple):
            if len(row) > len(ids):
                raise TableError(
                    "bad_params",
                    f"rows[{i}] has {len(row)} cells; the table has {len(ids)} columns",
                )
            cells = [_cell(v) for v in row]
            cells.extend([""] * (len(ids) - len(cells)))
        else:
            raise TableError("bad_params", f"rows[{i}] must be a list or an object")
        for col, v in zip(columns, cells, strict=True):
            _check_cell(i, col, v)
        out.append(cells)
    return out


def _check_cell(i: int, col: dict[str, Any], v: str) -> None:
    """An initial cell must fit its column's input: a number, or one option."""
    if v == "":
        return
    kind = col.get("input")
    if kind == "number" and not NUMBER.match(v):
        raise TableError(
            "bad_params", f"rows[{i}] {col['label']!r} takes a number, not {v!r}"
        )
    if kind == "select" and v not in col["options"]:
        raise TableError(
            "bad_params",
            f"rows[{i}] {col['label']!r} takes one of its options, not {v!r}",
        )


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return str(v)
    return str(v)


def normalize_edit(edit: Any, columns: list[dict[str, Any]]) -> dict[str, Any] | None:
    if edit is None:
        return None
    if edit is False:
        return None
    if edit is True:
        edit = {}
    if not isinstance(edit, dict):
        raise TableError("bad_params", "edit must be an object, true, false, or null")
    ids = {c["id"] for c in columns}
    cells = edit.get("cells", True)
    if cells is True:
        cell_ids: bool | list[str] = True
    elif cells is False:
        cell_ids = False
    elif isinstance(cells, list):
        cell_ids = []
        for x in cells:
            cid = str(x)
            if cid not in ids:
                raise TableError(
                    "bad_params", f"edit.cells names unknown column {cid!r}"
                )
            if cid not in cell_ids:
                cell_ids.append(cid)
    else:
        raise TableError(
            "bad_params", "edit.cells must be true, false, or a list of column ids"
        )
    out = {
        "cells": cell_ids,
        "add_rows": bool(edit.get("add_rows", False)),
        "remove_rows": bool(edit.get("remove_rows", False)),
        "add_columns": bool(edit.get("add_columns", False)),
        "remove_columns": bool(edit.get("remove_columns", False)),
    }
    if not (
        out["cells"]
        or out["add_rows"]
        or out["remove_rows"]
        or out["add_columns"]
        or out["remove_columns"]
    ):
        raise TableError(
            "bad_params",
            "edit enables nothing: set cells, add_rows, remove_rows, add_columns, or remove_columns",
        )
    unknown = set(edit) - {
        "cells",
        "add_rows",
        "remove_rows",
        "add_columns",
        "remove_columns",
    }
    if unknown:
        raise TableError(
            "bad_params",
            f"edit has unknown keys: {', '.join(sorted(unknown))}",
        )
    return out


def parse_markdown(text: str) -> tuple[list[dict[str, Any]], list[list[str]]]:
    lines = [ln.rstrip() for ln in text.strip().splitlines() if ln.strip()]
    # Find the first GFM table block.
    start = None
    for i, ln in enumerate(lines):
        if _MD_ROW.match(ln) and i + 1 < len(lines) and _MD_SEP.match(lines[i + 1]):
            start = i
            break
    if start is None:
        raise TableError(
            "bad_params", "markdown has no GFM table (header | --- | rows)"
        )
    header = _split_md_row(lines[start])
    body: list[list[str]] = []
    for ln in lines[start + 2 :]:
        if not _MD_ROW.match(ln) or _MD_SEP.match(ln):
            break
        cells = _split_md_row(ln)
        if len(cells) < len(header):
            cells.extend([""] * (len(header) - len(cells)))
        body.append(cells[: len(header)])
    columns = normalize_columns(header)
    rows = normalize_rows(body, columns)
    return columns, rows


def _split_md_row(ln: str) -> list[str]:
    m = _MD_ROW.match(ln)
    assert m
    # Split on | but keep escaped \| as a literal pipe in the cell.
    raw = m.group(1)
    parts: list[str] = []
    buf: list[str] = []
    esc = False
    for ch in raw:
        if esc:
            buf.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == "|":
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf).strip())
    return parts


class _TableHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_table = False
        self.in_cell = False
        self.cell: list[str] = []
        self.row: list[str] = []
        self.rows: list[list[str]] = []
        self.header: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "table":
            if self.in_table:
                return
            self.in_table = True
        elif not self.in_table:
            return
        elif t == "tr":
            self.row = []
        elif t in ("th", "td"):
            self.in_cell, self.cell = True, []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "table" and self.in_table:
            self.in_table = False
        elif not self.in_table:
            return
        elif t in ("th", "td") and self.in_cell:
            value = "".join(self.cell)
            self.row.append(value.strip())
            self.in_cell = False
        elif t == "tr" and self.row:
            if self.header is None:
                self.header = self.row
            else:
                self.rows.append(self.row)

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self.cell.append(data)


def parse_html(text: str) -> tuple[list[dict[str, Any]], list[list[str]]]:
    p = _TableHTML()
    try:
        p.feed(text)
        p.close()
    except Exception as e:
        raise TableError("bad_params", f"html is not a table: {e}") from e
    if not p.header:
        raise TableError("bad_params", "html has no <table> with a header row")
    columns = normalize_columns(p.header)
    # Pad / trim body rows to the header width.
    width = len(columns)
    body: list[list[str]] = []
    for row in p.rows:
        cells = list(row[:width]) + [""] * max(0, width - len(row))
        body.append(cells)
    return columns, normalize_rows(body, columns)


def build_state(
    *,
    columns: list[Any] | None,
    rows: list[Any] | None,
    markdown: str | None,
    html_src: str | None,
    edit: Any,
    submit_label: str,
) -> dict[str, Any]:
    sources = sum(1 for x in (markdown, html_src, columns) if x is not None)
    if markdown is not None:
        if sources != 1 or rows is not None:
            raise TableError(
                "bad_params",
                "pass markdown alone, or columns+rows, or html alone",
            )
        cols, rws = parse_markdown(markdown)
    elif html_src is not None:
        if sources != 1 or rows is not None:
            raise TableError(
                "bad_params",
                "pass html alone, or columns+rows, or markdown alone",
            )
        cols, rws = parse_html(html_src)
    else:
        if columns is None or rows is None:
            raise TableError(
                "bad_params",
                "pass columns and rows, or markdown, or html",
            )
        cols = normalize_columns(columns)
        rws = normalize_rows(rows, cols)
    policy = normalize_edit(edit, cols)
    state = {
        "columns": cols,
        "rows": rws,
        "edit": policy,
        "submit_label": submit_label,
        "q": "",
        "sort": None,
    }
    n = artifacts.json_size(state)
    if n > artifacts.MAX_STATE_BYTES:
        raise TableError(
            "too_large",
            f"table state is {n} bytes; the limit is {artifacts.MAX_STATE_BYTES}",
        )
    return state


def sources(title: str, state: dict) -> dict[str, str]:
    def cell(text):
        return html.escape(text).replace("\n", "&#10;").replace("\r", "&#13;")

    client = Path(__file__).parent / "client"
    labels = "".join(f"<th>{cell(c['label'])}</th>" for c in state["columns"])
    rows = "\n".join(
        "<tr>" + "".join(f"<td>{cell(v)}</td>" for v in row) + "</tr>"
        for row in state["rows"]
    )
    config = json.dumps(
        dict(columns=state["columns"], edit=state["edit"]), ensure_ascii=False
    )
    return dict(
        md=f"""# {re.sub(r"([^\w ])", r"\\\1", title)}

<table class="tbl-data">
<thead><tr>{labels}</tr></thead>
<tbody>
{rows}</tbody>
</table>

""",
        css=(client / "css/artifact.css").read_text(),
        js=(client / "js/table-artifact.js").read_text()
        + f"\naegisTable.document({config});\n",
    )


def source_grid(binding, source):
    """Match Interactive's table.tbl-data after Markdown and HTML parsing."""
    # A literal table in a fence or raw text element isn't an interactive grid.
    from html5lib import parse
    from markdown_it import MarkdownIt

    rendered = MarkdownIt("commonmark", {"html": True}).render(source)
    doc = parse(rendered, namespaceHTMLElements=False, scripting=True)
    grids = [t for t in doc.iter("table") if "tbl-data" in t.get("class", "").split()]
    columns = binding["columns"]

    def check(ok):
        if not ok:
            raise TableError(
                "table_policy",
                f"In Source, restore one table.tbl-data with one header row and {len(columns)} cells per row, without merged cells.",
            )

    check(len(grids) == 1)
    grid = grids[0]
    check(
        len(grid.findall("thead/tr")) == 1
        and len(grid.findall("tbody")) == 1
        and grid.find("tfoot") is None
    )

    def cells(row, tag):
        items = [c for c in row if isinstance(c.tag, str)]
        check(
            len(items) == len(columns)
            and all(
                c.tag == tag and "colspan" not in c.attrib and "rowspan" not in c.attrib
                for c in items
            )
        )
        return ["".join(c.itertext()) for c in items]

    labels = cells(grid.find("thead/tr"), "th")
    check(all(label.strip() for label in labels))
    columns = [
        col | dict(label=label.strip())
        for col, label in zip(columns, labels, strict=True)
    ]
    rows = [cells(row, "td") for row in grid.findall("tbody/tr")]
    try:
        normalize_rows(rows, columns)
    except TableError as e:
        raise TableError(
            "table_policy", "Correct the initial values in Source. " + e.message
        ) from e
    return columns, rows


def validate_response(binding, response, source, *, from_source=False):
    """Check the stored policy even when the document script was replaced."""

    return _validate(
        binding, response, *source_grid(binding, source), from_source=from_source
    )


def _validate(binding, response, original, prior, *, from_source=False):
    def require(ok):
        if not ok:
            raise TableError("table_policy", "Response violates the table edit policy")

    if from_source:
        require(response is None)
        response = dict(columns=original, rows=prior)
    require(isinstance(response, dict) and set(response) == {"columns", "rows"})
    cols, rows = response["columns"], response["rows"]
    require(isinstance(cols, list) and isinstance(rows, list))
    require(cols == normalize_columns(cols))
    require(rows == normalize_rows(rows, cols))
    policy = binding["edit"] or {}
    ids = [c["id"] for c in original]
    keep = [c for c in cols if c["id"] in ids]
    require(policy.get("remove_columns") or keep == original)
    require(policy.get("add_columns") or cols == keep)
    require(keep == [c for c in original if c in keep])
    require(cols[: len(keep)] == keep)
    editable = policy.get("cells", False)
    locked = [
        (j, ids.index(c["id"]))
        for j, c in enumerate(keep)
        if editable is not True and c["id"] not in (editable or [])
    ]
    # Source edits redefine initial cell values. Interactive edits may
    # only drop existing rows in order and append new rows as permitted.
    index = 0
    for row in rows:
        while index < len(prior) and any(row[j] != prior[index][k] for j, k in locked):
            require(policy.get("remove_rows"))
            index += 1
        require(index < len(prior) or policy.get("add_rows"))
        index += 1
    require(index >= len(prior) or policy.get("remove_rows"))
    return response


def columns_as_dicts(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"id": c["id"], "label": c["label"]} for c in state["columns"]]


def rows_as_objects(state: dict[str, Any]) -> list[dict[str, Any]]:
    ids = [c["id"] for c in state["columns"]]
    return [{cid: row[i] for i, cid in enumerate(ids)} for row in state["rows"]]


def reconcile(binding, old, new, state):
    """Apply saved edits only to cells unchanged between source grids."""
    try:
        grid = source_grid(binding, new)
    except TableError:
        return None
    return reconcile_grid(binding, old, grid, state)


def reconcile_grid(binding, old, grid, state):
    if not isinstance(state, dict):
        return None
    current, after = grid
    try:
        columns, before = source_grid(binding, old)
        saved = _validate(binding, state.get("response"), columns, before)
    except TableError:
        return None

    labels = {c["id"]: c for c in current}
    cols = [labels.get(c["id"], c) for c in saved["columns"]]
    rows = saved["rows"]
    if before != after:
        ids = [c["id"] for c in columns]
        policy = binding["edit"] or {}
        editable = policy.get("cells", False)
        # Locked cells identify a row even when the source has reordered it.
        # With all cells editable, use the first source field as the key.
        locked = [
            i
            for i, cid in enumerate(ids)
            if editable is not True and cid not in (editable or [])
        ]
        key = locked or [0]

        def unique(rows, fields):
            keys = [tuple(row[i] for i in fields) for row in rows]
            counts = Counter(keys)
            return counts, {
                k: row
                for k, row in zip(keys, rows, strict=True)
                if counts[k] == 1 and any(k)
            }

        positions = [ids.index(c["id"]) if c["id"] in ids else None for c in cols]
        old_keys, old_rows = unique(before, key)
        new_keys, new_rows = unique(after, key)
        removed = set()
        added = []
        # Without row removal the original rows retain their positions in
        # the saved response, even if a key was edited or hidden.
        if not policy.get("remove_rows") or (
            len(rows) == len(before) and not policy.get("add_rows")
        ):
            saved_rows = {
                tuple(base[i] for i in key): row
                for base, row in zip(before, rows, strict=False)
            }
            if policy.get("add_rows"):
                added = rows[len(before) :]
        elif locked and all(i in positions for i in key):
            saved_keys, saved_rows = unique(rows, [positions.index(i) for i in key])
            # A duplicate key is ambiguous, not evidence of deletion.
            removed = old_rows.keys() - saved_keys.keys()
            if policy.get("add_rows"):
                added = [
                    row
                    for k, row in saved_rows.items()
                    if k not in old_keys and k not in new_keys
                ]
        else:
            saved_rows = {}
        merged = []
        for row in after:
            k = tuple(row[i] for i in key)
            if k in removed and k in new_rows and old_rows[k] == row:
                continue
            cells = [row[i] if i is not None else "" for i in positions]
            if k in old_rows and k in new_rows and k in saved_rows:
                for j, pos in enumerate(positions):
                    if pos is None or old_rows[k][pos] == row[pos]:
                        cells[j] = saved_rows[k][j]
            merged.append(cells)
        rows = merged + added
    response = dict(columns=cols, rows=rows)
    try:
        _validate(binding, response, current, after)
    except TableError:
        return None
    result = state | dict(response=response)
    if artifacts.json_size(result) > artifacts.MAX_STATE_BYTES:
        return None
    return result
