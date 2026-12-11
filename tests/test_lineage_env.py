"""The session lineage in a child's environment (#1244): ``session_env`` applies and
strips the six names; a session computes them at every start."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from aegis.harness import LINEAGE_VARS, Launch, session_env

from .conftest import until
from .test_agents import CONFIG, World, mcp, turn
from .test_schedules_e2e import create, frozen, runs, tick
from .test_workflow_store import BY
from .test_workflows_e2e import RESULT, flow, ok
from .test_workflows_launch import TOKEN


def launch(**kw) -> Launch:
    defaults = dict(
        cwd=Path("."),
        model="m",
        effort="low",
        permission="full",
        resume_id=None,
        mcp=None,
        system_prompt=None,
        stderr_path=Path("stderr.log"),
        on_line=lambda line: None,
        on_exit=lambda code, tail: None,
    )
    return Launch(**(defaults | kw))


def test_lineage_is_set_and_the_inherited_one_is_stripped():
    base = {"PATH": "/bin", "AEGIS_CONTINUES": "outer", "AEGIS_QUEUE_TASK": "t-outer"}
    env = session_env(launch(log_id="L1", lineage={"AEGIS_SPAWNED_BY": "P1"}), base)
    assert env["AEGIS_SESSION"] == "L1" and env["AEGIS_SPAWNED_BY"] == "P1"
    assert "AEGIS_CONTINUES" not in env and "AEGIS_QUEUE_TASK" not in env
    assert env["PATH"] == "/bin"


def test_a_hosts_env_cannot_forge_lineage():
    env = session_env(
        launch(log_id="L1", env={"AEGIS_CONTINUES": "forged", "X": "1"}), {}
    )
    assert "AEGIS_CONTINUES" not in env and env["X"] == "1"
    env = session_env(
        launch(
            log_id="L1",
            env={"AEGIS_CONTINUES": "forged"},
            lineage={"AEGIS_CONTINUES": "real"},
        ),
        {},
    )
    assert env["AEGIS_CONTINUES"] == "real"


def test_a_probe_launch_is_stripped_too(monkeypatch):
    assert session_env(launch(log_id=None), {"A": "1", "AEGIS_WORKFLOW_RUN": "r"}) == {
        "A": "1"
    }
    for k in LINEAGE_VARS:
        monkeypatch.delenv(k, raising=False)
    assert session_env(launch(log_id=None)) is None  # inherit, nothing to strip
    monkeypatch.setenv("AEGIS_SCHEDULE_RUN", "outer#1")
    env = session_env(launch(log_id=None))
    assert env is not None and "AEGIS_SCHEDULE_RUN" not in env


# -- a session computes its lineage at every start ---------------------------------
@pytest.fixture
async def world(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await World(tmp_path, fake_claude).start()
    yield w
    await w.stop()


@pytest.fixture
def env_log(tmp_path, monkeypatch) -> Path:
    """The file the fake claude writes each start's AEGIS_ variables to."""
    path = tmp_path / "env.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_ENV_LOG", str(path))
    return path


async def envs(path: Path, log_id: str) -> list[dict]:
    """The records of the processes started for ``log_id``; waits for one."""

    def read() -> list[dict]:
        if not path.exists():
            return []
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        return [r for r in rows if r.get("AEGIS_SESSION") == log_id]

    await until(read, 8, f"a process started for {log_id}")
    return read()


def LIN(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if k != "AEGIS_SESSION"}


async def lineage(path: Path, s) -> dict:
    """The lineage of the first process started for session ``s`` (or a log id)."""
    return LIN((await envs(path, getattr(s, "log_id", s)))[0])


def child_of(world, parent):
    return next(
        (
            s
            for s in world.app.sessions.sessions.values()
            if s.spec.spawned_by == parent.log_id
        ),
        None,
    )


async def test_a_persons_session_has_none(world, env_log):
    s = await world.spawn()
    assert await lineage(env_log, s) == {}


async def test_the_servers_own_lineage_does_not_leak(world, env_log, monkeypatch):
    for k in LINEAGE_VARS:
        monkeypatch.setenv(k, "outer")
    s = await world.spawn()
    assert await lineage(env_log, s) == {}


async def test_an_agent_spawn_names_its_parent(world, env_log):
    a = await world.spawn()
    await turn(a, mcp("session_spawn", agent="opus"))
    await until(lambda: child_of(world, a), 8, "the child")
    assert await lineage(env_log, child_of(world, a)) == {"AEGIS_SPAWNED_BY": a.log_id}


