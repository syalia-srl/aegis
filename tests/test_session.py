# ruff: noqa: F811  (pytest fixtures imported from other test modules)
import dataclasses
import json
import errno
import os
from pathlib import Path

import pytest

from aegis.meta import MetaStore
from aegis.ops import OpError
from aegis.claude.process import ControlError
from aegis.session import Connection, Leg, Host, Session, SpawnSpec
from aegis.transcript.entries import fold_records
from aegis.transcript.store import Store, read_store

from .conftest import cmdline, until
from .test_agents import World, turn, world  # noqa: F401  (fixture)
from .test_claude_login import BAD, cards, put


class Harness:
    def __init__(self, tmp_path: Path, fake: str, **kw):
        self.published: list[tuple[str, list[dict]]] = []
        self.path = tmp_path / "state" / "transcripts" / "log-abc.jsonl"
        self.metas = MetaStore(tmp_path / "state" / "sessions")
        self.fake = fake
        self.tmp_path = tmp_path
        self.kw = kw
        self.snapshot: list[dict] = []  # what a browser subscribed with
        self.session = self.make()

    def make(self, **meta) -> Session:
        """A Session over the same store, as a registry builds one at boot."""
        return Session(
            log_id="log-abc",
            spec=SpawnSpec("opus", "opus", "high", "full", self.tmp_path),
            handle="quiet-owl",
            store=Store(self.path),
            stderr_path=self.tmp_path / "state" / "stderr" / "log-abc.log",
            claude_bin=self.fake,
            publish=lambda ch, ops: self.published.append((ch, ops)),
            metas=self.metas,
            **meta,
            **self.kw,
        )

    def statuses(self) -> list[str]:
        """The states the sessions channel announced, repeats folded."""
        out: list[str] = []
        for ch, ops in self.published:
            if ch != "sessions":
                continue
            for op in ops:
                state = op["upsert"]["state"]
                if not out or out[-1] != state:
                    out.append(state)
        return out

    def kinds(self) -> list[tuple[str, str]]:
        return [(e["kind"], e["status"]) for e in self.session.entries()]

    def patches_rebuild_entries(self) -> bool:
        """What a browser that took ``snapshot`` and then every patch would hold."""
        shown: dict[str, dict] = {e["id"]: e for e in self.snapshot}
        for ch, ops in self.published:
            if ch != self.session.channel:
                continue
            for op in ops:
                if "upsert" in op:
                    shown[op["upsert"]["id"]] = op["upsert"]
                else:
                    shown.pop(op["remove"], None)
        # What the channel serves: wired, each agent message with its unread flag.
        return list(shown.values()) == self.session.snapshot()["entries"]

    def refold_matches(self) -> bool:
        records, damaged = read_store(self.path)
        return (
            damaged == 0 and fold_records(records).entries() == self.session.entries()
        )


def tools(s: Session) -> list[dict]:
    return [e for e in s.entries() if e["kind"] == "tool"]


@pytest.fixture
async def h(tmp_path, fake_claude):
    harness = Harness(tmp_path, fake_claude)
    await harness.session.start()
    yield harness
    await harness.session.stop()
    assert harness.refold_matches(), "live entries differ from a fold of the store"
    assert harness.patches_rebuild_entries(), (
        "the published patches do not add up to the entries"
    )


async def test_a_prompt_runs_a_turn(h):
    await h.session.send("hello")
    await until(
        lambda: h.session.status == "idle" and h.session.cost_usd, what="the result"
    )
    assert h.statuses() == ["idle", "working", "idle"]
    kinds = h.kinds()
    assert ("user", "ok") in kinds and ("prose", "ok") in kinds
    assert not [k for k in kinds if k[1] == "pending"]
    assert h.session.context_window == 200000 and h.session.context_tokens == 1030
    assert h.session.wire()["model"] == "opus"
    assert h.session.wire()["model_id"] == "fake-model"
    assert h.session.title == "hello" and h.session.resume_id


async def test_the_configured_model_and_the_resolved_id_are_apart_from_spawn_on(h):
    """The harness names the resolved id with its first init; until then it is
    null, and `model` is the configured value either side of it (#243)."""
    s = h.session
    assert (s.wire()["model"], s.wire()["model_id"]) == ("opus", None)
    await s.send("hello")
    await until(lambda: s.model_id == "fake-model", what="the init")
    assert (s.wire()["model"], s.wire()["model_id"]) == ("opus", "fake-model")


async def test_text_streams_before_the_turn_ends_and_no_delta_is_stored(h):
    def prose() -> list[str]:
        return [e["md"] for e in h.session.entries() if e["kind"] == "prose"]

    await h.session.send("/stream 4")
    await until(lambda: any("chunk1" in m for m in prose()), what="the first chunk")
    assert not any("chunk4" in m for m in prose()), "drawn while it streams"
    await until(lambda: h.session.status == "idle", timeout=5, what="the end")
    assert prose() == ["chunk1 chunk2 chunk3 chunk4"]
    assert '"stream_event"' not in h.path.read_text()


