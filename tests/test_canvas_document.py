"""Durable scoped mutations, conflict reports and person send boundaries."""

import pytest

from aegis import canvas
from aegis.ops import OpError


def test_disjoint_operations_rebase_and_duplicate_retry_is_inert(tmp_path):
    path = tmp_path / "doc.json"
    canvas.initialize(path, "Alpha and omega", {})
    left = canvas.Edit(kind="text", block="intro", start=0, end=5, text="First word")
    right = canvas.Edit(kind="text", block="intro", start=10, end=15, text="last")
    canvas.apply(path, 0, "person-1", "person", left)
    result = canvas.apply(path, 0, "agent-1", "agent", right)
    assert result["blocks"][0]["text"] == "First word and last"
    assert result["revision"] == 2
    assert canvas.apply(path, 0, "person-1", "person", left) == result
    with pytest.raises(OpError, match="canvas_conflict") as raised:
        canvas.apply(path, 0, "agent-2", "agent", left)
    assert raised.value.data["revision"] == 2
    assert canvas.load(path)["blocks"][0]["text"] == "First word and last"


def test_send_boundary_excludes_agent_changes_and_intermediate_state(tmp_path):
    path = tmp_path / "doc.json"
    canvas.initialize(path, "", {"filter": 0})
    for index, value in enumerate((1, 2, 3)):
        canvas.apply(
            path,
            index,
            f"op-{index}",
            "agent" if value == 3 else "person",
            canvas.Edit(kind="state", block="component", value={"filter": value}),
        )
    (edit,) = canvas.human_changes(canvas.load(path), 3)
    assert edit["before"] == 0
    assert edit["value"] == 2
    (edit,) = canvas.human_changes(canvas.load(path), 1)
    assert edit["value"] == 1


def test_revision_snapshot_and_person_priority(tmp_path):
    path = tmp_path / "doc.json"
    canvas.initialize(path, "Keep this", {})
    canvas.apply(
        path,
        0,
        "agent",
        "agent",
        canvas.Edit(kind="text", block="intro", start=5, end=9, text="the old text"),
    )
    final = canvas.apply(
        path,
        0,
        "person",
        "person",
        canvas.Edit(kind="text", block="intro", start=5, end=9, text="my text"),
    )
    assert final["blocks"][0]["text"] == "Keep my text"
    assert final["operations"][-1]["overwrites"] == [1]
    old = canvas.snapshot(canvas.load(path), through=1)
    assert old["blocks"][0]["text"] == "Keep the old text"
    assert old["revision"] == 1


def test_html_import_preserves_links_and_inline_formatting(tmp_path):
    path = tmp_path / "doc.json"
    canvas.initialize(
        path,
        "",
        None,
        '<p id="caption">Read <a href="https://example.com">the <em>draft</em></a>.</p>',
    )
    caption = canvas.load(path)["blocks"][1]
    assert caption["target"] == "caption"
    assert caption["original"] == "Read the draft."
    assert caption["text"] == "Read [the *draft*](https://example.com)."
