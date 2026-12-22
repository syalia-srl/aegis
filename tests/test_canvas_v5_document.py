# ruff: noqa: F811  (pytest fixtures imported from other test modules)
"""Canvas source publication through the real loopback server and transports."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from aegis import canvas_v5
from aegis.ops import Caller

from .test_agents import World, mcp, turn
from .test_artifacts_e2e import ok, world  # noqa: F401
from .test_call import AEGIS, sh
from .test_links import Browser, pair  # noqa: F401


def request():
    return str(uuid4())


async def tool(session, name, **args):
    return ok(await turn(session, mcp(f"artifact_{name}", **args)))


def write(copy, name, value):
    Path(copy["paths"][name]).write_bytes(value.encode())


def browser_node(world):
    return SimpleNamespace(port=world.port, base=world.base, token="tok")


def value(reply):
    assert "error" not in reply, reply
    return reply["result"]


async def test_close_description_and_help_explain_draft_lifetime(world):
    async with httpx.AsyncClient() as client:
        reply = await client.post(
            world.base + "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"accept": "application/json, text/event-stream"},
        )
    tools = {item["name"]: item for item in reply.json()["result"]["tools"]}
    description = " ".join(tools["artifact_close"]["description"].split())
    print(description)
    assert "removes its ledger and API access" in description
    assert "keeps the issued work files at their existing paths" in description
    assert "a server restart" in description
    assert "removes its draft directory" in description

    session = await world.spawn()
    help_page = await turn(session, mcp("help_read", page="artifacts"))
    assert help_page.startswith("mcp ok: "), help_page
    assert "removes its source ledger and API access" in help_page
    assert (
        "remain at their existing paths through close and a server restart" in help_page
    )
    assert "removes its draft directory" in help_page


async def test_close_unsent_canvas_v5_keeps_work_files_through_restart(world):
    session = await world.spawn()
    draft = await tool(session, "create", title="Unsent Canvas")
    assert draft["format"] == "canvas_v5"
    assert set(draft["paths"]) == {"artifact.md", "artifact.css", "artifact.js"}
    paths = {name: Path(path) for name, path in draft["paths"].items()}
    for name in paths:
        write(draft, name, f"Synthetic marker for {name}\r\n")

    def snapshot():
        return {
            name: (p.resolve(strict=True), p.read_bytes()) for name, p in paths.items()
        }

    original = snapshot()
    artifact_id = draft["id"]
    ledger = world.root / ".aegis" / "state" / "canvas-v5" / session.log_id
    ledger = ledger / f"{artifact_id}.json"
    assert ledger.is_file()
    print(f"{session.log_id} {artifact_id} {original}")

    assert (
        await turn(session, mcp("artifact_close", id=artifact_id)) == "mcp ok: closed"
    )
    for restarted in (False, True):
        if restarted:
            log_id = session.log_id
            await world.restart()
            session = world.session(log_id)
        for op in ("read", "checkout", "send"):
            args = {"request_id": request()} if op == "checkout" else {}
            result = await turn(session, mcp(f"artifact_{op}", id=artifact_id, **args))
            assert result.startswith("mcp error: no_artifact:"), result
        assert not ledger.exists()
        assert snapshot() == original


async def test_close_unsent_legacy_html_removes_draft_directory(world):
    session = await world.spawn()
    draft = await tool(session, "create", format="legacy_html", title="Unsent HTML")
    artifact_id = draft["id"]
    path = Path(draft["path"])
    assert (
        path
        == world.root / ".aegis" / "state" / "artifacts" / artifact_id / "index.html"
    )
    path.write_text("<p>Synthetic legacy draft</p>")
    assert path.is_file()
    print(f"{session.log_id} {artifact_id} {path}")

    assert (
        await turn(session, mcp("artifact_close", id=artifact_id)) == "mcp ok: closed"
    )
    assert not path.parent.exists()
    for op in ("read", "send"):
        result = await turn(session, mcp(f"artifact_{op}", id=artifact_id))
        assert result.startswith("mcp error: no_artifact:"), result


@pytest.mark.slow
async def test_two_agents_human_edits_atomic_conflicts_and_restart(world):
    a, b = await world.spawn(), await world.spawn()
    assert a.log_id != b.log_id
    draft = await tool(a, "create", title="Document")
    address = {"owner": a.log_id, "id": draft["id"]}
    host = {"log_id": a.log_id, "artifact_id": draft["id"]}
    assert draft["format"] == "canvas_v5" and "path" not in draft
    assert {
        p.name for p in Path(draft["paths"]["artifact.md"]).parent.iterdir()
    } == set(canvas_v5.NAMES)
    original = "---\r\nstyles: replace\r\n---\r\n\r\n<figure data-extra='a'>é Title</figure>\r\n"
    write(draft, "artifact.md", original)
    called = {"id": draft["id"], "request_id": request(), "dock": "right"}
    first = await tool(a, "send", **called)
    assert first["revision"] == 1 and first["files"]["artifact.md"] == original
    assert first["initial_mode"] == "interact"
    assert first["message_permission"] == "manual" and first["network_origins"] == []
    copy_a = first["copy"]
    copy_b = (await tool(b, "checkout", **address, request_id=request()))["copy"]
    assert copy_a["paths"] != copy_b["paths"] and copy_b["base"] == 1
    assert copy_b["owner"] == b.log_id

    async with Browser(browser_node(world)) as browser:

        async def edit(base, before, after, *, request_id=None):
            start = original.encode().index(b"Title")
            return value(
                await browser.call(
                    "canvas.source.edit",
                    **host,
                    base=base,
                    request_id=request_id or request(),
                    patches=[
                        {
                            "file": "artifact.md",
                            "start_byte": start,
                            "end_byte": start + len(before),
                            "text": after,
                        }
                    ],
                )
            )

        assert (await edit(1, "Title", "Human"))["revision"] == 2
        write(copy_a, "artifact.css", "figure { color: red }")
        args_a = {"id": draft["id"], "base": 1, "request_id": request()}
        merged = await tool(a, "update", **args_a)
        assert merged["revision"] == 3 and merged["copy_sync"] == "synced"
        assert (
            Path(merged["copy"]["paths"]["artifact.md"]).read_bytes()
            == original.replace("Title", "Human").encode()
        )

        write(copy_b, "artifact.md", original.replace("Title", "Agent"))
        write(copy_b, "artifact.js", "globalThis.rejected = true;")
        write(copy_b, "artifact.css", "p { color: blue }")
        args_b = {**address, "base": 1, "request_id": request()}
        conflict = await tool(b, "update", **args_b)
        assert conflict["status"] == "conflict" and (
            conflict["base"],
            conflict["current"],
        ) == (1, 3)
        assert any(c["file"] == "artifact.md" for c in conflict["conflicts"])
        assert "Agent" in Path(copy_b["paths"]["artifact.md"]).read_text()
        assert (await tool(b, "refresh", **address, request_id=request()))[
            "status"
        ] == "conflict"
        current = await tool(b, "read", **address)
        assert current["files"]["artifact.css"] == "figure { color: red }"
        assert current["files"]["artifact.js"] == ""

        # Reverse arrival order. Rechecking a proposed human resolution must
        # detect a third edit against the same visible range.
        write(merged["copy"], "artifact.md", original.replace("Title", "First"))
        assert (await tool(a, "update", id=draft["id"], base=3, request_id=request()))[
            "revision"
        ] == 4
        human_id = request()
        rejected = await edit(3, "Human", "Later", request_id=human_id)
        assert rejected["status"] == "conflict" and rejected["current"] == 4
        at_four = await tool(a, "read", id=draft["id"])
        write(at_four["copy"], "artifact.md", original.replace("Title", "Third"))
        assert (await tool(a, "update", id=draft["id"], base=4, request_id=request()))[
            "revision"
        ] == 5
        assert (await edit(4, "First", "Later"))["status"] == "conflict"
        assert (await edit(5, "Third", "Later"))["revision"] == 6
        restore_id = request()
        restored = value(
            await browser.call(
                "canvas.source.restore",
                **host,
                base=6,
                revision=1,
                request_id=restore_id,
            )
        )
        assert restored["revision"] == 7

    ids = a.log_id, b.log_id
    await world.restart()
    a, b = (world.session(log_id) for log_id in ids)
    async with Browser(browser_node(world)) as browser:
        latest = value(await browser.call("canvas.source.read", **host))
        assert latest["files"] == first["files"]
        assert (
            latest["digests"]["artifact.md"]
            == hashlib.sha256(original.encode()).hexdigest()
        )
        assert latest["revision"] == 7
        assert [r["id"] for r in latest["history"]] == list(range(1, 8))
        assert latest["history"][1]["author"]["kind"] == "person"
        assert latest["history"][2]["author"]["session"] == ids[0]
        assert latest["history"][-1]["restored_from"] == 1
        assert (
            value(
                await browser.call(
                    "canvas.source.restore",
                    **host,
                    base=6,
                    revision=1,
                    request_id=restore_id,
                )
            )
            == restored
        )
        r4 = value(await browser.call("canvas.source.read", **host, revision=4))
        assert "First" in r4["files"]["artifact.md"] and r4["published_revision"] == 7
    assert await tool(a, "send", **called) == first
    assert await tool(a, "update", **args_a) == merged
    assert await tool(b, "update", **args_b) == conflict
    assert (await tool(b, "read", **address))["copy"] == copy_b
    row = next(e for e in a.entries() if e["id"] == draft["id"])
    assert row["detail"]["manifest"]["revision"] == 7
    print(
        json.dumps(
            {
                "history": latest["history"],
                "agent_conflict": conflict["conflicts"],
                "human_conflict": rejected["conflicts"],
                "restored": latest["digests"],
            }
        )
    )

    # Retain all three rejected files, then use a clean old base to refresh.
    saved = {name: Path(path).read_bytes() for name, path in copy_b["paths"].items()}
    assert saved == {name: text.encode() for name, text in conflict["proposal"].items()}
    async with Browser(browser_node(world)) as browser:
        start = original.encode().index(b"Title")
        advanced = value(
            await browser.call(
                "canvas.source.edit",
                **host,
                base=7,
                request_id=request(),
                patches=[
                    {
                        "file": "artifact.md",
                        "start_byte": start,
                        "end_byte": start + len("Title"),
                        "text": "Published",
                    }
                ],
            )
        )
    assert advanced["revision"] == 8
    for name, text in first["files"].items():
        write(copy_b, name, text)
    rebased = await tool(b, "refresh", **address, request_id=request())
    assert rebased["copy_sync"] == "synced" and rebased["copy"]["base"] == 8
    published = await tool(b, "read", **address)
    assert published["revision"] == 8
    assert Path(rebased["copy"]["paths"]["artifact.md"]).read_bytes() == (
        original.replace("Title", "Published").encode()
    )
    resolved = {
        **saved,
        "artifact.md": saved["artifact.md"].replace(b"Agent", b"Published + Agent"),
    }
    for name, data in resolved.items():
        Path(rebased["copy"]["paths"][name]).write_bytes(data)
    retried = await tool(b, "update", **address, base=8, request_id=request())
    assert retried["status"] == "ok" and retried["revision"] == 9
    accepted = await tool(b, "read", **address)
    assert accepted["files"] == {name: data.decode() for name, data in resolved.items()}
    assert accepted["history"][-1]["author"]["session"] == b.log_id
    assert await tool(b, "update", **args_b) == conflict


@pytest.mark.slow
async def test_cli_migration_and_rejected_sources(world, tmp_path):
    a = await world.spawn()
    rc, out, err = await sh(a, tmp_path, f"{AEGIS} tools artifact_create")
    assert rc == 0 and not err
    schema = json.loads(out[out.index("\n{") :])
    assert schema["required"] == ["title"]
    assert schema["properties"]["format"]["default"] == "canvas_v5"
    assert schema["properties"]["format"]["enum"] == ["canvas_v5", "legacy_html"]
    rc, out, err = await sh(a, tmp_path, f"{AEGIS} call artifact_create title=CLI")
    assert rc == 0 and not err
    draft = json.loads(out)
    assert set(draft["paths"]) == set(canvas_v5.NAMES)
    rc, out, err = await sh(
        a, tmp_path, f"{AEGIS} call artifact_create title=Old format=legacy_html"
    )
    legacy = json.loads(out)
    assert rc == 0 and not err and Path(legacy["path"]).read_text() == legacy["html"]
    md = Path(draft["paths"]["artifact.md"])
    md.write_bytes(b"\xff")
    command = f"{AEGIS} call artifact_send id={draft['id']}"
    rc, out, err = await sh(a, tmp_path, command)
    assert rc == 1 and not out and "invalid_encoding" in err
    md.write_bytes(b"abcd")
    rc, out, err = await sh(a, tmp_path, command)
    assert rc == 0 and not err and json.loads(out)["revision"] == 1
    address = {"id": draft["id"]}
    first = await tool(a, "read", **address)
    assert first["files"]["artifact.md"] == "abcd"
    md.write_bytes(b"# Updated")
    update_id = request()
    update = (
        f"{AEGIS} call artifact_update id={draft['id']} base=1 request_id={update_id}"
    )
    updated_rc, updated, updated_err = await sh(a, tmp_path, update)
    assert updated_rc == 0 and not updated_err and json.loads(updated)["revision"] == 2
    latest = await tool(a, "read", **address)
    assert latest["files"]["artifact.md"] == "# Updated"
    assert latest["history"][-1]["author"]["session"] == a.log_id
    assert latest["history"][-1]["request_id"] == update_id
    print(
        json.dumps(
            {
                "cli_exit": rc,
                "revision": json.loads(out)["revision"],
                "legacy": Path(legacy["path"]).name,
            }
        )
    )


@pytest.mark.slow
@pytest.mark.parametrize("harness", ["claude-code", "codex", "opencode"])
async def test_default_canvas_through_each_harness_mcp(
    harness, tmp_path, fake_claude, fake_codex, fake_opencode
):
    models = {"claude-code": "opus", "codex": "openai/fake-pro", "opencode": "fake/m1"}
    (tmp_path / ".aegis.yaml").write_text(
        f"agents:\n  opus: {{harness: {harness}, model: {models[harness]}, "
        "effort: high, permission: full}\n"
    )
    world = await World(
        tmp_path, fake_claude, codex=fake_codex, opencode=fake_opencode
    ).start()
    try:
        agent = await world.spawn()
        await turn(agent, mcp("artifact_create", title="Samples"))
        (artifact_id,) = agent.artifacts.items
        await turn(agent, mcp("artifact_send", id=artifact_id))
        snapshot = await world.app.registry.call(
            "artifact.read", {"id": artifact_id}, Caller("agent", agent.log_id)
        )
        assert snapshot["format"] == "canvas_v5"
        assert snapshot["revision"] == 1
        assert snapshot["files"] == {
            "artifact.md": "---\nstyles: extend\n---\n\n# Samples\n",
            "artifact.css": "",
            "artifact.js": "",
        }
        assert snapshot["history"][0]["author"]["session"] == agent.log_id
        (card,) = [row for row in agent.entries() if row["kind"] == "artifact"]
        assert card["id"] == artifact_id
    finally:
        await world.stop()


@pytest.mark.slow
async def test_linked_source_authority_and_attribution(pair):
    alpha, beta = pair
    s = await beta.spawn()
    draft = await tool(s, "create", title="Linked")
    write(draft, "artifact.md", "é")
    await tool(s, "send", id=draft["id"])
    args = {"log_id": s.log_id, "artifact_id": draft["id"]}
    async with Browser(alpha) as browser:
        got = value(await browser.call("canvas.source.read", server="beta", **args))
        assert got["owner"] == s.log_id and got["files"]["artifact.md"] == "é"
        patch = {"file": "artifact.md", "start_byte": 0, "end_byte": 1, "text": "a"}
        bad = await browser.call(
            "canvas.source.edit",
            server="beta",
            **args,
            base=1,
            request_id=request(),
            patches=[patch],
        )
        assert bad["error"]["code"] == "invalid_range"
        patch["end_byte"] = 2
        result = value(
            await browser.call(
                "canvas.source.edit",
                server="beta",
                **args,
                base=1,
                request_id=request(),
                patches=[patch],
            )
        )
        assert result["revision"] == 2
    latest = await tool(s, "read", id=draft["id"])
    assert latest["files"]["artifact.md"] == "a"
    assert latest["history"][-1]["author"]["link"] == "alpha"
    print(
        json.dumps(
            {
                "linked_revision": result["revision"],
                "author": latest["history"][-1]["author"],
            }
        )
    )


@pytest.mark.slow
async def test_atomic_commit_recovers_projection_and_later_copy_writes(
    world, monkeypatch
):
    a, b = await world.spawn(), await world.spawn()
    draft = await tool(a, "create", title="Recovery")
    first = await tool(a, "send", id=draft["id"])
    address = {"owner": a.log_id, "id": draft["id"]}
    b_copy = (await tool(b, "checkout", **address, request_id=request()))["copy"]
    write(first["copy"], "artifact.css", "body { color: red }")
    await tool(a, "update", id=draft["id"], base=1, request_id=request())

    write(b_copy, "artifact.md", "# Bob")
    refreshed = await tool(b, "refresh", **address, request_id=request())
    assert refreshed["revision"] == 2 and refreshed["copy"]["base"] == 2
    working = refreshed["copy"]
    assert Path(working["paths"]["artifact.md"]).read_text() == "# Bob"
    assert Path(working["paths"]["artifact.css"]).read_text() == "body { color: red }"
    write(working, "artifact.js", "let ready = true;")
    args = {**address, "base": 2, "request_id": request()}

    # Fail before the manifest rename, with the candidate copy already staged.
    ledger = canvas_v5.path_for(a.state_root, a.log_id, draft["id"])
    replace = canvas_v5.os.replace

    def interrupt_replace(old, new):
        if new == ledger:
            raise OSError("synthetic commit interruption")
        return replace(old, new)

    with monkeypatch.context() as m:
        m.setattr(canvas_v5.os, "replace", interrupt_replace)
        failed = await turn(b, mcp("artifact_update", **args))
        assert failed.startswith("mcp error:"), failed
    prior = await tool(b, "read", **address)
    assert prior["revision"] == 2 and prior["files"]["artifact.js"] == ""
    assert prior["copy"] == working and len(prior["history"]) == 2

    # A writer using the issued paths can save after capture. Its local
    # bytes remain intact while that request commits a complete snapshot.
    capture = canvas_v5.capture
    work_dir = Path(working["paths"]["artifact.md"]).parent
    captured = False

    def late_write(*params):
        nonlocal captured
        files = capture(*params)
        if params[-1] == work_dir and not captured:
            captured = True
            write(working, "artifact.js", "let newer = true;")
        return files

    record = a.record_artifact

    def interrupt_projection(event):
        if event.get("kind") == "artifact_canvas":
            raise OSError("synthetic projection interruption")
        record(event)

    # Lose the reply after the commit and before the transcript projection.
    with monkeypatch.context() as m:
        m.setattr(canvas_v5, "capture", late_write)
        m.setattr(a, "record_artifact", interrupt_projection)
        failed = await turn(b, mcp("artifact_update", **args))
        assert failed.startswith("mcp error:"), failed
    assert captured
    ids = a.log_id, b.log_id
    await world.restart()
    a, b = (world.session(log_id) for log_id in ids)
    row = next(e for e in a.entries() if e["id"] == draft["id"])
    assert row["detail"]["manifest"]["revision"] == 3
    replayed = await tool(b, "update", **args)
    assert replayed["revision"] == 3 and replayed["copy_sync"] == "retained"
    assert replayed["copy"] == working
    latest = await tool(b, "read", **address)
    assert latest["files"] == {
        "artifact.md": "# Bob",
        "artifact.css": "body { color: red }",
        "artifact.js": "let ready = true;",
    }
    assert [r["author"]["session"] for r in latest["history"]] == [
        ids[0],
        ids[0],
        ids[1],
    ]
    assert Path(working["paths"]["artifact.js"]).read_text() == "let newer = true;"
    reused = await turn(b, mcp("artifact_update", **(args | {"base": 3})))
    assert reused.startswith("mcp error: request_reused")
    assert (await tool(b, "read", **address))["revision"] == 3
    print(
        json.dumps(
            {
                "interrupted_revision": prior["revision"],
                "replayed_revision": replayed["revision"],
                "copy_sync": replayed["copy_sync"],
                "published": latest["files"],
            }
        )
    )


@pytest.mark.slow
@pytest.mark.parametrize(
    "agent_first", [False, True], ids=["human-first", "agent-first"]
)
@pytest.mark.parametrize("repeated", [True, False], ids=["repeated", "nonrepeating"])
async def test_long_line_merges_disjoint_source_edits(world, agent_first, repeated):
    a, b = await world.spawn(), await world.spawn()
    draft = await tool(a, "create", title="Long document")
    address = {"owner": a.log_id, "id": draft["id"]}
    host = {"log_id": a.log_id, "artifact_id": draft["id"]}
    middle = (
        "Middle " * 2500
        if repeated
        else "Middle é " + "".join(f"item-{i:04x} " for i in range(2500))
    )
    base = f"<section><h1>Title</h1><p>{middle}</p><footer>Footer</footer></section>"
    write(draft, "artifact.md", base)
    first = await tool(a, "send", id=draft["id"])
    assert first["files"] == {
        "artifact.md": base,
        "artifact.css": "",
        "artifact.js": "",
    }
    copy = (await tool(b, "checkout", **address, request_id=request()))["copy"]
    assert a.log_id != b.log_id and copy["base"] == 1
    write(copy, "artifact.md", base.replace("Middle", "Hello", 1))
    patches = []
    for before, after in (("Title", "First"), ("Footer", "Last")):
        start = base.encode().index(before.encode())
        patches.append(
            {
                "file": "artifact.md",
                "start_byte": start,
                "end_byte": start + len(before),
                "text": after,
            }
        )
    update = {**address, "base": 1, "request_id": request()}
    async with Browser(browser_node(world)) as browser:

        async def edit():
            return value(
                await browser.call(
                    "canvas.source.edit",
                    **host,
                    base=1,
                    request_id=request(),
                    patches=patches,
                )
            )

        if agent_first:
            agent = await tool(b, "update", **update)
            human = await edit()
        else:
            human = await edit()
            agent = await tool(b, "update", **update)
        for reply in (agent, human):
            assert reply["status"] == "ok", (
                reply["status"],
                [c["base_range"] for c in reply.get("conflicts", [])],
            )
        assert (human["revision"], agent["revision"]) == (
            (3, 2) if agent_first else (2, 3)
        )
        assert agent["copy_sync"] == "synced"
        expected = (
            base.replace("Title", "First")
            .replace("Footer", "Last")
            .replace("Middle", "Hello", 1)
        )
        expected_copy = base.replace("Middle", "Hello", 1) if agent_first else expected
        assert (
            Path(agent["copy"]["paths"]["artifact.md"]).read_bytes()
            == expected_copy.encode()
        )
        latest = value(await browser.call("canvas.source.read", **host))
        assert latest["files"] == {
            "artifact.md": expected,
            "artifact.css": "",
            "artifact.js": "",
        }
        assert latest["history"][agent["revision"] - 1]["author"]["session"] == b.log_id
        assert latest["history"][human["revision"] - 1]["author"]["kind"] == "person"

    peer_id = b.log_id
    await world.restart()
    b = world.session(peer_id)
    reopened = await tool(b, "read", **address)
    assert reopened["files"] == latest["files"]
    assert reopened["history"] == latest["history"]
    assert await tool(b, "update", **update) == agent


@pytest.mark.slow
async def test_guarded_human_resolution_rechecks_head_and_replays(world):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Concurrent resolution")
    write(draft, "artifact.md", "Title 🐈\r\n")
    await tool(owner, "send", id=draft["id"])
    host = {"log_id": owner.log_id, "artifact_id": draft["id"]}

    async with Browser(browser_node(world)) as browser:

        async def edit(**params):
            return value(await browser.call("canvas.source.edit", **host, **params))

        pending = {
            "base": 1,
            "request_id": request(),
            "require_current": True,
            "patches": [
                {"file": "artifact.md", "start_byte": 0, "end_byte": 5, "text": "Human"}
            ],
        }
        changed = await edit(
            base=1,
            request_id=request(),
            patches=[
                {
                    "file": "artifact.css",
                    "start_byte": 0,
                    "end_byte": 0,
                    "text": "/* Ω */\r\n",
                }
            ],
        )
        assert changed["revision"] == 2
        stale = await edit(**pending)
        assert (stale["status"], stale["current"]) == ("conflict", 2)
        accepted = {**pending, "base": 2, "request_id": request()}
        assert (await edit(**accepted))["revision"] == 3
        assert await edit(**pending) == stale
        assert (await edit(**accepted))["revision"] == 3
        # Keeping the published text succeeds without creating a duplicate revision.
        assert (await edit(**{**accepted, "base": 3, "request_id": request()}))[
            "revision"
        ] == 3
        snapshot = value(await browser.call("canvas.source.read", **host))
        assert snapshot["files"] == {
            "artifact.md": "Human 🐈\r\n",
            "artifact.css": "/* Ω */\r\n",
            "artifact.js": "",
        }
        assert snapshot["revision"] == 3


@pytest.mark.slow
@pytest.mark.parametrize("client", ["source", "agent"])
@pytest.mark.parametrize(
    "deleted,edited,scenario",
    [
        (deleted, edited, scenario)
        for scenario in ("repeated", "distinct", "restart")
        for deleted in range(2)
        for edited in range(2)
    ],
)
async def test_stale_edit_preserves_occurrence_identity(
    world, client, deleted, edited, scenario
):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Repeated source ranges")
    host = {"log_id": owner.log_id, "artifact_id": draft["id"]}
    address = {"owner": owner.log_id, "id": draft["id"]}
    words = ["Café", "Thé" if scenario == "distinct" else "Café"]
    blocks = [word + "\r\n\r\n" for word in words]
    starts = [0, len(blocks[0].encode())]
    original = {
        "artifact.md": "".join(blocks),
        "artifact.css": "/* original */\r\n",
        "artifact.js": "const marker = 'é';\r\n",
    }
    for name, content in original.items():
        write(draft, name, content)
    assert (await tool(owner, "send", id=draft["id"]))["files"] == original

    async def read(browser):
        return value(await browser.call("canvas.source.read", **host))

    async def edit(browser, args):
        return value(await browser.call("canvas.source.edit", **host, **args))

    def patch(file, start, end, text):
        return {"file": file, "start_byte": start, "end_byte": end, "text": text}

    def args(*patches, base=1):
        return {"base": base, "request_id": request(), "patches": list(patches)}

    def file_bytes(files):
        return {name: content.encode() for name, content in files.items()}

    def copy_bytes(copy):
        return {name: Path(path).read_bytes() for name, path in copy["paths"].items()}

    async with Browser(browser_node(world)) as a, Browser(browser_node(world)) as b:
        for reader in (a, b):
            initial = await read(reader)
            assert initial["revision"] == 1 and initial["files"] == original
        if client == "agent":
            agent = await world.spawn()
            checked = await tool(agent, "checkout", **address, request_id=request())
            assert checked["revision"] == checked["copy"]["base"] == 1
            copy = checked["copy"]
            assert copy_bytes(copy) == file_bytes(original)

        prefix = "Intro é\r\n\r\n" if scenario == "restart" else ""
        revision = 2
        if prefix:
            assert (await edit(a, args(patch("artifact.md", 0, 0, prefix))))[
                "revision"
            ] == 2
            revision += 1
        start = starts[deleted]
        remove = args(
            patch("artifact.md", start, start + len(blocks[deleted].encode()), "")
        )
        publication = await edit(a, remove)
        assert publication["revision"] == revision
        assert await edit(a, remove) == publication
        before = original | {"artifact.md": prefix + blocks[1 - deleted]}
        assert (await read(a))["files"] == before

    if prefix:
        await world.restart()
        if client == "agent":
            agent = world.session(agent.log_id)

    proposed_blocks = blocks.copy()
    proposed_blocks[edited] = "Changed\r\n\r\n"
    css = "/* independent */" + original["artifact.css"]
    proposal = original | {"artifact.md": "".join(proposed_blocks), "artifact.css": css}
    start = starts[edited]
    async with Browser(browser_node(world)) as b:
        if client == "agent":
            for name, content in proposal.items():
                write(copy, name, content)
            update = {**address, "base": 1, "request_id": request()}
            result = await tool(agent, "update", **update)
            replayed = await tool(agent, "update", **update)
        else:
            update = args(
                patch(
                    "artifact.md", start, start + len(words[edited].encode()), "Changed"
                ),
                patch("artifact.css", 0, 0, "/* independent */"),
            )
            result = await edit(b, update)
            replayed = await edit(b, update)
        latest = await read(b)
        print(
            json.dumps(
                {
                    "original": original,
                    "published_before": before,
                    "proposal": proposal,
                    "result": result,
                    "replayed": replayed,
                    "latest": latest,
                    "latest_hex": {
                        name: data.hex()
                        for name, data in file_bytes(latest["files"]).items()
                    },
                },
                ensure_ascii=False,
            )
        )
        assert replayed == result
        if deleted == edited:
            assert result["status"] == "conflict"
            assert (result["base"], result["current"]) == (1, revision)
            assert result["proposal"] == proposal
            assert result["conflicts"] == [
                {
                    "file": "artifact.md",
                    "base_range": [start, start + len(blocks[edited].encode())],
                    "original": blocks[edited],
                    "published": "",
                    "proposed": proposed_blocks[edited],
                }
            ]
            expected = before
            if client == "agent":
                assert result["copy"]["base"] == 1
                assert copy_bytes(result["copy"]) == file_bytes(proposal)
        else:
            revision += 1
            assert result["status"] == "ok" and result["revision"] == revision
            expected = before | {
                "artifact.md": prefix + proposed_blocks[edited],
                "artifact.css": css,
            }
            if client == "agent":
                assert result["copy_sync"] == "synced"
                assert result["copy"]["base"] == revision
                assert copy_bytes(result["copy"]) == file_bytes(expected)
        assert latest["revision"] == latest["published_revision"] == revision
        assert file_bytes(latest["files"]) == file_bytes(expected)
        assert [item["id"] for item in latest["history"]] == list(
            range(1, revision + 1)
        )
        assert all(
            set(item)
            == {
                "id",
                "parent",
                "digests",
                "author",
                "committed_at",
                "request_id",
                "restored_from",
            }
            for item in latest["history"]
        )
        if client == "agent":
            observed = await tool(agent, "read", **address)
            assert observed["revision"] == revision and observed["files"] == expected
            assert observed["copy"] == result["copy"]


@pytest.mark.slow
@pytest.mark.parametrize("published_by", ["agent", "legacy", "restore"])
async def test_stale_edit_conflicts_with_ambiguous_snapshot(world, published_by):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Ambiguous snapshot")
    block = "Café\r\n\r\n"
    anchor = "Anchor\r\n"
    host = {"log_id": owner.log_id, "artifact_id": draft["id"]}
    short = block + anchor
    long = block * 2 + anchor
    write(draft, "artifact.md", short if published_by == "restore" else long)
    await tool(owner, "send", id=draft["id"])
    base = 1

    async with Browser(browser_node(world)) as a:
        if published_by == "restore":
            write(draft, "artifact.md", long)
            await tool(owner, "update", id=draft["id"], base=1, request_id=request())
            base = 2
            await tool(
                owner,
                "restore",
                id=draft["id"],
                base=2,
                revision=1,
                request_id=request(),
            )
        elif published_by == "agent":
            write(draft, "artifact.md", short)
            await tool(owner, "update", id=draft["id"], base=1, request_id=request())
        else:
            await a.call(
                "canvas.source.edit",
                **host,
                base=1,
                request_id=request(),
                patches=[
                    {"file": "artifact.md", "start_byte": 0, "end_byte": 9, "text": ""}
                ],
            )

    if published_by == "legacy":
        await world.stop()
        ledger = (
            world.root
            / ".aegis"
            / "state"
            / "canvas-v5"
            / owner.log_id
            / f"{draft['id']}.json"
        )
        data = json.loads(ledger.read_text())
        data["revisions"][-1].pop("source_changes", None)
        ledger.write_text(json.dumps(data))
        await world.restart()

    async with Browser(browser_node(world)) as b:
        for start in (0, 9):
            result = value(
                await b.call(
                    "canvas.source.edit",
                    **host,
                    base=base,
                    request_id=request(),
                    patches=[
                        {
                            "file": "artifact.md",
                            "start_byte": start,
                            "end_byte": start + 5,
                            "text": "Changed",
                        }
                    ],
                )
            )
            print(result)
            assert result["status"] == "conflict" and result["current"] == base + 1
            assert result["conflicts"][0]["base_range"] == [0, 18]
            assert result["conflicts"][0]["published"] == block
        result = value(
            await b.call(
                "canvas.source.edit",
                **host,
                base=base,
                request_id=request(),
                patches=[
                    {
                        "file": "artifact.md",
                        "start_byte": 18,
                        "end_byte": 24,
                        "text": "Kept",
                    }
                ],
            )
        )
        assert result["status"] == "ok" and result["revision"] == base + 2
        latest = value(await b.call("canvas.source.read", **host))
        assert latest["files"] == {
            "artifact.md": block + "Kept\r\n",
            "artifact.css": "",
            "artifact.js": "",
        }


@pytest.mark.slow
@pytest.mark.parametrize(
    "agent_first", [False, True], ids=["human-first", "agent-first"]
)
@pytest.mark.parametrize(
    "size,count,overlap,repeated",
    [
        pytest.param(300, 32, False, False, id="budget-128"),
        pytest.param(300, 33, False, False, id="budget-132"),
        pytest.param(11833, 21, False, False, id="cells-1999946"),
        pytest.param(11834, 21, False, False, id="cells-2000115"),
        pytest.param(300, 32, True, False, id="true-overlap"),
        pytest.param(300, 32, False, True, id="repeated-budget-128"),
        pytest.param(300, 33, False, True, id="repeated-budget-132"),
        pytest.param(11833, 21, False, True, id="repeated-cells-1999946"),
        pytest.param(11834, 21, False, True, id="repeated-cells-2000115"),
        pytest.param(300, 33, True, True, id="repeated-budget-overlap"),
        pytest.param(11834, 21, True, True, id="repeated-cells-overlap"),
    ],
)
async def test_snapshot_diff_budget_preserves_disjoint_edits(
    world, size, count, overlap, repeated, agent_first
):
    owner, peer = await world.spawn(), await world.spawn()
    draft = await tool(owner, "create", title="Snapshot diff budget")
    address = {"owner": owner.log_id, "id": draft["id"]}
    host = {"log_id": owner.log_id, "artifact_id": draft["id"]}
    md = "artifact.md"
    base = "".join(chr(0x4E00 + i) for i in range(size))
    if repeated:
        base = base[0] * 2 + base[2:]
    agent_chars = list(base)
    for index, start in enumerate((10, size - 10 - count)):
        agent_chars[start : start + count] = [
            chr(0x9000 + index * count + i) for i in range(count)
        ]
    agent_text = "".join(agent_chars)
    at = 11 if overlap else size // 2
    marker = chr(0xA000)
    human_text = base[:at] + marker + base[at + 1 :]
    merged = agent_text[:at] + marker + agent_text[at + 1 :]
    write(draft, md, base)
    first = await tool(owner, "send", id=draft["id"])
    assert first["files"][md] == base
    copy = (await tool(peer, "checkout", **address, request_id=request()))["copy"]
    assert copy["base"] == 1
    write(copy, md, agent_text)

    update = {**address, "base": 1, "request_id": request()}
    byte_start = len(base[:at].encode())
    edit = {
        **host,
        "base": 1,
        "request_id": request(),
        "patches": [
            {
                "file": md,
                "start_byte": byte_start,
                "end_byte": byte_start + len(base[at].encode()),
                "text": marker,
            }
        ],
    }
    async with Browser(browser_node(world)) as browser:
        if agent_first:
            agent = await tool(peer, "update", **update)
            human = value(await browser.call("canvas.source.edit", **edit))
            earlier, later = agent, human
        else:
            human = value(await browser.call("canvas.source.edit", **edit))
            agent = await tool(peer, "update", **update)
            earlier, later = human, agent
        latest = value(await browser.call("canvas.source.read", **host))

    ranges = [item["base_range"] for item in later.get("conflicts", [])]
    print(f"first={earlier['status']} second={later['status']} ranges={ranges}")
    assert (earlier["status"], earlier["revision"]) == ("ok", 2)
    if overlap:
        assert (later["status"], later["base"], later["current"]) == ("conflict", 1, 2)
        assert ranges == [[30, 3 * (10 + count)]]
        assert later["proposal"][md] == (human_text if agent_first else agent_text)
        expected = agent_text if agent_first else human_text
    else:
        assert later["status"] == "ok", ranges
        assert later["revision"] == 3
        expected = merged

    head = 2 if overlap else 3
    assert latest["files"] == {md: expected, "artifact.css": "", "artifact.js": ""}
    assert len(latest["history"]) == head
    for reply, author in (
        (agent, {"session": peer.log_id}),
        (human, {"kind": "person"}),
    ):
        if reply["status"] == "ok":
            published = latest["history"][reply["revision"] - 1]["author"]
            assert all(published[key] == expected for key, expected in author.items())
    assert agent["copy"]["base"] == (2 if agent_first else 1 if overlap else 3)
    if agent["status"] == "ok":
        assert agent["copy_sync"] == "synced"
    expected_copy = agent_text if agent_first or overlap else merged
    copy_path = Path(agent["copy"]["paths"][md])
    assert copy_path.read_bytes() == expected_copy.encode()

    await world.restart()
    peer = world.session(peer.log_id)
    assert await tool(peer, "update", **update) == agent
    async with Browser(browser_node(world)) as browser:
        assert value(await browser.call("canvas.source.edit", **edit)) == human
        reopened = value(await browser.call("canvas.source.read", **host))
    assert reopened == latest
    assert copy_path.read_bytes() == expected_copy.encode()


@pytest.mark.parametrize("shared", ["aba", "acb"], ids=["repeated", "reordered"])
def test_snapshot_diff_over_budget_keeps_ambiguous_gap(shared):
    base = "x" * 40 + "abc" + "x" * 40
    proposal = "y" * 40 + shared + "y" * 40
    assert canvas_v5.diff(base, proposal) == [(0, len(base), proposal)]


def test_snapshot_diff_proves_ordered_shared_matches_before_banded_search(monkeypatch):
    def allocate_band(*args):
        pytest.fail("A proven alignment should not allocate a search band")

    monkeypatch.setattr(canvas_v5, "bytearray", allocate_band, raising=False)

    base = "".join(chr(0x4E00 + i) for i in range(11833))
    base = base[0] + base[:-1]
    proposal = base[:10] + "a" * 21 + base[31:-31] + "b" * 21 + base[-10:]
    assert canvas_v5.diff(base, proposal) == [
        (10, 31, "a" * 21),
        (len(base) - 31, len(base) - 10, "b" * 21),
    ]
    assert list(canvas_v5._stable_matches("a", "b", 2)) == []
    assert list(canvas_v5._stable_matches("ab", "ac", 1)) == []


@pytest.mark.slow
async def test_merged_receipt_uses_proposal_coordinates_on_replay(world):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Proposal coordinates")
    host = {"log_id": owner.log_id, "artifact_id": draft["id"]}
    md, css = "artifact.md", "artifact.css"
    write(draft, md, "head a cat")
    write(draft, css, "old")
    await tool(owner, "send", id=draft["id"])

    def patch(file, start, end, text):
        return dict(file=file, start_byte=start, end_byte=end, text=text)

    shared = patch(md, 5, 6, "an")
    proposal = dict(
        **host,
        base=1,
        request_id=request(),
        include_changes=True,
        patches=[patch(md, 0, 4, "🐈"), shared],
    )
    async with Browser(browser_node(world)) as browser:
        value(
            await browser.call(
                "canvas.source.edit",
                **host,
                base=1,
                request_id=request(),
                patches=[shared, patch(md, 7, 10, "cats"), patch(css, 0, 3, "new")],
            )
        )
        saved = value(await browser.call("canvas.source.edit", **proposal))
        assert saved == {
            "status": "ok",
            "revision": 3,
            "changes": {md: [[5, 8, "cats"]], css: [[0, 3, "new"]], "artifact.js": []},
        }
        assert (
            value(await browser.call("canvas.source.read", **host))["files"][md]
            == "🐈 an cats"
        )
    await world.restart()
    async with Browser(browser_node(world)) as browser:
        assert value(await browser.call("canvas.source.edit", **proposal)) == saved


@pytest.mark.parametrize("order", ["prepend", "append", "delete-first", "delete-last"])
async def test_composed_insertions_compete_as_one_range(world, order):
    agent = await world.spawn()
    draft = await tool(agent, "create", title="Composed insertions")
    md = "artifact.md"
    write(draft, md, "XFin" if order.startswith("delete") else "Fin")
    await tool(agent, "send", id=draft["id"])
    address = {"log_id": agent.log_id, "artifact_id": draft["id"]}

    async with Browser(browser_node(world)) as browser:

        async def edit(base, patches, key=None):
            return value(
                await browser.call(
                    "canvas.source.edit",
                    **address,
                    base=base,
                    request_id=key or request(),
                    include_changes=True,
                    patches=[
                        dict(file=md, start_byte=i, end_byte=j, text=text)
                        for i, j, text in patches
                    ],
                )
            )

        async def insert(base, at, text, key=None):
            return await edit(base, [(at, at, text)], key)

        base = 1
        combined = [[0, 0, "one two "]]
        if order.startswith("delete"):
            deletion = [(0, 1, "")]
            additions = [(0, 0, "one "), (1, 1, "two ")]
            first, second = (
                (deletion, additions)
                if order == "delete-first"
                else (additions, deletion)
            )
            assert (await edit(1, first))["revision"] == 2
            key = request()
            saved = await edit(1, second, key)
            assert saved["revision"] == 3
            assert await edit(1, second, key) == saved
            if order == "delete-last":
                assert saved["changes"][md] == combined
                current = value(await browser.call("canvas.source.read", **address))
                assert current["files"][md] == "one two Fin"
                return
            assert saved["changes"][md] == [[4, 5, ""]]
            base = 2
        else:
            prepend = order == "prepend"
            assert (await insert(1, 0, "two " if prepend else "one "))["revision"] == 2
            second_save = (
                await insert(2, 0, "one ") if prepend else await insert(2, 4, "two ")
            )
            assert second_save["revision"] == 3
        state = value(
            await browser.call("canvas.source.read", **address, changes_since=base)
        )
        assert state["files"][md] == "one two Fin"
        assert state["changes"][md] == combined

        for part in ("one ", "two "):
            different = await insert(base, 0, part)
            assert different["status"] == "conflict"
            assert different["conflicts"] == [
                dict(
                    file=md,
                    base_range=[0, 0],
                    original="",
                    published="one two ",
                    proposed=part,
                )
            ]

        same_key, other_key = request(), request()
        same = await insert(base, 0, "one two ", same_key)
        assert same["status"] == "ok" and same["changes"][md] == []
        other = await insert(base, 3, "!", other_key)
        assert other["status"] == "ok" and other["changes"][md] == state["changes"][md]
        assert await insert(base, 0, "one two ", same_key) == same
        assert await insert(base, 3, "!", other_key) == other
        current = value(await browser.call("canvas.source.read", **address))
        assert current["files"][md] == "one two Fin!"


def test_coincident_insertions_from_existing_ledger():
    md = "artifact.md"
    changes = {md: [[0, 0, "one "], [0, 0, "two "], [0, 1, "f"]]}
    original = {"files": {md: "Fin"}}
    published = {"files": {md: "one two fin"}, "source_changes": changes}
    receipt = {"status": "ok", "revision": 2, "changes": changes}
    doc = {"revisions": [original, published], "requests": {}}
    canvas_v5.remember(doc, "key", {}, receipt)
    expected = [(0, 0, "one two "), (0, 1, "f")]
    assert canvas_v5.published_changes(doc, 1, md) == expected
    assert canvas_v5.replay(doc, "key", {})["changes"][md] == expected
    assert len(changes[md]) == 3


@pytest.mark.parametrize("agent_first", [False, True])
@pytest.mark.parametrize("replacement", ["cats", "dog"])
async def test_work_copy_suffix_competes_with_source_replacement(
    world, agent_first, replacement
):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Work copy suffix")
    md, aid = "artifact.md", draft["id"]
    write(draft, md, "cat Fin")
    first = await tool(owner, "send", id=aid)
    write(first["copy"], md, "cats Fin")
    host = {"log_id": owner.log_id, "artifact_id": aid}
    update_key, edit_key = request(), request()
    async with Browser(browser_node(world)) as browser:

        async def edit():
            return value(
                await browser.call(
                    "canvas.source.edit",
                    **host,
                    base=1,
                    request_id=edit_key,
                    include_changes=True,
                    patches=[dict(file=md, start_byte=0, end_byte=3, text=replacement)],
                )
            )

        async def update():
            return await tool(owner, "update", id=aid, base=1, request_id=update_key)

        publish, reconcile = (update, edit) if agent_first else (edit, update)
        assert (await publish())["revision"] == 2
        result = await reconcile()
        assert await reconcile() == result
        read = value(await browser.call("canvas.source.read", **host, changes_since=1))
        published = "cats" if agent_first else replacement
        assert read["files"][md] == published + " Fin"
        assert read["changes"][md] == (
            [[3, 3, "s", "inferred"]] if agent_first else [[0, 3, replacement]]
        )
        if replacement == "cats":
            assert (
                result["status"] == "ok" and result["revision"] == read["revision"] == 3
            )
            if agent_first:
                assert result["changes"][md] == []
        else:
            assert result["status"] == "conflict" and read["revision"] == 2
            assert result["conflicts"] == [
                dict(
                    file=md,
                    base_range=[0, 3],
                    original="cat",
                    published=published,
                    proposed=replacement if agent_first else "cats",
                )
            ]


async def test_inferred_insertion_survives_shift_composition_and_replay(world):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Shifted work copy")
    md, aid = "artifact.md", draft["id"]
    write(draft, md, "a cat Fin")
    first = await tool(owner, "send", id=aid)
    write(first["copy"], md, "a cats Fin")
    host = {"log_id": owner.log_id, "artifact_id": aid}
    async with Browser(browser_node(world)) as browser:

        async def edit(base, start, end, text, key=None):
            return value(
                await browser.call(
                    "canvas.source.edit",
                    **host,
                    base=base,
                    request_id=key or request(),
                    include_changes=True,
                    patches=[dict(file=md, start_byte=start, end_byte=end, text=text)],
                )
            )

        assert (await edit(1, 0, 1, "the"))["revision"] == 2
        assert (await tool(owner, "update", id=aid, base=1, request_id=request()))[
            "revision"
        ] == 3
        key = request()
        saved = await edit(1, 0, 1, "the", key)
        assert saved["changes"][md] == [[7, 7, "s", "inferred"]]
        assert saved["revision"] == 4
        assert (await edit(2, 4, 7, "dog"))["status"] == "conflict"
        assert (await edit(2, 7, 7, "s"))["status"] == "ok"
        assert await edit(1, 0, 1, "the", key) == saved
        assert (
            value(await browser.call("canvas.source.read", **host))["files"][md]
            == "the cats Fin"
        )


def test_explicit_insertion_next_to_replacement_stays_independent():
    md = "artifact.md"
    files = dict.fromkeys(canvas_v5.NAMES, "") | {md: "cat Fin"}
    changes = {name: [] for name in canvas_v5.NAMES} | {md: [(3, 3, "s")]}
    doc = {
        "revisions": [
            {"id": 1, "files": files},
            {"id": 2, "files": files | {md: "cats Fin"}, "source_changes": changes},
        ]
    }
    proposal = files | {md: "dog Fin"}
    result, conflicts, effective = canvas_v5.merge(
        doc, 1, proposal, changes | {md: [(0, 3, "dog")]}
    )
    assert result[md] == "dogs Fin" and not conflicts
    assert effective[md] == [(0, 3, "dog")]


@pytest.mark.parametrize("at", [0, 4])
def test_ambiguous_snapshot_insertion_keeps_both_endpoints(at):
    md = "artifact.md"
    files = dict.fromkeys(canvas_v5.NAMES, "") | {md: "cat Fin"}
    changes = {name: [] for name in canvas_v5.NAMES}
    doc = {
        "revisions": [
            {"id": 1, "files": files},
            {"id": 2, "files": files | {md: "cat cat Fin"}},
            {
                "id": 3,
                "files": files | {md: "cat cat Fin!"},
                "source_changes": changes | {md: [(11, 11, "!")]},
            },
        ]
    }
    assert canvas_v5.published_changes(doc, 1, md) == [
        (0, 4, "cat cat ", "inferred"),
        (7, 7, "!"),
    ]
    for word in ("cat ", "dog "):
        files_at_base = files[md]
        proposed = files | {md: files_at_base[:at] + word + files_at_base[at:]}
        receipt = {}
        merged, conflicts, effective = canvas_v5.merge(
            doc, 1, proposed, changes | {md: [(at, at, word)]}, intervening=receipt
        )
        if word == "cat ":
            assert not conflicts and merged[md] == "cat cat Fin!"
            assert effective[md] == []
            assert receipt[md] == [(11, 11, "!")]
        else:
            assert conflicts == [
                dict(
                    file=md,
                    base_range=[0, 4],
                    original="cat ",
                    published="cat cat ",
                    proposed=proposed[md][:8],
                )
            ]


async def test_compact_source_ranges_are_atomic_and_replayable(world):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Large independent edits")
    md, css = "artifact.md", "artifact.css"
    original = "éx" * 1025
    write(draft, md, original)
    await tool(owner, "send", id=draft["id"])
    host = dict(log_id=owner.log_id, artifact_id=draft["id"])
    async with Browser(browser_node(world)) as browser:

        async def edit(patches, key=None):
            return await browser.call(
                "canvas.source.edit",
                **host,
                base=1,
                request_id=key or request(),
                include_changes=True,
                patches=patches,
            )

        for ranges in (
            [[0, 1, "", 1025]],
            [[0, 3, "", 1026]],
            [[0, 0, "a"], [0, 0, "b"]],
        ):
            rejected = await edit({md: ranges, css: [[0, 0, "bad"]]})
            assert rejected["error"]["code"] == "invalid_range"
        before = value(await browser.call("canvas.source.read", **host))
        assert before["revision"] == 1 and before["files"][css] == ""
        first = value(await edit([dict(file=md, start_byte=0, end_byte=2, text="ü")]))
        assert first["revision"] == 2
        conflict = value(await edit({md: [[0, 2, "", 1]], css: [[0, 0, "bad"]]}))
        assert conflict["status"] == "conflict"
        assert (
            value(await browser.call("canvas.source.read", **host))["files"][css] == ""
        )
        key = request()
        ranges = {md: [[2, 1, ""]] * 1025, css: [[0, 0, "/* good */", "inferred"]]}
        result = value(await edit(ranges, key))
        assert result["revision"] == 3 and result["changes"][md] == [[0, 1, "ü"]]
        assert value(await edit(ranges, key)) == result
        current = value(
            await browser.call("canvas.source.read", **host, changes_since=2)
        )
        assert current["revision"] == 3
        assert current["files"][md] == "ü" + "é" * 1024
        assert current["files"][css] == "/* good */"
        assert len(current["changes"][md]) == 1025
        assert current["changes"][css] == [[0, 0, "/* good */", "inferred"]]


@pytest.mark.parametrize(
    "original,left,right,expected",
    [
        ("a\rXY\nb", [(2, 3, "")], [(3, 4, "")], "a\r\r\nb"),
        ("🌱\rXY\nb", [(0, 1, "abc"), (2, 3, "")], [(3, 4, "")], "abc\r\r\nb"),
        ("aXYb", [(1, 2, "\r")], [(2, 3, "\n")], "a\r\r\nb"),
        (
            "aXYbXYc",
            [(1, 2, "\r"), (4, 5, "\r")],
            [(2, 3, "\n"), (5, 6, "\n")],
            "a\r\r\nb\r\r\nc",
        ),
        ("a\rX\nb", [(2, 3, "")], [(4, 5, "B")], "a\r\nB"),
        ("a\r\nb", [(0, 2, "Z\r")], [(2, 4, "\nB")], "Z\r\nB"),
    ],
)
def test_merge_keeps_breaks_and_reconstructs_both_change_sets(
    original, left, right, expected
):
    md = "artifact.md"

    def files(text):
        return dict.fromkeys(canvas_v5.NAMES, "") | {md: text}

    def patches(changes):
        return {name: changes if name == md else [] for name in canvas_v5.NAMES}

    def apply(text, edits):
        return canvas_v5.apply(text, edits, 0, len(text))

    for first, second in [(left, right), (right, left)]:
        published = apply(original, first)
        proposal = apply(original, second)
        revisions = [
            {"id": 1, "files": files(original)},
            {"id": 2, "files": files(published), "source_changes": patches(first)},
        ]
        doc = {"revisions": revisions}
        receipt = {}
        args = doc, 1, files(proposal), patches(second)
        merged, conflicts, effective = canvas_v5.merge(*args, intervening=receipt)
        assert not conflicts and merged[md] == expected
        assert canvas_v5.merge(*args) == (merged, conflicts, effective)
        assert apply(published, effective[md]) == expected
        assert apply(proposal, receipt[md]) == expected
        revisions.append({"id": 3, "files": merged, "source_changes": effective})
        assert apply(original, canvas_v5.published_changes(doc, 1, md)) == expected
