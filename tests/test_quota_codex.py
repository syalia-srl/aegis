import asyncio
import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from aegis.harnesses.codex.quota import PROVIDER as CODEX
from aegis.quota import Quota, account_hash
from aegis.harnesses.codex import quota as codex
from aegis.harnesses.codex.quota import (
    account_id,
    fetch_usage,
    parse_limits,
    read_token,
)
from aegis.quota.core import QuotaError


@pytest.fixture(autouse=True)
def _forget_the_last_account(monkeypatch):
    """Each test starts before any probe has named an account."""
    monkeypatch.setattr(codex, "_ACCOUNT", None)


def _account(email):
    return json.dumps(
        {
            "account": {"type": "chatgpt", "email": email, "planType": "pro"},
            "requiresOpenaiAuth": True,
        }
    )


def test_identity_and_login_come_from_the_app_server_not_auth_json(
    tmp_path, monkeypatch, fake_codex
):
    """The credential file is a canary: nothing may read it, not even a byte."""
    canary = tmp_path / "auth.json"
    canary.write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "tokens": {"account_id": "canary-account", "access_token": "private"},
            }
        )
    )
    before = (canary.read_bytes(), canary.stat().st_mtime_ns)
    monkeypatch.setenv("CODEX_AUTH", str(canary))
    opened = []
    real_open = Path.open

    def watched(self, *args, **kwargs):
        opened.append(self)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", watched)

    snap = fetch_usage(fake_codex)

    assert snap.window("weekly_all").percent == 12
    assert account_id() == "fake@example.com"
    assert canary not in opened
    assert (canary.read_bytes(), canary.stat().st_mtime_ns) == before


def test_read_token_is_the_installed_executable_only(monkeypatch):
    monkeypatch.setattr(codex.shutil, "which", lambda name: f"/bin/{name}")
    assert read_token() == "/bin/codex"
    monkeypatch.setattr(codex.shutil, "which", lambda name: None)
    assert read_token() is None


def test_an_api_key_login_has_no_subscription_reading(
    tmp_path, monkeypatch, fake_codex
):
    monkeypatch.setenv(
        "FAKE_CODEX_ACCOUNT",
        json.dumps({"account": {"type": "apiKey"}, "requiresOpenaiAuth": True}),
    )
    with pytest.raises(QuotaError, match="no_credentials"):
        fetch_usage(fake_codex)
    assert account_id() is None
    log = (tmp_path / "fake-codex.log").read_text()
    assert "account/read" in log
    assert "account/rateLimits/read" not in log


def test_an_account_with_no_email_keeps_the_identity_unknown(fake_codex, monkeypatch):
    """The app-server reported a ChatGPT plan but no email: show its windows,
    invent no identity, so no cache or wire value can name an account."""
    monkeypatch.setenv(
        "FAKE_CODEX_ACCOUNT",
        json.dumps(
            {
                "account": {"type": "chatgpt", "email": None, "planType": "pro"},
                "requiresOpenaiAuth": True,
            }
        ),
    )
    snap = fetch_usage(fake_codex)
    assert snap.window("weekly_all").percent == 12
    assert account_id() is None


def test_a_missing_account_is_no_credentials(fake_codex, monkeypatch):
    monkeypatch.setenv(
        "FAKE_CODEX_ACCOUNT",
        json.dumps({"account": None, "requiresOpenaiAuth": True}),
    )
    with pytest.raises(QuotaError, match="no_credentials"):
        fetch_usage(fake_codex)
    assert account_id() is None


def test_primary_can_be_the_weekly_window_and_multibucket_codex_wins():
    payload = {
        "rateLimits": {"primary": {"usedPercent": 99}},
        "rateLimitsByLimitId": {
            "codex": {
                "primary": {
                    "usedPercent": 12,
                    "windowDurationMins": 10080,
                    "resetsAt": 1800000000,
                },
                "secondary": None,
            }
        },
    }
    snap = parse_limits(payload, now=123)
    (week,) = snap.windows
    assert week.kind == "weekly_all" and week.percent == 12
    assert week.span_s == 604800
    assert week.resets_at == datetime.fromtimestamp(1800000000, timezone.utc)
    assert snap.fetched_at == 123


def test_five_hours_and_unknown_duration_keep_their_actual_spans():
    snap = parse_limits(
        {
            "rateLimits": {
                "primary": {"usedPercent": 25, "windowDurationMins": 300},
                "secondary": {"usedPercent": 85, "windowDurationMins": 15},
            }
        },
        now=1,
    )
    assert [(w.kind, w.span_s) for w in snap.windows] == [
        ("session", 18000),
        ("secondary", 900),
    ]
    assert snap.windows[1].severity == "warning"


@pytest.mark.parametrize("value", [True, -1, 101, float("nan"), "12", None])
def test_malformed_usage_does_not_become_a_zero_percent_gauge(value):
    with pytest.raises(QuotaError, match="unreachable"):
        parse_limits({"rateLimits": {"primary": {"usedPercent": value}}}, now=1)