async def test_the_store_is_named_by_the_log_id(h):
    assert h.path.name == "log-abc.jsonl" and h.path.exists()


async def test_notices_never_start_a_turn(h):
    h.session._on_line('{"type":"system","subtype":"hook_started"}')
    h.session._on_line('{"type":"system","subtype":"thinking_tokens"}')
    assert h.session.status == "idle"


async def test_a_prompt_sent_mid_turn_is_echoed_in_order_and_one_result_ends_both(h):
    await h.session.send("/busy 0.4")
    await until(lambda: tools(h.session), what="the tool call")
    await h.session.send("steer this")
    await until(lambda: h.session.status == "idle", what="idle")
    users = [e["md"] for e in h.session.entries() if e["kind"] == "user"]
    assert users == ["/busy 0.4", "steer this"]
    assert h.statuses() == ["idle", "working", "idle"]


async def test_interrupt_ends_the_turn(h):
    await h.session.send("/busy 5")
    await until(lambda: tools(h.session), what="the tool call")
    await h.session.interrupt()
    await until(lambda: h.session.status == "idle", what="idle after interrupt")
    assert h.session.entries()[-1]["summary"].startswith("interrupted")
    (tool,) = tools(h.session)
    assert tool["status"] == "err"


async def test_interrupt_when_idle_does_nothing(h):
    await h.session.interrupt()
    assert h.session.status == "idle"


async def test_an_unanswered_interrupt_is_an_error(tmp_path, fake_claude):
    h = Harness(tmp_path, fake_claude, interrupt_timeout=0.3)
    await h.session.start()
    try:
        await h.session.send("/deafsleep 2")
        await until(lambda: tools(h.session), what="the tool call")
        await h.session.interrupt()
        await until(lambda: h.session.status == "error", what="error")
        assert (
            h.session.entries()[-1]["summary"]
            == "the interrupt went unanswered for 0.3s"
        )
    finally:
        await h.session.stop()


async def test_a_dead_claude_leaves_the_session_stopped_and_the_next_prompt_resumes(h):
    await h.session.send("first prompt")
    await until(
        lambda: h.session.status == "idle" and h.session.cost_usd,
        what="the first result",
    )
    await h.session.send("/exit 3")
    await until(lambda: h.session.status == "asleep", what="stopped")
    last = h.session.entries()[-1]
    assert last["summary"] == "Claude Code exited with code 3"
    assert "fatal: something broke" in last["detail"]["tail"]
    await h.session.send("/recall")
    await until(lambda: h.session.status == "idle", what="the resumed turn")
    prose = [e["md"] for e in h.session.entries() if e["kind"] == "prose"]
    assert prose[-1] == "earlier: first prompt | /exit 3"


async def test_a_2mb_line_is_stored_and_its_entry_carries_only_the_tail(h):
    await h.session.send("/big")
    await until(lambda: h.session.status == "idle", what="idle")
    (tool,) = tools(h.session)
    assert tool["status"] == "ok" and tool["detail"]["result"] == "30000 lines"
    assert len(tool["detail"]["tail"].encode()) <= 8192 + 3
    assert h.path.stat().st_size > 2_000_000


async def test_a_line_the_store_cannot_take_is_dropped_and_the_next_turn_shows(
    tmp_path, fake_claude
):
    """A full disk fails the store's append. The line is lost, but the reader
    goes on, so the session shows the next turn once there is room (#395)."""
    h = Harness(tmp_path, fake_claude)
    s = h.session
    await s.start()
    try:
        append, dropped, full = s.store.append, [], [False]

        def append_unless_full(record: dict) -> dict:
            if full[0]:
                dropped.append(record.get("line", ""))
                raise OSError(errno.ENOSPC, "No space left on device")
            return append(record)

        s.store.append = append_unless_full
        await s.send("first")
        full[0] = True
        await until(
            lambda: any('"type": "result"' in line for line in dropped),
            what="the first turn's result, dropped",
        )
        full[0] = False
        await s.send("second")
        await until(
            lambda: any(
                e["kind"] == "prose" and "second" in e["md"] for e in s.entries()
            ),
            what="the second turn's answer",
        )
        await until(lambda: s.status == "idle", what="idle")
    finally:
        await s.stop()


async def test_a_stderr_file_that_cannot_be_written_still_reports_the_exit(
    tmp_path, fake_claude
):
    """The stderr drain keeps the tail in memory when the file refuses a write,
    so a dead child still leaves the session stopped with its last words (#395)."""
    h = Harness(tmp_path, fake_claude)
    (tmp_path / "state" / "stderr" / "log-abc.log").mkdir(parents=True)
    await h.session.start()
    try:
        await h.session.send("/exit 3")
        await until(lambda: h.session.status == "asleep", what="stopped")
        last = h.session.entries()[-1]
        assert last["summary"] == "Claude Code exited with code 3"
        assert "fatal: something broke" in last["detail"]["tail"]
    finally:
        await h.session.stop()


