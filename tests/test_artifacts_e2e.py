"""Artifacts end to end: the fake claude calls the real tools over /mcp, and
the person's side is called through the registry as the browser would."""

import json
from pathlib import Path

import httpx
import pytest

from aegis import artifacts, dictation, files
from aegis.ops import Caller, OpError

from .conftest import until
from .test_agents import CONFIG, World, inbox, mcp, turn


@pytest.fixture
async def world(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await World(tmp_path, fake_claude).start()
    yield w
    await w.stop()


def ok(said: str) -> dict:
    assert said.startswith("mcp ok: "), said
    return json.loads(said.removeprefix("mcp ok: "))


def arts(s):
    return [e for e in s.entries() if e["kind"] == "artifact"]


PAGE = (
    '<script src="/static/js/artifact.js"></script><button id="b">B</button>'
    '<script>aegis.ready(() => { b.onclick = () => aegis.submit({p: "b"}, "Picked B"); });</script>'
)


def old_draft(session, title="T", caption=None, state=None):
    a = session.artifacts.create(title, caption, state)
    path = artifacts.draft_path(session.drafts, a.id)
    return dict(id=a.id, path=str(path), html=path.read_text())


async def test_historical_send_read_update_close(world, tmp_path):
    a = await world.spawn()
    made = old_draft(a, "Pick", "Pick one", {"n": 0})
    assert made["id"].startswith("art-") and made["html"] == artifacts.skeleton("Pick")
    path = tmp_path / ".aegis" / "state" / "artifacts" / made["id"] / "index.html"
    assert made["path"] == str(path) and path.read_text() == made["html"]
    assert arts(a) == []  # a draft is not in the transcript

    path.write_text(PAGE)
    sent = ok(await turn(a, mcp("artifact_send", id=made["id"])))
    assert (
        sent["started"] is None
        and sent["watching"] is False
        and sent["url"].startswith("/files/")
    )  # nobody is watching
    (e,) = arts(a)
    assert (
        e["status"] == "live"
        and e["md"] == "Pick one"
        and e["detail"]["state"] == {"n": 0}
    )
    async with httpx.AsyncClient() as c:
        r = await c.get(world.base + sent["url"])
    # The preview carries the pointing script (#479); the page is the agent's.
    assert b"/static/js/canvas-page.js" in r.content
    assert r.headers["content-security-policy"] == "sandbox allow-scripts"

    got = ok(await turn(a, mcp("artifact_read", id=made["id"])))
    assert got["canvas"]["revision"] == 0 and got["state"] == {"n": 0}
    assert got["status"] == "live"
    upd = ok(
        await turn(a, mcp("artifact_update", id=made["id"], state={"n": 2}, revision=0))
    )
    assert upd["revision"] == 1 and upd["state"] == {"n": 2}
    ok(await turn(a, mcp("artifact_update", id=made["id"], caption="now")))
    assert arts(a)[0]["md"] == "now"

    path.write_text(PAGE.replace("B</button>", "C</button>"))
    re = ok(await turn(a, mcp("artifact_update", id=made["id"], resend=True)))
    assert re["url"] != sent["url"] and arts(a)[0]["detail"]["url"] == re["url"]
    got = ok(await turn(a, mcp("artifact_read", id=made["id"])))
    assert got["state"] == {"n": 2}

    assert (
        await turn(a, mcp("artifact_close", id=made["id"], label="never mind"))
        == "mcp ok: closed"
    )
    assert (
        arts(a)[0]["status"] == "closed"
        and arts(a)[0]["detail"]["label"] == "never mind"
    )
    said = await turn(a, mcp("artifact_update", id=made["id"], state={}))
    assert said.startswith("mcp error: not_live")


@pytest.mark.parametrize("resend", [False, True])
async def test_canvas_send_checks_theme_tokens(world, resend):
    session = await world.spawn()
    made = old_draft(session, "Theme")
    path = Path(made["path"])
    aid = made["id"]
    compliant = f'<link rel="stylesheet" href="{artifacts.STYLE_HREF}"><p>Body</p>'
    path.write_text(compliant)
    operation = mcp("artifact_send", id=aid)
    if resend:
        first = ok(await turn(session, operation))
        operation = mcp("artifact_update", id=aid, resend=True)

    path.write_text(compliant + "<style>:root { --ink: red }</style>")
    result = await turn(session, operation)
    assert result.startswith("mcp error: theme_tokens"), result
    if resend:
        assert arts(session)[0]["detail"]["url"] == first["url"]
    else:
        assert arts(session) == []

    path.write_text(compliant)
    ok(await turn(session, operation))


async def test_plain_html_is_imported_even_without_widget_integration(world, tmp_path):
    a = await world.spawn()
    made = old_draft(a)
    Path(made["path"]).write_text('<h1 id="title">Title</h1><p>Body</p>')
    ok(await turn(a, mcp("artifact_send", id=made["id"])))
    got = ok(await turn(a, mcp("artifact_read", id=made["id"])))
    assert [
        (b["target"], b["text"]) for b in got["canvas"]["blocks"] if "target" in b
    ] == [("title", "Title"), ("@1", "Body")]


async def test_a_failed_probe_deletes_the_snapshot_and_lands_nothing(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(artifacts, "PROBE_TIMEOUT_S", 2.0)
    a = await world.spawn()
    made = old_draft(a)
    (
        tmp_path / ".aegis" / "state" / "artifacts" / made["id"] / "index.html"
    ).write_text(PAGE)
    probes = []
    original = world.app.channels.publish

    def publish(channel, ops):
        probes.extend(op["probe"] for op in ops if "probe" in op)
        original(channel, ops)

    world.app.channels.publish = publish
    # A subscriber, as a browser with the tab open would be.
    world.app.channels.subscribe(a.channel, lambda msg: None)
    await a.send(mcp("artifact_send", id=made["id"]))
    await until(lambda: probes, what="the probe request")
    (p,) = probes
    assert p["artifact_id"] == made["id"] and p["url"].startswith("/files/")
    async with httpx.AsyncClient() as c:
        assert (await c.get(world.base + p["url"])).status_code == 200
    await world.app.registry.call(
        "artifact.probed",
        {
            "log_id": a.log_id,
            "probe_id": p["id"],
            "started": False,
            "message": "ReferenceError: d3 is not defined",
            "stack": "at index.html:14",
        },
    )
    await until(lambda: a.status == "idle", what="the turn")
    said = [e["md"] for e in a.entries() if e["kind"] == "prose"][-1]
    assert (
        said.startswith("mcp error: page_error")
        and "d3 is not defined" in said
        and "index.html:14" in said
    )
    assert arts(a) == []
    async with httpx.AsyncClient() as c:
        assert (
            await c.get(world.base + p["url"])
        ).status_code == 404  # the snapshot is gone
    assert (
        await world.app.registry.call(
            "artifact.probed",
            {"log_id": a.log_id, "probe_id": p["id"], "started": True},
        )
        == "dropped"
    )


async def test_a_probe_nobody_answers_says_a_browser_was_watching(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(artifacts, "PROBE_TIMEOUT_S", 0.2)
    a = await world.spawn()
    made = old_draft(a)
    (
        tmp_path / ".aegis" / "state" / "artifacts" / made["id"] / "index.html"
    ).write_text(PAGE)
    world.app.channels.subscribe(a.channel, lambda msg: None)  # never answers
    sent = ok(await turn(a, mcp("artifact_send", id=made["id"])))
    assert sent["started"] is None and sent["watching"] is True
    (e,) = arts(a)
    assert e["status"] == "live"


async def landed(world, tmp_path, page=PAGE):
    a = await world.spawn()
    made = old_draft(a)
    # Recreate a historical artifact record with the unversioned Board API.
    draft = Path(made["path"])
    draft.write_text(page)
    (rec,) = files.store_all(world.app.roots.state_root, [draft], a.log_id)
    artifact = a.artifacts.get(made["id"])
    a.artifacts.land(artifact, rec["file_id"], rec["name"], None, None)
    return a, made["id"]


async def test_a_submit_during_a_resend_probe_wins_and_the_new_page_is_dropped(
    world, tmp_path
):
    a, aid = await landed(world, tmp_path)
    (tmp_path / ".aegis" / "state" / "artifacts" / aid / "index.html").write_text(
        PAGE.replace("B<", "C<")
    )
    world.app.channels.subscribe(
        a.channel, lambda msg: None
    )  # a browser, so the probe waits
    await a.send(mcp("artifact_update", id=aid, resend=True))
    # Submit only after the replacement page is waiting for its browser.
    await until(lambda: a.artifacts._probes, what="the resend probe")
    (probe_id,) = a.artifacts._probes
    await world.app.registry.call(
        "artifact.submit",
        {
            "log_id": a.log_id,
            "artifact_id": aid,
            "data": {"p": "b"},
            "label": "Picked B",
        },
    )
    assert (
        await world.app.registry.call(
            "artifact.probed",
            {"log_id": a.log_id, "probe_id": probe_id, "started": True},
        )
        == "ok"
    )
    await until(
        lambda: (
            a.status == "idle"
            and len(inbox(a)) == 1
            and sum(e["kind"] == "prose" for e in a.entries()) == 2
        ),
        timeout=10,
        what="the late submit and the refused resend",
    )
    said = [e["md"] for e in a.entries() if e["kind"] == "prose"][-2]
    assert said.startswith("mcp error: not_live"), said
    (e,) = arts(a)
    assert e["status"] == "submitted"
    assert (
        len([p for p in (tmp_path / ".aegis" / "state" / "files").iterdir()]) == 1
    )  # the new snapshot is gone


async def test_a_submit_wakes_the_agent_and_a_second_is_refused(world, tmp_path):
    a, aid = await landed(world, tmp_path)
    reg = world.app.registry
    await reg.call(
        "artifact.state", {"log_id": a.log_id, "artifact_id": aid, "state": {"n": 1}}
    )
    await reg.call(
        "artifact.submit",
        {
            "log_id": a.log_id,
            "artifact_id": aid,
            "data": {"p": "b"},
            "label": "Picked B",
        },
    )
    await until(lambda: inbox(a) and a.status == "idle", what="the wake")
    (m,) = inbox(a)
    assert m["title"].startswith(f"artifact:{aid} · submit")
    assert 'Picked B\n```json\n{"p": "b"}\n```' in m["md"]
    assert arts(a)[0]["status"] == "submitted" and arts(a)[0]["detail"]["state"] == {
        "n": 1
    }
    with pytest.raises(OpError) as e:
        await reg.call(
            "artifact.submit",
            {"log_id": a.log_id, "artifact_id": aid, "data": {}, "label": "x"},
        )
    assert e.value.code == "not_live"
    with pytest.raises(OpError) as e:
        await reg.call(
            "artifact.state", {"log_id": a.log_id, "artifact_id": aid, "state": {}}
        )
    assert e.value.code == "not_live"


async def test_an_emit_wakes_the_agent_and_leaves_the_page_live(world, tmp_path):
    a, aid = await landed(world, tmp_path)
    await world.app.registry.call(
        "artifact.emit",
        {"log_id": a.log_id, "artifact_id": aid, "name": "hover", "data": [1, 2]},
    )
    await until(lambda: inbox(a) and a.status == "idle", what="the wake")
    assert (
        inbox(a)[0]["title"].startswith(f"artifact:{aid} · hover")
        and "[1, 2]" in inbox(a)[0]["md"]
    )
    assert arts(a)[0]["status"] == "live"
    assert (
        ok(await turn(a, mcp("artifact_read", id=aid)))["events"][0]["name"] == "hover"
    )


async def test_a_dictated_answer_carries_the_note(world, tmp_path):
    a, aid = await landed(world, tmp_path)
    await world.app.registry.call(
        "artifact.submit",
        {
            "log_id": a.log_id,
            "artifact_id": aid,
            "data": {"q": "said"},
            "label": "Done",
            "dictated": True,
        },
    )
    await until(lambda: inbox(a) and a.status == "idle", what="the wake")
    assert dictation.NOTE in inbox(a)[0]["md"]


async def test_an_upload_lands_in_the_inbox_as_an_event_and_wakes_the_agent(
    world, tmp_path
):
    a, aid = await landed(world, tmp_path)
    reg = world.app.registry
    uid = (
        await reg.call(
            "attachment.begin", {"log_id": a.log_id, "name": "a.txt", "size": 2}
        )
    )["upload_id"]
    await reg.call(
        "attachment.put",
        {"log_id": a.log_id, "upload_id": uid, "offset": 0, "data": "aGk="},
    )
    sent = await reg.call(
        "artifact.upload", {"log_id": a.log_id, "artifact_id": aid, "upload_id": uid}
    )
    assert Path(sent["path"]).read_text() == "hi"
    await until(lambda: inbox(a) and a.status == "idle", what="the wake")
    (m,) = inbox(a)
    assert m["title"].startswith(f"artifact:{aid} · upload")
    assert sent["path"] in m["md"]
    assert arts(a)[0]["status"] == "live"
    read = ok(await turn(a, mcp("artifact_read", id=aid)))
    assert read["events"][0]["name"] == "upload"
    assert read["events"][0]["data"]["path"] == sent["path"]


async def test_a_page_cannot_emit_the_upload_event_itself(world, tmp_path):
    a, aid = await landed(world, tmp_path)
    with pytest.raises(OpError) as e:
        await world.app.registry.call(
            "artifact.emit",
            {"log_id": a.log_id, "artifact_id": aid, "name": "upload", "data": {}},
        )
    assert e.value.code == "bad_name"


async def test_an_upload_over_the_rate_stays_staged_and_wakes_nobody(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(artifacts, "EMITS_PER_MINUTE", 0)
    a, aid = await landed(world, tmp_path)
    reg = world.app.registry
    uid = (
        await reg.call(
            "attachment.begin", {"log_id": a.log_id, "name": "a.txt", "size": 0}
        )
    )["upload_id"]
    with pytest.raises(OpError) as e:
        await reg.call(
            "artifact.upload",
            {"log_id": a.log_id, "artifact_id": aid, "upload_id": uid},
        )
    assert e.value.code == "rate_limited"
    assert inbox(a) == []
    await reg.call("attachment.drop", {"log_id": a.log_id, "upload_id": uid})


async def test_caps_are_enforced_before_anything_reaches_the_agent(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(artifacts, "MAX_STATE_BYTES", 32)
    a, aid = await landed(world, tmp_path)
    reg = world.app.registry
    for op, extra in (
        ("artifact.state", {"state": "x" * 40}),
        ("artifact.emit", {"name": "e", "data": "x" * 40}),
    ):
        with pytest.raises(OpError) as e:
            await reg.call(op, {"log_id": a.log_id, "artifact_id": aid, **extra})
        assert e.value.code == "too_large"
    with pytest.raises(OpError) as e:
        await reg.call(
            "artifact.emit",
            {"log_id": a.log_id, "artifact_id": aid, "name": "Bad Name"},
        )
    assert e.value.code == "bad_name"
    with pytest.raises(OpError) as e:
        await reg.call(
            "artifact.submit", {"log_id": a.log_id, "artifact_id": aid, "label": "a\nb"}
        )
    assert e.value.code == "bad_params"
    with pytest.raises(OpError) as e:
        await reg.call(
            "artifact.state",
            {"log_id": a.log_id, "artifact_id": "art-00000000", "state": 1},
        )
    assert e.value.code == "no_artifact"
    with pytest.raises(OpError) as e:
        await reg.call(
            "artifact.state",
            {"log_id": a.log_id, "artifact_id": aid, "state": 1},
            Caller("agent", a.log_id),
        )
    assert e.value.code == "not_for_agents"
    assert inbox(a) == []


async def test_a_probes_error_is_truncated_in_the_failed_send(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(artifacts, "PROBE_TIMEOUT_S", 2.0)
    a = await world.spawn()
    made = old_draft(a)
    (
        tmp_path / ".aegis" / "state" / "artifacts" / made["id"] / "index.html"
    ).write_text(PAGE)
    probes = []
    original = world.app.channels.publish

    def publish(channel, ops):
        probes.extend(op["probe"] for op in ops if "probe" in op)
        original(channel, ops)

    world.app.channels.publish = publish
    world.app.channels.subscribe(a.channel, lambda msg: None)
    await a.send(mcp("artifact_send", id=made["id"]))
    await until(lambda: probes, what="the probe request")
    await world.app.registry.call(
        "artifact.probed",
        {
            "log_id": a.log_id,
            "probe_id": probes[0]["id"],
            "started": False,
            "message": "x" * 10_000,
            "stack": "",
        },
    )
    await until(lambda: a.status == "idle", what="the turn")
    said = [e["md"] for e in a.entries() if e["kind"] == "prose"][-1]
    assert said.startswith("mcp error: page_error") and len(said) < 5000


async def test_errors_wake_once_per_landed_page(world, tmp_path):
    a, aid = await landed(world, tmp_path)
    reg = world.app.registry
    assert (
        await reg.call(
            "artifact.error",
            {
                "log_id": a.log_id,
                "artifact_id": aid,
                "message": "boom",
                "stack": "at x:1",
            },
        )
        == "ok"
    )
    assert (
        await reg.call(
            "artifact.error",
            {"log_id": a.log_id, "artifact_id": aid, "message": "boom2", "stack": ""},
        )
        == "dropped"
    )
    await until(lambda: inbox(a) and a.status == "idle", what="the wake")
    (m,) = inbox(a)
    assert (
        m["title"].startswith(f"artifact:{aid} · error")
        and "boom\n```\nat x:1\n```" in m["md"]
    )
    # The wake's turn has ended: a mounted card's next error is still dropped.
    assert (
        await reg.call(
            "artifact.error",
            {"log_id": a.log_id, "artifact_id": aid, "message": "boom3", "stack": ""},
        )
        == "dropped"
    )
    assert ok(await turn(a, mcp("artifact_read", id=aid)))["errors"] == 2
    ok(await turn(a, mcp("artifact_update", id=aid, resend=True)))
    assert (
        await reg.call(
            "artifact.error",
            {"log_id": a.log_id, "artifact_id": aid, "message": "boom4", "stack": ""},
        )
        == "ok"
    )  # the resend landed a new page, which earns its own wake
    await until(lambda: len(inbox(a)) == 2 and a.status == "idle", what="the rewake")


async def test_a_long_error_wakes_the_agent_truncated(world, tmp_path):
    a, aid = await landed(world, tmp_path)
    assert (
        await world.app.registry.call(
            "artifact.error",
            {"log_id": a.log_id, "artifact_id": aid, "message": "x" * 10_000},
        )
        == "ok"
    )
    await until(lambda: inbox(a) and a.status == "idle", what="the wake")
    (m,) = inbox(a)
    assert m["title"].startswith(f"artifact:{aid} · error")
    assert len(m["md"]) < 5000


async def test_a_restart_forgets_drafts_but_a_live_page_can_still_be_resent(
    world, tmp_path
):
    a, aid = await landed(world, tmp_path)
    draft = ok(await turn(a, mcp("artifact_create", title="D")))
    await world.restart()
    a = world.session(a.log_id)
    said = await turn(a, mcp("artifact_send", id=draft["id"]))
    assert said.startswith("mcp error: no_artifact")  # the board forgot the draft
    (tmp_path / ".aegis" / "state" / "artifacts" / aid / "index.html").write_text(
        PAGE.replace("B<", "Z<")
    )
    re = ok(
        await turn(a, mcp("artifact_update", id=aid, resend=True))
    )  # its working copy survived
    assert arts(a)[0]["detail"]["url"] == re["url"]


async def test_table_send_lands_view_and_edit_tables(world, tmp_path):
    a = await world.spawn()
    view = ok(
        await turn(
            a,
            mcp(
                "table_send",
                title="Scores",
                columns=["name", "score"],
                rows=[["Ada", "12"], ["Grace", "9"]],
            ),
        )
    )
    assert view["revision"] == 1
    assert arts(a)[0]["detail"]["markdown"]
    assert "<td>Ada</td>" in Path(view["paths"]["md"]).read_text()
    params = dict(log_id=a.log_id, artifact_id=view["id"], revision=1)
    call = world.app.registry.call
    response = dict(
        columns=[dict(id=k, label=k) for k in ("name", "score")],
        rows=[["Ada", "99"], ["Grace", "9"]],
    )
    await call(
        "markdown.state", params | dict(version=0, value=dict(response=response))
    )
    with pytest.raises(OpError, match="policy"):
        await call(
            "markdown.send",
            params
            | dict(
                version=1, nonce="00000000-0000-0000-0000-000000000001", attachments=[]
            ),
        )
    assert not inbox(a)

    edit = ok(
        await turn(
            a,
            mcp(
                "table_send",
                title="Edit me",
                markdown="| n |\n|---|\n| 1 |\n| 2 |",
                edit={"cells": True, "add_rows": True},
                submit_label="Save",
            ),
        )
    )
    assert len(arts(a)) == 2
    got = ok(await turn(a, mcp("artifact_read", id=edit["id"])))
    assert "<td>2</td>" in got["md"]
    params["artifact_id"] = edit["id"]
    response = dict(columns=[dict(id="n", label="n")], rows=[["1"], ["2"], ["3"]])
    await call(
        "markdown.state", params | dict(version=0, value=dict(response=response))
    )
    assert not inbox(a)
    params.update(
        version=1, nonce="00000000-0000-0000-0000-000000000002", attachments=[]
    )
    html = ok(
        await turn(
            a,
            mcp(
                "table_send",
                title="HTML",
                html="<table><tr><th>Title</th></tr><tr><td>Cell</td></tr></table>",
            ),
        )
    )
    assert "<td>Cell</td>" in Path(html["paths"]["md"]).read_text()

    receipt = await call("markdown.send", params)
    assert receipt["accepted"] and receipt["response"] == response
    assert await call("markdown.send", params) == receipt


async def test_table_send_refuses_mixed_sources(world):
    a = await world.spawn()
    said = await turn(
        a,
        mcp(
            "table_send",
            title="Bad",
            columns=["a"],
            rows=[["1"]],
            markdown="| a |\n|---|\n| 1 |",
        ),
    )
    assert said.startswith("mcp error: bad_params")


@pytest.mark.slow
async def test_canvas_steers_an_active_codex_tool_in_order(
    tmp_path, fake_claude, fake_codex
):
    (tmp_path / ".aegis.yaml").write_text(
        "agents:\n  cx: {harness: codex, model: openai/gpt-5.2, effort: high, permission: full}\n"
    )
    world = await World(tmp_path, fake_claude, codex=fake_codex).start()
    try:
        # A fake Codex app-server receives turn/steer over its actual RPC pipe.
        spawned = await world.app.registry.call("session.spawn", {"agent": "cx"})
        agent = world.session(spawned["log_id"])
        await turn(
            agent,
            mcp("table_send", title="Steer", columns=["Input"], rows=[[""]], edit=True),
        )
        (card,) = arts(agent)
        await agent.send("/busy 4")
        await until(
            lambda: any(
                e["kind"] == "tool" and e["status"] == "running"
                for e in agent.entries()
            ),
            what="active shell tool",
        )
        common = {"log_id": agent.log_id, "artifact_id": card["id"]}
        for index, correction in enumerate(("FIRST-CORRECTION", "SECOND-CORRECTION")):
            await world.app.registry.call(
                "markdown.state",
                common
                | dict(
                    revision=1,
                    version=index,
                    value=dict(
                        response=dict(
                            columns=[dict(id="input", label="Input")],
                            rows=[[correction]],
                        )
                    ),
                ),
            )
            sent = await world.app.registry.call(
                "markdown.send",
                common
                | dict(
                    revision=1,
                    version=index + 1,
                    attachments=[],
                    nonce=f"00000000-0000-0000-0000-00000000002{index}",
                ),
            )
            assert sent["accepted"] and correction in sent["text"]
            assert agent.status == "working"
        await until(
            lambda: agent.status == "idle", timeout=10, what="busy turn completion"
        )
        reply = [e["md"] for e in agent.entries() if e["kind"] == "prose"][-1]
        assert reply.index("FIRST-CORRECTION") < reply.index("SECOND-CORRECTION")
    finally:
        await world.stop()
