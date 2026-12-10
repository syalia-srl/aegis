"""SCOPE-2: a quota failure may not continue a turn on another quota.

The real app, a cascade that crosses providers, and the fake OpenCode. The
constitution permits displaying a harness's quota; it forbids pooling or
switching quotas to continue a task (CONSTITUTION.md, SCOPE-2). These tests
exercise the actual dispatch, not the names of the functions that decide it:

* a normal cross-provider cascade runs on its first model;
* a 503 (availability, not quota) may fall across providers;
* a Zen usage limit on a model with no provable pool must not fall to
  ``anthropic/claude-sonnet``, and the turn ends on the model that failed;
* a usage limit on a model whose pool is provable may retry another model in
  that same pool.

This file is the executable statement of SCOPE-2: no quota may continue a
turn on another pool.
"""

import asyncio
from collections import Counter

import pytest

from aegis.session import CONTINUE_PROMPT
from aegis.transcript.store import read_store

from .conftest import until
from .test_agents import World

MODELS = ["opencode/zen-free", "anthropic/claude-sonnet"]
SAME = ["opencode-go/a", "opencode-go/b"]
CONFIG = f"""\
default_agent: mixed
agents:
  mixed:
    harness: opencode
    models: [{", ".join(MODELS)}]
    effort: high
    permission: full
  same:
    harness: opencode
    models: [{", ".join(SAME)}]
    effort: high
    permission: full
  pooled:
    harness: opencode
    models: [opencode-go/a, anthropic/claude-sonnet]
    effort: high
    permission: full
queues:
  mixed: {{agent: mixed}}
"""

QUOTA = "APIError: 429 FreeUsageLimitError: free usage limit reached"
UNAVAILABLE = "APIError: 503 Service Unavailable"


class ScopeWorld(World):
    async def start(self) -> "ScopeWorld":
        await super().start()
        self.ended: Counter = Counter()
        reg = self.app.sessions
        inner = reg.turn_ended

        def counted(s):
            self.ended[s.log_id] += 1
            inner(s)

        reg.turn_ended = counted
        return self

    async def spawn_on(self, agent: str, prompt: str | None = "hello"):
        p = {"agent": agent} | ({"prompt": prompt} if prompt else {})
        r = await self.app.registry.call("session.spawn", p)
        return self.session(r["log_id"])

    async def ended_turn(self, s, n: int = 1) -> None:
        await until(
            lambda: self.ended[s.log_id] >= n and s.status == "idle",
            timeout=10,
            what="the turn to end",
        )

    def rows(self, s) -> list[str]:
        return [e["summary"] for e in s.entries() if e["kind"] == "system"]

    def sends(self, s) -> list[str]:
        return [
            r["text"]
            for r in read_store(s.store.path)[0]
            if r.get("kind") == "send" and isinstance(r.get("text"), str)
        ]


@pytest.fixture
async def world(tmp_path, fake_claude, fake_opencode):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await ScopeWorld(tmp_path, fake_claude, fake_opencode).start()
    yield w
    await w.stop()


def continued(world, s) -> bool:
    return any(t.startswith("The previous model failed") for t in world.sends(s))


def failed(s) -> bool:
    return any(
        e["kind"] == "error" and e["summary"].startswith("turn failed")
        for e in s.entries()
    )


async def test_a_normal_cross_provider_cascade_runs_on_its_first_model(world):
    s = await world.spawn_on("mixed")
    await world.ended_turn(s)
    assert s.spec.model == "opencode/zen-free"
    assert any((e.get("md") or "").strip() == "you said: hello" for e in s.entries())
    assert not continued(world, s)
    assert not any(r.startswith("cascade") for r in world.rows(s))
    assert s.meta()["cascade"] == {"models": MODELS, "at": 0}


async def test_a_provider_unavailability_may_fall_across_providers(world, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE_UNAVAILABLE", "opencode/zen-free")
    s = await world.spawn_on("mixed")
    await world.ended_turn(s)
    assert s.spec.model == "anthropic/claude-sonnet"
    rows = world.rows(s)
    assert any(r.startswith("cascade: opencode/zen-free failed") for r in rows), rows
    sent = world.sends(s)[-1]
    assert sent.startswith("> from aegis:cascade · ")
    assert sent.endswith(
        "\n"
        + CONTINUE_PROMPT.format(error=UNAVAILABLE, model="anthropic/claude-sonnet")
    )
    assert s.meta()["cascade"] == {"models": MODELS, "at": 1}


async def test_a_quota_failure_does_not_continue_on_another_quota(world, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode/zen-free")
    s = await world.spawn_on("mixed")
    await world.ended_turn(s)
    # The task stays on the model whose quota failed; the turn ends there.
    assert s.spec.model == "opencode/zen-free"
    assert not continued(world, s)
    assert not any("anthropic/claude-sonnet" in t for t in world.sends(s))
    rows = world.rows(s)
    assert any(
        r.startswith(
            "cascade held: a quota failure may not continue on a model that "
            "draws on another quota"
        )
        for r in rows
    ), rows
    assert not any(r.startswith("cascade exhausted") for r in rows), rows
    assert s.meta()["cascade"] == {"models": MODELS, "at": 0}
    assert failed(s)


async def test_a_known_pool_does_not_fall_to_another_pool(world, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode-go/a")
    s = await world.spawn_on("pooled")
    await world.ended_turn(s)
    assert s.spec.model == "opencode-go/a"
    assert not continued(world, s)
    assert not any("anthropic/claude-sonnet" in t for t in world.sends(s))
    assert any(r.startswith("cascade held") for r in world.rows(s))


async def test_a_quota_failure_may_retry_a_model_in_the_same_pool(world, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode-go/a")
    s = await world.spawn_on("same")
    await world.ended_turn(s)
    assert s.spec.model == "opencode-go/b"
    rows = world.rows(s)
    assert any(r.startswith("cascade: opencode-go/a failed") for r in rows), rows
    sent = world.sends(s)[-1]
    assert sent.endswith(
        "\n" + CONTINUE_PROMPT.format(error=QUOTA, model="opencode-go/b")
    )
    assert s.meta()["cascade"] == {"models": SAME, "at": 1}


async def test_a_restart_continues_the_same_model_after_a_blocked_fall(
    world, monkeypatch
):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode/zen-free")
    s = await world.spawn_on("mixed")
    await world.ended_turn(s)
    log_id = s.log_id
    await world.restart()
    s = world.session(log_id)
    # Restart replays a cut turn on its own model; it never picks another
    # quota. The blocked quota failure left the session on the first model.
    assert s.spec.model == "opencode/zen-free"
    assert s.spec.cascade == tuple(MODELS)
    assert s.meta()["cascade"] == {"models": MODELS, "at": 0}
    assert not any("anthropic/claude-sonnet" in t for t in world.sends(s))


async def test_a_queued_task_that_meets_a_quota_failure_does_not_switch(
    world, monkeypatch
):
    monkeypatch.setenv("FAKE_OPENCODE_EXHAUSTED", "opencode/zen-free")
    q = world.app.queues
    t = await asyncio.wait_for(
        q.enqueue("mixed", "hello", False, None, str(world.root)), 3
    )
    await until(lambda: t.status not in ("pending", "running"), timeout=10)
    metas, _ = world.app.sessions.metas.read_all()
    row = next(m for m in metas if m.get("log_id") == t.worker)
    assert row["model"] == "opencode/zen-free"