async def test_stop_ends_the_child_and_keeps_the_session(h):
    pid = h.session.pid
    assert pid is not None
    await h.session.stop()
    assert (
        h.session.status == "asleep" and h.session.entries()[-1]["summary"] == "asleep"
    )
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_a_stopped_session_resumes_with_its_context_in_the_same_store(h):
    await h.session.send("remember PELICAN")
    await until(
        lambda: h.session.status == "idle" and h.session.cost_usd,
        what="the first result",
    )
    first_id = h.session.resume_id
    await h.session.stop()
    await h.session.send("/recall")
    await until(lambda: h.session.status == "idle", what="the resumed turn")
    assert h.session.resume_id == first_id
    summaries = [e["summary"] for e in h.session.entries() if e["kind"] == "system"]
    assert "asleep" in summaries and "resumed" in summaries
    prose = [e["md"] for e in h.session.entries() if e["kind"] == "prose"]
    assert prose[-1] == "earlier: remember PELICAN"


async def test_a_session_rebuilt_from_its_meta_resumes(h):
    await h.session.send("before the restart")
    await until(
        lambda: h.session.status == "idle" and h.session.cost_usd, what="the result"
    )
    await h.session.shutdown()
    kept = {k: v for k, v in h.session.meta().items() if k in ("resume_id", "title")}
    h.published.clear()
    reborn = h.session = h.make(**kept)
    assert reborn.status == "asleep" and not reborn.running
    h.snapshot = reborn.view()  # a browser subscribes after the restart
    await reborn.send("/recall")
    await until(lambda: reborn.status == "idle", what="the resumed turn")
    prose = [e["md"] for e in reborn.entries() if e["kind"] == "prose"]
    assert prose[-1] == "earlier: before the restart"


async def test_a_missing_binary_on_resume_leaves_it_stopped(h):
    await h.session.stop()
    h.session.harness.bin = "/no/such/claude"
    with pytest.raises(FileNotFoundError):
        await h.session.send("hello")
    assert h.session.status == "asleep" and not h.session.running
    h.session.harness.bin = h.fake


async def test_interrupt_on_a_stopped_session_does_nothing(h):
    await h.session.stop()
    await h.session.interrupt()
    assert h.session.status == "asleep"


async def test_a_missing_binary_raises_on_start(tmp_path):
    h = Harness(tmp_path, str(tmp_path / "no-such-claude"))
    with pytest.raises(FileNotFoundError):
        await h.session.start()


async def test_a_process_start_fetches_the_catalog_and_tells_the_host(
    tmp_path, fake_claude
):
    seen = []

    class Spy(Host):
        def catalog_ready(self, session, catalog):
            seen.append(catalog)

    h = Harness(tmp_path, fake_claude, host=Spy())
    await h.session.start()
    try:
        cat = await h.session.catalog_task
        assert cat is not None and cat.has("hello") and seen == [cat]
    finally:
        await h.session.stop()


async def test_configure_live_switches_the_process_and_the_spec(h):
    await h.session.send("hi")
    await until(
        lambda: h.session.status == "idle" and h.session.cost_usd, what="the turn"
    )
    await h.session.configure(model="sonnet", effort="max", permission="read")
    s = h.session
    assert (s.spec.model, s.spec.effort, s.spec.permission) == ("sonnet", "max", "read")
    assert s.wire()["model"] == "sonnet"
    await s.send("again")
    await until(lambda: s.model_id == "fake-sonnet", what="the new model's init")
    assert [e["summary"] for e in s.entries() if " → " in e["summary"]] == [
        "model → sonnet · effort → max · permission → read"
    ]


async def test_configure_on_a_stopped_session_starts_nothing_and_the_next_start_uses_it(
    h,
):
    await h.session.stop()
    await h.session.configure(model="haiku")
    assert h.session.pid is None
    assert h.session.entries()[-1]["summary"] == "model → haiku (when it resumes)"
    await h.session.send("hello")
    argv = await cmdline(h.session.pid)
    assert argv[argv.index(b"--model") + 1] == b"haiku"


async def test_a_refused_change_keeps_what_applied_before_it(h):
    with pytest.raises(ControlError):
        await h.session.configure(model="haiku", effort="low")  # no effort on haiku
    assert (h.session.spec.model, h.session.spec.effort) == ("haiku", "high")


async def test_a_slash_command_does_not_title_the_session(h):
    await h.session.send("/context")
    await until(lambda: h.session.status == "idle", what="/context")
    assert h.session.title == ""
    await h.session.send("fix the parser")
    assert h.session.title == "fix the parser"


