"""The Devin ACP process, driven through a real ``Session`` against
``tests/fake_acp.py`` (a stand-in for ``devin acp`` whose quirks the test sets
through environment variables: HTTP MCP on or off, auth_required or not).

Mirror of tests/test_session_cursor.py for the Devin profile. Cursor's tests
and the fake_cursor binary are untouched.
"""

import asyncio
import os
from pathlib import Path

import pytest

from aegis.claude.process import ControlError
from aegis.harness import harness_for
from aegis.meta import MetaStore
from aegis.session import Host, Session, SpawnSpec
from aegis.transcript.entries import fold_records
from aegis.transcript.store import Store, read_store

from .conftest import until


class DX:
    def __init__(self, tmp_path: Path, fake: str, host: Host | None = None):
        self.published: list[tuple[str, list[dict]]] = []
        self.path = tmp_path / "state" / "transcripts" / "log-dx.jsonl"
        self.metas = MetaStore(tmp_path / "state" / "sessions")
        self.tmp_path, self.fake = tmp_path, fake
        self.log = tmp_path / "fake-devin.log"
        self.session = self.make(host=host)

    def make(self, host: Host | None = None, **meta) -> Session:
        kwargs = dict(
            log_id="log-dx",
            spec=SpawnSpec(
                "dx", "swe-2-flash-medium", "", "full", self.tmp_path, harness="devin"
            ),
            handle="quiet-heron",
            store=Store(self.path),
            stderr_path=self.tmp_path / "state" / "stderr" / "log-dx.log",
            claude_bin="claude-unused",
            devin_bin=self.fake,
            publish=lambda ch, ops: self.published.append((ch, ops)),
            metas=self.metas,
        )
        if host is not None:
            kwargs["host"] = host
        kwargs.update(meta)
        return Session(**kwargs)

    def prose(self) -> list[str]:
        return [e["md"] for e in self.session.entries() if e["kind"] == "prose"]

    def done_lines(self) -> int:
        return sum(
            e["summary"].startswith(("done in", "interrupted"))
            for e in self.session.entries()
        )

    async def turn(self, text: str) -> None:
        before = self.done_lines()
        await self.session.send(text)
        await until(
            lambda: self.done_lines() > before and self.session.status == "idle",
            timeout=8,
            what=f"{text!r}",
        )

    def pids(self, tag: str) -> list[int]:
        return [
            int(ln.split()[1])
            for ln in self.log.read_text().splitlines()
            if ln.startswith(tag + " ")
        ]

    def refold_matches(self) -> bool:
        records, damaged = read_store(self.path)
        return (
            damaged == 0 and fold_records(records).entries() == self.session.entries()
        )

    def patches_rebuild_entries(self) -> bool:
        shown: dict[str, dict] = {}
        for ch, ops in self.published:
            if ch != self.session.channel:
                continue
            for op in ops:
                if "upsert" in op:
                    shown[op["upsert"]["id"]] = op["upsert"]
                else:
                    shown.pop(op["remove"], None)
        return list(shown.values()) == self.session.snapshot()["entries"]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except FileNotFoundError:
        return False


@pytest.fixture
async def dx(tmp_path, fake_acp):
    h = DX(tmp_path, fake_acp)
    await h.session.start()
    yield h
    await h.session.stop()
    assert h.refold_matches(), "live entries differ from a fold of the store"
    assert h.patches_rebuild_entries(), "the published patches do not add up"


async def test_a_prompt_runs_a_turn_with_the_model_and_the_session(dx):
    await dx.turn("hello")
    s = dx.session
    assert dx.prose() == ["you said: hello"]
    assert s.model_id == "swe-2-flash-medium" and s.resume_id
    assert s.wire()["harness_label"] == "Devin"
    assert any(e["summary"] == "Devin · swe-2-flash-medium" for e in s.entries())


async def test_a_turn_reads_real_usage_and_context_from_devin(dx):
    await dx.turn("hello")
    s = dx.session
    # Real usage from the session/prompt answer, and context from the
    # usage_update (not the subagent copy).
    assert s.context_tokens == 38540
    assert s.context_window == 262144
    assert s.turn_tokens == [38524, 16]


async def test_the_http_mcp_entry_reaches_session_new(tmp_path, fake_acp):
    class McpHost(Host):
        def spawn_args(self, session):
            return ("http://127.0.0.1:9/mcp", "tok-secret"), "primer"

    h = DX(tmp_path, fake_acp, host=McpHost())
    await h.session.start()
    try:
        await h.turn("/servers")
        servers = h.prose()[-1].removeprefix("servers: ")
        assert "http" in servers and "X-Aegis-Session" in servers
        await h.turn("/env")
        assert h.prose()[-1].startswith("env: ")
    finally:
        await h.session.stop()


