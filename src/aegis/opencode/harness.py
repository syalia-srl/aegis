"""OpenCode behind the harness interface: ``opencode serve`` over HTTP."""

from __future__ import annotations

from pathlib import Path

from ..claude.control import Catalog
from ..harness import Launch
from .process import OpenCodeProcess, probe
from .stream import LABEL


class OpenCode:
    name = "opencode"
    src = "opencode"
    label = LABEL
    # A notice written at a tool call is read inside the running turn: measured
    # on 2.1.2 with a real model, 2026-11-30 (#1205). A person's message still
    # waits for the turn to end, which is the route #880 left untested.
    steers_mid_turn = False
    steers_notices = True
    mcp_transports = frozenset({"http", "stdio"})
    contains = frozenset({"harness_tools", "isolated"})
    tool_prefix = "aegis_"

    def __init__(self, bin: str) -> None:
        self.bin = bin

    def process(self, launch: Launch) -> OpenCodeProcess:
        return OpenCodeProcess(self.bin, launch)

    async def probe(self, spec, stderr_path: Path) -> Catalog:
        return await probe(self.bin, spec.cwd, stderr_path)
