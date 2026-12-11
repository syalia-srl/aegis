"""SCOPE-2: an automatic workflow retry stays on the same quota.

``tests/test_scope2_cascade.py`` covers a session's own turn. A workflow
node's ``retries`` is a second automatic entry point: it spawns the same step
of the same run again. That used to start from the agent's cascade, so once a
quota failure cooled the model the retry picked the next one: the same task
continued on another provider's quota.

These tests drive the real engine with a persisted run. A quota-bound retry
must stay on the model whose quota failed (or wait for it), including after a
restart; a non-quota availability error may still use another model, and a new
task the person starts is not held back.
"""

import pytest

from aegis import cascade

from .conftest import until
from .test_agents import World, mcp, turn
from .test_workflows_e2e import ok

CONFIG = """\
default_agent: main
agents:
  main: {harness: claude-code, model: opus, effort: high, permission: full}
  mixed:
    harness: opencode
    models: [opencode/zen-free, anthropic/claude-sonnet]
    effort: high
    permission: full
workflows: {max_agents: 2}
"""

ONE = (
    "id: probe\n"
    "title: Probe\n"
    "say: Probe.\n"
    "root: {agent: {agent: mixed, prompt: 'hello'}, id: w, retries: 1, say: Work.}\n"
)


@pytest.fixture
async def world(tmp_path, fake_claude, fake_opencode):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await World(tmp_path, fake_claude, fake_opencode).start()
    yield w
    await w.stop()


async def arm(world, definition: str = ONE) -> str:
    """Arm and approve a one-node run, as a person does."""
    r = await world.app.registry.call("session.spawn", {"agent": "main"})
    main = world.session(r["log_id"])
    run = ok(await turn(main, mcp("workflow_arm", definition=definition)))["run"]
    await world.app.registry.call("workflow.approve", {"run": run})
    return run


def attempts(world, node: str = "w") -> list[dict]:
    metas, _ = world.app.sessions.metas.read_all()
    return [m for m in metas if (m.get("workflow") or {}).get("node") == node]


def status(world, run: str, node: str = "w") -> str:
    n = world.app.workflows.runs[run].nodes.get(node)
    return n.status if n is not None else ""


def blocked(s) -> bool:
    return any(
        e["kind"] == "system" and str(e.get("summary", "")).startswith("cascade")
        for e in s.entries()
    )


async def test_a_quota_retry_stays_on_the_model_whose_quota_failed(world, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode/zen-free")
    # The retry may wait for the model to cool; make that wait short.
    monkeypatch.setattr(cascade, "DEFAULT_COOL_S", 0.05)
    run = await arm(world)
    await until(
        lambda: status(world, run) == "failed",
        timeout=60,
        what="the node to exhaust its retries",
    )
    rows = attempts(world)
    assert len(rows) == 2, rows
    assert {m["model"] for m in rows} == {"opencode/zen-free"}, rows


async def test_a_quota_retry_stays_on_its_model_across_a_restart(world, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode/zen-free")
    # Long enough that the retry is still held when the server restarts.
    monkeypatch.setattr(cascade, "DEFAULT_COOL_S", 600.0)
    run = await arm(world)

    def retrying() -> bool:
        return any(
            "Retrying" in (r.get("text") or "")
            for r in world.app.workflows.runs[run].story
        )

    await until(retrying, timeout=60, what="the first attempt to fail")
    await world.restart()
    await until(
        lambda: status(world, run) == "failed",
        timeout=60,
        what="the restored run to exhaust its retries",
    )
    rows = attempts(world)
    assert len(rows) == 2, rows
    assert {m["model"] for m in rows} == {"opencode/zen-free"}, rows


async def test_a_workflow_node_may_fall_across_providers_on_an_outage(
    world, monkeypatch
):
    monkeypatch.setenv("FAKE_OPENCODE_UNAVAILABLE", "opencode/zen-free")
    run = await arm(world)
    await until(
        lambda: status(world, run) == "failed",
        timeout=60,
        what="the node to fail without a result",
    )
    # A 503 is an availability failure, not a quota one: the node's same turn
    # may move to the next model, as the in-turn cascade does.
    assert "anthropic/claude-sonnet" in {m["model"] for m in attempts(world)}


async def test_a_new_task_may_start_on_another_model_while_a_quota_cools(
    world, monkeypatch
):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode/zen-free")

    r = await world.app.registry.call(
        "session.spawn", {"agent": "mixed", "prompt": "hello"}
    )
    first = world.session(r["log_id"])
    await until(
        lambda: first.turn_failed is not None,
        timeout=10,
        what="the first task's quota failure",
    )

    r = await world.app.registry.call(
        "session.spawn", {"agent": "mixed", "prompt": "hello"}
    )
    second = world.session(r["log_id"])
    await until(lambda: second.status == "idle", timeout=10, what="the new task")
    # A new task is the person's, not a continuation: it may use another model.
    assert second.spec.model == "anthropic/claude-sonnet"
