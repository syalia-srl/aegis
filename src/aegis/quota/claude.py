"""Claude subscription quota, as Claude Code reports it on a turn.

Claude Code emits a ``rate_limit_event`` carrying ``unifiedWindows`` on each
turn, and ``quota/__init__.py`` feeds it to the gauges. Aegis reads no OAuth
token and calls no Anthropic endpoint: the installed harness is the only source
of the account's usage (CONSTITUTION.md, HARNESS-1). Before a turn reports, the
value is unknown.

The account's local id, from Claude Code's own config, is read only to tell two
accounts apart on one screen; its hash is all that reaches the wire.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .core import QuotaProvider, QuotaSnapshot, QuotaWindow, _severity, installed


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
    return QuotaSnapshot(windows=tuple(out), fetched_at=now) if out else None


PROVIDER = QuotaProvider(
    name="claude",
    label="Claude",
    harness="claude-code",
    # The two windows the gauges draw; the stream reports more.
    bar_windows=(("session", "5 hours"), ("weekly_all", "week")),
    available=installed("claude"),
    account=account_id,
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
