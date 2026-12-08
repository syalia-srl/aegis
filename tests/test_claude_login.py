# ruff: noqa: F811  (pytest fixtures imported from other test modules)
"""Claude sign-in: the official CLI's own login, the card a failed sign-in
raises, and the quota windows read from the stream.

aegis collects, reads and keeps no Claude credential. These tests hold that:
the card runs ``claude auth login``, the person answers it in that terminal,
and no aegis token file is written, read or injected.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from aegis.claude.stream import RateLimit, Result, parse
from aegis.ops import OpError
from aegis.quota.claude import parse_stream
from aegis.quota.core import QuotaError, QuotaService

from .conftest import until
from .test_agents import inbox, installed_harnesses, turn, world  # noqa: F401  (fixtures)

GOOD = "sk-ant-oat01-" + "A1b2_C3d4-" * 9
OLD_PATH = "claude-oauth-token"


# -- no aegis-owned credential ------------------------------------------------------
def test_no_source_collects_reads_keeps_or_injects_a_claude_token():
    """The removal is structural, not a flag: no module names the old file,
    the old variable or the setup-token command."""
    root = Path(__file__).parents[1] / "src" / "aegis"
    files = [p for p in root.rglob("*.py")] + [root / "data" / "sign-in.toml"]
    for needle in (
        "AEGIS_CLAUDE_TOKEN_FILE",
        OLD_PATH,
        "CLAUDE_CODE_OAUTH_TOKEN",
        "setup-token",
    ):
        hits = [str(p.relative_to(root)) for p in files if needle in p.read_text()]
        assert hits == [], (needle, hits)


async def test_a_token_file_is_ignored_and_never_injected(world, monkeypatch, tmp_path):
    p = tmp_path / OLD_PATH
    p.write_text(GOOD + "\n")
    monkeypatch.setenv("AEGIS_CLAUDE_TOKEN_FILE", str(p))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    a = await world.spawn()
    reply = await turn(a, "/env CLAUDE_CODE_OAUTH_TOKEN")
    assert reply.strip() == "env CLAUDE_CODE_OAUTH_TOKEN="
    assert p.read_text() == GOOD + "\n", "aegis never writes the old token file"


async def test_an_externally_provisioned_environment_is_left_alone(world, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "externally-set")
    a = await world.spawn()
    reply = await turn(a, "/env CLAUDE_CODE_OAUTH_TOKEN")
    assert reply.strip() == "env CLAUDE_CODE_OAUTH_TOKEN=externally-set"


# -- the stream --------------------------------------------------------------------
def test_a_401_result_is_a_failed_sign_in_and_a_403_is_not():
    line = {"type": "result", "subtype": "success", "is_error": True, "result": "x"}
    (r,) = parse(json.dumps(line | {"api_error_status": 401}))
    assert isinstance(r, Result) and r.auth_failed
    (r,) = parse(json.dumps(line | {"api_error_status": 403}))
    assert not r.auth_failed
    (r,) = parse(json.dumps(line | {"result": "Not logged in · Please run /login"}))
    assert r.auth_failed
    (r,) = parse(json.dumps({**line, "is_error": False, "api_error_status": 401}))
    assert not r.auth_failed


def test_a_rate_limit_event_becomes_session_and_weekly_windows():
    line = {
        "type": "rate_limit_event",
        "rate_limit_info": {
            "status": "allowed",
            "unifiedWindows": {
                "five_hour": {"utilization": 0.12, "resetsAt": 1792768800},
                "seven_day": {"utilization": 0.04, "resetsAt": 1793340000},
                "something_new": {"utilization": 0.5},
            },
        },
    }
    (ev,) = parse(json.dumps(line))
    assert isinstance(ev, RateLimit)
    snap = parse_stream(ev.windows, now=5.0)
    assert snap.fetched_at == 5.0
    assert snap.window("session").percent == 12.0
    assert snap.window("weekly_all").percent == 4.0
    assert snap.window("session").resets_at.timestamp() == 1792768800
    assert len(snap.windows) == 2
    assert parse_stream({"five_hour": {"utilization": "high"}}, now=0) is None


async def test_the_endpoints_refusal_does_not_hide_a_stream_reading(tmp_path):
    def refused(token):
        raise QuotaError("unauthorized")

    svc = QuotaService(
        fetch=refused, token_reader=lambda: "credential", clock=lambda: 100.0
    )
    await svc.refresh(force=True)
    assert svc.current().failure == "unauthorized"
    svc.observe(parse_stream({"five_hour": {"utilization": 0.3}}, now=100.0))
    await svc.refresh(force=True)
    state = svc.current()
    assert state.failure == "" and state.snapshot.window("session").percent == 30.0
    gone = QuotaService(fetch=refused, token_reader=lambda: None, clock=lambda: 1.0)
    gone.observe(parse_stream({"five_hour": {"utilization": 0.3}}, now=1.0))
    await gone.refresh(force=True)
    assert gone.current().snapshot is not None


# -- the app -----------------------------------------------------------------------
@pytest.fixture
def toasts(world, monkeypatch):
    said: list[str] = []
    monkeypatch.setattr(
        world.app.sessions.sign_in, "_toast", lambda text, s: said.append(text)
    )
    return said


def cards(s) -> list[dict]:
    return [e for e in s.entries() if e["kind"] == "sign_in"]


def detail(s, i: int = -1) -> dict:
    return cards(s)[i]["detail"]


async def test_a_failed_sign_in_runs_the_official_login_and_restarts_both(
    world, toasts, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("FAKE_CLAUDE_AUTH_FAIL", "1")
    a, b = await world.spawn(), await world.spawn()
    await turn(a, "hello")
    await turn(b, "hello")
    await until(lambda: cards(a), what="the card")
    assert cards(b) == [] and len(toasts) == 1
    await until(lambda: len(detail(a).get("handles", [])) == 2, what="b joins")
    assert detail(a)["handles"] == [a.handle, b.handle]
    assert world.app.sessions.card(a)["attention_line"] == "Sign-in failed"
    await until(lambda: detail(a).get("step") == "open_url", what="the login link")
    assert detail(a)["url"].startswith("https://claude.com/cai/oauth/authorize?")

    # No field on the card takes a secret: the person answers the official
    # login in its own terminal. Once it succeeds, the sessions can run again.
    monkeypatch.delenv("FAKE_CLAUDE_AUTH_FAIL")
    sign_in = world.app.sessions.sign_in
    sign_in.cards[detail(a)["card_id"]].term.input("FAKECODE\r")
    await until(lambda: detail(a).get("step") == "done", what="the done card")
    await until(lambda: detail(a).get("restarted"), what="the restarted list")
    assert sorted(detail(a)["restarted"]) == sorted([a.handle, b.handle])
    for s in (a, b):
        await until(lambda s=s: inbox(s), timeout=8, what="the renewed message")
        assert "aegis:login · renewed" in json.dumps(inbox(s), ensure_ascii=False)
    everything = json.dumps([a.entries(), b.entries()]) + caplog.text
    assert "sk-ant-oat01" not in everything


async def test_the_old_paste_a_token_operation_is_gone(world):
    with pytest.raises(OpError):
        await world.app.registry.call(
            "claude.token",
            {"log_id": "log", "id": "card", "secret": GOOD},
        )


async def test_a_turns_rate_limit_event_moves_the_claude_gauges(world, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_RATE_LIMIT", "0.37")
    a = await world.spawn()
    await turn(a, "hello")

    def session_percent():
        for p in world.app.quota.snapshot()["providers"]:
            if p["name"] == "claude":
                for w in p["windows"]:
                    if w["kind"] == "session":
                        return w["percent"]
        return None

    await until(lambda: session_percent() == 37.0, what="the gauge")


async def test_an_agent_opens_a_sign_in_card_but_cannot_answer_it(world):
    from aegis.ops import Caller

    a = await world.spawn()
    reg = world.app.registry
    got = await reg.call("signin.open", {}, Caller("agent", log_id=a.log_id))
    await until(lambda: cards(a), what="the card")
    assert cards(a)[0]["id"] == got["card_id"]
    tools = {op.name for op in reg.agent_ops()}
    assert "signin.open" in tools
    assert not tools & {
        "signin.answer",
        "signin.choose",
        "signin.cancel",
        "signin.start",
        "claude.token",
    }
    with pytest.raises(OpError) as err:
        await reg.call(
            "signin.answer",
            {"log_id": a.log_id, "id": got["card_id"], "secret": "x"},
            Caller("agent", log_id=a.log_id),
        )
    assert err.value.code == "not_for_agents"
