import asyncio
import pytest

from aegis.knowledge import hint
from aegis.knowledge.service import Knowledge
from aegis.knowledge.search import Hit
from aegis.transcript.entries import split_notices
from aegis.transcript.store import read_store

from .conftest import until
from .knowledge_samples import mem, skill
from .test_commands import app, make_app, send, spawn  # noqa: F401
from .one_person import BEN, ben_home, mu_world, recorded  # noqa: F401


def hit(name, description):
    return Hit("skill", name, description, 1.0)


def sends(a, lid):
    records, _ = read_store(a.sessions.store_path(lid))
    return [r["text"] for r in records if r.get("kind") == "send"]


def test_the_block_names_three_of_each_and_cuts_descriptions():
    b = hint.block([hit("s1", "x" * 300)] * 3, [hit("m1", "fact")])
    assert b.startswith(hint.HEADER) and "x" * 121 not in b and "x" * 120 in b
    lines = [ln for ln in b.splitlines() if ln]
    assert lines[2] == "memories: m1: fact"
    assert lines[3] == (
        "read with skill_read / memory_read · search with skill_search / memory_search"
    )
    only = hint.block([], [hit("m1", "fact")])
    assert only.splitlines()[-1] == "read with memory_read · search with memory_search"
    assert split_notices("hello\n\n" + b) == ("hello", [b])


def test_an_empty_store_adds_nothing():
    assert hint.block([], []) == ""


async def test_a_send_carries_the_hint_and_a_slash_command_does_not(app):  # noqa: F811
    await app.knowledge.store.save(
        app.user, mem("bot-host", "the bot runs on host b"), "t"
    )
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    await send(app, lid, "deploy the bot")
    await until(
        lambda: any(
            "knowledge · may be relevant" in (e.get("md") or "") for e in s.entries()
        ),
        what="the hint row",
    )
    assert "bot-host" in sends(app, lid)[-1]
    rows = app.knowledge.usage.rows(app.user, "bot-host")
    assert [(r["event"], r["detail"], r["session"]) for r in rows] == [
        ("hinted", "rank=1", lid)
    ]
    assert app.knowledge.read_rank(lid, "bot-host") == 1
    await until(lambda: s.status == "idle", what="the first turn")
    await send(app, lid, "/compact")
    await until(lambda: len(sends(app, lid)) == 2, what="the command's send")
    assert "may be relevant" not in sends(app, lid)[-1]


async def test_a_send_with_no_match_carries_no_hint(app):  # noqa: F811
    await app.knowledge.store.save(
        app.user, mem("bot-host", "the bot runs on host b"), "t"
    )
    lid = await spawn(app)
    await send(app, lid, "hello there")
    await until(lambda: sends(app, lid), what="the send")
    assert "may be relevant" not in sends(app, lid)[-1]


@pytest.fixture
async def world(tmp_path, fake_claude, monkeypatch, ben_home, recorded):  # noqa: F811
    w = await mu_world(tmp_path, fake_claude, monkeypatch)
    yield w
    await w.stop()


async def test_a_datetime_expiry_does_not_break_the_send(app):  # noqa: F811
    d = app.knowledge.store.dir(app.user) / "memories"
    d.mkdir(parents=True)
    (d / "bot-host.md").write_text(
        "---\nname: bot-host\ndescription: the bot runs on host b\n"
        "lifetime: temporary\nexpires: 2026-12-01T00:00:00Z\n---\nHost b.\n"
    )
    lid = await spawn(app)
    await send(app, lid, "deploy the bot")
    await until(lambda: sends(app, lid), what="the send")
    assert sends(app, lid)[-1].startswith("deploy the bot")


async def test_a_failing_hint_never_breaks_a_send(app, monkeypatch, caplog):  # noqa: F811
    def boom(*a, **k):
        raise RuntimeError("index broke")

    monkeypatch.setattr(app.knowledge, "hint_for", boom)
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    await send(app, lid, "first")
    await until(lambda: s.status == "idle" and sends(app, lid), what="turn one")
    await send(app, lid, "second")
    await until(lambda: len(sends(app, lid)) == 2, what="turn two")
    assert sends(app, lid) == ["first", "second"]
    assert sum("index broke" in r.getMessage() for r in caplog.records) == 1


