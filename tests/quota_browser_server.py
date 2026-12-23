"""Serve the browser quota cases with fresh Claude usage and a Go 429."""

import runpy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from aegis import app
from aegis.quota import CLAUDE, OPENCODE_GO, Quota
from aegis.quota.core import (
    QuotaError,
    QuotaSnapshot,
    QuotaWindow,
    account_hash,
    boot_clock,
)


def window(kind, percent, seconds):
    return QuotaWindow(
        kind, percent, "normal", datetime.now(UTC) + timedelta(seconds=seconds), True
    )


def claude_usage(_):
    return QuotaSnapshot(
        (window("session", 71, 11160), window("weekly_all", 47, 172800)),
        boot_clock(),
        "Claude Code · get_usage",
        account_hash("browser-test"),
    )


def go_usage(_):
    raise QuotaError("rate_limited", account=account_hash("browser-test"))


def quota_for_browser(publish):
    providers = tuple(
        replace(
            p, fetch=fetch, read_token=lambda: "fixture", account=lambda: "browser-test"
        )
        for p, fetch in ((CLAUDE, claude_usage), (OPENCODE_GO, go_usage))
    )
    quota = Quota(publish, providers=providers)
    quota.services["opencode-go"].observe(
        QuotaSnapshot(
            (window("rolling", 64, 3480),),
            boot_clock() - 840,
            "OpenCode Go usage",
            account_hash("browser-test"),
        )
    )
    return quota


if __name__ == "__main__":
    app.Quota = quota_for_browser
    runpy.run_module("aegis", run_name="__main__")
