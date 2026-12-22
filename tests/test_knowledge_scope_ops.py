"""knowledge: scope per agent — searches and reads (#1112 v1).

The agent's ``knowledge:`` block filters ``skill_search``/``memory_search`` and
refuses ``skill_read``/``skill_run``/``skill_tool``/``memory_read`` for items
outside the scope with ``out_of_scope``.
"""

import json

import pytest

from .knowledge_samples import mem, skill
from .test_agents import World, mcp, turn


def ok(said: str):
    assert said.startswith("mcp ok: "), said
    return json.loads(said.removeprefix("mcp ok: "))


SCOPED = """\
default_agent: scoped
agents:
  scoped:
    harness: claude-code
    model: opus
    effort: high
    permission: full
    knowledge:
      hint: false
      skills: {allow: [release, verify-*]}
      memories: {deny: [user-*]}
"""


@pytest.fixture
async def scoped_world(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(SCOPED)
    w = World(tmp_path, fake_claude)
    await w.start()
    await w.app.boot()
    try:
        yield w
    finally:
        await w.stop()


async def _save_items(w):
    for it in (
        skill("release", "Cut a release", "1. bump\n2. tag\n"),
        skill("verify-build", "Verify the build", "1. run tests\n"),
        skill("deploy-bot", "Deploy the bot", "1. ship it\n"),
        mem("admin", "The admin fact", "admin host x\n"),
        mem("user-bot", "The bot host", "host b\n"),
    ):
        await w.app.knowledge.store.save(w.app.user, it, "t")
    await w.app.knowledge.refresh(w.app.user)


async def _spawn(w):
    r = await w.app.registry.call("session.spawn", {"agent": "scoped"})
    return w.app.sessions.sessions[r["log_id"]]


async def test_memory_search_respects_deny(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    hits = ok(await turn(s, mcp("memory_search", query="host")))
    names = [h["name"] for h in hits["hits"]]
    assert "admin" in names and "user-bot" not in names, names


async def test_skill_search_respects_allow(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    # "deploy" matches deploy-bot only, which is denied: no results.
    hits = ok(await turn(s, mcp("skill_search", query="deploy")))
    assert hits["hits"] == [], hits
    # "build" matches verify-build, which is allowed.
    hits = ok(await turn(s, mcp("skill_search", query="build")))
    names = [h["name"] for h in hits["hits"]]
    assert names == ["verify-build"], names


async def test_memory_read_out_of_scope_refuses(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    said = await turn(s, mcp("memory_read", names=["user-bot"]))
    assert said.startswith("mcp error: out_of_scope"), said
    assert "memory user-bot is outside this session's knowledge scope" in said
    # in-scope still works
    got = ok(await turn(s, mcp("memory_read", names=["admin"])))
    assert "admin host x" in got["memories"][0]["text"]


async def test_memory_read_all_validated_first(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    said = await turn(s, mcp("memory_read", names=["admin", "user-bot"]))
    assert said.startswith("mcp error: out_of_scope"), said


async def test_skill_read_out_of_scope_refuses(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    said = await turn(s, mcp("skill_read", name="deploy-bot"))
    assert said.startswith("mcp error: out_of_scope"), said
    assert "skill deploy-bot is outside this session's knowledge scope" in said
    # in-scope still works
    got = ok(await turn(s, mcp("skill_read", name="release")))
    assert "1. bump" in got["text"]


async def test_skill_run_out_of_scope_refuses(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    said = await turn(s, mcp("skill_run", skill="deploy-bot", script="bump.py"))
    assert said.startswith("mcp error: out_of_scope"), said
    assert "skill deploy-bot is outside this session's knowledge scope" in said
    # no usage marked, no script started
    assert s.skill_runs == {}


async def test_skill_tool_out_of_scope_refuses(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    said = await turn(
        s, f"/mcp skill_tool {json.dumps({'skill': 'deploy-bot', 'tool': 'run'})}"
    )
    assert said.startswith("mcp error: out_of_scope"), said
    assert "skill deploy-bot is outside this session's knowledge scope" in said


async def test_catalog_filters_personal_skills_by_allow(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    got = ok(await turn(s, mcp("knowledge_catalog")))
    names = [it["name"] for it in got["items"] if it["kind"] == "skill"]
    assert names == ["release", "verify-build"], names


async def test_catalog_filters_personal_memories_by_deny(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    got = ok(await turn(s, mcp("knowledge_catalog")))
    names = [it["name"] for it in got["items"] if it["kind"] == "memory"]
    assert names == ["admin"], names


async def test_catalog_search_filters_by_scope(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    got = ok(await turn(s, mcp("knowledge_catalog", query="deploy")))
    names = [it["name"] for it in got["items"]]
    # deploy-bot is denied (memories deny user-* doesn't cover skills; skills allow
    # release, verify-*; deploy-bot matches neither) so it is absent.
    assert "deploy-bot" not in names, names


async def test_catalog_read_entry_out_of_scope_refuses(scoped_world):
    w = scoped_world
    await _save_items(w)
    s = await _spawn(w)
    # Get entry_ids from the store directly (items out of scope are still saved).
    items = await w.app.knowledge.items(w.app.user)
    by_name = {it.name: it for it in items}
    deploy = by_name["deploy-bot"]
    said = await turn(s, mcp("knowledge_catalog", entry_id=deploy.id))
    assert said.startswith("mcp error: out_of_scope"), said
    # In-scope entry still reads.
    release = by_name["release"]
    got = ok(await turn(s, mcp("knowledge_catalog", entry_id=release.id)))
    assert "1. bump" in got["body"]
