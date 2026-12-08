"""Agents using aegis through its MCP endpoint, end to end.

The real app runs under uvicorn in the test's event loop; sessions run the fake
claude, whose `/mcp <tool> <json>` POSTs a real tools/call with the token from
its --mcp-config. So identity, the inbox, monitors and queues are exercised the
way a real Claude Code process reaches them.
"""

import asyncio
import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from aegis import files
from aegis.agents import agents_from, resolve
from aegis.app import App
from aegis.ops import OpError
from aegis.quota import codex as quota_codex
from aegis.quota import core as quota_core
from aegis.roots import make_roots
from aegis.web import build_web

from .conftest import until

CONFIG = """\
default_agent: opus
agents:
  opus: {harness: claude-code, model: opus, effort: high, permission: full}
  reviewer: {harness: claude-code, model: opus, effort: high, permission: read, priming: You review.}
queues:
  general: {agent: opus}
  solo: {agent: opus}
  reviewing: {agent: reviewer}
  broken: {priority: 1}
"""
# One worker at a time on the whole server (queues.py).
ONE_WORKER = "max_workers: 1\n" + CONFIG


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class World:
    def __init__(
        self, root: Path, fake: str, opencode: str = "opencode", codex: str = "codex"
    ):
        self.root, self.fake, self.opencode = root, fake, opencode
        self.codex = codex
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.app: App | None = None
        self.policy = None  # a host policy for the App (#959)
        self._server = None
        self._task = None

    async def start(self) -> "World":
        self.app = App(
            make_roots(self.root, None),
            claude_bin=self.fake,
            opencode_bin=self.opencode,
            codex_bin=self.codex,
            base_url=self.base,
            interrupt_timeout=1,
            policy=self.policy,
        )
        web = build_web(self.app, "tok", {f"127.0.0.1:{self.port}"})
        self._server = uvicorn.Server(
            uvicorn.Config(web, host="127.0.0.1", port=self.port, log_level="warning")
        )
        self._task = asyncio.create_task(self._server.serve())
        await until(lambda: self._server.started, timeout=10, what="uvicorn")
        return self

    async def stop(self) -> None:
        self._server.should_exit = True
        await asyncio.wait_for(self._task, 20)

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def spawn(self) -> "object":
        r = await self.app.registry.call("session.spawn", {"agent": "opus"})
        return self.app.sessions.sessions[r["log_id"]]

    def session(self, log_id):
        return self.app.sessions.sessions.get(log_id)


@pytest.fixture
def installed_harnesses(monkeypatch):
    """Name the harness executables the quota seam finds, never the host's.

    The providers ask ``shutil.which`` at call time, both for
    ``QuotaProvider.available`` and for Codex's probe, so a dev machine's
    installed Codex/Claude/OpenCode would otherwise decide the wire. Every test
    here starts with none, and a test calls this with the basenames that exist
    before the App's first quota tick."""
    stub = SimpleNamespace(which=lambda name: None)
    monkeypatch.setattr(quota_core, "shutil", stub)
    monkeypatch.setattr(quota_codex, "shutil", stub)

    def install(*names: str) -> None:
        stub.which = lambda name: f"/usr/bin/{name}" if name in names else None

    return install


@pytest.fixture
async def world(tmp_path, fake_claude, installed_harnesses):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    w = await World(tmp_path, fake_claude).start()
    yield w
    await w.stop()


def mcp(tool: str, **args) -> str:
    return f"/mcp {tool} {json.dumps(args)}"


async def turn(s, text: str, timeout: float = 8, by_person: bool = False) -> str:
    """Send a prompt, wait for the session's next idle, return the reply to it.

    The reply is the first prose after the prompt, not the last: a fast queue
    worker's callback can arrive and end a second turn before the idle is
    seen, and its prose would be read as this turn's answer (#375)."""
    before = len([e for e in s.entries() if e["kind"] == "prose"])
    await s.send(text, by_person=by_person)
    await until(
        lambda: (
            s.status == "idle"
            and len([e for e in s.entries() if e["kind"] == "prose"]) > before
        ),
        timeout=timeout,
        what=f"the turn {text[:40]!r}",
    )
    return [e["md"] for e in s.entries() if e["kind"] == "prose"][before]


def inbox(s) -> list[dict]:
    return [e for e in s.entries() if e["kind"] == "inbox"]


# -- the endpoint -----------------------------------------------------------------
async def test_every_tool_is_read_only_to_the_harness(world):
    """Claude Code 2.1.301 and later refuse an MCP call in plan mode, hook or
    not, unless the tool says it is read-only; aegis gates its own tools, so
    each one says so and a read session can call them (#442)."""
    async with httpx.AsyncClient() as c:
        r = await c.post(
            world.base + "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"accept": "application/json, text/event-stream"},
        )
    tools = r.json()["result"]["tools"]
    assert tools
    assert [
        t["name"] for t in tools if not (t.get("annotations") or {}).get("readOnlyHint")
    ] == []


async def test_the_tools_are_named_after_their_operations_and_take_no_handle(world):
    async with httpx.AsyncClient() as c:
        r = await c.post(
            world.base + "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"accept": "application/json, text/event-stream"},
        )
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert {
        "monitor_start",
        "monitor_cancel",
        "monitor_list",
        "monitor_sessions",
        "queue_enqueue",
        "task_status",
        "task_cancel",
        "task_resume",
        "peer_handoff",
        "peer_read",
        "session_list",
        "session_rename",
        "meta",
        "quota_read",
        "file_send",
        "plan_update",
        "turn_end",
        "toast",
        "artifact_create",
        "artifact_send",
        "artifact_read",
        "artifact_update",
        "artifact_close",
        "journal_search",
        "journal_note",
    } <= set(tools)
    assert "journal_rows" not in tools
    assert {"session_spawn", "agents_list", "session_close"} <= set(tools)
    for t in tools.values():
        assert "from_handle" not in t["inputSchema"].get("properties", {})


async def test_a_read_session_keeps_its_card_and_is_refused_what_acts(world):
    """#305: a read session calls its own card's tools and reading, is refused
    what acts on anything else, and follows a live permission change."""
    r = await world.app.registry.call("session.spawn", {"agent": "reviewer"})
    s = world.session(r["log_id"])
    said = await turn(s, mcp("plan_update", items=[{"text": "look", "state": "doing"}]))
    assert not said.startswith("mcp error"), said
    assert await turn(s, mcp("session_list")) and s.standing.get("plan")
    for tool, args in (
        ("session_spawn", {"agent": "reviewer"}),
        (
            "monitor_start",
            {"description": "w", "done": "true", "progress": None, "source": None},
        ),
        ("peer_handoff", {"target": s.handle, "context": "x"}),
    ):
        said = await turn(s, mcp(tool, **args))
        assert said.startswith("mcp error: read_only"), said
        can = said.split("it can call ")[1].split(", ")
        assert "turn_end" in can and tool not in can, said
    await s.configure(permission="write")
    said = await turn(s, mcp("session_spawn", agent="reviewer"))
    assert not said.startswith("mcp error"), said


async def test_a_call_without_a_valid_token_is_refused(world):
    async with httpx.AsyncClient() as c:
        for headers in ({}, {"X-Aegis2-Session": "forged"}):
            r = await c.post(
                world.base + "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "session_list", "arguments": {}},
                },
                headers={"accept": "application/json, text/event-stream", **headers},
            )
            res = r.json()["result"]
            assert res["isError"] and "unknown session" in res["content"][0]["text"]