async def test_a_report_is_published_at_once_and_survives_a_rebuild(
    tmp_path, fake_claude
):
    h = Harness(tmp_path, fake_claude)
    s = h.session
    await s.start()
    n = len(h.published)
    s.report({"kind": "plan", "items": [{"text": "read", "state": "doing"}]})
    assert [(i["text"], i["state"]) for i in s.standing["plan"]] == [("read", "doing")]
    cards = [
        op["upsert"] for ch, ops in h.published[n:] if ch == "sessions" for op in ops
    ]
    assert cards  # the report itself published the card, without waiting
    assert "standing" not in cards[-1]  # the card carries derived fields, not the dict
    await s.shutdown()
    meta = h.metas.read_all()[0][0]
    plan = meta["standing"]["plan"]
    assert [(i["text"], i["state"]) for i in plan] == [("read", "doing")]
    again = h.make(standing=meta["standing"])
    assert again.standing == meta["standing"]
    # A record adopts the fold's object, so later records compare by identity.
    again.report({"kind": "plan", "items": [{"text": "read", "state": "doing"}]})
    assert again.standing is again.fold().standing


async def test_a_session_from_an_old_meta_has_an_empty_standing(tmp_path, fake_claude):
    from aegis.transcript.entries import EMPTY_STANDING

    h = Harness(tmp_path, fake_claude)
    assert h.session.standing == EMPTY_STANDING


async def test_a_status_change_tells_the_host(tmp_path, fake_claude):
    from aegis.session import Host

    seen: list[str] = []

    class Spy(Host):
        def status_changed(self, session):
            seen.append(session.status)

    h = Harness(tmp_path, fake_claude, host=Spy())
    await h.session.start()
    await h.session.send("hello")
    await until(lambda: h.session.status == "idle" and "working" in seen, what="a turn")
    assert seen[:3] == ["idle", "working", "idle"]
    await h.session.shutdown()


async def test_agent_messages_arrive_unread_and_a_read_clears_them(h):
    await h.session.send("hello")
    await until(lambda: h.session.status == "idle" and h.session.unread, what="a reply")
    (pid,) = [e["id"] for e in h.session.entries() if e["kind"] == "prose"]
    assert h.session.unread == {pid}
    assert [e["unread"] for e in h.session.view() if e["kind"] == "prose"] == [True]
    assert "unread" not in next(e for e in h.session.entries() if e["id"] == pid)
    assert h.session.wire()["unread"] == 1
    n = len(h.published)
    assert h.session.read([pid, "nope"]) == 1
    assert h.session.unread == set() and h.session.last_read_at
    ups = [
        op["upsert"]
        for ch, ops in h.published[n:]
        if ch == h.session.channel
        for op in ops
    ]
    assert [(u["id"], u["unread"]) for u in ups] == [(pid, False)]
    cards = [
        op["upsert"] for ch, ops in h.published[n:] if ch == "sessions" for op in ops
    ]
    assert cards and cards[-1]["unread"] == 0
    assert h.session.read([pid]) == 0  # already read: nothing published


async def test_read_state_survives_a_rebuild_and_an_old_meta_has_none(
    tmp_path, fake_claude
):
    h = Harness(tmp_path, fake_claude)
    assert h.session.unread == set() and h.session.last_read_at is None
    await h.session.start()
    await h.session.send("hello")
    await until(lambda: h.session.status == "idle" and h.session.unread, what="a reply")
    unread = set(h.session.unread)
    await h.session.shutdown()
    meta = h.metas.read_all()[0][0]
    assert set(meta["unread"]) == unread
    again = h.make(unread=meta["unread"], last_read_at=meta["last_read_at"])
    assert again.unread == unread


async def test_a_delta_after_a_restart_carries_reads_from_before_it(h):
    await h.session.send("hello")
    await until(lambda: h.session.status == "idle" and h.session.unread, what="a reply")
    (pid,) = [e["id"] for e in h.session.entries() if e["kind"] == "prose"]
    held = h.session.snapshot()  # a tab takes the transcript, then leaves
    assert h.session.read([pid]) == 1
    await h.session.shutdown()
    keep = ("resume_id", "title", "unread", "last_read_at")
    kept = {k: v for k, v in h.session.meta().items() if k in keep}
    h.published.clear()
    reborn = h.session = h.make(**kept)
    h.snapshot = reborn.view()
    # The new process never saw the read, so the tab coming back with its rev
    # gets every agent message, dressed.
    delta = reborn.snapshot(held["rev"])
    assert delta["since"] == held["rev"] == delta["rev"]
    assert [(e["id"], e["unread"]) for e in delta["entries"]] == [(pid, False)]
    # Once the fold moves on, a delta from after the load carries only reads
    # made since then.
    await reborn.send("again")
    await until(lambda: reborn.status == "idle" and reborn.unread, what="a reply")
    later = reborn.snapshot()
    (new,) = reborn.unread
    assert reborn.snapshot(later["rev"])["entries"] == []
    assert reborn.read([new]) == 1
    delta = reborn.snapshot(later["rev"])
    assert [(e["id"], e["unread"]) for e in delta["entries"]] == [(new, False)]


