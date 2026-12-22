import json
from pathlib import Path

import pytest

from aegis.agents import Agent, resolve
from aegis.freebuff.snapshot import parse_snapshot
from aegis.harness import human_only_refusal, harness_for
from aegis.meta import MetaStore
from aegis.ops import OpError
from aegis.registry import Registry
from aegis.roots import make_roots
from aegis.session import Session, SpawnSpec
from aegis.transcript.entries import Fold, fold_records
from aegis.transcript.store import Store, read_store

from .conftest import until


class FB:
    def __init__(self, tmp_path: Path, fake: str):
        self.tmp_path = tmp_path
        self.fake = fake
        self.published: list[tuple[str, list[dict]]] = []
        self.path = tmp_path / "state" / "transcripts" / "log-fb.jsonl"
        self.metas = MetaStore(tmp_path / "state" / "sessions")
        self.log = tmp_path / "fake-freebuff.log"
        self.session = self.make()

    def make(self, **meta) -> Session:
        return Session(
            log_id="log-fb",
            spec=SpawnSpec(
                "fb",
                "freebuff",
                "high",
                "full",
                self.tmp_path / "work",
                harness="freebuff",
            ),
            handle="quiet-owl",
            store=Store(self.path),
            stderr_path=self.tmp_path / "state" / "stderr" / "log-fb.log",
            claude_bin="claude-unused",
            opencode_bin="opencode-unused",
            codex_bin="codex-unused",
            cursor_bin="cursor-unused",
            freebuff_bin=self.fake,
            publish=lambda ch, ops: self.published.append((ch, ops)),
            metas=self.metas,
            **meta,
        )

    def entries(self, kind: str | None = None) -> list[dict]:
        out = self.session.entries()
        return [e for e in out if kind is None or e["kind"] == kind]

    def prose(self) -> list[str]:
        return [e.get("md") or "" for e in self.entries("prose")]

    def lines(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(ln) for ln in self.log.read_text().splitlines() if ln]

    def refold_matches(self) -> bool:
        records, damaged = read_store(self.path)
        return (
            damaged == 0 and fold_records(records).entries() == self.session.entries()
        )


@pytest.fixture
async def fb(tmp_path, fake_freebuff, monkeypatch):
    (tmp_path / "work").mkdir()
    h = FB(tmp_path, fake_freebuff)
    h.session.launch_by = "person"
    await h.session.start()
    yield h
    await h.session.stop()
    assert h.refold_matches(), "live entries differ from a fold of the store"


async def test_a_prompt_is_echoed_once_and_reads_the_reply_from_chat_messages(fb):
    await fb.session.send("hello", by_person=True)
    await until(
        lambda: fb.session.status == "idle" and fb.prose(),
        what="the first reply",
    )
    assert fb.prose() == ["answer: hello"]
    users = fb.entries("user")
    assert len(users) == 1 and users[0]["md"] == "hello"
    assert not [e for e in fb.entries() if e["status"] == "pending"]
    assert fb.session.resume_id
    assert fb.session.model_id == "freebuff"
    # The chat lives in this session's own config dir, not the person's.
    chat = fb.tmp_path / "state" / "freebuff" / "log-fb" / "config"
    assert list(chat.rglob("chat-messages.json"))
    argv = next(ln for ln in fb.lines() if ln["event"] == "start")
    assert "--continue" not in argv["argv"]


async def test_multiline_input_is_preserved_and_control_characters_are_refused(fb):
    await fb.session.send("line one\nline two", by_person=True)
    await until(
        lambda: fb.session.status == "idle" and fb.prose(),
        what="the multiline reply",
    )
    assert fb.prose()[-1] == "answer: line one\nline two"
    assert fb.entries("user")[-1]["md"] == "line one\nline two"
    with pytest.raises(ValueError):
        await fb.session.send("bad\x07", by_person=True)
    errors = fb.entries("error")
    assert errors and "control characters" in errors[-1]["summary"]


async def test_a_repeated_prompt_is_a_new_turn_and_a_mid_turn_send_waits(fb):
    await fb.session.send("hello", by_person=True)
    await until(
        lambda: fb.session.status == "idle" and fb.prose() == ["answer: hello"],
        what="the first turn",
    )
    await fb.session.send("hello", by_person=True)
    await until(
        lambda: fb.session.status == "idle" and len(fb.prose()) == 2,
        what="the repeated turn",
    )
    assert len(fb.entries("user")) == 2
    await fb.session.send("linger one", by_person=True)
    await fb.session.send("linger two", by_person=True)
    await until(
        lambda: fb.session.status == "idle" and fb.prose()[-1] == "answer: linger two",
        timeout=8,
        what="the queued turn",
    )
    assert fb.prose()[-2:] == ["answer: linger one", "answer: linger two"]
    assert [e["md"] for e in fb.entries("user")][-2:] == ["linger one", "linger two"]