async def test_a_call_acts_as_its_own_session(world):
    a, b = await world.spawn(), await world.spawn()
    said = await turn(a, mcp("session_list"))
    listed = json.loads(said.removeprefix("mcp ok: "))
    assert {x["handle"]: x["you"] for x in listed} == {a.handle: True, b.handle: False}
    said = await turn(a, mcp("session_rename", title="Renamed by itself"))
    assert a.title == "Renamed by itself"
    said = await turn(a, mcp("session_rename", log_id=b.log_id, title="nope"))
    assert said.startswith("mcp error: not_yours")
    rows = [e for e in a.entries() if e["kind"] == "tool"]
    assert rows[0]["title"] == "session_list" and rows[0]["glyph"] == "swap"


async def test_quota_read_returns_the_snapshot(world, installed_harnesses):
    installed_harnesses()
    a = await world.spawn()
    said = await turn(a, mcp("quota_read"))
    # No harness is installed in this world, so no provider has a row at all.
    assert json.loads(said.removeprefix("mcp ok: ")) == {"providers": []}


async def test_quota_read_shows_an_installed_silent_harness_as_unknown(
    world, installed_harnesses
):
    installed_harnesses("claude")
    a = await world.spawn()
    said = await turn(a, mcp("quota_read"))
    assert json.loads(said.removeprefix("mcp ok: ")) == {
        "providers": [
            {
                "name": "claude",
                "label": "Claude",
                "harness": "claude-code",
                "account": None,
                "state": "unknown",
                "note": "the installed harness has not reported this reading",
                "read_at": None,
                "retry_at": None,
                "windows": [],
            }
        ]
    }


# -- the inbox ----------------------------------------------------------------------
async def test_messages_to_a_busy_session_are_held_and_arrive_once_in_one_turn(world):
    a, b = await world.spawn(), await world.spawn()
    await b.send("/busy 1")
    await until(
        lambda: b.status == "working" and any(e["kind"] == "tool" for e in b.entries()),
        what="b busy",
    )
    await turn(a, mcp("peer_handoff", target=b.handle, context="first note"))
    await turn(a, mcp("peer_handoff", target=b.handle, context="second note"))
    assert len(b.held) == 2
    await until(lambda: inbox(b), timeout=8, what="the delivery")
    await until(lambda: b.status == "idle" and not b.busy, what="b idle")
    (row,) = inbox(b)
    assert row["md"].count(f"> from agent:{a.handle}") == 2
    assert row["md"].index("first note") < row["md"].index("second note")
    assert b.held == []


async def test_a_prompt_sent_right_after_a_wake_gets_its_own_reply(world):
    """The wake's reply never reads as the answer to it: the prompt's row moves
    under that reply when the harness reads it (#445)."""
    a = await world.spawn()
    await a.deliver("> from agent:peer · now", "the wake")
    await a.send("my prompt", by_person=True)
    await until(
        lambda: (
            a.status == "idle"
            and len([e for e in a.entries() if e["kind"] == "prose"]) == 2
        ),
        what="both replies",
    )
    rows = [e for e in a.entries() if e["kind"] in ("inbox", "user", "prose")]
    assert [e["kind"] for e in rows] == ["inbox", "prose", "user", "prose"]
    assert "the wake" in rows[1]["md"] and "my prompt" not in rows[1]["md"]
    assert rows[2]["md"] == "my prompt" and "my prompt" in rows[3]["md"]


async def busy(s, seconds: float = 1) -> None:
    await s.send(f"/busy {seconds}")
    await until(
        lambda: s.status == "working" and any(e["kind"] == "tool" for e in s.entries()),
        what=f"{s.handle} busy",
    )


async def test_an_urgent_handoff_is_steered_into_the_running_turn(world):
    a, b = await world.spawn(), await world.spawn()
    await busy(b)
    said = await turn(
        a, mcp("peer_handoff", target=b.handle, context="stop now", urgent=True)
    )
    assert said == f"mcp ok: steered into {b.handle}"
    assert b.held == []
    await until(lambda: inbox(b), timeout=8, what="the steered row")
    (row,) = inbox(b)
    assert "stop now" in row["md"] and row["detail"] == {"steered": True}
    await until(lambda: b.status == "idle", what="b idle")
    # Read inside the turn it was sent into: that turn's last word names it.
    assert any("done: > from agent:" in (e.get("md") or "") for e in b.entries())


async def test_an_urgent_handoff_waits_where_the_harness_cannot_steer(
    world, monkeypatch
):
    a, b = await world.spawn(), await world.spawn()
    monkeypatch.setattr(b.harness, "steers_mid_turn", False)
    await busy(b)
    said = await turn(
        a, mcp("peer_handoff", target=b.handle, context="stop now", urgent=True)
    )
    assert said == (
        f"mcp ok: held for {b.handle} (its harness cannot take a message mid-turn)"
    )
    assert [m["body"] for m in b.held] == ["stop now"]


async def test_urgent_to_an_idle_session_lands_and_with_interrupt_is_refused(world):
    a, b = await world.spawn(), await world.spawn()
    said = await turn(
        a, mcp("peer_handoff", target=b.handle, context="hi", urgent=True)
    )
    assert said == f"mcp ok: landed at {b.handle}"
    said = await turn(
        a,
        mcp("peer_handoff", target=b.handle, context="x", urgent=True, interrupt=True),
    )
    assert said.startswith("mcp error: bad_params: urgent and interrupt together")


async def test_peer_read_shows_the_other_side(world):
    a, b = await world.spawn(), await world.spawn()
    await turn(b, "hello from b")
    said = await turn(a, mcp("peer_read", target=b.handle, last=5))
    assert "user: hello from b" in said and "agent: You said:" in said


# -- monitors ----------------------------------------------------------------------
async def test_a_monitor_wakes_its_owner_with_the_roster(world, tmp_path):
    a = await world.spawn()
    flag = tmp_path / "flag"
    said = await turn(
        a,
        mcp(
            "monitor_start",
            description="wait for the flag",
            done=f"test -f {flag}",
            progress=None,
            interval_s=1,
            source=None,
        ),
    )
    first = json.loads(said.removeprefix("mcp ok: "))["monitor_id"]
    await turn(
        a,
        mcp(
            "monitor_start",
            description="never",
            done="false",
            progress=None,
            interval_s=60,
            source=None,
        ),
    )
    assert [m["description"] for m in a.wire()["monitors"]] == [
        "wait for the flag",
        "never",
    ]
    flag.touch()
    await until(
        lambda: any(e["title"].startswith("monitor:") for e in inbox(a)),
        timeout=10,
        what="the wake",
    )
    # The status block rides on the wake as its own row (notices.py).
    (wake,) = [e for e in inbox(a) if e["title"].startswith("monitor:")]
    assert wake["title"].startswith(f"monitor:{first} · ok")
    assert "Your other live monitors" in wake["md"] and "never" in wake["md"]


async def test_monitor_progress_and_fail(world, tmp_path):
    a = await world.spawn()
    (tmp_path / "pct").write_text("42\n")
    await turn(
        a,
        mcp(
            "monitor_start",
            description="build",
            done="false",
            fail="test -f broke",
            progress="cat pct",
            interval_s=1,
            source=None,
        ),
    )
    await until(
        lambda: a.wire()["monitors"] and a.wire()["monitors"][0]["progress"] == 42,
        what="progress",
    )
    (tmp_path / "broke").touch()
    await until(lambda: inbox(a), timeout=10, what="the fail wake")
    assert " · fail · " in inbox(a)[0]["title"]