async def test_a_tab_holding_a_rev_from_before_a_send_gets_the_folded_recap(h):
    await h.session.send("hello")
    await until(lambda: h.session.status == "idle" and h.session.unread, what="a reply")
    n = len(h.published)
    h.session.report({"kind": "recap", "upto": 3, "context": "ctx", "ask": ""})
    (live,) = [
        op["upsert"]
        for ch, ops in h.published[n:]
        if ch == h.session.channel
        for op in ops
        if op.get("upsert", {}).get("kind") == "recap"
    ]
    held = h.session.snapshot()  # a tab takes the transcript, then leaves
    assert [e for e in held["entries"] if e["kind"] == "recap"] == [live]
    await h.session.send("again")
    await until(lambda: h.session.status == "idle", what="the second turn")
    delta = h.session.snapshot(held["rev"])
    (recap,) = [e for e in delta["entries"] if e["kind"] == "recap"]
    assert recap["id"] == live["id"] and recap["detail"]["folded"] is True
    assert held["rev"] < recap["rev"] <= delta["rev"]


async def test_turn_tokens_count_new_input_and_output_and_restart_each_turn(h):
    """The working row's counter (#938): cache reads are left out, a call
    written as several lines counts once, and a new turn starts from zero."""

    def line(mid: str, inp: int, created: int, read: int, out: int) -> str:
        usage = {
            "input_tokens": inp,
            "cache_creation_input_tokens": created,
            "cache_read_input_tokens": read,
            "output_tokens": out,
        }
        msg = {
            "id": mid,
            "role": "assistant",
            "content": [{"type": "text", "text": "x"}],
            "usage": usage,
        }
        return json.dumps({"type": "assistant", "message": msg})

    s = h.session
    s._on_line(line("m1", 2, 300, 9000, 40))
    s._on_line(line("m1", 2, 300, 9000, 40))
    s._on_line(line("m2", 3, 100, 9300, 60))
    assert s.status == "working" and s.wire()["turn_tokens"] == [405, 100]
    s._set(status="idle")
    s._set(status="working")
    assert s.turn_tokens == [0, 0]
    s._on_line(line("m3", 3, 100, 9300, 60))
    assert s.turn_tokens == [103, 60]


async def test_turn_output_takes_the_final_count_from_message_delta(h):
    """Claude's assistant lines carry the output count at message_start; the
    message_delta that ends the message carries the real one (#938)."""
    usage = {"input_tokens": 2, "cache_creation_input_tokens": 50, "output_tokens": 4}
    msg = {
        "id": "m1",
        "role": "assistant",
        "content": [{"type": "text", "text": "x"}],
        "usage": usage,
    }
    delta = {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 84}}
    s = h.session
    s._on_line(json.dumps({"type": "assistant", "message": msg}))
    assert s.turn_tokens == [52, 4]
    s._on_line(json.dumps({"type": "stream_event", "event": delta}))
    assert s.turn_tokens == [52, 84]
    s._on_line(json.dumps({"type": "stream_event", "event": delta}))
    assert s.turn_tokens == [52, 84]


def test_an_old_record_loads_with_no_pool(tmp_path):
    spec = SpawnSpec.from_record(
        {"agent": "a", "harness": "claude-code", "model": "opus"}, tmp_path
    )
    assert spec.pool is None
    assert "pool" not in spec.record()


def test_a_recorded_pool_round_trips_as_written(tmp_path):
    for pool in ("opencode-go", "none"):
        spec = SpawnSpec("a", "opus", "high", "full", tmp_path, pool=pool)
        assert spec.record()["pool"] == pool
        assert SpawnSpec.from_record(spec.record(), tmp_path).pool == pool


def test_a_connection_record_holds_the_key_files_path_never_the_key(tmp_path):
    key = tmp_path / "go.key"
    key.write_text("sk-the-key")
    conn = Connection(
        base_url="https://opencode.ai/inference/go/anthropic",
        api_key_file=str(key),
        env=(("ANTHROPIC_DEFAULT_HAIKU_MODEL", "m"),),
    )
    spec = SpawnSpec(
        "go", "m", "high", "full", tmp_path, pool="opencode-go", connection=conn
    )
    rec = spec.record()
    assert rec["connection"] == {
        "base_url": "https://opencode.ai/inference/go/anthropic",
        "api_key_file": str(key),
        "env": {"ANTHROPIC_DEFAULT_HAIKU_MODEL": "m"},
    }
    assert "sk-the-key" not in json.dumps(rec)
    back = SpawnSpec.from_record(json.loads(json.dumps(rec)), tmp_path)
    assert back.connection == conn and back.pool == "opencode-go"


def test_an_old_record_loads_with_no_connection(tmp_path):
    spec = SpawnSpec.from_record({"agent": "a", "model": "opus"}, tmp_path)
    assert spec.connection is None
    assert "connection" not in spec.record()


GO = Leg(
    agent="go-sonnet",
    harness="claude-code",
    models=("ds-flash",),
    connection=Connection(base_url="https://go.example/anthropic"),
    pool="opencode-go",
)
OC = Leg(
    agent="opencode",
    harness="opencode",
    models=("opencode-go/a", "opencode-go/b"),
    connection=None,
    pool=None,
)


