"""A cascade that crosses harnesses, end to end: an agent whose first leg is
OpenCode and whose fallback is a claude-code agent. An exhausted leg hands the
session off to the next engine with its task; a queue task follows
(spec 2026-12-07)."""

import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

from aegis import app as app_mod
from aegis import cascade
from aegis.cascade import Fall
from aegis.queues import Queues, Task
from aegis.session import Session
from aegis.transcript.store import read_store

from .conftest import until
from .test_cascade_e2e import CascadeWorld, exhaust, model_of

CROSS = """\
default_agent: free
agents:
  free:
    harness: opencode
    models: [opencode/a, {agent: claude}]
    effort: high
    permission: full
  claude:
    harness: claude-code
    model: sonnet
    effort: high
    permission: full
queues:
  general: {agent: free}
"""


async def until_value(f, timeout: float = 10):
    await until(lambda: f(), timeout=timeout)
    return f()


@pytest.fixture
async def world(tmp_path, fake_claude, fake_opencode):
    (tmp_path / ".aegis.yaml").write_text(CROSS)
    w = await CascadeWorld(tmp_path, fake_claude, fake_opencode).start()
    yield w
    await w.stop()


async def test_the_card_lists_the_engines_left(world):
    old = await world.spawn_free(None)
    (nxt,) = old.meta()["cascade"]["next"]
    assert (nxt["agent"], nxt["harness"]) == ("claude", "claude-code")
    assert nxt["models"] == ["sonnet"]


async def test_an_exhausted_leg_hands_off_to_the_next_engine(world, monkeypatch):
    exhaust(monkeypatch, "opencode/a")
    old = await world.spawn_free("fix the login bug")
    await until(
        lambda: old.continued_by not in (None, "pending", "starting"),
        timeout=10,
        what="the handoff to start",
    )
    recs = read_store(old.store.path)[0]
    fell = [r for r in recs if r.get("kind") == "cascade_handoff"]
    assert fell and fell[0]["to_harness"] == "claude-code" and fell[0]["to"] == "sonnet"
    new = world.session(old.continued_by)
    assert (new.spec.harness, new.spec.model, new.spec.agent) == (
        "claude-code",
        "sonnet",
        "free",
    )
    assert new.spec.fallbacks == () and new.spec.continues == old.log_id
    await until(lambda: world.sends(new), timeout=10, what="its first message")
    first = world.sends(new)[0]
    assert "fix the login bug" in first
    assert f"peer_read target={old.handle} last=200 tools=true" in first
    await world.turn_ended(new)
    await until(
        lambda: world.app.sessions.sessions.get(old.log_id) is None,
        timeout=10,
        what="the old session to be archived",
    )


async def test_a_queue_task_follows_the_fall_and_completes(world, monkeypatch):
    exhaust(monkeypatch, "opencode/a")
    q = world.app.queues
    t = await asyncio.wait_for(
        q.enqueue("general", "hello", False, None, str(world.root)), 3
    )
    first = await until_value(lambda: t.worker)
    await until(lambda: t.status not in ("pending", "running"), timeout=15)
    assert t.status == "completed", (t.status, t.error)
    assert t.worker != first and model_of(world, t.worker) == "sonnet"
    # The new session's answer, which echoes its opening, not the failed one's.
    assert "The previous model" in t.result, t.result


async def test_a_called_off_fall_fails_the_task_with_its_reason(world, monkeypatch):
    exhaust(monkeypatch, "opencode/a")
    reg, spawn = world.app.sessions, world.app.sessions.spawn

    async def refuse(spec, *a, **k):
        if spec.harness == "claude-code":
            raise OSError("no such binary")
        return await spawn(spec, *a, **k)

    monkeypatch.setattr(reg, "spawn", refuse)
    t = await asyncio.wait_for(
        world.app.queues.enqueue("general", "hello", False, None, str(world.root)), 3
    )
    await until(lambda: t.status not in ("pending", "running"), timeout=15)
    assert t.status == "failed" and "could not hand off" in t.error


