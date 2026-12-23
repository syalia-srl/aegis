from pathlib import Path

import pytest

from aegis.ops import Caller
from .test_agents import mcp, turn
from .test_artifacts_e2e import arts, ok, world  # noqa: F401


async def test_two_writers_and_history(world):  # noqa: F811
    a = await world.spawn()
    draft = ok(await turn(a, mcp("artifact_create", title="Report", format="markdown")))
    aid = draft["id"]
    paths = {k: Path(v) for k, v in draft["paths"].items()}
    assert draft["revision"] == 0 and all(p.is_absolute() for p in paths.values())
    paths["md"].write_bytes(b"# Report\r\n")
    assert ok(await turn(a, mcp("artifact_send", id=aid, revision=0))) == dict(
        id=aid, revision=1
    )
    paths["css"].write_text("p{}")
    ref = dict(log_id=a.log_id, artifact_id=aid)
    saved = await world.app.registry.call(
        "markdown.save",
        dict(**ref, revision=1, md="# Results", js="", css=""),
        Caller("user"),
    )
    assert saved["revision"] == 2
    assert ok(await turn(a, mcp("artifact_update", id=aid, revision=1))) == dict(
        error="conflict", base=1, current=2
    )
    latest = ok(await turn(a, mcp("artifact_read", id=aid)))
    assert latest["md"] == "# Results" and paths["md"].read_bytes() == b"# Report\r\n"
    paths["md"].write_text(latest["md"])
    assert ok(await turn(a, mcp("artifact_update", id=aid, revision=2))) == dict(
        id=aid, revision=3
    )
    assert len(arts(a)) == 1
    assert ok(await turn(a, mcp("artifact_read", id=aid)))["css"] == "p{}"
    assert "no_artifact" in await turn(
        await world.spawn(), mcp("artifact_read", id=aid)
    )
    await turn(a, mcp("artifact_close", id=aid))
    old = ok(await turn(a, mcp("artifact_read", id=aid, revision=1)))
    assert old == dict(
        id=aid,
        revision=1,
        title="Report",
        closed=True,
        md="# Report\r\n",
        css="",
        js="",
    )
    assert "not_live" in await turn(a, mcp("artifact_update", id=aid, revision=3))


def test_unpublished_write_is_invisible(tmp_path):
    from aegis.markdown_artifacts import database

    path = tmp_path / "doc.db"
    with database(path) as db:
        db.execute("INSERT INTO sources VALUES (1, 'a', '', '', 'agent')")
    with pytest.raises(OSError), database(path) as db:
        db.execute("INSERT INTO sources VALUES (2, 'b', 'c', 'd', 'person')")
        with database(path) as reader:
            assert reader.execute("SELECT md FROM sources").fetchall() == [("a",)]
        raise OSError("failed before commit")
    with database(path) as db:
        assert db.execute("SELECT md FROM sources").fetchall() == [("a",)]


async def test_receipt_rejects_different_content(world, monkeypatch):  # noqa: F811
    from uuid import uuid4
    from aegis.ops import OpError

    a = await world.spawn()
    draft = ok(await turn(a, mcp("artifact_create", title="Test", format="markdown")))
    aid = draft["id"]
    ok(await turn(a, mcp("artifact_send", id=aid, revision=0)))
    params = dict(
        log_id=a.log_id,
        artifact_id=aid,
        revision=1,
        version=0,
        nonce=str(uuid4()),
        attachments=[],
    )

    async def send(**changes):
        return await world.app.registry.call(
            "markdown.send", params | changes, Caller("user")
        )

    from threading import get_ident
    from aegis import markdown_artifacts

    event_thread = get_ident()
    original = markdown_artifacts.freeze

    def freeze(*args):
        assert get_ident() != event_thread
        return original(*args)

    monkeypatch.setattr(markdown_artifacts, "freeze", freeze)
    receipt = await send()
    assert receipt["accepted"] and await send() == receipt
    for changes in (dict(revision=2), dict(version=1), dict(attachments=["else"])):
        with pytest.raises(OpError) as err:
            await send(**changes)
        assert err.value.code == "nonce_conflict"


@pytest.mark.parametrize(
    "html", ["<input>", "<div><input></div>", "<label>Qty<input></label>"]
)
def test_prose_after_controls(html):
    from aegis.markdown_artifacts import compatible

    old = dict(md=html, js="program")
    for prose in ("\nNotes", "\n\nExtra notes.", "\n\nMore\n\nText"):
        assert compatible(old, old | dict(md=html + prose))
    for changed in (
        "<textarea>",
        "<input id=x>",
        "<label>Price<input></label>",
        "<input",
    ):
        assert not compatible(old, old | dict(md=changed))


def test_review_does_not_restore_an_answer_to_a_replaced_field(tmp_path):
    from types import SimpleNamespace
    from aegis.markdown_artifacts import database, current_interaction, freeze
    from aegis.ops import OpError

    a = SimpleNamespace(id="card", title="Test", status="live")
    with database(tmp_path / "card.db") as db:
        for i, name in enumerate(("price", "qty", "price"), 1):
            db.execute(
                "INSERT INTO sources VALUES (?,?, '', '', 'agent')",
                (i, f'<input id="{name}">'),
            )
            db.execute(
                "INSERT INTO interactions VALUES (?,?,?,?)",
                (i, i, '{"response":{"price":9}}', i > 1),
            )
        saved = current_interaction(db, a)
        assert saved == dict(state=None, version=4, review=False)
        assert current_interaction(db, a) == saved
        with pytest.raises(OpError, match="confirmed"):
            freeze(db, a, SimpleNamespace(revision=3, version=3), 1)


@pytest.mark.parametrize("change_script", [False, True])
def test_table_repair_history(tmp_path, change_script):
    from types import SimpleNamespace
    from aegis import tables
    from aegis.markdown_artifacts import database, path_for, publish

    session = SimpleNamespace(state_root=tmp_path, log_id="test")
    table = tables.build_state(
        columns=["Product", dict(label="Quantity", input="number")],
        rows=[["Tea", 2], ["Coffee", 8]],
        edit=dict(cells=["quantity"]),
        markdown=None,
        html_src=None,
        submit_label="Done",
    )
    files = tables.sources("Cafe", table)
    original = dict(
        response=dict(columns=table["columns"], rows=[["Tea", "6"], ["Coffee", "9"]]),
        view=dict(q="e"),
    )
    card = SimpleNamespace(id="card", title="Cafe", state=original, status="live")
    publish(session, card, 0, files, table=table)
    path = path_for(session, card)
    with database(path) as db:
        history = db.execute("SELECT * FROM interactions").fetchall()
    partial = files | dict(md=files["md"].replace("<td>2</td>", ""))
    assert publish(session, card, 1, partial)["state"] is None
    invalid = files | dict(md=files["md"].replace(">2<", ">-<"))
    if change_script:
        invalid["js"] += "// changed"
    assert publish(session, card, 2, invalid)["state"] is None
    repaired = files | dict(md=files["md"].replace(">2<", ">3<"))
    result = publish(session, card, 3, repaired)["state"]
    if change_script:
        assert result is None
    else:
        assert result["view"] == original["view"]
        assert result["response"]["rows"] == [["Tea", "3"], ["Coffee", "9"]]
        assert publish(session, card, 4, files)["state"]["response"]["rows"] == [
            ["Tea", "2"],
            ["Coffee", "9"],
        ]
    with database(path) as db:
        assert (
            db.execute("SELECT * FROM interactions WHERE revision=1").fetchall()
            == history
        )
