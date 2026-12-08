"""Claude quota: the stream's reading and the local account id only."""

from __future__ import annotations

import json

from aegis.quota import account_hash
from aegis.quota.claude import PROVIDER, account_id, parse_stream
from aegis.quota.cursor import PROVIDER as CURSOR
from aegis.quota.opencode import PROVIDER as OPENCODE_GO


def test_parse_stream_reads_the_harness_windows():
    snap = parse_stream(
        {
            "five_hour": {"utilization": 0.64, "resetsAt": 1_800_000_000},
            "seven_day": {"utilization": 0.07, "resetsAt": 1_800_500_000},
            "seven_day_opus": None,
            "something_new": {"utilization": 0.5},
        },
        now=100.0,
    )
    assert snap is not None
    assert [w.kind for w in snap.windows] == ["session", "weekly_all"]
    assert snap.window("session").percent == 64.0
    assert snap.window("session").resets_at.timestamp() == 1_800_000_000
    assert snap.fetched_at == 100.0


def test_parse_stream_refuses_a_report_with_no_readable_window():
    assert parse_stream({}, now=0.0) is None
    assert parse_stream({"five_hour": {"utilization": "high"}}, now=0.0) is None


def test_a_reading_names_its_account_by_hash_only(tmp_path, monkeypatch):
    cfg = tmp_path / "claude.json"
    monkeypatch.setenv("CLAUDE_CONFIG", str(cfg))
    assert PROVIDER.account() is None
    cfg.write_text(json.dumps({"oauthAccount": {"accountUuid": "uuid-1"}}))
    assert account_id() == "uuid-1"
    h = account_hash(PROVIDER.account())
    assert h is not None and len(h) == 12 and "uuid" not in h
    assert account_hash("uuid-2") != h and account_hash(None) is None


def test_the_adapters_read_no_token_and_call_no_endpoint():
    for provider in (PROVIDER, CURSOR, OPENCODE_GO):
        assert provider.fetch is None
        assert provider.read_token is None