async def test_the_index_is_incremental_and_sees_edits_after_the_scan(tmp_path):
    kn = Knowledge(tmp_path)
    now = [1000.0]
    kn._clock = lambda: now[0]
    await kn.store.save("ana", mem("bot-host", "the bot runs on host b"), "t")
    await kn.store.save("ana", mem("tea", "green tea in the morning"), "t")
    assert "bot-host" in kn.hint_for("ana", "s1", "deploy the bot", None)
    parsed = kn.store.parses
    path = kn.store.dir("ana") / "memories" / "bot-host.md"
    path.write_text("---\ndescription: the kettle sits in room c\n---\nKettle.\n")
    # Inside the scan interval the edit is not seen yet, and nothing is parsed.
    assert "bot-host" not in kn.hint_for("ana", "s1", "where is the kettle", None)
    assert kn.store.parses == parsed
    now[0] += 6
    # A stale index answers this send as it is, and a refresh runs in a thread.
    assert "bot-host" not in kn.hint_for("ana", "s1", "where is the kettle", None)
    await asyncio.gather(*kn._refreshing.values())
    assert "bot-host" in kn.hint_for("ana", "s1", "where is the kettle", None)
    assert kn.store.parses == parsed + 1  # only the edited file
    now[0] += 6
    kn.hint_for("ana", "s1", "where is the kettle", None)
    await asyncio.gather(*kn._refreshing.values())
    assert kn.store.parses == parsed + 1  # a scan with no change parses nothing
    kn.usage.stop()


def test_the_docs_promise_only_what_this_release_has():
    from pathlib import Path

    import aegis

    page = (Path(aegis.__file__).parent / "help" / "knowledge.md").read_text()
    assert "can be restored" not in page and "one line" not in page
    assert "skill_read" in page.split("## The hint", 1)[1].split("##", 1)[0]
    stub = (Path(aegis.__file__).parent / "api" / "ops.pyi").read_text()
    delete = (
        stub.split("class _memory:", 1)[1]
        .split("async def delete", 1)[1]
        .split('"""', 2)[1]
    )
    assert "can be restored" not in delete and "Knowledge view" in delete
    assert not hasattr(hint, "FOOTER")


async def test_aegis_wakes_carry_no_hint_and_messages_from_people_do(app):  # noqa: F811
    await app.knowledge.store.save(
        app.user, mem("bot-host", "the bot runs on host b"), "t"
    )
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    texts = [
        ("> from monitor:m1 · ok · deploy the bot finished", False),
        ("> from aegis:notice · disk · warn\ndeploy the bot", False),
        ("> from artifact:a1 · submit\ndeploy the bot", False),
        ("> from knowledge:kn-1 · approved\ndeploy the bot", False),
        ("> from agent:ana · handoff\ndeploy the bot", True),
        ("> from schedule:nightly · run#3\ndeploy the bot", True),
        ("> from workflow:w1 · step\ndeploy the bot", True),
        ("deploy the bot", True),
    ]
    for i, (text, hinted) in enumerate(texts, 1):
        await until(lambda: s.status != "working", what="the last turn")
        await send(app, lid, text)
        await until(lambda: len(sends(app, lid)) == i, what="the send")
        assert ("may be relevant" in sends(app, lid)[-1]) == hinted, text


async def _spawn(a, agent="scoped"):
    return (await a.registry.call("session.spawn", {"agent": agent}))["log_id"]


async def _scoped_app(tmp_path, fake_claude, knowledge: str):
    """Boot an app whose single agent carries ``knowledge:``."""
    root = tmp_path
    (root / ".aegis.yaml").write_text(
        "default_agent: scoped\nagents:\n  scoped:\n    harness: claude-code\n"
        "    model: opus\n    effort: high\n    permission: full\n"
        f"    knowledge: {knowledge}\n"
    )
    a = make_app(root, fake_claude)
    await a.boot()
    return a


async def test_hint_false_gives_no_block(tmp_path, fake_claude):
    a = await _scoped_app(tmp_path, fake_claude, "{hint: false}")
    try:
        await a.knowledge.store.save(
            a.user, mem("bot-host", "the bot runs on host b"), "t"
        )
        lid = await _spawn(a)
        await send(a, lid, "deploy the bot")
        await until(lambda: sends(a, lid), what="the send")
        assert "may be relevant" not in sends(a, lid)[-1]
    finally:
        await a.shutdown()


