"""ChatGPT subscription quota through Codex's authenticated app-server.

No OAuth token is copied, refreshed or read: Codex owns authentication. A short
probe asks ``account/read`` (with ``refreshToken: false``) and then
``account/rateLimits/read`` without opening a thread or calling a model. Both
answers are the installed harness's own; aegis reads no ``auth.json`` keyring
or token file to decide whether a login exists or which account it is.

The account identity that reaches the cache and the wire is the email the
app-server reports for a ChatGPT account, hashed so only a short tag leaves
this process. When the app-server reports no email, the identity stays unknown:
aegis does not fall back to a plan name, an auth mode or a local file, and an
unknown identity never adopts a reading cached for some other login. The
returned window duration, not primary/secondary position, determines whether a
bucket is the five-hour or weekly allowance (#105). The protocol is OpenAI's
Codex app-server documentation, auth endpoints and ``account/read``.
"""

from __future__ import annotations

import asyncio
import math
import shutil
import tempfile
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from .core import (
    QuotaError,
    QuotaProvider,
    QuotaSnapshot,
    QuotaWindow,
    _severity,
    boot_clock,
)

# The account the last account/read reported, for the wire and the cache tag.
# It is None until a probe answers and whenever the answer names no email.
_ACCOUNT: str | None = None

# Auth modes account/read may report for a ChatGPT subscription. API keys,
# Bedrock, agent identities and personal tokens are not plan quota.
_PLAN_TYPES = ("chatgpt", "chatgptAuthTokens")


def _remember(account: object) -> bool:
    """Store the identity account/read reported and say whether it has a plan.

    Only the reported email identifies an account. A null or absent email
    leaves the identity unknown rather than inventing one from the type, the
    plan name or a local file.
    """
    global _ACCOUNT
    if not isinstance(account, dict):
        _ACCOUNT = None
        return False
    # JSON decodes objects as dict; pin the key and value types for the checker.
    entry = cast("Mapping[str, object]", account)
    if entry.get("type") not in _PLAN_TYPES:
        _ACCOUNT = None
        return False
    email = entry.get("email")
    _ACCOUNT = email.strip() if isinstance(email, str) and email.strip() else None
    return True


def read_token(path: Path | None = None) -> str | None:
    """A probe executable, not a token: Codex decides whether it has a login.

    ``path`` is accepted for the provider seam's signature and ignored; no
    local credential or account file is opened. None when Codex is absent, so
    an uninstalled harness is never probed.
    """
    return shutil.which("codex")


def account_id(path: Path | None = None) -> str | None:
    """The account identity the last account/read reported, or None."""
    return _ACCOUNT


def parse_limits(payload: dict, *, now: float) -> QuotaSnapshot:
    """Read Codex's bucket, retaining the actual span and Unix-second reset.

    New servers carry multiple buckets; prefer codex over the legacy single
    bucket. Do not combine unrelated model allowances into one percentage.
    """
    by_id = payload.get("rateLimitsByLimitId")
    limits = by_id.get("codex") if isinstance(by_id, dict) else None
    if not isinstance(limits, dict):
        limits = payload.get("rateLimits")
    if not isinstance(limits, dict):
        raise QuotaError("unreachable")
    windows = []
    seen = set()
    for slot in ("primary", "secondary"):
        raw = limits.get(slot)
        if not isinstance(raw, dict):
            continue
        percent, mins, reset = (
            raw.get(k) for k in ("usedPercent", "windowDurationMins", "resetsAt")
        )
        if (
            isinstance(percent, bool)
            or not isinstance(percent, (int, float))
            or not math.isfinite(percent)
            or not 0 <= percent <= 100
        ):
            continue
        span = (
            float(mins) * 60
            if isinstance(mins, (int, float))
            and not isinstance(mins, bool)
            and math.isfinite(mins)
            and mins > 0
            else None
        )
        kind = "session" if span == 18000 else "weekly_all" if span == 604800 else slot
        if kind in seen:
            continue
        resets_at = None
        if (
            isinstance(reset, (int, float))
            and not isinstance(reset, bool)
            and math.isfinite(reset)
        ):
            try:
                resets_at = datetime.fromtimestamp(reset, timezone.utc)
            except (ValueError, OverflowError, OSError):
                pass
        windows.append(
            QuotaWindow(
                kind, float(percent), _severity(percent, None), resets_at, True, span
            )
        )
        seen.add(kind)
    if not windows:
        raise QuotaError("unreachable")
    return QuotaSnapshot(tuple(windows), now)


async def _read_limits(bin: str, timeout: float) -> dict:
    from .. import launch
    from ..codex.process import CodexProcess
    from ..harness import Launch

    with tempfile.TemporaryDirectory(prefix="aegis-codex-quota-") as folder:
        root = Path(folder)
        process = CodexProcess(
            bin,
            Launch(
                cwd=root,
                model="",
                effort="",
                permission="read",
                resume_id=None,
                mcp=None,
                system_prompt=None,
                stderr_path=root / "stderr",
                via=launch.resolve_via(),
                on_line=lambda _: None,
                on_exit=lambda *_: None,
            ),
        )
        try:
            await process._spawn()
            # Ask the harness who is signed in without forcing a token refresh.
            answer = await process._call(
                "account/read", {"refreshToken": False}, timeout
            )
            if not _remember(answer.get("account")):
                # An API key, Bedrock, no login or an identity the harness does
                # not describe: no subscription windows to report.
                raise QuotaError("no_credentials")
            return await process._call("account/rateLimits/read", {}, timeout)
        finally:
            await process.terminate()


def fetch_usage(
    bin: str, *, timeout: float = 10, now: float | None = None
) -> QuotaSnapshot:
    from ..codex.process import RpcError

    try:
        payload = asyncio.run(_read_limits(bin, timeout))
    except RpcError as exc:
        message = str(exc).lower()
        kind = (
            "unauthorized"
            if any(s in message for s in ("auth", "login", "sign in"))
            else "rate_limited"
            if "429" in message
            else "unreachable"
        )
        raise QuotaError(kind) from None
    except (OSError, TimeoutError, ConnectionError, ValueError, TypeError):
        raise QuotaError("unreachable") from None
    return parse_limits(payload, now=boot_clock() if now is None else now)


PROVIDER = QuotaProvider(
    name="codex",
    label="ChatGPT",
    harness="codex",
    bar_windows=(
        ("session", "5 hours"),
        ("weekly_all", "week"),
        ("primary", "primary"),
        ("secondary", "secondary"),
    ),
    fetch=fetch_usage,
    read_token=read_token,
    account=account_id,
    window_spans={"session": 18000, "weekly_all": 604800},
    poll_s=60,
    turn_floor_s=30,
)