def base_spec(tmp_path, **kw):
    return SpawnSpec(
        agent="surgeon",
        model="sonnet",
        effort="high",
        permission="full",
        cwd=tmp_path,
        harness="claude-code",
        cascade=("sonnet", "kimi"),
        **kw,
    )


def test_a_spec_without_fallbacks_records_no_key(tmp_path):
    assert "fallbacks" not in base_spec(tmp_path).record()


def test_fallbacks_round_trip_through_the_record(tmp_path):
    spec = base_spec(tmp_path, fallbacks=(GO, OC))
    back = SpawnSpec.from_record(spec.record(), tmp_path)
    assert back.fallbacks == (GO, OC)


def test_on_leg_takes_the_engine_and_keeps_the_role(tmp_path):
    spec = base_spec(tmp_path, priming="be careful", fallbacks=(GO, OC))
    moved = spec.on_leg(0)
    assert (moved.harness, moved.model, moved.cascade) == (
        "claude-code",
        "ds-flash",
        ("ds-flash",),
    )
    assert moved.connection == GO.connection and moved.pool == "opencode-go"
    assert moved.fallbacks == (OC,)
    assert (moved.agent, moved.priming, moved.permission) == (
        "surgeon",
        "be careful",
        "full",
    )
    assert spec.on_leg(1, model="opencode-go/b").model == "opencode-go/b"


def test_leg_specs_lists_the_spec_then_each_leg(tmp_path):
    spec = base_spec(tmp_path, fallbacks=(GO, OC))
    assert [s.harness for s in spec.leg_specs()] == [
        "claude-code",
        "claude-code",
        "opencode",
    ]
    assert base_spec(tmp_path).leg_specs() == (base_spec(tmp_path),)


GO_AGENT = (
    "agents:\n  go: {harness: claude-code, model: m, effort: high, "
    "permission: full, base_url: '%s', pool: none, api_key_file: '%s'}\n"
)


def _go(tmp_path: Path, url: str) -> str:
    """GO_AGENT at ``url``, with a key file the start accepts."""
    key = tmp_path / "go.key"
    key.write_text("sk-go\n")
    key.chmod(0o600)
    return GO_AGENT % (url, key)


async def test_a_restart_keeps_the_endpoint_after_its_agent_is_edited(
    tmp_path, fake_claude
):
    cfg = tmp_path / ".aegis.yaml"
    cfg.write_text(_go(tmp_path, "https://one.example/anthropic"))
    w = await World(tmp_path, fake_claude).start()
    try:
        r = await w.app.registry.call("session.spawn", {"agent": "go"})
        s = w.session(r["log_id"])
        assert s.spec.connection.base_url == "https://one.example/anthropic"
        assert s.spec.pool == "none"
        cfg.write_text(_go(tmp_path, "https://two.example/anthropic"))
        await w.restart()
        reborn = w.session(r["log_id"])
        assert reborn.spec.connection.base_url == "https://one.example/anthropic"
        assert reborn.spec.pool == "none"
    finally:
        await w.stop()


async def test_a_live_session_answers_its_meta_before_the_file_is_written(
    tmp_path, fake_claude
):
    """A turn can end before the first publish writes the meta; the journal
    then asks the live session, so its usage row keeps its agent, pool and
    connection instead of billing a Go turn to Claude."""
    cfg = tmp_path / ".aegis.yaml"
    cfg.write_text(_go(tmp_path, "https://one.example/anthropic"))
    w = await World(tmp_path, fake_claude).start()
    try:
        r = await w.app.registry.call("session.spawn", {"agent": "go"})
        s = w.session(r["log_id"])
        w.app.sessions.metas.path(s.log_id).unlink()
        meta = w.app._meta_of_session(s.log_id)
        assert meta["agent"] == "go"
        assert meta["pool"] == "none"
        assert meta["connection"]
    finally:
        await w.stop()


# -- What only Claude's pool does (registry.rate_limit, turn_ended, sign_in_failed)


def _on_pool(s, pool: str | None) -> None:
    """Give a live session the pool a connection would record on its spawn."""
    s.spec = dataclasses.replace(s.spec, pool=pool)


def _claude_session_percent(app) -> float | None:
    for p in app.quota.snapshot()["providers"]:
        if p["name"] == "claude":
            for w in p["windows"]:
                if w["kind"] == "session":
                    return w["percent"]
    return None