async def test_a_continuation_names_the_session_it_continues(world, env_log):
    a = await world.spawn()
    await turn(a, mcp("session_handoff", msg="go on"))
    await until(
        lambda: any(
            s.spec.continues == a.log_id for s in world.app.sessions.sessions.values()
        ),
        8,
        "the new session",
    )
    b = next(
        s for s in world.app.sessions.sessions.values() if s.spec.continues == a.log_id
    )
    assert await lineage(env_log, b) == {"AEGIS_CONTINUES": a.log_id}


async def test_a_queue_worker_names_its_task(world, env_log):
    a = await world.spawn()
    said = await turn(a, mcp("queue_enqueue", queue="general", payload="hello"))
    task_id = ok(said)["task_id"]
    t = world.app.queues.tasks[task_id]
    await until(lambda: t.worker, 8, "the worker")
    # started_by is not exported: only the task names the worker's origin.
    assert await lineage(env_log, t.worker) == {"AEGIS_QUEUE_TASK": task_id}


async def test_a_workflow_node_names_its_run(world, env_log):
    main = await world.spawn()
    armed = ok(
        await turn(main, mcp("workflow_arm", definition=flow(RESULT, RESULT), args={}))
    )
    run = armed["run"]
    await world.app.registry.call("workflow.approve", {"run": run})
    wf = world.app.workflows
    await until(lambda: wf.runs[run].status == "done", timeout=20)
    st = wf.runs[run]
    for node in ("one", "two"):
        got = await lineage(env_log, st.nodes[node])
        assert got == {"AEGIS_WORKFLOW_RUN": run, "AEGIS_SPAWNED_BY": main.log_id}


async def test_a_scheduled_session_and_its_child_name_the_schedule_run(world, env_log):
    t = frozen(world)
    create(
        world,
        "nightly-run",
        mcp("session_spawn", agent="opus"),
        fire={"agent": "opus", "spawn": True},
    )
    await tick(world, t)
    (fired,) = runs(world, "nightly-run", "fired")
    ses = world.app.sessions.sessions[fired["log_id"]]
    await until(lambda: child_of(world, ses), 10, "the child")
    want = {"AEGIS_SCHEDULE_RUN": f"nightly-run#{ses.schedule['run']}"}
    assert await lineage(env_log, ses) == want
    assert await lineage(env_log, child_of(world, ses)) == {
        **want,
        "AEGIS_SPAWNED_BY": ses.log_id,
    }


async def test_a_node_of_a_scheduled_workflow_names_the_schedule_run(world, env_log):
    text = flow(RESULT, RESULT)
    world.app.saved.save(text, world.app.workflows._agents(), BY)
    t = frozen(world)
    create(world, "nightly-run", "/workflow two-steps go [[slow]]")
    await tick(world, t)
    (fired,) = runs(world, "nightly-run", "fired")
    ses = world.app.sessions.sessions[fired["log_id"]]

    def launch_turn():
        return [
            e["md"]
            for e in ses.entries()
            if e["kind"] == "inbox" and "launches the saved workflow" in e["md"]
        ]

    await until(launch_turn, 10, "the launch turn")
    tok = TOKEN.search(launch_turn()[0]).group(1)
    wf = world.app.workflows
    st = wf.arm_launched(ses, "two-steps", {}, tok)
    await until(lambda: st.status == "done", timeout=20)
    assert await lineage(env_log, st.nodes["one"]) == {
        "AEGIS_WORKFLOW_RUN": st.run,
        "AEGIS_SPAWNED_BY": ses.log_id,
        "AEGIS_SCHEDULE_RUN": f"nightly-run#{ses.schedule['run']}",
    }


async def test_a_spawn_from_a_linked_server_names_its_asker(world, env_log):
    s = await world.spawn()
    assert await lineage(env_log, s) == {}
    s.spec = dataclasses.replace(s.spec, spawned_from="calm-hopper@far")
    await world.app.registry.call("session.restart", {"log_id": s.log_id})
    await until(lambda: len(_all(env_log, s)) == 2, 8, "the second process")
    assert LIN(_all(env_log, s)[-1]) == {"AEGIS_SPAWNED_FROM": "calm-hopper@far"}


def _all(path: Path, s) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return [r for r in rows if r.get("AEGIS_SESSION") == s.log_id]
