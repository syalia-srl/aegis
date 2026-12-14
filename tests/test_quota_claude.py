"""Claude quota: the stream's reading and the local account id only."""

from __future__ import annotations

import json

from aegis.quota import account_hash
from aegis.harnesses.claude.quota import PROVIDER, account_id, parse_stream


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


def test_native_usage_is_already_a_percentage(monkeypatch):
    import subprocess
    from aegis.harnesses.claude.quota import fetch_limits

    def run(argv, **kwargs):
        request = json.loads(kwargs["input"])
        assert request["request"] == {"subtype": "get_usage", "skip_behaviors": True}
        assert "--safe-mode" in argv
        out = {
            "type": "control_response",
            "response": {
                "request_id": "quota",
                "subtype": "success",
                "response": {
                    "rate_limits": {
                        "five_hour": {
                            "utilization": 0.6,
                            "resets_at": "2026-12-01T10:00:00Z",
                        }
                    }
                },
            },
        }
        return subprocess.CompletedProcess(argv, 0, json.dumps(out))

    monkeypatch.setattr(subprocess, "run", run)
    result = fetch_limits("claude")
    assert result.source == "Claude Code · get_usage"
    assert result.window("session").percent == 0.6


async def test_delayed_session_event_cannot_acquire_the_new_login(
    tmp_path, monkeypatch
):
    from dataclasses import replace
    from aegis.quota import Quota
    from aegis.quota.core import QuotaError

    cfg = tmp_path / "claude.json"
    monkeypatch.setenv("CLAUDE_CONFIG", str(cfg))
    cfg.write_text(json.dumps({"oauthAccount": {"accountUuid": "first"}}))

    def no_reading(_):
        raise QuotaError("no_reading")

    provider = replace(
        PROVIDER, fetch=no_reading, read_token=lambda: "cli", available=lambda: True
    )
    times = [400.0]
    q = Quota(
        lambda *_: None, providers=(provider,), cache=tmp_path, clock=lambda: times[0]
    )
    # A running session can emit this event after the machine changes login.
    delayed = {"five_hour": {"utilization": 0.42}}
    cfg.write_text(json.dumps({"oauthAccount": {"accountUuid": "second"}}))
    q.observe(delayed)
    [row] = q.snapshot()["providers"]
    assert row["account"] is None
    assert row["state"] == "ok" and row["windows"][0]["percent"] == 42
    assert row["source"] == "Claude Code · rate_limit_event" and row["read_at"]
    await q.tick()
    [row] = q.snapshot()["providers"]
    assert row["state"] == "unknown" and row["windows"] == []