async def test_only_a_claude_pool_session_moves_claudes_reading(world, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_RATE_LIMIT", "0.37")
    go, claude = await world.spawn(), await world.spawn()
    _on_pool(go, "opencode-go")
    before = _claude_session_percent(world.app)
    await turn(go, "hello")  # its rate_limit_event is read before its result
    assert _claude_session_percent(world.app) == before != 37.0
    await turn(claude, "hello")  # no connection: today's behaviour
    await until(lambda: _claude_session_percent(world.app) == 37.0, what="the gauge")


async def test_a_turn_end_passes_the_session_pool_to_the_quota(world, monkeypatch):
    seen: list[tuple] = []
    monkeypatch.setattr(world.app.quota, "turn_ended", lambda *a: seen.append(a))
    go, plain, ungauged = await world.spawn(), await world.spawn(), await world.spawn()
    _on_pool(go, "opencode-go")
    _on_pool(ungauged, "none")
    for s in (go, plain, ungauged):
        await turn(s, "hello")
    assert seen == [
        ("claude-code", "opencode-go"),
        ("claude-code", "claude"),
        # None would mean Claude to Quota.turn_ended; no account says so.
        ("claude-code", "none"),
    ]


async def test_a_failed_sign_in_off_claudes_pool_raises_no_claude_card(
    world, monkeypatch
):
    put(BAD)
    raised: list[str] = []
    real = world.app.sessions.sign_in.failed
    monkeypatch.setattr(
        world.app.sessions.sign_in,
        "failed",
        lambda s, h="claude-code": (raised.append(s.handle), real(s, h)),
    )
    go = await world.spawn()
    _on_pool(go, "opencode-go")
    await turn(go, "hello")
    assert raised == [] and cards(go) == []
    claude = await world.spawn()
    await turn(claude, "hello")  # no connection: the card, as today
    await until(lambda: cards(claude), what="the card")
    assert raised == [claude.handle]


# -- The child's environment for a connection (task 15) ----------------------

KEYED_AGENT = """\
agents:
  go:
    harness: claude-code
    model: m
    effort: high
    permission: full
    base_url: https://gw.example/anthropic
    pool: none
    api_key_file: {key}
    env: {{ANTHROPIC_DEFAULT_HAIKU_MODEL: m-small}}
{extra}"""


def _keyed(tmp_path, mode: int = 0o600, extra: str = "") -> Path:
    key = tmp_path / "gw.key"
    key.write_text("sk-gw-key\n")
    key.chmod(mode)
    (tmp_path / ".aegis.yaml").write_text(KEYED_AGENT.format(key=key, extra=extra))
    return key


def _envs(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


async def test_a_connection_child_runs_on_its_endpoint_without_a_claude_token(
    tmp_path, fake_claude, monkeypatch
):
    _keyed(tmp_path)
    put("sk-ant-oat01-" + "A1b2_C3d4-" * 9)  # a token file, as on any server
    log = tmp_path / "env.log"
    monkeypatch.setenv("FAKE_CLAUDE_ENV_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-the-servers-own")
    w = await World(tmp_path, fake_claude).start()
    try:
        r = await w.app.registry.call("session.spawn", {"agent": "go"})
        await until(lambda: log.exists(), what="the child's environment")
        env = _envs(log)[-1]
        assert env["ANTHROPIC_BASE_URL"] == "https://gw.example/anthropic"
        assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-gw-key"
        assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "m-small"
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
        assert "ANTHROPIC_API_KEY" not in env
        assert env["AEGIS_SESSION"] == r["log_id"]
        # A session on Anthropic beside it still gets the token.
        (tmp_path / ".aegis.yaml").write_text(
            KEYED_AGENT.format(
                key=tmp_path / "gw.key",
                extra="  opus: {harness: claude-code, model: opus, effort: high, "
                "permission: full}\n",
            )
        )
        await w.app.registry.call("session.spawn", {"agent": "opus"})
        await until(lambda: len(_envs(log)) == 2, what="the plain child")
        assert _envs(log)[-1]["CLAUDE_CODE_OAUTH_TOKEN"].startswith("sk-ant-oat01-")
    finally:
        await w.stop()


async def test_a_key_file_open_to_others_refuses_the_start(tmp_path, fake_claude):
    key = _keyed(tmp_path, mode=0o644)
    w = await World(tmp_path, fake_claude).start()
    try:
        with pytest.raises(OpError) as e:
            await w.app.registry.call("session.spawn", {"agent": "go"})
        assert "agent go" in e.value.message and "0600" in e.value.message
        assert str(key) in e.value.message
    finally:
        await w.stop()


async def test_an_isolated_connection_session_has_no_link_to_the_sign_in(
    tmp_path, fake_claude, monkeypatch
):
    own = tmp_path / "claude-home"
    own.mkdir()
    (own / ".credentials.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(own))
    log = tmp_path / "env.log"
    monkeypatch.setenv("FAKE_CLAUDE_ENV_LOG", str(log))
    key = _keyed(tmp_path)
    (tmp_path / ".aegis.yaml").write_text(
        KEYED_AGENT.format(key=key, extra="").replace(
            "    pool: none\n", "    pool: none\n    isolated: true\n"
        )
    )
    w = await World(tmp_path, fake_claude).start()
    try:
        await w.app.registry.call("session.spawn", {"agent": "go"})
        await until(lambda: log.exists(), what="the child's environment")
        home = Path(_envs(log)[-1]["CLAUDE_CONFIG_DIR"])
        assert home != own and home.is_dir()
        assert not (home / ".credentials.json").exists()
        assert not (home / ".credentials.json").is_symlink()
    finally:
        await w.stop()


def test_what_aegis_sets_wins_over_the_agents_env(tmp_path):
    from aegis.claude.harness import ClaudeSession
    from aegis.harness import Launch

    key = tmp_path / "k"
    key.write_text("sk-k")
    key.chmod(0o600)
    sess = ClaudeSession(
        "claude",
        Launch(
            cwd=tmp_path,
            model="m",
            effort="high",
            permission="full",
            resume_id=None,
            mcp=("http://127.0.0.1:1/mcp", "tok"),
            system_prompt=None,
            stderr_path=tmp_path / "err",
            on_line=lambda _: None,
            on_exit=lambda *_: None,
            log_id="the-session",
            home=tmp_path / "home",
            connection=Connection(
                base_url="https://gw.example/anthropic",
                api_key_file=str(key),
                env=(("AEGIS_SESSION", "not-this"), ("MY_FLAG", "1")),
            ),
            pool="none",
        ),
    )
    env = sess._proc.env
    assert env["AEGIS_SESSION"] == "the-session"
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "home")
    assert env["MY_FLAG"] == "1" and env["ANTHROPIC_AUTH_TOKEN"] == "sk-k"


async def test_model_offers_the_agents_own_models_for_a_connection_session(
    tmp_path, fake_claude
):
    _keyed(
        tmp_path,
        extra="  go2: {harness: claude-code, model: m-big, effort: high, "
        "permission: full, base_url: 'https://gw.example/anthropic', pool: none, "
        "api_key_file: '%s'}\n"
        "  opus: {harness: claude-code, model: opus, effort: high, "
        "permission: full}\n" % (tmp_path / "gw.key"),
    )
    w = await World(tmp_path, fake_claude).start()
    try:
        r = await w.app.registry.call("session.spawn", {"agent": "go"})
        s = w.session(r["log_id"])
        cat = await w.app.catalogs.get(s)
        assert [m.value for m in cat.models] == ["m", "m-big"]
        with pytest.raises(OpError) as e:
            await w.app.registry.call(
                "session.configure", {"log_id": s.log_id, "model": "opus"}
            )
        assert e.value.code == "unknown_model"
        plain = await w.app.registry.call("session.spawn", {"agent": "opus"})
        cat = await w.app.catalogs.get(w.session(plain["log_id"]))
        assert "m-big" not in [m.value for m in cat.models]
    finally:
        await w.stop()


async def test_a_handoff_resolves_the_agent_again_and_takes_its_connection(
    tmp_path, fake_claude
):
    """A handoff that names its agent resolves it from .aegis.yaml as it is
    now, connection and all; one that names none continues the old spec, as
    a resume does, and keeps the endpoint its record holds."""
    cfg = tmp_path / ".aegis.yaml"
    cfg.write_text(_go(tmp_path, "https://one.example/anthropic"))
    w = await World(tmp_path, fake_claude).start()

    def successor(old):
        return next(
            (
                s
                for s in w.app.sessions.sessions.values()
                if s.spec.continues == old.log_id
            ),
            None,
        )

    try:
        named, bare = [
            w.session(
                (await w.app.registry.call("session.spawn", {"agent": "go"}))["log_id"]
            )
            for _ in range(2)
        ]
        cfg.write_text(_go(tmp_path, "https://two.example/anthropic"))
        for old, params in ((named, {"agent": "go"}), (bare, {})):
            await w.app.registry.call(
                "session.handoff", {"log_id": old.log_id, "msg": "go on", **params}
            )
            await until(lambda: successor(old) is not None, what="the new session")
        assert successor(named).spec.connection.base_url == (
            "https://two.example/anthropic"
        )
        assert successor(named).spec.pool == "none"
        assert successor(bare).spec.connection.base_url == (
            "https://one.example/anthropic"
        )
    finally:
        await w.stop()


# -- The cost of a connection turn (task 16) ----------------------------------


async def test_a_connection_session_shows_its_tokens_and_no_dollars(
    tmp_path, fake_claude
):
    """Claude Code prices a connection's tokens at Anthropic's rates; the card
    keeps the tokens and drops that figure, while a plain session keeps its."""
    _keyed(
        tmp_path,
        extra="  opus: {harness: claude-code, model: opus, effort: high, "
        "permission: full}\n",
    )
    w = await World(tmp_path, fake_claude).start()
    try:
        go = w.session(
            (await w.app.registry.call("session.spawn", {"agent": "go"}))["log_id"]
        )
        plain = w.session(
            (await w.app.registry.call("session.spawn", {"agent": "opus"}))["log_id"]
        )
        await turn(go, "hello")
        await turn(plain, "hello")
        await until(lambda: plain.cost_usd, what="the plain session's cost")
        assert go.cost_usd is None
        assert go.wire()["cost_usd"] is None and go.meta()["cost_usd"] is None
        assert sum(go.turn_tokens) > 0
        go.cost_usd = 0.0597  # a meta written before this change held Claude's
        assert go.wire()["cost_usd"] is None and go.meta()["cost_usd"] is None
        assert plain.wire()["cost_usd"] == plain.cost_usd > 0
    finally:
        await w.stop()
