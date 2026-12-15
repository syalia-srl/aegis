"""Canvas tools through a released CLI and the local canary model."""

import json
import shlex
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from ..conftest import until
from .fakemodel import Call, Rule, Say, Shell
from .test_harnesses import said, tools


@pytest.mark.live
@pytest.mark.parametrize("setup", ["codex"], indirect=True)
async def test_canvas_steers_before_the_next_dependent_action(canary):
    canary.model.script(
        Rule(
            "CANARY-CANVAS-OPEN",
            [
                Call(
                    "table_send", {"title": "Inputs", "columns": ["Input"], "rows": []}
                ),
                Say("Table opened"),
            ],
        ),
        Rule(
            "CANARY-CANVAS-BUSY",
            [
                Shell("sleep 5"),
                Shell("printf obsolete > canvas-result.txt"),
                Say("Original instruction executed"),
            ],
        ),
        Rule(
            "CANARY-CANVAS-CORRECTION",
            [
                Shell("printf corrected > canvas-result.txt"),
                Say("Correction executed"),
            ],
        ),
    )
    session = await canary.spawn()
    await canary.send(session, "CANARY-CANVAS-OPEN")
    await until(lambda: session.status == "idle", timeout=60, what="table creation")
    (card,) = [row for row in session.entries() if row["kind"] == "artifact"]
    await canary.send(session, "CANARY-CANVAS-BUSY")
    await until(
        lambda: any(
            e["kind"] == "tool" and e["status"] == "running" for e in session.entries()
        ),
        timeout=60,
        what="the original instruction's running shell tool",
    )

    call = canary.app.registry.call
    params = {"log_id": session.log_id, "artifact_id": card["id"]}
    await call(
        "canvas.edit",
        params
        | {
            "since": 0,
            "nonce": "00000000-0000-0000-0000-000000000001",
            "edit": {
                "kind": "text",
                "block": "intro",
                "text": "CANARY-CANVAS-CORRECTION",
            },
        },
    )
    sent = await call(
        "canvas.send",
        params
        | {
            "revision": 1,
            "nonce": "00000000-0000-0000-0000-000000000002",
        },
    )
    assert sent["accepted"] and session.status == "working"
    await until(lambda: session.status == "idle", timeout=60, what="the corrected turn")
    assert (canary.root / "canvas-result.txt").read_text() == "corrected"
    assert not any(
        "printf obsolete" in str(row.get("detail")) for row in session.entries()
    )


@pytest.mark.canary
@pytest.mark.parametrize("setup", ["codex"], indirect=True)
async def test_canvas_v5_default_create_and_publish(
    canary, monkeypatch, record_property
):
    results = {}
    record = canary.model._record

    def capture(api, body, convo, reply):
        record(api, body, convo, reply)
        if convo.tool_results:
            assert api == "responses"
            results[convo.last_person] = convo

    monkeypatch.setattr(canary.model, "_record", capture)
    session = await canary.spawn()

    async def call(marker, *calls):
        done = marker + "-DONE"
        canary.model.script(Rule(marker, [*calls, Say(done)]))
        await canary.send(session, marker)
        await until(
            lambda: said(session, done) and session.status == "idle",
            timeout=60,
            what=marker,
        )
        convo = results[marker]
        mcp_calls = [
            name.rsplit("::", 1)[-1].rsplit("__", 1)[-1] for name in convo.called
        ]
        expected = [step.tool for step in calls if isinstance(step, Call)]
        assert [name for name in mcp_calls if name in expected] == expected
        record_property(
            marker, json.dumps({"api": "responses", "called": convo.called})
        )
        return [json.loads(result) for result in convo.tool_results]

    def payload(output):
        # Codex can prepend a separate timing block to the MCP text result.
        return json.loads(output[-1]["text"])

    (created,) = await call(
        "CANARY-V5-CREATE", Call("artifact_create", {"title": "Field notes"})
    )
    draft = payload(created)
    assert draft["format"] == "canvas_v5"
    assert draft["owner"] == session.log_id and draft["base"] == 0
    files = {
        "artifact.md": "# Field notes\n\nThree samples.\n",
        "artifact.css": "p { color: teal; }\n",
        "artifact.js": "aegis.ready(() => {});\n",
    }
    assert draft["paths"].keys() == files.keys()
    writes = []
    for name, path in draft["paths"].items():
        work_file = Path(path)
        assert work_file.name == name and work_file.is_file()
        writes.append(f"printf %s {shlex.quote(files[name])} > {shlex.quote(path)}")

    address = {"id": draft["id"]}
    request_id = str(uuid4())
    send = Call("artifact_send", address | {"request_id": request_id})
    markdown_path = shlex.quote(draft["paths"]["artifact.md"])
    _, published, replayed, _, read = await call(
        "CANARY-V5-PUBLISH",
        Shell(" && ".join(writes)),
        send,
        send,
        Shell(f"printf %s 'Unpublished draft' > {markdown_path}"),
        Call("artifact_read", address),
    )
    assert Path(draft["paths"]["artifact.md"]).read_text() == "Unpublished draft"
    receipt, snapshot = payload(published), payload(read)
    assert receipt == payload(replayed)
    assert receipt["status"] == "ok" and receipt["initial_mode"] == "interact"
    assert receipt["recipient"] == receipt["owner"] == session.log_id
    assert (
        receipt["message_permission"] == "manual" and receipt["network_origins"] == []
    )
    assert receipt["id"] == draft["id"]
    assert receipt["revision"] == receipt["published_revision"] == 1
    assert receipt["files"] == files
    assert receipt["digests"] == {
        name: sha256(source.encode()).hexdigest() for name, source in files.items()
    }
    for key in ("id", "owner", "revision", "files", "digests"):
        assert snapshot[key] == receipt[key]
    (revision,) = snapshot["history"]
    assert revision["request_id"] == request_id
    assert revision["author"]["kind"] == "agent"
    assert revision["author"]["session"] == session.log_id
    (card,) = [row for row in session.entries() if row["kind"] == "artifact"]
    assert card["id"] == draft["id"]
    assert card["detail"]["canvas_revision"] == 1
    assert all(row["status"] == "ok" for row in tools(session))
    record_property(
        "canvas_receipt",
        json.dumps({"request_id": request_id, "receipt": receipt, "card": card}),
    )