async def test_a_tool_block_becomes_a_tool_row(fb):
    await fb.session.send("use a tool", by_person=True)
    await until(
        lambda: fb.session.status == "idle" and fb.entries("tool"),
        what="the tool reply",
    )
    tools = fb.entries("tool")
    assert len(tools) == 1
    assert tools[0]["status"] == "ok"
    assert tools[0]["title"] == "Bash"
    assert "hi" in json.dumps(tools[0]["detail"])


async def test_interrupting_ends_the_turn_and_shows_it_was_interrupted(fb):
    await fb.session.send("slow work", by_person=True)
    await until(lambda: fb.session.status == "working", what="the slow turn")
    await fb.session.interrupt()
    await until(lambda: fb.session.status == "idle", timeout=5, what="idle")
    errors = [e for e in fb.entries() if e["kind"] == "error" and e["status"] == "err"]
    assert errors and errors[-1]["summary"] == "interrupted"
    assert "[response interrupted]" not in " ".join(fb.prose())


async def test_stop_and_resume_keeps_the_bound_chat_and_replays_nothing(
    tmp_path, fake_freebuff
):
    (tmp_path / "work").mkdir()
    h = FB(tmp_path, fake_freebuff)
    h.session.launch_by = "person"
    await h.session.start()
    await h.session.send("first", by_person=True)
    await until(lambda: h.session.status == "idle" and h.prose(), what="turn one")

    def content():
        return [
            (e["id"], e["kind"], e.get("md"))
            for e in h.session.entries()
            if e["kind"] in ("user", "prose", "thinking", "tool")
        ]

    before = content()
    resume_id = h.session.resume_id
    await h.session.stop()

    h.session = h.make(resume_id=resume_id)
    h.session.launch_by = "person"
    await h.session.start()
    assert h.session.resume_id == resume_id
    assert content() == before
    starts = [ln for ln in h.lines() if ln["event"] == "start"]
    assert starts[-1]["argv"][-2:] == ["--continue", resume_id]
    await h.session.send("second", by_person=True)
    await until(
        lambda: h.session.status == "idle" and h.prose()[-1:] == ["answer: second"],
        what="the resumed turn",
    )
    assert len(h.entries("user")) == 2
    assert [e.get("md") for e in h.entries("user")] == ["first", "second"]
    await h.session.stop()
    assert h.refold_matches()


@pytest.mark.parametrize(
    ("mode", "match"),
    [
        ("login", "not signed in"),
        ("takeover", "another session"),
        ("hours", "Not enough hours"),
    ],
)
async def test_blocking_screens_stop_the_session_with_a_diagnostic(
    tmp_path, fake_freebuff, monkeypatch, mode, match
):
    (tmp_path / "work").mkdir()
    monkeypatch.setenv("FAKE_FREEBUFF_MODE", mode)
    h = FB(tmp_path, fake_freebuff)
    h.session.launch_by = "person"
    with pytest.raises(ConnectionError, match=match):
        await h.session.start()
    await h.session.stop()


async def test_only_a_person_drives_freebuff(fb):
    with pytest.raises(OpError) as e:
        await fb.session._send("hello")
    assert e.value.code == "human_only"
    assert human_only_refusal("freebuff", human=False)
    assert human_only_refusal("freebuff", human=True) is None
    assert "human-directed" in human_only_refusal("freebuff", human=False)
    assert human_only_refusal("claude-code", human=False) is None


async def test_a_non_person_launch_or_spawn_is_refused(tmp_path, fake_freebuff):
    (tmp_path / "work").mkdir()
    h = FB(tmp_path, fake_freebuff)
    h.session.launch_by = "agent"
    with pytest.raises(OpError) as e:
        await h.session.start()
    assert e.value.code == "human_only"
    assert any(
        e["kind"] == "error" and "human-directed" in (e.get("summary") or "")
        for e in h.session.entries()
    )
    await h.session.stop()

    roots = make_roots(tmp_path, tmp_path)
    roots.state_root.mkdir(parents=True, exist_ok=True)
    reg = Registry(roots, lambda ch, ops: None, freebuff_bin=fake_freebuff)
    spec = SpawnSpec(
        "fb", "freebuff", "high", "full", tmp_path / "work", harness="freebuff"
    )
    for kwargs in (
        {"launch_by": "agent"},
        {"launch_by": "person", "worker": {"task_id": "t", "queue": "general"}},
        {"launch_by": "person", "schedule": {"name": "s", "run": 1, "spawn": True}},
        {"launch_by": "person", "workflow": {}},
    ):
        with pytest.raises(OpError) as e:
            await reg.spawn(spec, **kwargs)
        assert e.value.code == "human_only"
    bad = SpawnSpec(
        "fb", "freebuff", "high", "read", tmp_path / "work", harness="freebuff"
    )
    with pytest.raises(OpError) as e:
        await reg.spawn(bad, launch_by="person")
    assert e.value.code == "freebuff_permission"


