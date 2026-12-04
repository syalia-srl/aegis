import asyncio

import pytest

from aegis.app import App
from aegis.commands import escape, split, split_mentions
from aegis.ops import OpError
from aegis.roots import make_roots
from aegis.transcript.store import read_store

from .conftest import cmdline, until

CONFIG = "default_agent: opus\nagents:\n  opus: {harness: claude-code, model: opus, effort: high, permission: full}\n"


def make_app(root, fake) -> App:
    return App(make_roots(root, None), claude_bin=fake, interrupt_timeout=0.5)


@pytest.fixture
async def app(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    a = make_app(tmp_path, fake_claude)
    await a.boot()
    yield a
    await a.shutdown()


async def spawn(app) -> str:
    return (await app.registry.call("session.spawn", {"agent": "opus"}))["log_id"]


async def send(app, log_id, text):
    return await app.registry.call("session.send", {"log_id": log_id, "text": text})


def test_split_and_escape():
    assert split("/model sonnet") == ("model", "sonnet")
    assert split("/compact") == ("compact", "")
    assert split("//compact") is None and split("hello") is None and split("/") is None
    assert escape("//compact now") == " /compact now" and escape("/x") == "/x"


async def test_model_switches_live_and_survives_a_stop_and_resume(app):
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    await send(app, lid, "hi")
    await until(lambda: s.status == "idle", what="the first turn")
    wire = await send(app, lid, "/model sonnet")
    assert wire["model"] == "sonnet"
    await s.stop()
    await send(app, lid, "back")
    argv = await cmdline(s.pid)
    assert argv[argv.index(b"--model") + 1] == b"sonnet"


async def test_bad_models_and_efforts_are_refused_before_anything_is_sent(app):
    lid = await spawn(app)
    for text, code in (
        ("/model gpt-5", "unknown_model"),
        ("/model retired", "unknown_model"),
        ("/effort extreme", "bad_effort"),
        ("/permission god", "bad_permission"),
        ("/model", "missing_argument"),
    ):
        with pytest.raises(OpError) as e:
            await send(app, lid, text)
        assert e.value.code == code, text
    await send(app, lid, "/model haiku")
    with pytest.raises(OpError, match="Haiku takes no effort level"):
        await send(app, lid, "/effort high")


async def test_an_unknown_command_is_refused_and_nothing_is_stored(app):
    lid = await spawn(app)
    with pytest.raises(OpError, match="// to send it as text") as e:
        await send(app, lid, "/etc/hosts is broken")
    assert e.value.code == "unknown_command"
    records, _ = read_store(app.sessions.store_path(lid))
    assert not [r for r in records if r.get("kind") == "send"]


async def test_the_escape_sends_a_prompt_that_claude_does_not_run(app):
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    await send(app, lid, "//compact now")
    await until(lambda: s.status == "idle", what="the turn")
    es = s.entries()
    assert [e["md"] for e in es if e["kind"] == "user"] == ["/compact now"]
    assert not [e for e in es if "compacted" in e["summary"]]


async def test_claudes_commands_pass_through_and_fold_cleanly(app):
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    for text in ("/context", "/hello world", "/compact"):
        await send(app, lid, text)
        await until(lambda: s.status == "idle", what=text)
    await until(lambda: s.resume_id, what="a session id")
    first_id = s.resume_id
    await send(app, lid, "/clear")
    await until(lambda: s.status == "idle", what="/clear")
    await send(app, lid, "after")
    await until(
        lambda: s.status == "idle" and s.resume_id != first_id,
        what="the new conversation",
    )
    es = s.entries()
    assert not [e for e in es if e["status"] == "pending"]
    assert [e["title"] for e in es if e["kind"] == "command"] == [
        "/context",
        "/compact",
    ]
    assert [e["md"] for e in es if e["kind"] == "user"] == ["/hello world", "after"]
    assert any(e["summary"].startswith("context cleared") for e in es)


async def test_effort_mid_turn_says_from_the_next_turn(app):
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    await send(app, lid, "/busy 1")
    await until(lambda: s.status == "working", what="the turn")
    await send(app, lid, "/effort low")
    assert s.status == "working" and s.spec.effort == "low"
    assert any(e["summary"] == "effort → low (from the next turn)" for e in s.entries())


async def test_aegis_commands_rename_title_stop_and_close(app):
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    await send(app, lid, "/rename brave-otter")
    await send(app, lid, "/title Fix the parser")
    assert (s.handle, s.title) == ("brave-otter", "Fix the parser")
    await send(app, lid, "/stop")
    assert s.pid is None
    await send(app, lid, "/close")
    assert lid in app.sessions.archived


async def test_commands_list_puts_aegis_first_and_hides_what_it_shadows(app):
    lid = await spawn(app)
    r = await app.registry.call("commands.list", {"log_id": lid})
    names = [c["name"] for c in r["commands"]]
    assert names[:26] == [
        "model",
        "effort",
        "permission",
        "rename",
        "title",
        "sleep",
        "stop",
        "quiet",
        "autoclose",
        "autohandoff",
        "restart",
        "gc",
        "btw",
        "feedback",
        "setup",
        "remember",
        "consolidate",
        "workflow",
        "loop",
        "spawn",
        "handoff",
        "announce",
        "archive",
        "close",
        "lock",
        "unlock",
        "help",
        "tutorial",
    ]
    assert names.count("model") == 1 and names.count("rename") == 1
    # aegis's /feedback hides Claude Code's own.
    assert names.count("feedback") == 1
    src = {c["name"]: c["source"] for c in r["commands"]}
    assert (src["model"], src["compact"], src["hello"], src["busy"]) == (
        "aegis",
        "claude",
        "project",
        "skill",
    )
    assert [m["value"] for m in r["models"]] == ["opus", "sonnet", "haiku"]
    assert r["permissions"] == ["read", "write", "full", "auto"]


async def test_commands_preview_lists_aegis_then_the_harness_a_session_listed(app):
    # The new tab's menu (#632): no session yet, so no probe.
    r = await app.registry.call("commands.preview", {"harness": "claude-code"})
    names = {c["name"] for c in r["commands"]}
    assert {"effort", "model", "help"} <= names and "compact" not in names
    assert r["complete"] is False
    lid = await spawn(app)
    s = app.sessions.sessions[lid]
    assert s.spec.harness == "claude-code"
    await s.catalog_task  # the process lists its commands after it starts
    r = await app.registry.call(
        "commands.preview", {"harness": s.spec.harness, "cwd": str(s.spec.cwd)}
    )
    assert "compact" in {c["name"] for c in r["commands"]}
    r = await app.registry.call(
        "commands.preview", {"harness": s.spec.harness, "cwd": "/nowhere"}
    )
    assert "compact" not in {c["name"] for c in r["commands"]}


@pytest.mark.slow
async def test_a_stopped_session_after_a_restart_gets_its_catalog_from_a_probe(
    tmp_path, fake_claude
):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    a = make_app(tmp_path, fake_claude)
    await a.boot()
    lid = await spawn(a)
    await a.shutdown()
    b = make_app(tmp_path, fake_claude)
    await b.boot()
    try:
        r = await b.registry.call("commands.list", {"log_id": lid})
        assert "compact" in {c["name"] for c in r["commands"]}
        assert b.sessions.sessions[lid].pid is None
    finally:
        await b.shutdown()


def inits(path) -> int:
    return len(path.read_text().splitlines()) if path.exists() else 0


async def test_without_a_catalog_claudes_commands_still_pass_through(
    tmp_path, fake_claude, monkeypatch
):
    log = tmp_path / "init.log"
    monkeypatch.setenv("FAKE_CLAUDE_NO_INIT", "1")
    monkeypatch.setenv("FAKE_CLAUDE_INIT_LOG", str(log))
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    a = make_app(tmp_path, fake_claude)
    await a.boot()
    try:
        lid = await spawn(a)
        s = a.sessions.sessions[lid]
        await send(a, lid, "/compact")
        await until(lambda: s.status == "idle", what="/compact")
        assert [e["title"] for e in s.entries() if e["kind"] == "command"] == [
            "/compact"
        ]
        await s.stop()
        for _ in range(2):
            r = await a.registry.call("commands.list", {"log_id": lid})
            assert r["complete"] is False and r["models"] == []
            assert {c["source"] for c in r["commands"]} == {"aegis"}
        assert inits(log) == 1, "a failed lookup is remembered, not probed again"
    finally:
        await a.shutdown()


@pytest.mark.slow
async def test_concurrent_lookups_after_a_restart_start_one_probe(
    tmp_path, fake_claude, monkeypatch
):
    log = tmp_path / "init.log"
    monkeypatch.setenv("FAKE_CLAUDE_INIT_LOG", str(log))
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    a = make_app(tmp_path, fake_claude)
    await a.boot()
    lid = await spawn(a)
    await a.shutdown()
    before = inits(log)
    b = make_app(tmp_path, fake_claude)
    await b.boot()
    try:
        rs = await asyncio.gather(
            *(b.registry.call("commands.list", {"log_id": lid}) for _ in range(5))
        )
        assert all(r["complete"] for r in rs)
        assert inits(log) - before == 1
    finally:
        await b.shutdown()


async def test_help_reaching_the_server_sends_nothing(app):
    lid = await spawn(app)
    assert await send(app, lid, "/help") is None
    records, _ = read_store(app.sessions.store_path(lid))
    assert not [r for r in records if r.get("kind") == "send"]


async def test_help_with_words_sends_nothing_and_the_menu_says_it_takes_them(app):
    lid = await spawn(app)
    assert await send(app, lid, "/help wait for CI") is None
    records, _ = read_store(app.sessions.store_path(lid))
    assert not [r for r in records if r.get("kind") == "send"]
    r = await app.registry.call("commands.list", {"log_id": lid})
    help_row = next(c for c in r["commands"] if c["name"] == "help")
    assert help_row["hint"] == "[query]"
    assert "help pages" in help_row["doc"]


def test_every_script_the_fake_runs_is_in_the_catalog_it_advertises():
    """aegis refuses a slash command missing from the session's catalog, so a
    script the fake handles but does not list cannot be reached. #169 added
    /bash after #170 started refusing, and its browser test hung on main."""
    import re
    from pathlib import Path

    from . import fake_claude

    source = Path(fake_claude.__file__).read_text()
    handled = set(re.findall(r'word == "/([a-z]+)"', source))
    for group in re.findall(r"word in \(([^)]*)\)", source):
        handled |= set(re.findall(r'"/([a-z]+)"', group))
    assert handled <= {c["name"] for c in fake_claude.COMMANDS}


# -- /spawn (links.py makes @server reach a linked server) -------------------------
from aegis.commands import parse_spawn  # noqa: E402


def test_parse_spawn_takes_the_agent_alone():
    line = parse_spawn("opus")
    assert (line.agent, line.server, line.prompt) == ("opus", None, None)


def test_parse_spawn_takes_a_server_flags_and_the_prompt_verbatim():
    line = parse_spawn(
        'opus@vps --model sonnet --effort low --cwd repos/x fix "it" -- now --model'
    )
    assert (line.agent, line.server) == ("opus", "vps")
    assert (line.model, line.effort, line.cwd) == ("sonnet", "low", "repos/x")
    assert line.prompt == 'fix "it" -- now --model'


def test_parse_spawn_refuses_a_flag_without_a_value_and_an_unknown_flag():
    for bad in ("opus --model", "opus --colour red do it", "@vps do it", "opus@ go"):
        with pytest.raises(OpError) as e:
            parse_spawn(bad)
        assert e.value.code == "bad_spawn"


async def first_user_md(app, log_id) -> str:
    s = app.sessions.sessions[log_id]
    await until(lambda: s.status == "idle", what="the spawned session's first turn")
    return next(e["md"] for e in s.entries() if e["kind"] == "user")


async def test_slash_spawn_carries_the_tab_it_was_typed_in(app):
    lid = await spawn(app)
    src = app.sessions.sessions[lid]
    await send(app, lid, "the flaky test is test_reconnect_after_sleep")
    await until(lambda: src.status == "idle", what="the source's turn")
    r = await send(app, lid, "/spawn opus verify this test")
    md = await first_user_md(app, r["log_id"])
    assert f"`{src.handle}`" in md
    assert "user: the flaky test is test_reconnect_after_sleep" in md
    assert f'peer_read with target "{src.handle}"' in md
    assert f'peer_handoff to "{src.handle}"' in md
    assert md.endswith("The person's task: verify this test")
    assert app.sessions.sessions[r["log_id"]].title == "verify this test"


async def test_slash_spawn_from_an_empty_tab_sends_the_bare_prompt(app):
    lid = await spawn(app)
    r = await send(app, lid, "/spawn opus verify this test")
    assert await first_user_md(app, r["log_id"]) == "verify this test"


def test_spawn_tail_keeps_the_persons_lines_and_fences_backticks():
    from aegis.agent_ops import SPAWN_TAIL_CHARS, spawn_tail

    long = "x" * SPAWN_TAIL_CHARS
    entries = [
        {"kind": "user", "md": "old question"},
        {"kind": "prose", "md": "old answer"},
        {"kind": "user", "md": "q1"},
        {"kind": "prose", "md": long},
        {"kind": "user", "md": "q2 ```code```"},
        {"kind": "prose", "md": "a2"},
        {"kind": "user", "md": "q3"},
        {"kind": "prose", "md": "a3"},
    ]
    tail = spawn_tail(entries)
    assert "old question" not in tail
    assert all(f"user: {q}" in tail for q in ("q1", "q2 ```code```", "q3"))
    assert "a3" in tail and len(tail) <= SPAWN_TAIL_CHARS


async def test_commands_list_survives_a_broken_workflow_store(app, monkeypatch):
    def broken(agents):
        raise OSError("the workflows folder cannot be read")

    monkeypatch.setattr(app.saved, "listing", broken)
    r = await app.registry.call("commands.list", {"log_id": await spawn(app)})
    assert r["workflows"] == [] and r["commands"]


from aegis.commands import parse_handoff  # noqa: E402


def test_parse_handoff_keeps_the_first_word_in_the_text():
    line = parse_handoff("implement this plan")
    assert line.agent is None and line.text == "implement this plan"


def test_parse_handoff_alone_has_no_text():
    assert parse_handoff("").text is None


def test_parse_handoff_takes_flags_then_the_text_verbatim():
    line = parse_handoff("--agent sonnet@far --effort high go  on --model x")
    assert (line.agent, line.server, line.effort) == ("sonnet", "far", "high")
    assert line.text == "go  on --model x"


def test_parse_handoff_refuses_quiet():
    with pytest.raises(OpError) as e:
        parse_handoff("--quiet go")
    assert "--quiet" in str(e.value)


# -- @ mentions (mentions.py) ------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "names", "body"),
    [
        ("@ben-ci the flaky test", ["ben-ci"], "the flaky test"),
        (
            "@deepseek @fable @ben-ci review this",
            ["deepseek", "fable", "ben-ci"],
            "review this",
        ),
        ("@fable @fable twice", ["fable"], "twice"),
        ("@ana@lab hi there", ["ana@lab"], "hi there"),
        ("@ben-ci", ["ben-ci"], ""),
        ("@ben-ci then @cara mid-line", ["ben-ci"], "then @cara mid-line"),
    ],
)
def test_split_mentions_reads_the_leading_run(line, names, body):
    mentions, rest = split_mentions(line)
    assert [m.address for m in mentions] == names
    assert rest == body


def test_split_mentions_flags_and_what_is_text():
    (m,), _ = split_mentions("@!s:opus stop that")
    assert (m.name, m.urgent, m.session) == ("opus", True, True)
    assert split_mentions("ask @cara about it") is None
    assert split_mentions("@@ben is a literal") is None
    assert split_mentions("@ alone") is None
    assert escape("@@ben is a literal") == "@ben is a literal"
