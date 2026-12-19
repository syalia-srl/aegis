"""Freebuff behind the harness interface: the official CLI on a private PTY.

Freebuff is a user-directed, ad-supported coding CLI. Its driver keeps the
conversation in its own session-scoped config directory, reads the saved
``chat-messages.json`` snapshot into the transcript, and leaves model and
effort selection to the CLI.
"""

from __future__ import annotations

from pathlib import Path

from ..claude.control import Catalog
from ..harness import Launch
from .process import FreebuffProcess, _catalog


class Freebuff:
    name = "freebuff"
    src = "freebuff"
    label = "Freebuff"
    steers_mid_turn = False
    steers_notices = False
    mcp_transports = frozenset()
    contains = frozenset()
    tool_prefix = "mcp__aegis__"

    def __init__(self, bin: str) -> None:
        self.bin = bin

    def process(self, launch: Launch) -> FreebuffProcess:
        return FreebuffProcess(self.bin, launch)

    async def probe(self, spec, stderr_path: Path) -> Catalog:
        return _catalog()
