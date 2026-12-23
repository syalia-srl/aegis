"""Pure table.send helpers: parse, edit policy, state size, page HTML."""

import pytest

from aegis import tables
from aegis.tables import TableError


def test_normalize_columns_and_rows():
    cols = tables.normalize_columns(["Name", {"id": "age", "label": "Age"}])
    assert cols == [
        {"id": "name", "label": "Name"},
        {"id": "age", "label": "Age"},
    ]
    rows = tables.normalize_rows([["Ada", 36], {"name": "Grace", "age": "40"}], cols)
    assert rows == [["Ada", "36"], ["Grace", "40"]]


def test_parse_markdown_and_html():
    md = """\
| A | B |
| --- | --- |
| 1 | 2 |
| 3 | 4 |
"""
    cols, rows = tables.parse_markdown(md)
    assert [c["label"] for c in cols] == ["A", "B"]
    assert rows == [["1", "2"], ["3", "4"]]

    html = "<table><tr><th>X</th><th>Y</th></tr><tr><td>a</td><td>b</td></tr></table>"
    cols, rows = tables.parse_html(html)
    assert [c["label"] for c in cols] == ["X", "Y"] and rows == [["a", "b"]]


def test_edit_policy_and_view_only():
    cols = tables.normalize_columns(["a", "b"])
    assert tables.normalize_edit(None, cols) is None
    assert tables.normalize_edit(False, cols) is None
    assert tables.normalize_edit(True, cols) == {
        "cells": True,
        "add_rows": False,
        "remove_rows": False,
        "add_columns": False,
        "remove_columns": False,
    }
    pol = tables.normalize_edit(
        {"cells": ["a"], "add_rows": True, "remove_rows": True}, cols
    )
    assert pol["cells"] == ["a"] and pol["add_rows"] and pol["remove_rows"]
    with pytest.raises(TableError, match="unknown column"):
        tables.normalize_edit({"cells": ["z"]}, cols)
    with pytest.raises(TableError, match="enables nothing"):
        tables.normalize_edit({"cells": False}, cols)


def test_build_state_sources_are_exclusive():
    state = tables.build_state(
        columns=["n"],
        rows=[["1"]],
        markdown=None,
        html_src=None,
        edit=None,
        submit_label="Done",
    )
    assert state["columns"][0]["id"] == "n" and state["edit"] is None
    with pytest.raises(TableError, match="alone"):
        tables.build_state(
            columns=["n"],
            rows=[["1"]],
            markdown="| n |\n|---|\n| 1 |",
            html_src=None,
            edit=None,
            submit_label="Done",
        )


def test_sources_and_binding():
    state = tables.build_state(
        columns=["Code", {"id": "qty", "input": "number"}],
        rows=[[" <x> ", 2]],
        edit={"cells": ["qty"]},
        markdown=None,
        html_src=None,
        submit_label="Done",
    )
    files = tables.sources("Scores", state)
    assert "<td> &lt;x&gt; </td>" in files["md"]
    assert "aegis.state(" in files["js"] and ".tbl-cell" in files["css"]
    for row in [[" <x> ", "4"], ["Z", "4"], [" <x> ", "bad"]]:
        response = dict(columns=state["columns"], rows=[row])
        if row == [" <x> ", "4"]:
            tables.validate_response(state, response, files["md"])
        else:
            with pytest.raises(TableError):
                tables.validate_response(state, response, files["md"])


def test_too_many_rows_refused():
    with pytest.raises(TableError, match="2000"):
        tables.normalize_rows([["x"]] * 2001, tables.normalize_columns(["a"]))


def test_typed_columns_keep_their_input_and_options():
    cols = tables.normalize_columns(
        [
            {"id": "model", "label": "Model", "input": "select", "options": ["a", "b"]},
            {"id": "score", "label": "Score", "input": "number"},
            "Notes",
        ]
    )
    assert cols[0] == {
        "id": "model",
        "label": "Model",
        "input": "select",
        "options": ["a", "b"],
    }
    assert cols[1] == {"id": "score", "label": "Score", "input": "number"}
    assert cols[2] == {"id": "notes", "label": "Notes"}  # plain text stays bare


@pytest.mark.parametrize(
    "col",
    [
        {"label": "x", "input": "date"},
        {"label": "x", "input": "select"},
        {"label": "x", "input": "select", "options": []},
        {"label": "x", "input": "select", "options": ["a", "a"]},
        {"label": "x", "input": "select", "options": ["a\nb"]},
        {"label": "x", "input": "text", "options": ["a"]},
    ],
)
def test_bad_input_specs_refused(col):
    with pytest.raises(TableError) as e:
        tables.normalize_columns([col])
    assert e.value.code == "bad_params"


def test_initial_cells_must_fit_their_input():
    cols = tables.normalize_columns(
        [
            {"label": "Model", "input": "select", "options": ["flash", "pro"]},
            {"label": "Score", "input": "number"},
        ]
    )
    assert tables.normalize_rows([["pro", "12.5"], ["", ""]], cols) == [
        ["pro", "12.5"],
        ["", ""],
    ]
    for bad in (["mini", "1"], ["pro", "twelve"], ["pro", "1,5"]):
        with pytest.raises(TableError) as e:
            tables.normalize_rows([bad], cols)
        assert e.value.code == "bad_params"