THREE = """\
default_agent: free
agents:
  free:
    harness: opencode
    models: [opencode/a, {agent: mid}, {agent: last}]
    effort: high
    permission: full
  mid:
    harness: claude-code
    model: sonnet
    effort: high
    permission: full
  last:
    harness: opencode
    model: opencode/c
    effort: high
    permission: full
queues:
  general: {agent: free}
"""


@pytest.fixture
async def world3(tmp_path, fake_claude, fake_opencode):
    (tmp_path / ".aegis.yaml").write_text(THREE)
    w = await CascadeWorld(tmp_path, fake_claude, fake_opencode).start()
    yield w
    await w.stop()


async def test_a_second_fall_keeps_the_task_and_ends_on_the_third_session(
    world3, monkeypatch
):
    # Leg 0 (opencode/a) is exhausted; leg 1 is Claude Code, whose fake refuses
    # its token and whose error the cascade reads as a limit; leg 2 answers.
    exhaust(monkeypatch, "opencode/a")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-bad")
    real = cascade.classify
    monkeypatch.setattr(
        app_mod,
        "classify",
        lambda h, t: Fall("model", None) if h == "claude-code" else real(h, t),
    )
    world = world3
    t = await asyncio.wait_for(
        world.app.queues.enqueue("general", "hello", False, None, str(world.root)), 3
    )
    old0 = await until_value(lambda: t.worker)
    await until(lambda: t.status not in ("pending", "running"), timeout=20)
    assert t.status == "completed", (t.status, t.error)
    assert model_of(world, t.worker) == "opencode/c" and t.worker != old0
    assert t.result.lower().startswith("you said:"), t.result
    await until(
        lambda: world.app.sessions.sessions.get(old0) is None,
        timeout=10,
        what="the first session to be archived, not revived",
    )


FALL = {"cascade": {"leg": 0, "model": "sonnet", "error": "limit"}}


async def test_the_fall_flag_is_the_pending_handoff_and_survives_a_restart(world):
    s = await world.spawn_free("hello")
    await world.turn_ended(s)
    assert s.cascade_handoff is False
    s.mark_handoff_pending({"msg": "go on"})
    assert s.cascade_handoff is False
    s.mark_handoff_pending(FALL)
    assert s.cascade_handoff is True
    # What a restart restores is the meta, and the flag comes from it.
    meta = s.meta()
    assert meta["handoff_pending"] == FALL
    s.mark_continued(None)
    assert s.cascade_handoff is False


async def test_a_cut_turn_that_then_succeeds_neither_falls_nor_completes_twice(world):
    """A restart cut the turn that asked for the fall; the turn continues and
    succeeds: the pending fall is dropped, and the task completes once, with
    this session's answer."""
    s = await world.spawn_free("hello")
    await world.turn_ended(s)
    q = world.app.queues
    t = Task("t-b", "general", "hi", False, None, str(world.root))
    t.status, t.worker = "running", s.log_id
    q.tasks[t.id] = t
    started = []
    world.app.sessions.start_pending_handoff = lambda old: started.append(old)
    s.mark_handoff_pending(FALL)
    world.app.sessions.turn_ended(s)
    await until(lambda: t.status == "completed", timeout=5)
    assert not started and s.continued_by is None and t.worker == s.log_id


async def test_a_restarted_worker_that_already_has_its_opening_gets_no_restart(
    tmp_path,
):
    class Sessions:
        declined: set = set()
        continuing: set = set()

        def __init__(self, s):
            self.sessions = {"new": s}

    class New:
        log_id = "new"
        in_turn = False
        spec = SimpleNamespace(continues="old")
        delivered: list = []

        async def deliver(self, *a):
            self.delivered.append(a)

    class Registry:
        notices = None

    new = New()
    reg = Registry()
    reg.sessions, reg.declined, reg.continuing = {"new": new}, set(), set()
    q = Queues(reg, None, tmp_path / "queue.jsonl", None)

    async def noop():
        pass

    q.dispatch = noop
    t = Task("t-r", "general", "x", False, None, str(tmp_path))
    t.status, t.worker = "running", "old"
    q.tasks[t.id] = t
    assert q.move_worker("old", "new")
    await q.resume_after_boot([t])
    assert new.delivered == []