@pytest.mark.slow  # three polls a second apart
async def test_a_monitors_card_carries_its_commands_readings_and_eta(world, tmp_path):
    a = await world.spawn()
    pct = tmp_path / "pct"
    pct.write_text("0\n")
    await turn(
        a,
        mcp(
            "monitor_start",
            description="build",
            done="false",
            progress="cat pct",
            interval_s=1,
            source=None,
        ),
    )
    for prev, v in ((0, 20), (20, 40)):
        await until(
            lambda p=prev: a.wire()["monitors"][0]["progress"] == p,
            timeout=5,
            what=f"{prev}%",
        )
        pct.write_text(f"{v}\n")
    await until(
        lambda: a.wire()["monitors"][0]["progress"] == 40, timeout=5, what="40%"
    )
    (m,) = a.wire()["monitors"]
    assert [r[1] for r in m["readings"]] == [0, 20, 40]
    assert m["eta_at"] > m["readings"][-1][0]
    assert m["eta_basis"].endswith("since progress first moved")
    assert m["cwd"] == str(tmp_path) and m["timeout_s"] == 3600
    checks = {c["kind"]: c for c in m["checks"]}
    assert checks["done"]["cmd"] == "false"
    assert checks["done"]["verdict"] == "not yet" and not checks["done"]["bad"]
    assert checks["progress"]["verdict"] == "printed 40"
    assert checks["fail"]["cmd"] is None
    assert m["broken"] is False


async def test_a_check_that_cannot_run_shows_its_exit_code_and_stderr(world):
    """A missing command exits 127 on every poll; without this it looks exactly
    like a monitor still waiting, until its timeout (#174)."""
    a = await world.spawn()
    await turn(
        a,
        mcp(
            "monitor_start",
            description="never passes",
            done="no-such-aegis-cmd --status",
            progress=None,
            interval_s=1,
            source=None,
        ),
    )
    await until(
        lambda: a.wire()["monitors"][0]["broken"],
        what="the broken check reaches the card",
    )
    (m,) = a.wire()["monitors"]
    done = next(c for c in m["checks"] if c["kind"] == "done")
    assert done["rc"] == 127 and done["verdict"] == "command not found" and done["bad"]
    assert "no-such-aegis-cmd" in done["err"]
    assert done["since"] >= m["started_at"]


async def test_a_monitor_needs_progress_or_an_explicit_null(world):
    """Leaving `progress` out is refused, so an agent decides to opt out instead of
    forgetting: 44 of 51 monitors armed on zion in early October had none (#165)."""
    a = await world.spawn()
    said = await turn(
        a, mcp("monitor_start", description="forgot", done="false", source=None)
    )
    assert said.startswith("mcp error") and "progress" in said
    assert a.wire()["monitors"] == []
    said = await turn(
        a,
        mcp(
            "monitor_start",
            description="opted out",
            done="false",
            progress=None,
            source=None,
        ),
    )
    assert said.startswith("mcp ok: ")
    assert [m["description"] for m in a.wire()["monitors"]] == ["opted out"]


async def test_a_monitor_links_to_the_latest_tool_call_holding_its_source(world):
    """An agent never sees a row's id, so it names the call by what it wrote
    there, and its own monitor_start, which holds the same text, never wins (#870)."""
    a = await world.spawn()
    await turn(a, "/bash run the tests => old")
    await turn(a, "/bash build the image => other")
    await turn(a, "/bash run the tests => new")
    said = await turn(
        a,
        mcp(
            "monitor_start",
            description="tests",
            done="false",
            progress=None,
            source="run the tests",
        ),
    )
    assert said.startswith("mcp ok: ") and '"note"' not in said
    calls = [e for e in a.entries() if e["title"] == "Bash"]
    [m] = a.wire()["monitors"]
    assert m["source"] == {
        "id": calls[-1]["id"],
        "title": "Bash",
        "summary": calls[-1]["summary"],
    }


async def test_a_monitor_whose_source_matches_nothing_arms_and_says_so(world):
    a = await world.spawn()
    await turn(a, "/bash build the image => done")
    said = await turn(
        a,
        mcp(
            "monitor_start",
            description="w",
            done="false",
            progress=None,
            source="no such call",
        ),
    )
    assert said.startswith("mcp ok: ") and '"note"' in said
    [m] = a.wire()["monitors"]
    assert m["source"] is None


async def test_a_monitor_needs_a_source_or_an_explicit_null(world):
    """As with progress (#165): leaving it out is refused, so an agent decides."""
    a = await world.spawn()
    said = await turn(
        a, mcp("monitor_start", description="forgot", done="false", progress=None)
    )
    assert said.startswith("mcp error") and "source" in said
    assert a.wire()["monitors"] == []


async def test_an_agent_cannot_cancel_another_agents_monitor(world):
    a, b = await world.spawn(), await world.spawn()
    said = await turn(
        a,
        mcp(
            "monitor_start",
            description="mine",
            done="false",
            progress=None,
            interval_s=60,
            source=None,
        ),
    )
    mid = json.loads(said.removeprefix("mcp ok: "))["monitor_id"]
    said = await turn(b, mcp("monitor_cancel", monitor_id=mid))
    assert said.startswith("mcp error: not_yours")
    said = await turn(a, mcp("monitor_cancel", monitor_id=mid))
    assert json.loads(said.removeprefix("mcp ok: "))["remaining"] == []


async def test_a_monitor_survives_a_restart_and_resumes_a_stopped_owner(
    world, tmp_path
):
    a = await world.spawn()
    flag = tmp_path / "flag2"
    await turn(
        a,
        mcp(
            "monitor_start",
            description="after restart",
            done=f"test -f {flag}",
            progress=None,
            interval_s=1,
            source=None,
        ),
    )
    log_id = a.log_id
    await world.restart()
    a2 = world.session(log_id)
    assert (
        a2.status == "asleep"
        and a2.wire()["monitors"][0]["description"] == "after restart"
    )
    flag.touch()
    await until(lambda: inbox(a2), timeout=12, what="the wake after the restart")
    await until(lambda: a2.status == "idle", what="the resumed turn")


# -- waiting on sessions ------------------------------------------------------------
def wait_on(*handles: str, **kw) -> str:
    return mcp(
        "monitor_sessions",
        description="the others",
        sessions=list(handles),
        interval_s=1,
        **kw,
    )


async def hold(s) -> str:
    """Keep ``s`` running: a live monitor of its own makes it ``waiting``."""
    said = await turn(
        s,
        mcp(
            "monitor_start",
            description="hold",
            done="false",
            progress=None,
            interval_s=60,
            source=None,
        ),
    )
    return json.loads(said.removeprefix("mcp ok: "))["monitor_id"]


async def test_waiting_on_sessions_wakes_ok_once_every_one_finished(world):
    a, b, c = await world.spawn(), await world.spawn(), await world.spawn()
    held = await hold(b)
    assert b.wire()["attention"] == "waiting"
    await turn(c, mcp("turn_end", attention="done", line="Done."))
    said = await turn(a, wait_on(b.handle, c.handle))
    assert said.startswith("mcp ok: ")
    await until(
        lambda: a.wire()["monitors"] and a.wire()["monitors"][0]["progress"] == 50,
        what="1 of 2 finished",
    )
    (m,) = a.wire()["monitors"]
    assert [(r["handle"], r["state"]) for r in m["sessions"]] == [
        (b.handle, "running"),
        (c.handle, "finished"),
    ]
    assert m["checks"] == []
    assert inbox(a) == []
    await turn(b, mcp("monitor_cancel", monitor_id=held))
    await turn(b, mcp("turn_end", attention="done", line="Done."))
    await until(lambda: inbox(a), timeout=5, what="the wake")
    (wake,) = inbox(a)
    assert " · ok · " in wake["title"]
    assert f"{b.handle} done" in wake["md"] and f"{c.handle} done" in wake["md"]
    assert a.wire()["monitors"] == []


