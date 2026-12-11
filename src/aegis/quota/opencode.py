"""Read OpenCode's selected Console workspace, or the documented Go usage API.

The API uses the existing Go key as documented for external clients at
https://opencode.ai/docs/console/go#usage. An independent Console workspace
reading must never acquire the identity of the locally stored Go key.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .core import (
    account_hash,
    boot_clock,
    installed,
    QuotaError,
    QuotaProvider,
    QuotaSnapshot,
    QuotaWindow,
    _severity,
    _timestamp,
)

URL = "https://opencode.ai/inference/go/v1/usage"

# The endpoint's own window names, in the order they are worth reading. Any
# other key in ``usage`` is ignored rather than guessed at.
WINDOW_KINDS = ("rolling", "weekly", "monthly")


def _user_agent() -> str:
    try:
        from importlib.metadata import version

        return f"aegis/{version('aegis-harness')}"
    except Exception:  # noqa: BLE001 — an unknown version must not block a read
        return "aegis/0"


def _share() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))


def auth_path() -> Path:
    """Where OpenCode 1.x keeps its API keys. ``OPENCODE_AUTH`` overrides."""
    default = _share() / "opencode" / "auth.json"
    return Path(os.environ.get("OPENCODE_AUTH", str(default)))


def _go_key(entry: dict | None) -> str | None:
    if not isinstance(entry, dict) or entry.get("type") not in ("api", "key"):
        return None
    key = entry.get("key")
    return key if isinstance(key, str) and key else None


def _read_db_key() -> tuple[bool, str | None]:
    """Whether the current credential store exists, and the active Go key."""
    db = _share() / "opencode" / "opencode.db"
    if not db.is_file():
        return False, None
    try:
        conn = sqlite3.connect(
            f"{db.absolute().as_uri()}?mode=ro", uri=True, timeout=1.0
        )
        try:
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='credential'"
            ).fetchone():
                return False, None
            row = conn.execute(
                "SELECT value FROM credential WHERE integration_id = 'opencode-go'"
                " AND active = 1 ORDER BY time_updated DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        return True, _go_key(json.loads(row[0])) if row else None
    except (sqlite3.Error, ValueError, TypeError):
        return True, None


def read_key(path: Path | None = None) -> str | None:
    """The Go plan's API key, or None if there isn't a usable one.

    Never raises: a missing file, unreadable JSON and an absent entry are all
    the same answer — we cannot ask about quota. Note this is the ``opencode-go``
    entry specifically, not the ``opencode`` (Zen pay-as-you-go) one; they are
    separate accounts even when they currently hold the same key. OpenCode 2.x
    keeps it in its database and 1.x in ``auth.json``; the database is asked
    first unless a path or ``OPENCODE_AUTH`` names the file.
    """
    if path is None and "OPENCODE_AUTH" not in os.environ:
        has_store, key = _read_db_key()
        if has_store:
            return key
    p = path or auth_path()
    try:
        with Path(p).open() as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return _go_key(data.get("opencode-go"))


def parse_usage(payload: dict, *, now: float) -> QuotaSnapshot:
    """Build a snapshot from the response's ``usage`` object.

    Entries that cannot be read are dropped rather than failing the whole
    snapshot. Every window counts, so unlike the
    Anthropic payload there is no per-window active flag to honour.
    """
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return QuotaSnapshot(windows=(), fetched_at=now)

    windows: list[QuotaWindow] = []
    for kind in WINDOW_KINDS:
        raw = usage.get(kind)
        if not isinstance(raw, dict):
            continue
        percent = raw.get("percent")
        if (
            not isinstance(percent, (int, float))
            or isinstance(percent, bool)
            or not math.isfinite(percent)
            or not 0 <= percent <= 100
        ):
            continue
        reset = raw.get("resetsAt")
        resets_at = _timestamp(reset)
        if isinstance(reset, int) and not isinstance(reset, bool):
            try:
                resets_at = datetime.fromtimestamp(reset / 1000, timezone.utc)
            except (ValueError, OverflowError, OSError):
                pass
        if resets_at is not None and resets_at.tzinfo is None:
            resets_at = None
        windows.append(
            QuotaWindow(
                kind=kind,
                percent=float(percent),
                # ``status`` is "ok" in the healthy case, which is not one of the
                # severities we render — so this falls through to the percent
                # thresholds, while still honouring a real severity if one appears.
                severity=_severity(float(percent), raw.get("status")),
                resets_at=resets_at,
                is_active=True,
            )
        )
    return QuotaSnapshot(windows=tuple(windows), fetched_at=now)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_usage(
    key: str, *, timeout: float = 10.0, opener=None, now: float | None = None
) -> QuotaSnapshot:
    """Ask the endpoint. Blocking — callers run it off the event loop.

    The default opener refuses redirects.
    """
    request = urllib.request.Request(
        URL,
        headers={
            "Authorization": f"Bearer {key}",
            # Cloudflare fronts this endpoint and rejects urllib's default agent
            # with 403 "error code: 1010". Identify honestly instead of spoofing;
            # any real agent string is accepted.
            "User-Agent": _user_agent(),
        },
    )
    # The Go bearer belongs only to this endpoint. Never forward it on a redirect.
    open_url = opener or urllib.request.build_opener(_NoRedirect()).open
    try:
        with open_url(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            kind = "unauthorized"
        elif exc.code == 429:
            kind = "rate_limited"
        else:
            kind = "unreachable"
        raise QuotaError(kind) from exc
    except Exception as exc:  # noqa: BLE001 — every other failure is the same
        raise QuotaError("unreachable") from exc
    if not isinstance(payload, dict):
        raise QuotaError("unreachable")
    snapshot = parse_usage(payload, now=boot_clock() if now is None else now)
    if not snapshot.windows:
        raise QuotaError("no_reading")
    return replace(snapshot, source=URL, account=account_hash(key))


def fetch_limits(binary: str) -> QuotaSnapshot:
    try:
        run = subprocess.run(
            [binary, "api", "get", "/api/experimental/usage/limits"],
            capture_output=True,
            timeout=20,
            check=True,
            stdin=subprocess.DEVNULL,
        )
        data = json.loads(run.stdout).get("data")
        if isinstance(data, dict):
            snap = parse_usage({"usage": data.get("go")}, now=boot_clock())
            if snap.windows:
                return replace(snap, source="OpenCode CLI · Console workspace")
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        pass
    key = read_key()
    if not key:
        raise QuotaError("no_reading")
    try:
        return fetch_usage(key)
    except QuotaError as exc:
        raise QuotaError(exc.kind, account=account_hash(key)) from None


PROVIDER = QuotaProvider(
    name="opencode-go",
    label="OpenCode Go",
    harness="opencode",
    bar_windows=(("rolling", "5 hours"), ("weekly", "week"), ("monthly", "month")),
    fetch=fetch_limits,
    read_token=lambda: shutil.which("opencode"),
    available=installed("opencode"),
    shared_cache=False,
    # `monthly` is a calendar month, so 30 days is an approximation: on a
    # 31-day month it overstates the elapsed fraction by 3.3% and understates
    # the projection by about the same, which can only change a colour within
    # three points of a threshold. Calendar arithmetic for one window of one
    # provider is not worth the union type in `window_spans`.
    window_spans={
        "rolling": 5 * 3600,
        "weekly": 7 * 86400,
        "monthly": 30 * 86400,
    },
)
