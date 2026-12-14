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


def _cli() -> tuple[Any, ...]:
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


def _packages():
    from . import web_agent

    return (*_CLI, web_agent)


def usage_reader(src: str):
    """The usage reader declared by the harness whose stored lines use ``src``."""
    from importlib import import_module

    for module in _packages():
        if getattr(module, "SRC", None) != src:
            continue
        try:
            return import_module(f"{module.__name__}.usage")
        except ModuleNotFoundError:
            return None
    return None


def parsers() -> dict:
    """Parser class for each stored src tag, declared by the harness packages."""
    from importlib import import_module

    found = {}
    for module in _packages():
        src = getattr(module, "SRC", None)
        if not src or src in found:
            continue
        found[src] = import_module(f"{module.__name__}.stream").Parser
    return found


def quota_providers():
    """Quota providers declared by each harness package, in catalog order."""
    from importlib import import_module

    found = []
    seen = set()
    for module in _packages():
        try:
            quota = import_module(f"{module.__name__}.quota")
        except ModuleNotFoundError:
            continue
        declared = []
        provider = getattr(quota, "PROVIDER", None)
        if provider is not None:
            declared.append(provider)
        declared.extend(getattr(quota, "PROVIDERS", ()) or ())
        for item in declared:
            if getattr(item, "name", None) in seen:
                continue
            if getattr(item, "name", None) is None:
                continue
            seen.add(item.name)
            found.append(item)
    return tuple(found)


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