async def test_allow_with_no_match_gives_no_block(tmp_path, fake_claude):
    """A skill allow list that matches nothing yields no skills line, and with
    no memories either there is no block."""
    a = await _scoped_app(
        tmp_path, fake_claude, "{skills: {allow: [nothing-like-this]}}"
    )
    try:
        await a.knowledge.store.save(
            a.user, skill("deploy-bot", "deploy the bot now"), "t"
        )
        await a.knowledge.refresh(a.user)
        lid = await _spawn(a)
        await send(a, lid, "deploy the bot")
        await until(lambda: sends(a, lid), what="the send")
        assert "may be relevant" not in sends(a, lid)[-1]
    finally:
        await a.shutdown()


async def test_hint_filters_before_the_cut_to_three(tmp_path, fake_claude):
    """Five well-matching memories are denied and three worse ones allowed:
    the block names exactly the three allowed, proving the filter runs before
    the cut to three (post-cut filtering would yield no block)."""
    a = await _scoped_app(
        tmp_path,
        fake_claude,
        "{memories: {allow: [low-one, low-two, low-three]}}",
    )
    try:
        for name in ("high-one", "high-two", "high-three", "high-four", "high-five"):
            await a.knowledge.store.save(a.user, mem(name, "deploy the bot now"), "t")
        for name in ("low-one", "low-two", "low-three"):
            await a.knowledge.store.save(
                a.user, mem(name, "deploy mentioned once"), "t"
            )
        await a.knowledge.refresh(a.user)
        lid = await _spawn(a)
        s = a.sessions.sessions[lid]
        await send(a, lid, "deploy the bot")
        await until(
            lambda: any(
                "knowledge · may be relevant" in (e.get("md") or "")
                for e in s.entries()
            ),
            what="the hint row",
        )
        text = sends(a, lid)[-1]
        assert "may be relevant" in text, text
        for name in ("low-one", "low-two", "low-three"):
            assert name in text, text
        for name in ("high-one", "high-two", "high-three", "high-four", "high-five"):
            assert name not in text, text
    finally:
        await a.shutdown()


async def test_hint_without_knowledge_block_is_unchanged(app, tmp_path, fake_claude):  # noqa: F811
    """Regression: an agent with no knowledge: block hints exactly as on
    origin/main (uses the shared app fixture, no scope)."""
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    await app.knowledge.store.save(
        app.user, mem("bot-host", "the bot runs on host b"), "t"
    )
    await send(app, lid, "deploy the bot")
    await until(
        lambda: any(
            "knowledge · may be relevant" in (e.get("md") or "") for e in s.entries()
        ),
        what="the hint row",
    )
    assert "bot-host" in sends(app, lid)[-1]


async def test_hint_block_bytes_identical_with_empty_knowledge_block(
    tmp_path, fake_claude
):
    """Regression: an agent with ``knowledge: {}`` produces the same hint block
    bytes as an agent with no ``knowledge:`` block at all (same input)."""
    root = tmp_path
    (root / ".aegis.yaml").write_text(
        "default_agent: plain\nagents:\n  plain:\n    harness: claude-code\n"
        "    model: opus\n    effort: high\n    permission: full\n  empty:\n"
        "    harness: claude-code\n    model: opus\n    effort: high\n"
        "    permission: full\n    knowledge: {}\n"
    )
    a = make_app(root, fake_claude)
    await a.boot()
    try:
        await a.knowledge.store.save(
            a.user, mem("bot-host", "the bot runs on host b"), "t"
        )
        await a.knowledge.refresh(a.user)

        async def send_and_capture(agent: str):
            lid = (await a.registry.call("session.spawn", {"agent": agent}))["log_id"]
            s = a.sessions.sessions[lid]
            await send(a, lid, "deploy the bot")
            return lid, s

        lid1, s1 = await send_and_capture("plain")
        lid2, s2 = await send_and_capture("empty")
        await until(
            lambda: len(sends(a, lid1)) >= 1 and len(sends(a, lid2)) >= 1,
            what="both sends",
        )
        assert sends(a, lid1)[-1] == sends(a, lid2)[-1]
    finally:
        await a.shutdown()
