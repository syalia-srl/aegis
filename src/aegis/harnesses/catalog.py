"""The declaration of every harness Aegis can construct.

Each adapter package owns its name and default binary. This catalog gathers
those declarations and builds the adapter.
"""

from __future__ import annotations

from typing import Any

from . import claude, codex, cursor, opencode, pi


_CLI = (claude, opencode, codex, cursor, pi)

# Records written before a harness name was stored were Claude Code sessions.
DEFAULT_NAME = "claude-code"


def default_name() -> str:
    """The harness used when a stored record names none."""
    return DEFAULT_NAME


def _cli() -> tuple[type, ...]:
    from .claude.harness import ClaudeCode
    from .codex.harness import Codex
    from .cursor.harness import Cursor
    from .opencode.harness import OpenCode
    from .pi.harness import Pi

    return (ClaudeCode, OpenCode, Codex, Cursor, Pi)


def names() -> tuple[str, ...]:
    from .web_agent.providers import PROVIDERS

    return (*(module.NAME for module in _CLI), *PROVIDERS)


def chosen_bins(
    claude_bin: str,
    opencode_bin: str,
    codex_bin: str = "codex",
    cursor_bin: str = "cursor-agent",
    pi_bin: str = "pi",
) -> dict[str, str]:
    """Map the host's positional binary arguments onto harness names."""
    return {
        claude.NAME: claude_bin,
        opencode.NAME: opencode_bin,
        codex.NAME: codex_bin,
        cursor.NAME: cursor_bin,
        pi.NAME: pi_bin,
    }


def usage_reader(src: str):
    """The usage reader declared by the harness whose stored lines use ``src``."""
    if src == "claude":
        from .claude import usage

        return usage
    if src == "codex":
        from .codex import usage

        return usage
    if src == "opencode":
        from .opencode import usage

        return usage
    if src == "cursor":
        from .cursor import usage

        return usage
    return None


def parsers() -> dict:
    """Parser class for each stored src tag, declared by the harness packages."""
    from .claude.stream import Parser as ClaudeParser
    from .codex.stream import Parser as CodexParser
    from .cursor.stream import Parser as CursorParser
    from .opencode.stream import Parser as OpenCodeParser
    from .pi.stream import Parser as PiParser
    from .web_agent.stream import Parser as WebParser

    return {
        "claude": ClaudeParser,
        "opencode": OpenCodeParser,
        "codex": CodexParser,
        "cursor": CursorParser,
        "pi": PiParser,
        "web": WebParser,
    }


def default_bin(name: str) -> str:
    for module in _CLI:
        if module.NAME == name:
            return module.DEFAULT_BIN
    return ""


def labels() -> dict[str, str]:
    from .web_agent.providers import PROVIDERS

    found = {cls.name: cls.label for cls in _cli()}
    for name, provider in PROVIDERS.items():
        found[name] = provider.label
    return found


def build_from_bins(name: str, bins: dict[str, str]) -> Any:
    """Construct ``name`` with the binary the host chose for it."""

    filled = chosen_bins(
        bins.get(claude.NAME, default_bin(claude.NAME)),
        bins.get(opencode.NAME, default_bin(opencode.NAME)),
        bins.get(codex.NAME, default_bin(codex.NAME)),
        bins.get(cursor.NAME, default_bin(cursor.NAME)),
        bins.get(pi.NAME, default_bin(pi.NAME)),
    )
    from ..harness import harness_for

    return harness_for(
        name,
        filled[claude.NAME],
        filled[opencode.NAME],
        filled[codex.NAME],
        filled[cursor.NAME],
        filled[pi.NAME],
    )


def build(name: str, binary: str | None = None) -> Any:
    for module, cls in zip(_CLI, _cli(), strict=True):
        if module.NAME == name:
            chosen = binary if binary is not None else module.DEFAULT_BIN
            return cls(chosen)
    from .web_agent.providers import PROVIDERS

    provider = PROVIDERS.get(name)
    if provider is None:
        raise ValueError(f"no harness named {name!r}")
    from .web_agent.harness import WebHarness

    return WebHarness(provider)
