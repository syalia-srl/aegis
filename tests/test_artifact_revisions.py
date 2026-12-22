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


async def test_receipt_rejects_different_content(world):  # noqa: F811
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

    receipt = await send()
    assert receipt["accepted"] and await send() == receipt
    for changes in (dict(revision=2), dict(version=1), dict(attachments=["else"])):
        with pytest.raises(OpError) as err:
            await send(**changes)
        assert err.value.code == "nonce_conflict"