async def test_a_session_that_needs_the_person_ends_the_wait_blocked(world):
    a, b = await world.spawn(), await world.spawn()
    await hold(b)
    await turn(a, wait_on(b.handle))
    await until(
        lambda: (
            a.wire()["monitors"]
            and a.wire()["monitors"][0]["sessions"][0]["state"] == "running"
        ),
        what="b running",
    )
    await turn(b, mcp("turn_end", attention="needs_you", line="Rebase or merge?"))
    await until(lambda: inbox(a), timeout=5, what="the blocked wake")
    (wake,) = inbox(a)
    assert " · blocked · " in wake["title"]
    assert f"{b.handle} needs you: Rebase or merge?" in wake["md"]


async def test_sessions_already_finished_wake_the_waiter_after_its_turn(world):
    """Review focus 3: nothing to wait for still answers, once the turn ends."""
    a, b = await world.spawn(), await world.spawn()
    await turn(b, mcp("turn_end", attention="review", line="Read the diff."))
    await turn(a, wait_on(b.handle))
    await until(lambda: inbox(a), timeout=5, what="the wake")
    # The wake can land as soon as the arming turn ends, so the last prose may
    # already be the answer to it; the tool's reply is the one before.
    prose = [e["md"] for e in a.entries() if e["kind"] == "prose"]
    assert any(x.startswith("mcp ok: ") for x in prose)
    assert " · ok · " in inbox(a)[0]["title"]


async def test_a_watched_session_is_followed_through_a_rename_and_a_close(world):
    """Review focus 1, 2 and 4: kept by log id, listed once, closed is finished."""
    a, b = await world.spawn(), await world.spawn()
    await hold(b)
    await turn(a, wait_on(b.handle, b.handle))
    (m,) = a.wire()["monitors"]
    assert len(m["sessions"]) == 1
    await turn(b, mcp("session_rename", handle="renamed-peer"))
    await until(
        lambda: a.wire()["monitors"][0]["sessions"][0]["handle"] == "renamed-peer",
        timeout=3,
        what="the new handle on the card",
    )
    await world.app.registry.call("session.close", {"log_id": b.log_id})

    # An idle nudge can reach a loaded runner's inbox first (#972).
    def wakes():
        return [m for m in inbox(a) if not m["title"].startswith("aegis:nudge")]

    await until(wakes, timeout=5, what="the wake")
    assert len(wakes()) == 1, [m["title"] for m in inbox(a)]
    (wake,) = wakes()
    assert " · ok · " in wake["title"] and "renamed-peer closed" in wake["md"]


async def test_waiting_on_sessions_refuses_itself_unknown_far_and_archived(world):
    """Review focus 5, and the addresses target() already refuses."""
    a, b = await world.spawn(), await world.spawn()
    cases = (
        ([a.handle], "not_yourself"),
        (["no-such-one"], "no_session"),
        ([f"{b.handle}@far"], "unknown_server"),
    )
    for handles, code in cases:
        said = await turn(a, wait_on(*handles))
        assert said.startswith(f"mcp error: {code}"), said
    await world.app.registry.call("session.close", {"log_id": b.log_id})
    said = await turn(a, wait_on(b.handle))
    assert said.startswith("mcp error: archived"), said
    said = await turn(a, mcp("monitor_sessions", description="x", sessions=[]))
    assert said.startswith("mcp error"), said
    assert a.wire()["monitors"] == []


async def test_a_turn_that_ends_without_turn_end_is_not_finished(world):
    """A turn ended to wait on a queue task, or interrupted by the person, says
    nothing; reading that silence as done released the waiter early (review I1,
    I2). Only an explicit turn_end finishes a watched session."""
    a, b = await world.spawn(), await world.spawn()
    held = await hold(b)
    await turn(a, wait_on(b.handle))
    # Its wait ends in a turn that calls no turn_end: idle, and silent.
    await turn(b, mcp("monitor_cancel", monitor_id=held))
    await until(
        lambda: a.wire()["monitors"][0]["sessions"][0]["attention"] == "idle",
        timeout=3,
        what="b read as idle",
    )
    # a's own silent turn draws a nudge once b's turns outlast silent_s.
    wakes = lambda: [e for e in inbox(a) if "aegis:nudge" not in e["title"]]  # noqa: E731
    (m,) = a.wire()["monitors"]
    assert m["sessions"][0]["state"] == "running" and wakes() == []
    await turn(b, mcp("turn_end", attention="done", line="Shipped."))
    await until(wakes, timeout=5, what="the wake")
    assert " · ok · " in wakes()[0]["title"]


async def test_a_session_silent_past_the_grace_ends_the_wait_blocked(
    world, monkeypatch
):
    """Silence held past the grace is not a transient: the waiter is told,
    rather than released early or left waiting until the timeout. Haiku at low
    effort ends turns with no turn_end (seen in the live test)."""
    import aegis.monitors

    monkeypatch.setattr(aegis.monitors, "SILENT_GRACE_S", 0.5)
    a, b = await world.spawn(), await world.spawn()
    held = await hold(b)
    await turn(a, wait_on(b.handle))
    await turn(b, mcp("monitor_cancel", monitor_id=held))
    # a's own silent turn draws a nudge when the wake takes past silent_s.
    wakes = lambda: [e for e in inbox(a) if "aegis:nudge" not in e["title"]]  # noqa: E731
    await until(wakes, timeout=5, what="the blocked wake")
    (wake,) = wakes()
    assert " · blocked · " in wake["title"]
    assert f"{b.handle} went idle without saying it finished" in wake["md"]


@pytest.mark.slow  # a restart
async def test_a_session_monitor_survives_a_restart(world):
    a, b = await world.spawn(), await world.spawn()
    await hold(b)
    await turn(a, wait_on(b.handle))
    await world.restart()
    (m,) = world.session(a.log_id).wire()["monitors"]
    assert m["sessions"][0]["handle"] == b.handle


# -- queues ------------------------------------------------------------------------
async def test_a_worker_reports_back_and_is_archived(world):
    a = await world.spawn()
    said = await turn(
        a, mcp("queue_enqueue", queue="general", payload="summarize the README")
    )
    task_id = json.loads(said.removeprefix("mcp ok: "))["task_id"]
    await until(lambda: inbox(a), timeout=12, what="the callback")
    (cb,) = inbox(a)
    assert cb["title"].startswith(f"queue:general · task#{task_id} · ok")
    assert "You said: **summarize the README**" in cb["md"]
    t = world.app.queues.tasks[task_id]
    assert t.status == "completed" and t.worker in world.app.sessions.archived


async def test_a_worker_with_a_live_monitor_is_not_finished(world, tmp_path):
    a = await world.spawn()
    flag = tmp_path / "worker-flag"
    payload = mcp(
        "monitor_start",
        description="worker waits",
        done=f"test -f {flag}",
        progress=None,
        interval_s=1,
        source=None,
    )
    said = await turn(a, mcp("queue_enqueue", queue="general", payload=payload))
    task_id = json.loads(said.removeprefix("mcp ok: "))["task_id"]
    t = world.app.queues.tasks[task_id]
    await until(
        lambda: (
            t.worker
            and world.session(t.worker)
            and world.session(t.worker).status == "idle"
            and any(e["kind"] == "tool" for e in world.session(t.worker).entries())
        ),
        timeout=10,
        what="worker waiting",
    )
    await asyncio.sleep(1.5)
    assert t.status == "running" and not inbox(a), (
        "a turn ending with a live monitor finished the task"
    )
    flag.touch()
    await until(
        lambda: t.status == "completed" and inbox(a),
        timeout=12,
        what="completion after the wake",
    )
    assert "monitor:" in inbox(a)[0]["md"]  # the worker's last prose answered its wake