def test_agent_configuration_exposes_only_full_permission():
    a = Agent("fb", "freebuff", "freebuff", "high", "full")
    spec = resolve([a], "fb", "fb", {}, Path("/tmp"))
    assert (spec.model, spec.effort, spec.permission) == ("freebuff", "high", "full")
    bad = Agent("fb", "freebuff", "freebuff", "high", "read")
    with pytest.raises(OpError) as e:
        resolve([bad], "fb", "fb", {}, Path("/tmp"))
    assert e.value.code == "freebuff_permission"
    h = harness_for("freebuff", "claude", "opencode", freebuff_bin="fb-bin")
    assert (h.name, h.src, h.label, h.bin) == (
        "freebuff",
        "freebuff",
        "Freebuff",
        "fb-bin",
    )


def test_snapshot_is_idempotent_and_maps_blocks_to_events():
    divider = {
        "id": "divider-1",
        "variant": "ai",
        "content": "",
        "blocks": [{"type": "mode-divider", "mode": "LITE"}],
    }
    user = {"id": "user-1", "variant": "user", "content": "hello"}
    ai = {
        "id": "ai-1",
        "variant": "ai",
        "content": "",
        "blocks": [
            {"type": "text", "content": "thinking", "textType": "reasoning"},
            {"type": "text", "content": "hi", "textType": "text"},
        ],
        "isComplete": True,
        "credits": 0,
    }
    pending = {"text": "hello", "baseline": ["divider-1"], "phase": "submitted"}
    messages = [divider, user, ai]
    records, seen, pending, reply = parse_snapshot(messages, {}, pending)
    assert [r["type"] for r in records] == ["echo", "thinking", "text"]
    assert pending["phase"] == "acked"
    assert reply == {"id": "ai-1", "complete": True, "interrupted": False}
    # None of those roles is re-imported from the same snapshot.
    again, seen, pending, reply = parse_snapshot(messages, seen, pending)
    assert again == [] and reply["complete"]
    # A partial text revision re-emits the same keyed part; it never erases.
    ai2 = {
        **ai,
        "blocks": [
            ai["blocks"][0],
            {"type": "text", "content": "hi!", "textType": "text"},
        ],
    }
    revisions, seen, _, _ = parse_snapshot([divider, user, ai2], seen, pending)
    assert [r["type"] for r in revisions] == ["text"]
    assert revisions[0]["key"] == "fb-ai-1-1" and revisions[0]["text"] == "hi!"
    # An unknown block is named once, without its content.
    unknown = {**ai, "id": "ai-2", "blocks": [{"type": "image", "content": "secret"}]}
    records, seen, _, _ = parse_snapshot([divider, user, ai2, unknown], seen, pending)
    assert records == [{"type": "unsupported", "block": "image"}]
    assert parse_snapshot([divider, user, ai2, unknown], seen, pending)[0] == []


def test_snapshot_tool_and_interrupted_records():
    user = {"id": "u", "variant": "user", "content": "p"}
    tool = {
        "id": "a",
        "variant": "ai",
        "blocks": [
            {
                "type": "tool",
                "toolCallId": "c1",
                "toolName": "Bash",
                "input": {"command": "echo hi"},
                "output": "hi\n",
            }
        ],
        "isComplete": True,
    }
    pending = {"text": "p", "baseline": [], "phase": "submitted"}
    records, seen, pending, reply = parse_snapshot([user, tool], {}, pending)
    assert [r["type"] for r in records] == ["echo", "tool_call", "tool_output"]
    assert records[1]["id"] == "fb-a-c1" and records[2]["text"] == "hi\n"
    assert reply["complete"] and not reply["interrupted"]
    interrupted = {
        "id": "b",
        "variant": "ai",
        "blocks": [{"type": "text", "content": "[response interrupted]"}],
        "isComplete": True,
    }
    pending = {"text": "p", "baseline": ["u"], "phase": "acked", "user_id": "u"}
    records2, _, _, reply2 = parse_snapshot([user, interrupted], seen, pending)
    assert records2 == [] and reply2["interrupted"]
    # And the fold maps the driver's records through stream.Parser.
    f = Fold()
    for i, rec in enumerate(records):
        f.apply({"i": i, "ts": 1.0, "src": "freebuff", "line": json.dumps(rec)})
    kinds = [(e["kind"], e["status"]) for e in f.entries()]
    assert ("user", "ok") in kinds and ("tool", "ok") in kinds