async def test_a_refused_start_when_http_is_false(tmp_path, fake_acp, monkeypatch):
    monkeypatch.setenv("FAKE_ACP_HTTP", "false")
    h = DX(tmp_path, fake_acp)
    with pytest.raises(ConnectionError, match="HTTP MCP"):
        await h.session.start()


async def test_auth_required_ends_the_start_with_the_login_line(
    tmp_path, fake_acp, monkeypatch
):
    monkeypatch.setenv("FAKE_ACP_AUTH", "1")
    h = DX(tmp_path, fake_acp)
    with pytest.raises(ConnectionError, match="Run 'devin auth login' first"):
        await h.session.start()


async def test_model_and_mode_apply_to_the_live_child(dx):
    pid = dx.session.pid
    await dx.session.configure(model="swe-1-6-slow")
    await dx.turn("/model")
    # full maps to bypass per the DEVIN profile
    assert dx.prose()[-1] == "model: swe-1-6-slow mode: bypass"
    assert dx.session.wire()["model"] == "swe-1-6-slow"
    await dx.session.configure(permission="read")
    await dx.turn("/model")
    assert dx.prose()[-1] == "model: swe-1-6-slow mode: ask"
    assert dx.session.pid == pid  # a setting, not a restart


async def test_interrupt_via_cancel_ends_the_turn_and_keeps_the_child(dx):
    # A 30 s call: only a session/cancel that names its session ends it early.
    await dx.session.send("/sleep 30")
    await until(
        lambda: any(e["kind"] == "tool" for e in dx.session.entries()), what="the call"
    )
    pid = dx.session.pid
    await asyncio.wait_for(dx.session.interrupt(), timeout=5)
    await until(lambda: dx.session.status == "idle", timeout=5, what="idle")
    assert alive(pid), "cancel must not kill the Devin child"
    assert dx.done_lines() == 1  # the cancelled turn still gets its done line
    # The same child answers the next turn: an interrupt must not mute it.
    await dx.turn("/model")
    assert dx.session.pid == pid
    assert dx.prose()[-1].startswith("model:")


async def test_a_cancel_that_is_never_answered_ends_the_child(
    tmp_path, fake_acp, monkeypatch
):
    monkeypatch.setenv("FAKE_ACP_CANCEL", "ignore")
    monkeypatch.setattr("aegis.acp.process.CANCEL_S", 0.5)
    dx = DX(tmp_path, fake_acp)
    await dx.session.start()
    try:
        await dx.session.send("/sleep 30")
        await until(
            lambda: any(e["kind"] == "tool" for e in dx.session.entries()),
            what="the call",
        )
        pid = dx.session.pid
        await asyncio.wait_for(dx.session.interrupt(), timeout=8)
        await until(lambda: not alive(pid), timeout=8, what="the child gone")
    finally:
        await dx.session.stop()


async def test_permission_requests_are_answered_by_the_level(dx):
    await dx.turn("/ask")
    assert dx.prose()[-1] == "permission execute: allow-once"
    await dx.session.configure(permission="write")
    await dx.turn("/ask")
    assert dx.prose()[-1] == "permission execute: reject-once"
    await dx.turn("/ask edit")
    assert dx.prose()[-1] == "permission edit: allow-once"
    await dx.session.configure(permission="read")
    await dx.turn("/ask edit")
    assert dx.prose()[-1] == "permission edit: reject-once"
    await dx.session.configure(permission="auto")
    await dx.turn("/ask")
    assert dx.prose()[-1] == "permission execute: allow-once"
    assert all("always" not in m for m in dx.prose())


async def test_an_effort_is_refused(dx):
    # effort is not a separate setting: Devin carries it inside the model id.
    with pytest.raises(ControlError, match="inside its model id"):
        await dx.session.configure(effort="high")


async def test_a_line_over_the_stdio_limit_reaches_the_store(dx):
    await dx.turn("/big 200")  # one 200 KB rawOutput on one line
    (t,) = [e for e in dx.session.entries() if e["kind"] == "tool"]
    assert t["status"] == "ok"
    records, damaged = read_store(dx.path)
    assert damaged == 0
    assert any(len(r.get("line") or "") >= 200 * 1024 for r in records)
    assert dx.prose()[-1] == "big done"


async def test_the_title_reaches_the_session(dx):
    await dx.turn("/title Fix the door")
    assert dx.session.title == "Fix the door"


async def test_a_probe_reads_the_catalog_with_no_turn(tmp_path, fake_acp):
    h = harness_for(
        "devin",
        "claude-unused",
        "opencode-unused",
        "codex-unused",
        "cursor-agent",
        "pi",
        devin_bin=fake_acp,
    )
    cat = await h.probe(
        SpawnSpec("probe", "", "", "read", tmp_path, harness="devin"),
        tmp_path / "probe-stderr.log",
    )
    assert [m.value for m in cat.models] == ["swe-2-flash-medium", "swe-1-6-slow"]
