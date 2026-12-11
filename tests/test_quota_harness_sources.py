"""HARNESS-1 at the quota entry point.

The gauges may show a provider's usage only when the installed harness reports
it. These tests drive the real ``Quota`` with the shipped harness-only
providers, with every route to a provider account trapped: no token file is
read and no provider endpoint is reached. Claude's reading arrives as the
harness's own ``rate_limit_event``; with no report the value is unknown.
"""

from __future__ import annotations

import shutil
import socket
import urllib.request
from pathlib import Path

import pytest

from aegis.quota import Quota
from aegis.quota.claude import PROVIDER as CLAUDE
from aegis.quota.cursor import PROVIDER as CURSOR
from aegis.quota.opencode import PROVIDER as OPENCODE_GO

HARNESS_ONLY = (CLAUDE, CURSOR, OPENCODE_GO)
PROVIDER_HOSTS = ("api.anthropic.com", "api2.cursor.sh", "opencode.ai")
SECRET_FIELDS = (
    "accessToken",
    "access_token",
    "refresh_token",
    "api_key",
    "apiKey",
    "client_secret",
)


@pytest.fixture
def no_provider_account(monkeypatch):
    """Any attempt to open a provider connection fails the test and is counted.

    The harness binaries exist, so a missing reading is shown as unknown rather
    than hidden as an unused rail.
    """
    calls: list[tuple] = []
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")

    def refuse(*args, **kwargs):
        calls.append(args)
        raise AssertionError("the quota flow reached a provider account")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(urllib.request, "Request", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    return calls


def _quota(tmp_path: Path) -> Quota:
    return Quota(
        lambda channel, ops: None,
        providers=HARNESS_ONLY,
        cache=tmp_path / "cache",
    )


def test_harness_only_providers_have_no_fetch_and_no_credential_reader():
    for provider in HARNESS_ONLY:
        assert provider.fetch is None
        assert provider.read_token is None


def test_the_adapters_expose_no_direct_provider_route():
    from aegis.quota import claude, cursor, opencode

    for module in (claude, cursor, opencode):
        for name in ("fetch_quota", "fetch_usage", "read_token", "read_key", "URL"):
            assert not hasattr(module, name), f"{module.__name__}.{name}"


def test_quota_sources_name_no_provider_endpoint_or_secret_field():
    quota = Path(__file__).resolve().parents[1] / "src" / "aegis" / "quota"
    text = "\n".join(path.read_text() for path in quota.glob("*.py"))
    for host in PROVIDER_HOSTS:
        assert host not in text
    for field in SECRET_FIELDS:
        assert field not in text
    # The one protocol option with a token-like name: app-server account/read
    # must be asked not to refresh. A boolean false cannot copy a credential.
    assert '"refreshToken": False' in text
    assert "urllib.request" not in text and "urlopen" not in text


@pytest.mark.asyncio
async def test_a_tick_without_a_harness_report_exposes_unknown(
    tmp_path: Path, no_provider_account
):
    quota = _quota(tmp_path)
    await quota.tick()

    assert no_provider_account == []
    providers = {p["name"]: p for p in quota.snapshot()["providers"]}
    assert set(providers) == {p.name for p in HARNESS_ONLY}
    for wire in providers.values():
        assert wire["state"] == "unknown"
        assert wire["windows"] == []
        assert "not reported" in wire["note"]


@pytest.mark.asyncio
async def test_an_uninstalled_harness_has_no_empty_row(
    tmp_path: Path, monkeypatch, no_provider_account
):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    quota = _quota(tmp_path)
    await quota.tick()
    assert quota.snapshot()["providers"] == []


@pytest.mark.asyncio
async def test_a_harness_reported_reading_is_shown(tmp_path: Path, no_provider_account):
    quota = _quota(tmp_path)
    # Exactly the shape Claude Code's rate_limit_event carries.
    quota.observe(
        {
            "five_hour": {"utilization": 0.42, "resetsAt": 1_800_000_000},
            "seven_day": {"utilization": 0.10, "resetsAt": 1_800_500_000},
        }
    )

    assert no_provider_account == []
    providers = {p["name"]: p for p in quota.snapshot()["providers"]}
    claude = providers["claude"]
    assert claude["state"] == "ok"
    assert [w["kind"] for w in claude["windows"]] == ["session", "weekly_all"]
    assert claude["windows"][0]["percent"] == 42.0
    assert providers["cursor"]["state"] == "unknown"
    assert providers["opencode-go"]["state"] == "unknown"


@pytest.mark.asyncio
async def test_credentials_on_disk_never_reach_a_provider(
    tmp_path: Path, monkeypatch, no_provider_account
):
    """The old routes read these files. A canary token must stay unread, and a
    tick must neither fetch nor turn a canary into a reading."""
    canary = "sk-ant-oat01-canary-never-read"
    creds = tmp_path / "creds.json"
    creds.write_text(
        '{"claudeAiOauth": {"accessToken": "%s"}, '
        '"opencode-go": {"key": "%s"}, "accessToken": "%s"}' % (canary, canary, canary)
    )
    for variable in (
        "CLAUDE_CREDS",
        "CURSOR_AUTH",
        "OPENCODE_AUTH",
    ):
        monkeypatch.setenv(variable, str(creds))
    monkeypatch.setenv("CLAUDE_CONFIG", str(tmp_path / "no-harness-config.json"))

    opened: list[Path] = []
    real_open = Path.open

    def watched(self: Path, *args, **kwargs):
        if self == creds:
            opened.append(self)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", watched)

    quota = _quota(tmp_path)
    await quota.tick()

    assert no_provider_account == []
    assert opened == []
    shown = quota.snapshot()
    assert canary not in str(shown)
    assert all(p["windows"] == [] for p in shown["providers"])
