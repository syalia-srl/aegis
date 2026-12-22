"""Canvas correction through a released CLI and the local canary model."""

import pytest

from ..conftest import until
from .fakemodel import Call, Rule, Say, Shell

pytestmark = pytest.mark.live


@pytest.mark.parametrize("setup", ["codex"], indirect=True)
async def test_canvas_steers_before_the_next_dependent_action(canary):
    canary.model.script(
        Rule(
            "CANARY-CANVAS-OPEN",
            [
                Call(
                    "table_send",
                    {
                        "title": "Inputs",
                        "columns": ["Input"],
                        "rows": [[""]],
                        "edit": True,
                    },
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
        "markdown.state",
        params
        | dict(
            revision=1,
            version=0,
            value=dict(
                response=dict(
                    columns=[dict(id="input", label="Input")],
                    rows=[["CANARY-CANVAS-CORRECTION"]],
                )
            ),
        ),
    )
    sent = await call(
        "markdown.send",
        params
        | dict(
            revision=1,
            version=1,
            attachments=[],
            nonce="00000000-0000-0000-0000-000000000002",
        ),
    )
    assert sent["accepted"] and session.status == "working"
    await until(lambda: session.status == "idle", timeout=60, what="the corrected turn")
    assert (canary.root / "canvas-result.txt").read_text() == "corrected"
    assert not any(
        "printf obsolete" in str(row.get("detail")) for row in session.entries()
    )
