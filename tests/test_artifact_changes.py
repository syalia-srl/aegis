"""Only the difference to the previous accepted message enters the prompt."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from aegis import markdown_artifacts as md, tables


@pytest.fixture
def document(tmp_path):
    session = SimpleNamespace(state_root=tmp_path, log_id="test")
    card = SimpleNamespace(id="card", title="Cafe", state=None, status="live")
    grid = tables.build_state(
        columns=["Product", "Qty"],
        rows=[["Tea", 2], ["Coffee", 8]],
        edit=dict(cells=["qty"]),
        markdown=None,
        html_src=None,
        submit_label="Done",
    )
    files = tables.sources("Cafe", grid)
    md.publish(session, card, 0, files, table=grid)
    return session, card, files, grid


def send(session, card, revision, version, *, accept=True, nonce=None):
    p = md.Send(
        log_id=session.log_id,
        artifact_id=card.id,
        nonce=nonce or str(uuid4()),
        revision=revision,
        version=version,
        attachments=[],
    )
    receipt = md.reserve(session, card, p)
    if accept:
        with md.receipts(session) as store:
            md.accept(store, p.nonce)
    return receipt


def test_prose_only(document):
    session, card, files, grid = document
    new = files["md"].replace("Cafe", "Cafe today") + "here"
    md.publish(session, card, 1, files | dict(md=new))
    result = send(session, card, 2, 0)
    prompt = result["text"]
    assert " today" in prompt and "here" in prompt
    assert "Coffee" not in prompt and "Qty" not in prompt and "Response" not in prompt
    assert "artifact_read" not in prompt and "artifact.md" in prompt
    assert result["response"]["rows"] == grid["rows"]
    assert "No changes" in send(session, card, 2, 0)["text"]


def test_same_revision_retries_and_view(document):
    session, card, _, grid = document

    def answer(a, b, **kw):
        response = dict(columns=grid["columns"], rows=[["Tea", a], ["Coffee", b]])
        with md.database(md.path_for(session, card)) as db:
            v = md.record(db, 1, dict(response=response, view="Private filter"))[
                "version"
            ]
        return send(session, card, 1, v, **kw)

    first = answer("4", "8")
    assert '"4"' in first["text"] and "Coffee" not in first["text"]
    pending = answer("4", "6", accept=False)
    assert '"6"' in pending["text"] and '"4"' not in pending["text"]
    next_send = answer("4", "6")
    assert '"6"' in next_send["text"] and "Private filter" not in next_send["text"]
    assert send(session, card, 1, 2, accept=False, nonce=pending["nonce"]) == pending
    assert "No changes" in answer("4", "6")["text"]


def test_long_document(document):
    session, card, files, _ = document
    text = "untouched " * 12000
    md.publish(session, card, 1, files | dict(md=files["md"] + text))
    first = send(session, card, 2, 0)["text"]
    assert len(first.encode()) < 5000 and "artifact_read" in first
    md.publish(session, card, 2, files | dict(md=files["md"] + text + "!"))
    prompt = send(session, card, 3, 0)["text"]
    assert "!" in prompt and "untouched" not in prompt and len(prompt) < 300


def test_nested_answers_and_removals():
    from aegis.artifact_changes import answers

    before = dict(stable="unchanged", nested={"keep": 42, "remove": 0}, items=[1, 2, 3])
    after = dict(stable="unchanged", nested={"keep": 42, "new": None}, items=[1, 3])
    assert list(answers(before, after)) == [
        dict(path=("nested", "remove"), remove=True),
        dict(path=("nested", "new"), value=None),
        dict(path=("items",), splice=[1, 1, []]),
    ]
    assert list(answers(True, 1)) == [dict(path=(), value=1)]
    assert list(answers("a" * 500, "a" * 250 + "!" + "a" * 250)) == [
        dict(path=(), edits=[[250, 0, "!"]])
    ]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("abc\r\n☕\n", "ab\r\n☕ here\n"),
        ("x" * 80000, "x" * 40000 + "Y" + "x" * 39999),
        ("a\nb\nc\nd\n", "a\nC\nd\n"),
        ("# Title\n\nBody\n", "# New title\n\nBody\nNote"),
        ("", "Hello"),
        ("Deleted", ""),
    ],
)
def test_exact_edits(old, new):
    from aegis.artifact_changes import edits

    for start, count, value in reversed(list(edits(old, new))):
        old = old[:start] + value + old[start + count :]
    assert old == new


def test_distant_edits_in_a_long_line():
    from aegis.artifact_changes import edits

    body = "word " * 20000
    changed = body[:50] + "A" + body[50:-50] + "B" + body[-50:]
    assert list(edits(body, changed)) == [[50, 0, "A"], [len(body) - 50, 0, "B"]]


def test_repeated_rows_do_not_expand_a_deletion():
    from aegis.artifact_changes import answers

    rows = [["Tea", "2"]] * 1500
    delta = list(answers(rows, rows[:100] + [["Coffee", "3"]] + rows[1001:]))
    assert len(delta) == 1
    assert delta[0]["splice"][2] == [["Coffee", "3"]]


def test_last_accepted_not_last_reserved(document):
    session, card, files, _ = document
    pending = send(session, card, 1, 0, accept=False)
    md.publish(session, card, 1, files | dict(css="p{color: red}"))
    send(session, card, 2, 0)
    send(session, card, 1, 0, nonce=pending["nonce"])
    assert "artifact.css" in send(session, card, 2, 0)["text"]


def test_only_changed_cells_in_repeated_rows():
    from aegis.artifact_changes import answers

    rows = [["Tea", "2"]] * 1500
    changed = rows.copy()
    changed[12] = ["Tea", "3"]
    changed[1300] = ["Tea", "4"]
    assert list(answers(rows, changed)) == [
        dict(path=(12, 1), value="3"),
        dict(path=(1300, 1), value="4"),
    ]


def test_shifted_grid_does_not_repeat_surviving_rows():
    from aegis.artifact_changes import answers

    rows = [[f"Product {i}", str(i)] for i in range(1000)]
    changes = list(answers(rows, rows[1:] + [["New", "5"]]))
    assert changes == [
        dict(path=(), splice=[0, 1, []]),
        dict(path=(), splice=[1000, 0, [["New", "5"]]]),
    ]


def test_repeated_body_skips_unbounded_half_match(monkeypatch):
    from aegis.artifact_changes import edits, diff_match_patch

    # The default half-match search ignores the deadline and runs for
    # seconds on this input. Check the algorithm choice, not wall time.
    original = diff_match_patch.diff_halfMatch

    def check(self, *args):
        assert self.Diff_Timeout <= 0
        return original(self, *args)

    monkeypatch.setattr(diff_match_patch, "diff_halfMatch", check)
    body = "word " * 20000
    assert list(edits("A" + body + "B", "C" + body + "D")) == [
        [0, 1, "C"],
        [len(body) + 1, 1, "D"],
    ]


def test_simultaneous_reservations(document):
    from concurrent.futures import ThreadPoolExecutor

    session, card, _, _ = document
    nonce = str(uuid4())

    def reserve(_):
        return send(session, card, 1, 0, nonce=nonce, accept=False)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(reserve, range(4)))
    assert results == [results[0]] * 4


def test_grid_uses_column_ids_and_original_row_numbers():
    from aegis.artifact_changes import grid_answers

    product, qty, note = [dict(id=key, label=key) for key in ("product", "qty", "note")]
    original = dict(
        columns=[qty, product], rows=[["1", "Tea"], ["2", "Coffee"], ["3", "Juice"]]
    )
    other = dict(columns=[product, note], rows=[["Tea", "hot"], ["Juice", ""]])
    assert list(grid_answers(original, other, dict(cells=True, remove_rows=True))) == [
        dict(path=("columns",), splice=[0, 1, []]),
        dict(path=("columns",), splice=[2, 0, [note]]),
        dict(path=("rows",), splice=[1, 1, []]),
        dict(path=("rows", 0, 1), value="hot"),
    ]
    edited = dict(columns=[qty, product], rows=[["4", "Coffee"], ["3", "Juice"]])
    assert list(grid_answers(original, edited, dict(cells=True, remove_rows=True))) == [
        dict(path=("rows",), splice=[0, 1, []]),
        dict(path=("rows", 1, 0), value="4"),
    ]


@pytest.mark.parametrize("editable", [True, ["qty"]])
def test_row_alignment_uses_all_surviving_cells(editable):
    from aegis.artifact_changes import grid_answers

    columns = [dict(id="qty"), dict(id="name")]
    policy = dict(add_rows=True, remove_rows=True, cells=editable)
    old = dict(columns=columns, rows=[["2", "Tea"], ["8", "Coffee"], ["5", "Milk"]])
    swap = dict(columns=columns, rows=[["8", "Tea"], ["5", "Coffee"], ["2", "Milk"]])
    assert list(grid_answers(old, swap, policy)) == [
        dict(path=("rows", i, 0), value=value)
        for i, value in enumerate(["8", "5", "2"])
    ]
    shifted = dict(
        columns=columns, rows=[["8", "Coffee"], ["5", "Milk"], ["2", "Juice"]]
    )
    assert list(grid_answers(old, shifted, policy)) == [
        dict(path=("rows",), splice=[0, 1, []]),
        dict(path=("rows",), splice=[3, 0, [["2", "Juice"]]]),
    ]


def test_replaced_source_rows_with_other_cell_edits():
    from aegis.artifact_changes import grid_answers

    columns = [dict(id="qty"), dict(id="name")]
    old = dict(columns=columns, rows=[["2", "Tea"], ["8", "Coffee"], ["5", "Milk"]])
    new = dict(columns=columns, rows=[["3", "Coffee"], ["6", "Milk"], ["2", "Juice"]])
    assert list(grid_answers(old, new, None)) == [
        dict(path=("rows",), splice=[0, 1, []]),
        dict(path=("rows",), splice=[3, 0, [["2", "Juice"]]]),
        dict(path=("rows", 1, 0), value="3"),
        dict(path=("rows", 2, 0), value="6"),
    ]
