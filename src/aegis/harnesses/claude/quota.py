"""Claude subscription quota from its native get_usage request and turn events.

The account's local id, from Claude Code's own config, is read only to tell two
accounts apart on one screen; its hash is all that reaches the wire.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from ... import launch
from ...quota.core import (
    QuotaError,
    QuotaProvider,
    QuotaSnapshot,
    QuotaWindow,
    _severity,
    _timestamp,
    account_hash,
    boot_clock,
    installed,
)


def config_path() -> Path:
    """Claude Code's own config, which names the signed-in account.
    ``CLAUDE_CONFIG`` overrides."""
    return Path(os.environ.get("CLAUDE_CONFIG", str(Path.home() / ".claude.json")))


def account_id(path: Path | None = None) -> str | None:
    """The signed-in account's uuid from the harness's own config, or None.
    Never raises."""
    try:
        with (path or config_path()).open() as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    uuid = (data.get("oauthAccount") or {}).get("accountUuid")
    return uuid if isinstance(uuid, str) and uuid else None


# Claude Code's stream names its windows apart from the endpoint's kinds.
STREAM_KINDS = {
    "five_hour": "session",
    "seven_day": "weekly_all",
    "seven_day_opus": "weekly_opus",
}


def parse_stream(windows: dict, *, now: float) -> QuotaSnapshot | None:
    """A snapshot from a ``rate_limit_event``'s ``unifiedWindows``, where
    utilization is a fraction and ``resetsAt`` Unix seconds; None when no
    window can be read."""
    out: list[QuotaWindow] = []
    for name, raw in windows.items():
        kind = STREAM_KINDS.get(name)
        if kind is None or not isinstance(raw, dict):
            continue
        u = raw.get("utilization")
        if not isinstance(u, (int, float)) or isinstance(u, bool):
            continue
        percent = round(float(u) * 100, 1)
        resets = raw.get("resetsAt")
        out.append(
            QuotaWindow(
                kind=kind,
                percent=percent,
                severity=_severity(percent, None),
                resets_at=datetime.fromtimestamp(resets, timezone.utc)
                if isinstance(resets, (int, float)) and not isinstance(resets, bool)
                else None,
                is_active=False,
            )
        )
    # The event carries no account ID. The login may have changed since the
    # emitting process started, so the current config cannot identify it.
    return (
        QuotaSnapshot(tuple(out), now, "Claude Code · rate_limit_event")
        if out
        else None
    )


def fetch_limits(binary: str) -> QuotaSnapshot:
    """Ask Claude Code for its /usage data without submitting a model prompt."""
    identity = account_hash(account_id())
    request = {
        "type": "control_request",
        "request_id": "quota",
        "request": {"subtype": "get_usage", "skip_behaviors": True},
    }
    try:
        run = launch.run(
            [
                binary,
                "-p",
                "--safe-mode",
                "--no-session-persistence",
                "--tools",
                "",
                "--strict-mcp-config",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
            ],
            input=json.dumps(request) + "\n",
            text=True,
            timeout=15,
        )
        run.check_returncode()
        for line in run.stdout.splitlines():
            event = json.loads(line)
            if event.get("type") != "control_response":
                continue
            reply = event.get("response", {})
            if reply.get("request_id") != "quota" or reply.get("subtype") != "success":
                continue
            raw = reply.get("response", {}).get("rate_limits")
            if not isinstance(raw, dict):
                break
            windows = []
            for name, kind in STREAM_KINDS.items():
                entry = raw.get(name)
                if not isinstance(entry, dict):
                    continue
                pct = entry.get("utilization")
                if (
                    isinstance(pct, bool)
                    or not isinstance(pct, (int, float))
                    or not 0 <= pct <= 100
                ):
                    continue
                reset = _timestamp(entry.get("resets_at"))
                windows.append(
                    QuotaWindow(
                        kind,
                        pct,
                        _severity(pct, None),
                        reset if reset and reset.tzinfo else None,
                        False,
                    )
                )
            if windows and identity == account_hash(account_id()):
                return QuotaSnapshot(
                    tuple(windows), boot_clock(), "Claude Code · get_usage", identity
                )
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise QuotaError("no_reading")


PROVIDER = QuotaProvider(
    parse_report=parse_stream,
    name="claude",
    label="Claude",
    harness="claude-code",
    # The two windows the gauges draw; the stream reports more.
    bar_windows=(("session", "5 hours"), ("weekly_all", "week")),
    available=installed("claude"),
    account=account_id,
    fetch=fetch_limits,
    read_token=lambda: shutil.which("claude"),
    shared_cache=False,
    poll_s=300,
    turn_floor_s=300,
    # The five-hour window starts at the first message of a session and the
    # weekly ones roll on a fixed boundary, so in both cases the start is
    # `resets_at` minus the span. The stream says neither.
    window_spans={
        "session": 5 * 3600,
        "weekly_all": 7 * 86400,
        "weekly_opus": 7 * 86400,
        # Live in the stream as of 2026-09-27, resetting on the same boundary
        # as weekly_all. A kind we get wrong here loses its projection, it does
        # not gain a wrong one: an over-long reset trips the skew guard.
        "weekly_scoped": 7 * 86400,
    },
)
