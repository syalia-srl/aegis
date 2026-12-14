"""Cursor subscription quota: no permitted source, so the gauges say unknown.

Cursor's plan has two included pools, Auto and API, both resetting with the
billing month. Cursor's agent speaks ACP and reports no usage over it, and no
official CLI command reports the pools. Aegis therefore has no source the
installed harness provides, and does not read the CLI's or the editor's stored
token and call Cursor's private dashboard endpoint (CONSTITUTION.md,
HARNESS-1). The provider stays in the registry so a session on it can say the
reading is unknown rather than invent one.
"""

from __future__ import annotations

from ...quota.core import QuotaProvider, installed

# Longest month. Used only when a reading has no cycle of its own, so a pace
# line can still be offered. A real cycle replaces it (core.QuotaWindow.span_s).
MONTH_S = 31 * 86400


PROVIDER = QuotaProvider(
    name="cursor",
    label="Cursor",
    harness="cursor",
    bar_windows=(("auto", "Auto"), ("api", "API")),
    available=installed("cursor-agent"),
    window_spans={"auto": MONTH_S, "api": MONTH_S},
)
