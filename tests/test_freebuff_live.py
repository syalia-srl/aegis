"""A live Freebuff turn through the real CLI, when one is installed and signed in."""

import shutil
from pathlib import Path

import pytest

from aegis.meta import MetaStore
from aegis.session import Session, SpawnSpec
from aegis.transcript.store import Store

from .conftest import until

pytestmark = pytest.mark.live


async def test_a_live_freebuff_turn_reaches_the_transcript(tmp_path: Path):
    binary = shutil.which("freebuff")
    if not binary:
        pytest.skip("freebuff is not on PATH")
    source = Path.home() / ".config" / "manicode" / "credentials.json"
    if not source.is_file() and not (tmp_path / "credentials.json").is_file():
        pytest.skip("Freebuff is not signed in on this machine")
    work = tmp_path / "work"
    work.mkdir()
    s = Session(
        log_id="live-freebuff",
        spec=SpawnSpec(
            "freebuff", "freebuff", "high", "full", work, harness="freebuff"
        ),
        handle="live-freebuff",
        store=Store(tmp_path / "state" / "transcripts" / "live-freebuff.jsonl"),
        stderr_path=tmp_path / "state" / "stderr" / "live-freebuff.log",
        claude_bin="claude-unused",
        opencode_bin="opencode-unused",
        codex_bin="codex-unused",
        cursor_bin="cursor-unused",
        freebuff_bin=binary,
        publish=lambda ch, ops: None,
        metas=MetaStore(tmp_path / "sessions"),
    )
    s.launch_by = "person"
    try:
        try:
            await s.start()
            await s.send("Reply with only the number 17.", by_person=True)
            await until(
                lambda: (
                    s.status == "idle"
                    and any(e["kind"] == "prose" for e in s.entries())
                    or any(
                        e["kind"] == "error"
                        and "Not enough hours" in e.get("summary", "")
                        for e in s.entries()
                    )
                ),
                timeout=90,
                what="a live Freebuff turn",
            )
        except (ConnectionError, TimeoutError) as e:
            message = str(e)
            if any(
                x in message
                for x in ("not signed in", "another session", "Not enough hours")
            ):
                pytest.skip(message)
            raise
        errors = [
            e
            for e in s.entries()
            if e["kind"] == "error" and "Not enough hours" in e.get("summary", "")
        ]
        if errors:
            pytest.skip(errors[-1]["summary"])
        prose = [e.get("md") or "" for e in s.entries() if e["kind"] == "prose"]
        assert prose and "17" in prose[-1]
    finally:
        await s.stop()