async def test_a_worker_with_an_open_background_task_is_not_finished(world):
    a = await world.spawn()
    said = await turn(a, mcp("queue_enqueue", queue="general", payload="/bgtask 2"))
    t = world.app.queues.tasks[json.loads(said.removeprefix("mcp ok: "))["task_id"]]
    await until(
        lambda: t.worker and world.session(t.worker).open_tasks,
        timeout=10,
        what="the background task",
    )
    await asyncio.sleep(1)
    assert t.status == "running"
    await until(
        lambda: t.status == "completed" and inbox(a), timeout=10, what="completion"
    )
    assert "the background task finished" in inbox(a)[0]["md"]


async def test_a_dead_worker_fails_its_task_and_keeps_its_tab(world):
    a = await world.spawn()
    said = await turn(a, mcp("queue_enqueue", queue="general", payload="/exit 4"))
    t = world.app.queues.tasks[json.loads(said.removeprefix("mcp ok: "))["task_id"]]
    await until(lambda: inbox(a), timeout=10, what="the error callback")
    assert (
        " · error · " in inbox(a)[0]["title"]
        and "exited with code 4" in inbox(a)[0]["md"]
    )
    assert t.status == "failed" and t.worker in world.app.sessions.sessions


async def test_a_worker_stopped_by_an_api_error_fails_and_resumes(world):
    a = await world.spawn()
    said = await turn(a, mcp("queue_enqueue", queue="general", payload="/apierror"))
    t = world.app.queues.tasks[json.loads(said.removeprefix("mcp ok: "))["task_id"]]
    await until(lambda: inbox(a), timeout=10, what="the error callback")
    (cb,) = inbox(a)
    assert " · error · " in cb["title"] and "ERR_PROXY_TUNNEL" in cb["md"]
    assert t.status == "failed" and "ERR_PROXY_TUNNEL" in (t.error or "")
    assert t.worker in world.app.sessions.sessions  # not archived
    said = await turn(a, mcp("task_resume", task_id=t.id))
    assert json.loads(said.removeprefix("mcp ok: "))["status"] == "running"
    await until(lambda: t.status == "completed", timeout=10, what="the resumed task")
    assert t.result and "ERR_PROXY_TUNNEL" not in t.result


async def test_the_worker_limit_holds_tasks_back(world):
    (world.root / ".aegis.yaml").write_text(ONE_WORKER)
    a = await world.spawn()
    ids = []
    for i in range(2):
        said = await turn(
            a, mcp("queue_enqueue", queue="solo", payload="/busy 1", callback=False)
        )
        ids.append(json.loads(said.removeprefix("mcp ok: "))["task_id"])
    first, second = (world.app.queues.tasks[i] for i in ids)
    assert first.status == "running" and second.status == "pending"
    await until(lambda: second.status == "running", timeout=12, what="the second task")


async def test_agents_cancel_only_their_own_tasks(world):
    a, b = await world.spawn(), await world.spawn()
    said = await turn(
        a, mcp("queue_enqueue", queue="solo", payload="/busy 30", callback=False)
    )
    task_id = json.loads(said.removeprefix("mcp ok: "))["task_id"]
    said = await turn(b, mcp("task_cancel", task_id=task_id))
    assert said.startswith("mcp error: not_yours")
    said = await turn(a, mcp("task_cancel", task_id=task_id))
    assert json.loads(said.removeprefix("mcp ok: "))["status"] == "cancelled"


async def test_a_running_task_resumes_after_a_restart(world):
    a = await world.spawn()
    said = await turn(a, mcp("queue_enqueue", queue="general", payload="/busy 30"))
    task_id = json.loads(said.removeprefix("mcp ok: "))["task_id"]
    t = world.app.queues.tasks[task_id]
    await until(
        lambda: (
            t.worker
            and any(e["kind"] == "tool" for e in world.session(t.worker).entries())
        ),
        what="worker",
    )
    await world.restart()
    a2 = world.session(a.log_id)
    await until(lambda: inbox(a2), timeout=12, what="the callback after the restart")
    t2 = world.app.queues.tasks[task_id]
    assert t2.status == "completed"
    # The fake answers the nudge at once, so the worker can complete and be
    # archived tens of ms after the restart (#266): read it through the
    # registry, which keeps an archived session's transcript.
    worker = world.app.sessions.transcript(t2.worker)()["entries"]
    assert any(
        "server restarted" in (e.get("md") or "")
        for e in worker
        if e["kind"] == "inbox"
    )


# -- files -------------------------------------------------------------------------
def files_sent(s) -> list[dict]:
    return [e for e in s.entries() if e["kind"] == "file"]


async def test_an_agent_sends_a_file_and_the_link_serves_its_bytes(world, tmp_path):
    a = await world.spawn()
    (tmp_path / "out").mkdir()
    chart = tmp_path / "out" / "chart.png"
    chart.write_bytes(b"first png")
    said = await turn(a, mcp("file_send", paths=["out/chart.png"], caption="Weekly"))
    (first,) = json.loads(said.removeprefix("mcp ok: "))
    assert first["name"] == "chart.png" and first["size"] == 9
    assert first["mime"] == "image/png" and first["url"].startswith("/files/")
    (e,) = files_sent(a)
    assert e["md"] == "Weekly" and e["detail"]["files"][0]["url"] == first["url"]

    chart.write_bytes(b"second png")
    said = await turn(a, mcp("file_send", paths=[str(chart)]))
    (second,) = json.loads(said.removeprefix("mcp ok: "))
    assert second["url"] != first["url"]
    async with httpx.AsyncClient() as c:
        assert (await c.get(world.base + first["url"])).content == b"first png"
        assert (await c.get(world.base + second["url"])).content == b"second png"


async def test_several_files_go_out_as_one_entry_in_the_order_sent(world, tmp_path):
    a = await world.spawn()
    for name in ("b.png", "a.pdf", "c.md"):
        (tmp_path / name).write_bytes(name.encode())
    said = await turn(
        a, mcp("file_send", paths=["b.png", "a.pdf", "c.md"], caption="Three")
    )
    sent = json.loads(said.removeprefix("mcp ok: "))
    assert [f["name"] for f in sent] == ["b.png", "a.pdf", "c.md"]
    (e,) = files_sent(a)
    assert e["md"] == "Three" and e["summary"] == "3 files"
    assert [f["name"] for f in e["detail"]["files"]] == ["b.png", "a.pdf", "c.md"]
    assert [f["url"] for f in e["detail"]["files"]] == [f["url"] for f in sent]
    assert [f["preview"] for f in e["detail"]["files"]] == ["image", "pdf", "markdown"]
    assert e["detail"]["files"][2]["excerpt"] == "c.md"
    async with httpx.AsyncClient() as c:
        for f in sent:
            assert (await c.get(world.base + f["url"])).content == f["name"].encode()


async def test_one_bad_path_fails_the_call_before_any_file_is_copied(world, tmp_path):
    a = await world.spawn()
    (tmp_path / "a.png").write_bytes(b"png")
    (tmp_path / "big.bin").write_bytes(b"")
    stored = world.app.roots.state_root / "files"
    before = set(stored.iterdir()) if stored.exists() else set()
    said = await turn(a, mcp("file_send", paths=["a.png", "gone.png"]))
    assert said.startswith("mcp error: not_found") and "gone.png" in said
    assert "session's working directory" in said
    os.truncate(tmp_path / "big.bin", files.MAX_BYTES + 1)
    said = await turn(a, mcp("file_send", paths=["a.png", "big.bin"]))
    assert said.startswith("mcp error: too_large") and "big.bin" in said
    assert files_sent(a) == []
    assert (set(stored.iterdir()) if stored.exists() else set()) == before


