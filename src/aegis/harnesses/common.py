"""Shared harness types and the default harness behavior.

The types themselves live in ``events.py`` so a caller can read them without
loading the harness ports. ``DefaultHarness`` is the abstract harness: it
holds the common ports and the name used when a stored record names none.
"""

from __future__ import annotations

from ..harness_ports import PERMISSIONS, Ports
from .catalog import DEFAULT_NAME
from .events import *  # noqa: F403
from .events import (  # noqa: F401 — the names callers import from here
    DESC_MAX,
    TURN_BEARING,
    Catalog,
    CommandEcho,
    CommandOutput,
    Compact,
    ControlError,
    Delta,
    Echo,
    Event,
    ExternalUser,
    Garbled,
    Ignored,
    Init,
    LocalCommand,
    Model,
    Notice,
    RateLimit,
    Reset,
    Result,
    Step,
    Text,
    Thinking,
    Title,
    ToolCall,
    ToolOutput,
    Usage,
    _SOURCE,
    _doc,
)

EFFORTS = ("low", "medium", "high", "xhigh", "max")


class DefaultHarness(Ports):
    """Common behavior every harness inherits, and the fallback for a missing name."""

    name = DEFAULT_NAME
    label = "Claude Code"
    src = "claude"
    cache_ttl_s: int | None = None
    park_measured = False
    free_provider_selector = False
    replaceable_tools: tuple[str, ...] = ()
    scan_prices = False
    scan_default_model = "opus"
    keeps_shell_cwd = False
    efforts: tuple[str, ...] = EFFORTS
    permissions: tuple[str, ...] = PERMISSIONS
    models_available = True
    models_why = ""
    sign_in = False
    sign_in_paste = False
    sign_in_note = ""
    sign_in_label = ""
    default_bin = ""
    dynamic_models = False
    cascade_offered = False
    settings_agent = False
    web = False
    quota_by_model_prefix = False
    context_estimated = False
    native_locks = False
    keeps_background = False
    mcp_env_conflict = False
    cleans_resume = False

    def sweep(self) -> None:
        """End leftover processes of this harness. Most harnesses leave none."""
        return None

    def mcp_conflict(self, servers, environ) -> str | None:
        """Why these MCP servers cannot start on this harness, or None."""
        return None

    def credential_result(self, output: str) -> str | None:
        """Why a credential probe failed, or None when the credential works."""
        return None

    def propose(self, found) -> list:
        """Agents a first config gets from this harness, if it proposes any."""
        return []

    def read_usage(self, line: str):
        """Usage carried by one stored line, or None when the line has none."""
        return None

    def resume_leftovers(
        self, resume_id: str, *, state_root, log_id: str, claude_home
    ) -> list:
        """Files this harness left for a resume, as ``(kind, path)`` pairs."""
        return []