async def test_a_spawn_that_raises_anything_fails_the_task(world, monkeypatch):
    exhaust(monkeypatch, "opencode/a")
    reg, spawn = world.app.sessions, world.app.sessions.spawn

    async def boom(spec, *a, **k):
        if spec.harness == "claude-code":
            raise RuntimeError("something odd")
        return await spawn(spec, *a, **k)

    monkeypatch.setattr(reg, "spawn", boom)
    t = await asyncio.wait_for(
        world.app.queues.enqueue("general", "hello", False, None, str(world.root)), 3
    )
    await until(lambda: t.status not in ("pending", "running"), timeout=15)
    assert t.status == "failed" and "could not hand off" in t.error
    old = world.session(t.worker)
    assert old.continued_by is None and old.cascade_handoff is False


async def test_a_first_message_that_times_out_moves_the_task_back_and_closes(
    world, monkeypatch
):
    exhaust(monkeypatch, "opencode/a")
    sent = []
    real_send = Session.send

    async def send(self, *a, **k):
        if self.spec.harness == "claude-code":
            sent.append(self.log_id)
            raise TimeoutError("no answer")
        return await real_send(self, *a, **k)

    monkeypatch.setattr(Session, "send", send)
    t = await asyncio.wait_for(
        world.app.queues.enqueue("general", "hello", False, None, str(world.root)), 3
    )
    first = await until_value(lambda: t.worker)
    await until(lambda: t.status not in ("pending", "running"), timeout=15)
    assert t.status == "failed" and "could not hand off" in t.error
    assert t.worker == first and sent
    await until(
        lambda: world.app.sessions.sessions.get(sent[0]) is None,
        timeout=10,
        what="the half-started session to be closed",
    )


async def test_a_fall_runs_the_leg_and_model_it_named_without_a_re_pick(
    world, monkeypatch
):
    exhaust(monkeypatch, "opencode/a")
    app = world.app
    real = app.start_spec

    def repick(spec, queue=None, guarded=True):
        spec, g = real(spec, queue, guarded)
        if spec.harness == "claude-code":
            spec = dataclasses.replace(spec, model="opus")  # a re-pick elsewhere
        return spec, g

    monkeypatch.setattr(app, "start_spec", repick)
    old = await world.spawn_free("fix it")
    await until(
        lambda: old.continued_by not in (None, "pending", "starting"), timeout=10
    )
    new = world.session(old.continued_by)
    fell = [
        r for r in read_store(old.store.path)[0] if r.get("kind") == "cascade_handoff"
    ]
    assert new.spec.model == fell[0]["to"] == "sonnet"


async def test_a_fall_waits_for_a_paused_server(world, monkeypatch):
    exhaust(monkeypatch, "opencode/a")
    reg = world.app.sessions
    leg = reg.cascade_legs

    def pause_then_pick(s):
        world.app.paused = object()  # the server pauses as the leg runs out
        return leg(s)

    monkeypatch.setattr(reg, "cascade_legs", pause_then_pick)
    t = await asyncio.wait_for(
        world.app.queues.enqueue("general", "hello", False, None, str(world.root)), 3
    )
    await until(lambda: t.status not in ("pending", "running"), timeout=15)
    assert t.status == "failed" and "could not hand off" in t.error


async def test_a_fall_does_not_overwrite_a_handoff_the_agent_asked_for(
    world, monkeypatch
):
    exhaust(monkeypatch, "opencode/a")
    reg = world.app.sessions
    leg = reg.cascade_legs
    asked = {"msg": "mine"}

    def agent_asked_first(s):
        s.mark_handoff_pending(asked)  # session_handoff, earlier in this turn
        return leg(s)

    monkeypatch.setattr(reg, "cascade_legs", agent_asked_first)
    s = await world.spawn_free("hello")
    await until(
        lambda: any(r.startswith("cascade exhausted:") for r in world.rows(s)),
        timeout=10,
        what="the cascade to be exhausted",
    )
    assert not s.cascade_handoff
    assert not any(
        r.get("kind") == "cascade_handoff" for r in read_store(s.store.path)[0]
    )