async def test_a_person_peeks_at_the_file_a_tool_row_read(world, tmp_path):
    a = await world.spawn()
    notes = tmp_path / "notes.md"
    notes.write_text("# Notes\n")
    await turn(a, f"/read {notes}")
    await turn(a, "/fail")
    read, bash = [e for e in a.entries() if e["kind"] == "tool"]
    assert read["detail"]["path"] == str(notes)

    notes.write_text("# Notes, edited since\n")
    peek = world.app.registry.call
    sent = await peek("file.peek", {"log_id": a.log_id, "entry_id": read["id"]})
    (f,) = a.fold().entry(read["id"])["detail"]["peek"]["files"]
    assert sent == [
        {"url": f["url"], "name": "notes.md", "size": 22, "root_path": "notes.md"}
    ]
    assert "root_path" not in f, "the stored peek keeps its shape"
    assert f["excerpt"] == "# Notes, edited since"
    assert files_sent(a) == [], "a peek is not a file the agent sent"
    async with httpx.AsyncClient() as c:
        assert (await c.get(world.base + f["url"])).content == notes.read_bytes()

    with pytest.raises(OpError) as e:
        await peek("file.peek", {"log_id": a.log_id, "entry_id": bash["id"]})
    assert e.value.code == "no_path"
    notes.unlink()
    stored = set((world.app.roots.state_root / "files").iterdir())
    with pytest.raises(OpError) as e:
        await peek("file.peek", {"log_id": a.log_id, "entry_id": read["id"]})
    assert e.value.code == "not_found"
    assert set((world.app.roots.state_root / "files").iterdir()) == stored


async def test_a_peek_names_its_root_path_only_under_the_root(world, tmp_path):
    a = await world.spawn()
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text("# Away\n")
    token = world.app.roots.state_root / "token"
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text("secret")
    await turn(a, f"/read {outside}")
    await turn(a, f"/read {token}")
    away, state = [e for e in a.entries() if e["kind"] == "tool"]
    peek = world.app.registry.call
    (f,) = await peek("file.peek", {"log_id": a.log_id, "entry_id": away["id"]})
    assert "root_path" not in f
    (g,) = await peek("file.peek", {"log_id": a.log_id, "entry_id": state["id"]})
    assert "root_path" not in g, "the Files view never opens the state root"


async def test_a_path_in_a_reply_opens_by_its_index_root_first_then_cwd(
    world, tmp_path
):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "r.md").write_text("# Root\n")
    (tmp_path / "sub" / "pkg").mkdir(parents=True)
    (tmp_path / "sub" / "pkg" / "here.py").write_text("x = 1\n")
    r = await world.app.registry.call("session.spawn", {"agent": "opus", "cwd": "sub"})
    s = world.session(r["log_id"])
    await turn(s, "/md See `docs/r.md:3`, `pkg/here.py` and `gone/none.py`.")
    reply = [e for e in s.entries() if e["kind"] == "prose"][-1]
    assert reply["detail"]["paths"] == ["docs/r.md:3", "pkg/here.py", "gone/none.py"]
    call = world.app.registry.call
    ask = {"log_id": s.log_id, "entry_id": reply["id"]}
    (f,) = await call("file.peek", {**ask, "index": 0})
    assert f["name"] == "r.md" and f["preview"] == "markdown"
    assert f["root_path"] == "docs/r.md"
    assert f["url"].startswith("/files/") and f["download"] == f["url"] + "?download=1"
    (newer,) = await call("file.peek", {**ask, "index": 0})
    assert newer["key"] == f["key"] and newer["version"] == 2
    (g,) = await call("file.peek", {**ask, "index": 1})
    assert g["name"] == "here.py", "found under the session's cwd"
    assert g["root_path"] == "sub/pkg/here.py"
    with pytest.raises(OpError) as e:
        await call("file.peek", {**ask, "index": 2})
    assert e.value.code == "no_file" and str(tmp_path) in str(e.value.args)
    with pytest.raises(OpError) as e:
        await call("file.peek", {**ask, "index": 3})
    assert e.value.code == "no_path"
    peeks = s.fold().entry(reply["id"])["detail"]["path_peeks"]
    assert peeks["0"]["files"][0] == {
        k: v for k, v in newer.items() if k != "root_path"
    }
    assert peeks["1"]["files"][0]["key"] == g["key"]
    assert s.dockable(f["key"]) and s.dockable(g["key"])


