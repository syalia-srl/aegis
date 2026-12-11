"""OpenCode Go quota: no permitted source, so the gauges say unknown.

OpenCode stores API keys for its 1.x and 2.x clients, but no official CLI
command reports the Go plan's windows, and the harness stream carries no quota
event. Aegis therefore has no source the installed harness provides, and does
not read those keys and call the Zen gateway's private usage endpoint
(CONSTITUTION.md, HARNESS-1). The provider stays in the registry so a session
on it can say the reading is unknown rather than invent one.
"""

from __future__ import annotations

from .core import QuotaProvider, installed


PROVIDER = QuotaProvider(
    name="opencode-go",
    label="OpenCode Go",
    harness="opencode",
    bar_windows=(("rolling", "5 hours"), ("weekly", "week"), ("monthly", "month")),
    available=installed("opencode"),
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