async def test_codex_rpc_populates_the_real_quota_wire(tmp_path, fake_codex):
    provider = dataclasses.replace(CODEX, read_token=lambda: fake_codex)
    quota = Quota(lambda *_: None, providers=(provider,), cache=tmp_path / "cache")
    await quota.tick()
    (got,) = quota.snapshot()["providers"]
    assert got["name"] == "codex" and got["harness"] == "codex" and got["state"] == "ok"
    assert got["account"] == account_hash("fake@example.com")
    (week,) = got["windows"]
    assert week["kind"] == "weekly_all" and week["percent"] == 12
    log = (tmp_path / "fake-codex.log").read_text()
    methods = log.splitlines()
    assert "account/read" in methods
    assert "account/rateLimits/read" in methods
    assert "thread/start" not in methods and "turn/start" not in methods


async def test_the_wire_shows_no_account_hash_when_the_identity_is_unknown(
    tmp_path, fake_codex, monkeypatch
):
    monkeypatch.setenv(
        "FAKE_CODEX_ACCOUNT",
        json.dumps(
            {
                "account": {"type": "chatgpt", "email": None, "planType": "pro"},
                "requiresOpenaiAuth": True,
            }
        ),
    )
    provider = dataclasses.replace(CODEX, read_token=lambda: fake_codex)
    quota = Quota(lambda *_: None, providers=(provider,), cache=tmp_path / "cache")
    await quota.tick()
    (got,) = quota.snapshot()["providers"]
    assert got["state"] == "ok" and got["account"] is None
    assert got["windows"][0]["percent"] == 12


async def test_an_api_key_at_the_service_entry_point_shows_no_gauge(
    tmp_path, fake_codex, monkeypatch
):
    monkeypatch.setenv(
        "FAKE_CODEX_ACCOUNT",
        json.dumps({"account": {"type": "apiKey"}, "requiresOpenaiAuth": True}),
    )
    provider = dataclasses.replace(CODEX, read_token=lambda: fake_codex)
    quota = Quota(lambda *_: None, providers=(provider,), cache=tmp_path / "cache")
    await quota.tick()
    assert quota.snapshot()["providers"] == []
    log = (tmp_path / "fake-codex.log").read_text()
    assert "account/read" in log.splitlines()
    assert "account/rateLimits/read" not in log


async def test_an_uninstalled_codex_is_never_probed(tmp_path, monkeypatch):
    log = tmp_path / "fake-codex.log"
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setattr(codex.shutil, "which", lambda _: None)
    quota = Quota(lambda *_: None, providers=(CODEX,), cache=tmp_path / "cache")
    await quota.tick()
    assert quota.snapshot()["providers"] == []
    assert not log.exists()


async def test_a_new_account_never_reuses_the_previous_accounts_cache(
    tmp_path, fake_codex, monkeypatch
):
    """The same shared cache and a changed login: a failed new fetch must not
    fall back to the previous account's reading."""
    cache = tmp_path / "cache"
    provider = dataclasses.replace(CODEX, read_token=lambda: fake_codex)
    first = Quota(lambda *_: None, providers=(provider,), cache=cache)
    await first.tick()
    assert first.snapshot()["providers"][0]["windows"][0]["percent"] == 12

    monkeypatch.setenv("FAKE_CODEX_ACCOUNT", _account("other@example.com"))
    monkeypatch.setenv("FAKE_CODEX_QUOTA_ERROR", "codex is temporarily unreachable")
    second = Quota(lambda *_: None, providers=(provider,), cache=cache)
    await second.tick()
    (got,) = second.snapshot()["providers"]
    assert got["state"] == "failed"
    assert got["windows"] == []
    assert got["account"] == account_hash("other@example.com")


async def test_a_successful_new_account_replaces_the_reading(
    tmp_path, fake_codex, monkeypatch
):
    cache = tmp_path / "cache"
    provider = dataclasses.replace(CODEX, read_token=lambda: fake_codex)
    first = Quota(lambda *_: None, providers=(provider,), cache=cache)
    await first.tick()

    monkeypatch.setenv("FAKE_CODEX_ACCOUNT", _account("other@example.com"))
    monkeypatch.setenv(
        "FAKE_CODEX_LIMITS",
        json.dumps(
            {"rateLimits": {"primary": {"usedPercent": 47, "windowDurationMins": 300}}}
        ),
    )
    second = Quota(lambda *_: None, providers=(provider,), cache=cache)
    await second.tick()
    (got,) = second.snapshot()["providers"]
    assert got["state"] == "ok"
    assert got["account"] == account_hash("other@example.com")
    assert got["windows"][0]["percent"] == 47


async def test_an_unauthenticated_rpc_is_an_explicit_failure(fake_codex, monkeypatch):
    monkeypatch.setenv(
        "FAKE_CODEX_QUOTA_ERROR",
        "codex account authentication required to read rate limits",
    )
    with pytest.raises(QuotaError, match="unauthorized"):
        await asyncio.to_thread(fetch_usage, fake_codex)