async def test_a_path_in_both_the_root_and_the_cwd_asks_which_one(world, tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("# Root\n")
    (tmp_path / "sub" / "docs").mkdir(parents=True)
    (tmp_path / "sub" / "docs" / "x.md").write_text("# Under the cwd\n")
    r = await world.app.registry.call("session.spawn", {"agent": "opus", "cwd": "sub"})
    s = world.session(r["log_id"])
    await turn(s, "/md See `docs/x.md:2`.")
    reply = [e for e in s.entries() if e["kind"] == "prose"][-1]
    call = world.app.registry.call
    ask = {"log_id": s.log_id, "entry_id": reply["id"], "index": 0}
    with pytest.raises(OpError) as e:
        await call("file.peek", ask)
    assert e.value.code == "ambiguous_path"
    assert str(tmp_path / "docs" / "x.md") in e.value.message
    assert str(tmp_path / "sub" / "docs" / "x.md") in e.value.message
    (f,) = await call("file.peek", {**ask, "pick": "cwd"})
    assert f["excerpt"] == "# Under the cwd"
    (g,) = await call("file.peek", {**ask, "pick": "root"})
    assert g["excerpt"] == "# Root"
    with pytest.raises(OpError) as e:
        await call("file.peek", {**ask, "index": 99})
    assert e.value.code == "no_path", "a forged index opens nothing"


async def test_path_stat_says_what_each_path_in_a_reply_is(world, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a = 1\n")
    a = await world.spawn()
    await turn(
        a,
        "/md See `src/a.py:2`, `src/`, `src/gone.py`, `octo/aegis#3`, `octo/none` and `a/b/c`.",
    )
    reply = [e for e in a.entries() if e["kind"] == "prose"][-1]
    call = world.app.registry.call
    got = await call("path.stat", {"log_id": a.log_id, "entry_id": reply["id"]})
    assert got == {"kinds": ["file", "dir", "missing", "repo", "repo", "code"]}
    assert "peek" not in a.fold().entry(reply["id"])["detail"], "a stat records nothing"
    forged = await call("path.stat", {"log_id": a.log_id, "entry_id": "no-such-row"})
    assert forged == {"kinds": []}


async def test_path_stat_answers_at_most_64_kinds(world, tmp_path):
    a = await world.spawn()
    await turn(a, "/md " + " ".join(f"`d/f{n}.py`" for n in range(70)))
    reply = [e for e in a.entries() if e["kind"] == "prose"][-1]
    got = await world.app.registry.call(
        "path.stat", {"log_id": a.log_id, "entry_id": reply["id"]}
    )
    assert got["kinds"] == ["missing"] * 64 + ["code"] * 6


async def test_a_session_at_the_root_finds_one_file_not_two(world, tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("# Root\n")
    a = await world.spawn()
    assert a.spec.cwd.resolve() == tmp_path.resolve()
    await turn(a, "/md See `docs/x.md`.")
    reply = [e for e in a.entries() if e["kind"] == "prose"][-1]
    ask = {"log_id": a.log_id, "entry_id": reply["id"], "index": 0}
    (f,) = await world.app.registry.call("file.peek", ask)
    assert f["excerpt"] == "# Root"


async def test_a_relative_path_resolves_against_the_session_cwd(world, tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "notes.md").write_text("# Notes\n")
    r = await world.app.registry.call("session.spawn", {"agent": "opus", "cwd": "sub"})
    s = world.session(r["log_id"])
    said = await turn(s, mcp("file_send", paths=["notes.md"]))
    assert json.loads(said.removeprefix("mcp ok: "))[0]["name"] == "notes.md"
    assert files_sent(s)[0]["detail"]["files"][0]["excerpt"] == "# Notes"


async def test_a_directory_is_not_a_file(world, tmp_path):
    a = await world.spawn()
    said = await turn(a, mcp("file_send", paths=["."]))
    assert said.startswith("mcp error: not_a_file")
    assert files_sent(a) == []


async def test_a_missing_relative_path_says_where_it_looked(world, tmp_path):
    # The agent wrote out/chart.png, then sent chart.png: its shell's cd does
    # not carry over, so the name resolves against the session's cwd.
    a = await world.spawn()
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "chart.png").write_bytes(b"png")
    said = await turn(a, mcp("file_send", paths=["chart.png"]))
    assert said.startswith("mcp error: not_found")
    assert f"session's working directory, {tmp_path}" in said
    assert "absolute path" in said


async def test_an_agent_spawns_with_overrides_its_cwd_and_the_agents_priming(
    world, tmp_path
):
    (tmp_path / "sub").mkdir()
    r = await world.app.registry.call("session.spawn", {"agent": "opus", "cwd": "sub"})
    a = world.session(r["log_id"])
    said = await turn(
        a,
        mcp("session_spawn", agent="reviewer", effort="max", cwd=".", prompt="/argv"),
    )
    child = world.session(json.loads(said.removeprefix("mcp ok: "))["log_id"])
    assert child.spec.spawned_by == a.log_id
    assert child.spec.cwd == (tmp_path / "sub").resolve()
    assert child.spec.overridden == ("effort",)
    await until(
        lambda: any(e["kind"] == "prose" for e in child.entries()),
        timeout=8,
        what="the child's first turn",
    )
    md = next(e["md"] for e in child.entries() if e["kind"] == "prose")
    argv = json.loads(md.removeprefix("argv: "))
    assert argv[argv.index("--effort") + 1] == "max"
    system = argv[argv.index("--append-system-prompt") + 1]
    assert system.startswith("You are running inside aegis")
    assert system.endswith("\n\nYou review.")


async def test_an_agent_lists_the_agents(world):
    a = await world.spawn()
    said = await turn(a, mcp("agents_list"))
    listed = json.loads(said.removeprefix("mcp ok: "))
    assert [x["name"] for x in listed["agents"]] == ["opus", "reviewer"]


async def test_a_worker_gets_its_agents_priming(world):
    a = await world.spawn()
    await turn(a, mcp("queue_enqueue", queue="reviewing", payload="/argv"))
    await until(lambda: inbox(a), timeout=12, what="the callback")
    (cb,) = inbox(a)
    assert "You review." in cb["md"]


async def test_a_queue_missing_a_field_says_which(world):
    a = await world.spawn()
    said = await turn(a, mcp("queue_enqueue", queue="broken", payload="x"))
    assert said.startswith("mcp error: bad_config")
    assert "agent is missing" in said


async def test_a_logged_task_on_a_queue_that_broke_does_not_stop_dispatch(world):
    # A task logged while `broken` was valid must not crash the dispatcher
    # with a KeyError on a field it lost; the other queues keep working.
    from aegis.queues import Task

    t = Task(
        id="task-old",
        queue="broken",
        payload="x",
        callback=False,
        enqueuer=None,
        cwd=str(world.root),
    )
    world.app.queues.tasks[t.id] = t
    a = await world.spawn()
    said = await turn(
        a, mcp("queue_enqueue", queue="general", payload="hi", callback=False)
    )
    assert said.startswith("mcp ok")
    # And the stranded task fails with the queue's error instead of waiting
    # forever for a slot the queue can no longer give it.
    old = world.app.queues.tasks["task-old"]
    assert old.status == "failed"
    assert "agent is missing" in old.error


async def test_an_agent_spawns_with_at_most_its_own_permission(world):
    r = await world.app.registry.call(
        "session.spawn", {"agent": "opus", "permission": "write"}
    )
    writer = world.session(r["log_id"])
    said = await turn(writer, mcp("session_spawn", agent="opus"))
    assert said.startswith("mcp error: not_allowed")
    assert "at most write" in said and "full" in said
    said = await turn(writer, mcp("session_spawn", agent="opus", permission="read"))
    child = world.session(json.loads(said.removeprefix("mcp ok: "))["log_id"])
    assert child.spec.permission == "read"
    # A full-permission agent may hand out less, and a person is not limited.
    full = await world.spawn()
    said = await turn(full, mcp("session_spawn", agent="reviewer"))
    assert said.startswith("mcp ok")


async def test_a_queue_added_on_disk_takes_tasks_without_a_restart(world, tmp_path):
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "  late: {agent: opus}\n")
    r = await world.app.registry.call(
        "queue.enqueue", {"queue": "late", "payload": "say hi"}
    )
    t = world.app.queues.tasks[r["task_id"]]
    await until(
        lambda: t.status == "completed", timeout=12, what="the late queue's task"
    )


async def test_raising_max_workers_on_disk_starts_a_waiting_task(world, tmp_path):
    (tmp_path / ".aegis.yaml").write_text(ONE_WORKER)
    flag = tmp_path / "hold"
    hold = mcp(
        "monitor_start",
        description="hold",
        done=f"test -f {flag}",
        progress=None,
        interval_s=1,
        source=None,
    )
    ids = [
        (
            await world.app.registry.call(
                "queue.enqueue", {"queue": "solo", "payload": hold}
            )
        )["task_id"]
        for _ in range(2)
    ]
    first, second = (world.app.queues.tasks[i] for i in ids)
    await until(lambda: first.status == "running", timeout=8, what="the first worker")
    assert second.status == "pending"
    (tmp_path / ".aegis.yaml").write_text("max_workers: 2\n" + CONFIG)
    await until(lambda: second.status == "running", timeout=5, what="the raised limit")
    flag.touch()


async def test_a_broken_file_keeps_spawning_with_the_last_good_agents(world, tmp_path):
    (tmp_path / ".aegis.yaml").write_text("agents: [1, 2\n")
    roster = await world.app.registry.call("agents.list", {})
    assert [a["name"] for a in roster["agents"]] == ["opus", "reviewer"]
    assert ".aegis.yaml" in roster["config_error"]
    await world.spawn()


def _held(tmp_path, n: int, flag, queue: str = "solo", start: int = 0):
    from aegis.queues import Task

    hold = mcp(
        "monitor_start",
        description="hold",
        done=f"test -f {flag}",
        progress=None,
        interval_s=1,
        source=None,
    )
    return [
        Task(
            id=f"task-h{i}",
            queue=queue,
            payload=hold,
            callback=False,
            enqueuer=None,
            cwd=str(tmp_path),
            created_at=i,
        )
        for i in range(start, start + n)
    ]


def _running(q, queue: str) -> int:
    return sum(
        1 for t in q.tasks.values() if t.queue == queue and t.status == "running"
    )


WEIGHED = """\
default_agent: opus
max_workers: 3
agents:
  opus: {harness: claude-code, model: opus, effort: high, permission: full}
queues:
  heavy: {agent: opus, priority: 2}
  light: {agent: opus}
"""


async def test_free_slots_follow_the_queues_priorities(world, tmp_path):
    # heavy at 2 runs two workers for light's one, inside max_workers: 3.
    (tmp_path / ".aegis.yaml").write_text(WEIGHED)
    flag = tmp_path / "hold"
    q = world.app.queues
    for t in _held(tmp_path, 3, flag, "light") + _held(tmp_path, 3, flag, "heavy", 3):
        q.tasks[t.id] = t
    await q.dispatch()
    try:
        assert (_running(q, "heavy"), _running(q, "light")) == (2, 1)
    finally:
        flag.touch()


async def test_a_queue_with_nothing_pending_leaves_its_share_to_the_others(
    world, tmp_path
):
    (tmp_path / ".aegis.yaml").write_text(WEIGHED)
    flag = tmp_path / "hold"
    q = world.app.queues
    for t in _held(tmp_path, 4, flag, "light"):
        q.tasks[t.id] = t
    await q.dispatch()
    try:
        assert _running(q, "light") == 3
    finally:
        flag.touch()


async def test_priority_zero_pauses_a_queue_until_it_is_raised(world, tmp_path):
    paused = WEIGHED.replace(
        "light: {agent: opus}", "light: {agent: opus, priority: 0}"
    )
    (tmp_path / ".aegis.yaml").write_text(paused)
    flag = tmp_path / "hold"
    q = world.app.queues
    r = await world.app.registry.call(
        "queue.enqueue", {"queue": "light", "payload": "say hi"}
    )
    t = q.tasks[r["task_id"]]
    assert t.status == "pending"
    status = await world.app.registry.call("task.status", {"task_id": t.id})
    assert status["paused"] is True
    (tmp_path / ".aegis.yaml").write_text(WEIGHED)
    await until(lambda: t.status == "completed", timeout=12, what="the raised queue")
    flag.touch()


async def test_max_workers_left_out_runs_four(world, tmp_path):
    assert "max_workers" not in CONFIG
    flag = tmp_path / "hold"
    q = world.app.queues
    for t in _held(tmp_path, 5, flag):
        q.tasks[t.id] = t
    await q.dispatch()
    try:
        assert _running(q, "solo") == 4
    finally:
        flag.touch()


async def test_a_legacy_max_parallel_is_ignored(world, tmp_path):
    (tmp_path / ".aegis.yaml").write_text(
        CONFIG.replace("solo: {agent: opus}", "solo: {agent: opus, max_parallel: 1}")
    )
    flag = tmp_path / "hold"
    q = world.app.queues
    for t in _held(tmp_path, 2, flag):
        q.tasks[t.id] = t
    await q.dispatch()
    try:
        assert _running(q, "solo") == 2
    finally:
        flag.touch()


async def test_a_moment_without_the_file_fails_no_pending_task(world, tmp_path):
    # Vim and Emacs rename the old file away before writing the new one, and a
    # git checkout unlinks and rewrites it: a read in that gap sees no file.
    q = world.app.queues
    t = _held(tmp_path, 1, tmp_path / "hold")[0]
    q.tasks[t.id] = t
    world.app._config_task.cancel()
    (tmp_path / ".aegis.yaml").unlink()
    await q.dispatch()
    assert t.status == "pending"


async def test_a_config_change_during_a_dispatch_is_not_lost(
    world, tmp_path, monkeypatch
):
    (tmp_path / ".aegis.yaml").write_text(ONE_WORKER)
    flag = tmp_path / "hold"
    q = world.app.queues
    first, second = _held(tmp_path, 2, flag)
    q.tasks[first.id], q.tasks[second.id] = first, second
    world.app._config_task.cancel()  # only the dispatch under test may see the change
    real = world.app.sessions.spawn
    raised = []

    async def spawn(*args, **kwargs):
        if not raised:
            raised.append(True)
            (tmp_path / ".aegis.yaml").write_text("max_workers: 2\n" + CONFIG)
            await q.dispatch()  # what _on_config schedules; it lands mid-dispatch
        return await real(*args, **kwargs)

    monkeypatch.setattr(world.app.sessions, "spawn", spawn)
    await q.dispatch()
    try:
        await until(
            lambda: second.status == "running", timeout=5, what="the raised limit"
        )
    finally:
        flag.touch()


def test_models_list_makes_a_cascade_and_model_is_its_head():
    (a,) = agents_from(
        {
            "agents": {
                "free": {
                    "provider": "opencode",
                    "models": ["opencode/a", "opencode/b"],
                    "effort": "high",
                    "permission": "full",
                }
            }
        }
    )
    assert (
        a.error is None
        and a.models == ("opencode/a", "opencode/b")
        and a.model == "opencode/a"
    )


def test_model_and_models_together_is_an_error():
    (a,) = agents_from(
        {
            "agents": {
                "x": {
                    "provider": "opencode",
                    "model": "opencode/a",
                    "models": ["opencode/b"],
                    "effort": "high",
                    "permission": "full",
                }
            }
        }
    )
    assert a.error == "give model or models, not both"


def test_an_empty_models_list_is_an_error():
    (a,) = agents_from(
        {
            "agents": {
                "x": {
                    "provider": "opencode",
                    "models": [],
                    "effort": "high",
                    "permission": "full",
                }
            }
        }
    )
    assert a.error == "models is empty"


def test_resolve_carries_the_cascade_unless_the_model_is_overridden(tmp_path):
    agents = agents_from(
        {
            "agents": {
                "free": {
                    "provider": "opencode",
                    "models": ["opencode/a", "opencode/b"],
                    "effort": "high",
                    "permission": "full",
                }
            }
        }
    )
    assert resolve(agents, None, "free", {}, tmp_path).cascade == (
        "opencode/a",
        "opencode/b",
    )
    spec = resolve(agents, None, "free", {"model": "opencode/z"}, tmp_path)
    assert spec.cascade == () and spec.model == "opencode/z"


def test_a_one_model_agent_has_no_cascade(tmp_path):
    agents = agents_from(
        {
            "agents": {
                "o": {
                    "provider": "claude-code",
                    "model": "opus",
                    "effort": "high",
                    "permission": "full",
                }
            }
        }
    )
    assert resolve(agents, None, "o", {}, tmp_path).cascade == ()


async def test_descriptions_are_discovered_through_real_mcp_calls(world):
    from aegis.scopes import Scope
    from dataclasses import replace

    path = world.root / ".aegis.yaml"
    path.write_text(
        CONFIG.replace(
            "priming: You review.", "priming: You review., description: Review changes."
        ).replace(
            "general: {agent: opus}",
            "general: {agent: opus, description: General implementation.}",
        )
    )
    a = await world.spawn()
    said = await turn(a, mcp("agents_list"))
    agents = json.loads(said.removeprefix("mcp ok: "))["agents"]
    assert (
        next(x for x in agents if x["name"] == "reviewer")["description"]
        == "Review changes."
    )
    said = await turn(a, mcp("queues_list"))
    queues = json.loads(said.removeprefix("mcp ok: "))
    assert next(x for x in queues if x["name"] == "general") == {
        "name": "general",
        "agent": "opus",
        "priority": 1,
        "description": "General implementation.",
    }
    assert "mention" not in {x["name"] for x in queues}
    a.spec = replace(a.spec, scope=Scope(queues=frozenset({"general"})))
    said = await turn(a, mcp("queues_list"))
    assert [x["name"] for x in json.loads(said.removeprefix("mcp ok: "))] == ["general"]
