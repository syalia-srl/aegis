"""The declaration of every harness Aegis can construct.

Each adapter owns its name, default binary and label. This catalog gathers
those declarations and builds the adapter.
"""

from __future__ import annotations

from typing import Any

from . import claude_code, codex, cursor, opencode, pi, web


_CLI = (claude_code, opencode, codex, cursor, pi)


def names() -> tuple[str, ...]:
    return (*(module.NAME for module in _CLI), *web.declared())


def default_bin(name: str) -> str:
    for module in _CLI:
        if module.NAME == name:
            return getattr(module.declared(), "default_bin", module.DEFAULT_BIN)
    return web.DEFAULT_BIN


def labels() -> dict[str, str]:
    found = {module.NAME: module.declared().label for module in _CLI}
    for name, provider in web.declared().items():
        found[name] = provider.label
    return found


def build(name: str, binary: str | None = None) -> Any:
    for module in _CLI:
        if module.NAME == name:
            cls = module.declared()
            chosen = (
                binary
                if binary is not None
                else getattr(cls, "default_bin", module.DEFAULT_BIN)
            )
            return cls(chosen)
    provider = web.declared().get(name)
    if provider is None:
        raise ValueError(f"no harness named {name!r}")
    from ..web_agent.harness import WebHarness

    return WebHarness(provider)
