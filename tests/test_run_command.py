"""``aegis run``: one agent, one prompt, one value, and the exit codes.

The app runs under uvicorn in the test's loop and sessions run the fake claude.
The operation is called as a person and as an agent, and the CLI is invoked in a
thread because it calls ``asyncio.run``.
"""

import asyncio
import dataclasses
import hashlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis import cli
from aegis.ops import Caller, OpError

from .test_agents import World

CONFIG = """\
default_agent: opus
agents:
  opus: {harness: claude-code, model: opus, effort: high, permission: full}
  writer: {harness: claude-code, model: opus, effort: high, permission: write}
  narrow:
    harness: claude-code
    model: opus
    effort: high
    permission: full
    tools: {agents: [writer]}
"""

SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {"answer": {"type": "integer"}},
        "required": ["answer"],
        "additionalProperties": False,
    }
)


@pytest.fixture
async def world(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await World(tmp_path, fake_claude).start()
    yield w
    await w.stop()


async def call(world, **params):
    params.setdefault("agent", "opus")
    params.setdefault("cwd", str(world.root))
    params.setdefault("timeout_s", 15)
    return await world.app.registry.call("run", params, Caller("user"))


def prose(s) -> list[str]:
    return [e["md"] for e in s.entries() if e["kind"] == "prose"]


async def test_a_valid_value_is_printed_and_the_session_closes(world):
    r = await call(world, prompt='/json {"answer": 42}', schema=SCHEMA)
    assert r["exit"] == 0, r
    assert r["value"] == {"answer": 42}
    assert r["agent"] == "opus" and r["model"] == "opus"
    assert r["schema_sha256"] == hashlib.sha256(SCHEMA.encode()).hexdigest()
    assert r["session"] not in world.app.sessions.sessions


async def test_a_non_empty_text_run_needs_no_schema(world):
    r = await call(world, prompt="/md hello there")
    assert r["exit"] == 0, r
    assert r["value"] == "hello there"
    assert r["schema_sha256"] is None


async def test_prose_instead_of_json_is_exit_11_after_retries(world):
    r = await call(
        world,
        prompt="/jsonschema not json => still not json",
        schema=SCHEMA,
        retries=1,
    )
    assert r["exit"] == 11, r
    assert "not JSON" in r["error"]
    assert r["text"] == "still not json"
    # A failure closes the session too; only --keep leaves it open.
    assert r["session"] not in world.app.sessions.sessions


async def test_a_missing_field_is_corrected_on_retry(world):
    r = await call(
        world,
        prompt='/jsonschema {"answer": "no"} => {"answer": 42}',
        schema=SCHEMA,
        retries=2,
    )
    assert r["exit"] == 0, r
    assert r["value"] == {"answer": 42}
    assert r["session"] not in world.app.sessions.sessions


async def test_a_schema_violation_after_retries_is_exit_12(world):
    r = await call(
        world,
        prompt='/jsonschema {"answer": "no"} => {"answer": "still no"}',
        schema=SCHEMA,
        retries=1,
    )
    assert r["exit"] == 12, r
    assert "$.answer" in r["error"]


async def test_a_lone_fenced_json_block_is_the_whole_message(world):
    r = await call(
        world,
        prompt='/json ```json\\n{"answer": 7}\\n```',
        schema=SCHEMA,
    )
    assert r["exit"] == 0, r
    assert r["value"] == {"answer": 7}


async def test_a_session_with_no_final_message_is_exit_10(world):
    r = await call(world, prompt="/clear")
    assert r["exit"] == 10, r
    assert "no final message" in r["error"]


async def test_a_slow_run_times_out_and_is_interrupted(world):
    r = await call(world, prompt="/busy 5", timeout_s=1)
    assert r["exit"] == 13, r
    assert "did not finish" in r["error"]
    assert r["session"] not in world.app.sessions.sessions


async def test_a_failed_run_closes_its_session_unless_keep(world):
    failed = await call(world, prompt="/exit 1")
    assert failed["exit"] == 14, failed
    assert failed["session"] not in world.app.sessions.sessions

    kept = await call(world, prompt="/exit 1", keep=True)
    assert kept["exit"] == 14, kept
    assert kept["session"] in world.app.sessions.sessions
    await world.app.sessions.close(kept["session"])


async def test_keep_leaves_the_session_open_and_meta_has_no_value(world, tmp_path):
    meta = tmp_path / "run.json"
    result = await asyncio.to_thread(
        CliRunner().invoke,
        cli.app,
        [
            "run",
            "--root",
            str(world.root),
            "--port",
            str(world.port),
            "--agent",
            "opus",
            "--prompt",
            '/json {"answer": 42}',
            "--schema",
            str(write_schema(tmp_path)),
            "--cwd",
            str(world.root),
            "--keep",
            "--meta",
            str(meta),
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"answer": 42}
    record = json.loads(meta.read_text())
    assert set(record) == {
        "session",
        "agent",
        "model",
        "exit",
        "duration_ms",
        "schema_sha256",
    }
    assert record["session"] in world.app.sessions.sessions


async def test_the_cli_exits_with_the_contract_code(world, tmp_path):
    schema = write_schema(tmp_path)
    bad = await asyncio.to_thread(
        CliRunner().invoke,
        cli.app,
        [
            "run",
            "--root",
            str(world.root),
            "--port",
            str(world.port),
            "--agent",
            "opus",
            "--prompt",
            "/jsonschema prose => prose still",
            "--schema",
            str(schema),
            "--retries",
            "0",
            "--cwd",
            str(world.root),
        ],
    )
    assert bad.exit_code == 11, bad.output
    assert "not JSON" in bad.output


async def test_a_scoped_agent_cannot_run_an_agent_outside_its_scope(world):
    r = await world.app.registry.call("session.spawn", {"agent": "narrow"})
    parent = world.app.sessions.sessions[r["log_id"]]
    caller = Caller("agent", parent.log_id)
    with pytest.raises(OpError) as e:
        await world.app.registry.call(
            "run",
            {"agent": "opus", "prompt": "/md hi", "cwd": str(world.root)},
            caller,
        )
    assert e.value.code == "out_of_scope"
    allowed = await world.app.registry.call(
        "run",
        {"agent": "writer", "prompt": "/md hi", "cwd": str(world.root)},
        caller,
    )
    assert allowed["exit"] == 0, allowed


async def test_the_flag_cannot_raise_the_agents_configured_permission(world):
    r = await world.app.registry.call("session.spawn", {"agent": "opus"})
    parent = world.app.sessions.sessions[r["log_id"]]
    out = await world.app.registry.call(
        "run",
        {
            "agent": "writer",
            "prompt": "/md hi",
            "cwd": str(world.root),
            "permission": "full",
            "keep": True,
        },
        Caller("agent", parent.log_id),
    )
    child = world.app.sessions.sessions[out["session"]]
    assert child.spec.permission == "write"
    await world.app.sessions.close(child.log_id)


async def test_the_cli_exits_15_when_the_run_is_refused(world):
    refused = await asyncio.to_thread(
        CliRunner().invoke,
        cli.app,
        [
            "run",
            "--root",
            str(world.root),
            "--port",
            str(world.port),
            "--agent",
            "opus",
            "--prompt",
            "/md hi",
            "--cwd",
            str(world.root),
        ],
        env={"AEGIS_RUN_DEPTH": "4"},
    )
    assert refused.exit_code == 15, refused.output
    assert "depth 3" in refused.output


async def test_the_cli_exits_15_with_no_server(tmp_path):
    result = await asyncio.to_thread(
        CliRunner().invoke,
        cli.app,
        [
            "run",
            "--root",
            str(tmp_path),
            "--agent",
            "opus",
            "--prompt",
            "/md hi",
        ],
    )
    assert result.exit_code == 15, result.output
    assert "no aegis server" in result.output


async def test_the_cli_exits_14_when_the_harness_fails(world):
    failed = await asyncio.to_thread(
        CliRunner().invoke,
        cli.app,
        [
            "run",
            "--root",
            str(world.root),
            "--port",
            str(world.port),
            "--agent",
            "opus",
            "--prompt",
            "/exit 1",
            "--cwd",
            str(world.root),
        ],
    )
    assert failed.exit_code == 14, failed.output
    assert "harness or the session failed" in failed.output


async def test_depth_4_is_refused(world):
    with pytest.raises(OpError) as e:
        await call(world, prompt="/md hi", depth=4)
    assert e.value.code == "run_depth"


async def test_an_agent_cannot_run_itself(world):
    r = await world.app.registry.call("session.spawn", {"agent": "opus"})
    parent = world.app.sessions.sessions[r["log_id"]]
    with pytest.raises(OpError) as e:
        await world.app.registry.call(
            "run",
            {
                "agent": "opus",
                "prompt": "/md hi",
                "cwd": str(world.root),
                "timeout_s": 10,
            },
            Caller("agent", parent.log_id),
        )
    assert e.value.code == "run_self"


async def test_an_agent_run_is_capped_at_the_callers_permission(world):
    r = await world.app.registry.call("session.spawn", {"agent": "writer"})
    parent = world.app.sessions.sessions[r["log_id"]]
    out = await world.app.registry.call(
        "run",
        {
            "agent": "opus",
            "prompt": '/json {"answer": 1}',
            "schema": SCHEMA,
            "cwd": str(world.root),
            "timeout_s": 10,
            "keep": True,
        },
        Caller("agent", parent.log_id),
    )
    child = world.app.sessions.sessions[out["session"]]
    assert child.spec.permission == "write"
    await world.app.sessions.close(child.log_id)


async def test_an_agents_depth_comes_from_its_session_tag(world):
    r = await world.app.registry.call("session.spawn", {"agent": "opus"})
    parent = world.app.sessions.sessions[r["log_id"]]
    parent.spec = dataclasses.replace(parent.spec, tags={"aegis.run.depth": "4"})
    with pytest.raises(OpError) as e:
        await world.app.registry.call(
            "run",
            {
                "agent": "opus",
                "prompt": "/md hi",
                "cwd": str(world.root),
                "timeout_s": 10,
            },
            Caller("agent", parent.log_id),
        )
    assert e.value.code == "run_depth"


def write_schema(tmp_path: Path) -> Path:
    path = tmp_path / "schema.json"
    path.write_text(SCHEMA)
    return path
