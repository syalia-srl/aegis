"""The silence notice: a running turn that has written nothing the person can
read for the window is asked where it is, on its next tool call. One item per
window, no item outside a turn, and no item once the person's prose is back.
"""

import asyncio

import pytest

from aegis import nudges
from aegis.nudges import silence_items

from .test_agents import CONFIG, World, inbox, turn


def test_one_item_per_window_and_none_under_it():
    standing = {"read_at": 1000.0}
    cfg = {"min": 15.0}
    assert silence_items(standing, cfg, 1000.0 + 14 * 60) == []
    (first,) = silence_items(standing, cfg, 1000.0 + 16 * 60)
    assert (first.key, first.level, first.wake) == ("silent:1", "warn", False)
    assert "has not read anything in 16 minutes" in first.text
    assert "4 sentences" in first.text and "then continue" in first.text
    (second,) = silence_items(standing, cfg, 1000.0 + 31 * 60)
    assert second.key == "silent:2"


def test_no_clock_no_notice():
    assert silence_items({"read_at": None}, {"min": 15.0}, 1e9) == []
    assert silence_items({}, {"min": 15.0}, 1e9) == []


@pytest.fixture
def fast(monkeypatch):
    """Before `world`: its loop reads EVERY_S as it goes to sleep."""
    monkeypatch.setattr(nudges, "EVERY_S", 0.1)


@pytest.fixture
async def world(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG + "notices: {silence: {min: 0.02}}\n")
    w = await World(tmp_path, fake_claude).start()
    yield w
    await w.stop()


def silence_rows(s) -> list[dict]:
    return [e for e in inbox(s) if "has not read anything" in (e.get("md") or "")]


def silence_set(app, s) -> dict:
    return {
        k: v
        for k, v in app.notices._items.get(s.log_id, {}).items()
        if k.startswith("silence:")
    }


async def test_a_long_silent_turn_is_told_on_its_next_tool_call(fast, world):
    s = await world.spawn()
    await turn(s, "start the task")
    script = (
        '/script [["sleep", 2], '
        '["plan_update", {"items": [{"text": "a", "state": "doing"}]}]]'
    )
    await turn(s, script, timeout=15)
    (row,) = silence_rows(s)
    assert "aegis:notice · silence:silent:1 · warn" in row["title"]
    # Told once: the second window would be a new key, and this turn is over.
    assert "silence:silent:2" not in row["title"]


async def test_a_turn_that_ended_is_not_asked(fast, world):
    s = await world.spawn()
    await turn(s, "start the task")
    await asyncio.sleep(1.5)  # past the window, and the turn is over
    await world.app.nudges.tick()
    assert silence_set(world.app, s) == {}
    assert silence_rows(s) == []