def test_build_state_carries_inputs_into_the_state():
    st = tables.build_state(
        columns=[{"label": "Model", "input": "select", "options": ["flash", "pro"]}],
        rows=[["pro"]],
        markdown=None,
        html_src=None,
        edit={"cells": False, "add_rows": True},
        submit_label="Done",
    )
    assert st["columns"][0]["options"] == ["flash", "pro"]
    assert st["edit"]["add_rows"] is True


def test_grid_binding_uses_only_the_rendered_grid():
    binding = tables.build_state(
        columns=["Product", dict(id="qty", label="Quantity", input="number")],
        rows=[["Tea", 2]],
        edit=dict(cells=["qty"]),
        markdown=None,
        html_src=None,
        submit_label="Done",
    )
    md = tables.sources("Cafe", binding)["md"]
    current = md.replace("Quantity", "Units").replace(">2<", ">3<")
    source = f"~~~html\n{md}~~~\n\n{current}"
    expected = dict(
        columns=[
            dict(id="product", label="Product"),
            dict(id="qty", label="Units", input="number"),
        ],
        rows=[["Tea", "3"]],
    )
    tables.validate_response(binding, expected, source)
    for wrong in [
        None,
        {},
        expected | dict(rows=[["Coffee", "4"]]),
        expected | dict(rows=[["Tea", "bad"]]),
        expected | dict(columns=binding["columns"]),
        expected | dict(rows=[["Tea"]]),
    ]:
        with pytest.raises(TableError):
            tables.validate_response(binding, wrong, source)
    for invalid in [
        md + md,
        f"```html\n{md}```",
        md.replace("<th>Quantity</th>", ""),
        md.replace("<td>2</td>", ""),
        md.replace("<td>2", "<td colspan='2'>2"),
        md.replace(">2<", ">bad<"),
    ]:
        with pytest.raises(TableError, match="Source"):
            tables.validate_response(
                binding, dict(columns=binding["columns"], rows=binding["rows"]), invalid
            )


def test_reconcile_by_locked_key_and_column_id():
    binding = tables.build_state(
        columns=["Product", "Cost", "Quantity", "Note"],
        rows=[["Tea", "1", "2", ""], ["Coffee", "4", "8", ""]],
        edit=dict(cells=["cost", "quantity", "note"], remove_columns=True),
        markdown=None,
        html_src=None,
        submit_label="Done",
    )
    old = tables.sources("Cafe", binding)["md"]
    state = dict(
        response=dict(
            columns=[binding["columns"][i] for i in [0, 2, 3]],
            rows=[["Tea", "7", "hot"], ["Coffee", "9", "iced"]],
        ),
        view=dict(q="Tea", sort=dict(id="quantity", dir=1)),
    )
    renamed = old.replace("Quantity", "Units")
    assert (
        tables.reconcile(binding, old, renamed, state)["response"]["rows"]
        == state["response"]["rows"]
    )
    new = renamed.replace(">2<", ">3<")
    tea, coffee = [
        line.split("</tr>")[0] for line in new.splitlines() if line.startswith("<tr>")
    ]
    new = new.replace(tea + "</tr>\n" + coffee, coffee + "</tr>\n" + tea)
    result = tables.reconcile(binding, old, new, state)
    assert result["view"] == state["view"]
    assert result["response"]["columns"][1] == dict(id="quantity", label="Units")
    assert result["response"]["rows"] == [["Coffee", "9", "iced"], ["Tea", "3", "hot"]]
    tables.validate_response(binding, result["response"], new)
    for replacement in ["Tea", "Juice"]:
        changed = old.replace("Coffee", replacement)
        rows = tables.reconcile(binding, old, changed, state)["response"]["rows"]
        assert rows[1] == [replacement, "8", ""]
        if replacement == "Tea":
            assert rows[0] == ["Tea", "2", ""]
    assert tables.reconcile(binding, old, old[: old.index("<tbody>")], state) is None


@pytest.mark.parametrize(
    "saved,expected",
    [
        (
            [["Tea", "2"], ["Coffee", "9"], ["Juice", "1"]],
            [["Tea", "3"], ["Coffee", "9"], ["Juice", "1"]],
        ),
        ([["Tea", "2"]], [["Tea", "3"]]),
        ([["Tea", "2"], ["Juice", "1"]], [["Tea", "3"], ["Juice", "1"]]),
        (
            [["Tea", "2"], ["Coffee", "9"], ["Coffee", "1"]],
            [["Tea", "3"], ["Coffee", "8"]],
        ),
    ],
)
def test_reconcile_row_edits(saved, expected):
    binding = tables.build_state(
        columns=["Product", "Quantity"],
        rows=[["Tea", 2], ["Coffee", 8]],
        edit=dict(cells=["quantity"], add_rows=True, remove_rows=True),
        markdown=None,
        html_src=None,
        submit_label="Done",
    )
    old = tables.sources("Cafe", binding)["md"]
    new = old.replace(">2<", ">3<")
    state = dict(response=dict(columns=binding["columns"], rows=saved))
    result = tables.reconcile(binding, old, new, state)
    assert result["response"]["rows"] == expected
    tables.validate_response(binding, result["response"], new)
    binding["edit"].update(add_rows=False, remove_rows=False)
    assert tables.reconcile(binding, old, new, state) is None
